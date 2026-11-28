"""Shared read-only ready-issue snapshots; held callers never construct dependencies."""

import copy
import re
import threading
import time
from datetime import datetime
from urllib.parse import urlsplit

from autofix.gitlab import GitLabError
from autofix.models import Identity
from autofix.monitoring_types import APIError, display_text, timestamp
from autofix.rules import issue_ready

PAGE_SIZE = 10
ISSUE_WEB_PATH = re.compile(r"/[A-Za-z0-9_./-]+/-/(?:issues|work_items)/[1-9][0-9]*")


def _iso_timestamp(value):
    try:
        parsed = datetime.fromisoformat(value or "")
        if parsed.tzinfo is not None:
            return timestamp(parsed.timestamp())
    except (ValueError, TypeError, OverflowError):
        pass
    return None


class ReadyIssues:
    """Bounded inventory of open issues assigned to the Automation Owner and ready."""

    def __init__(self, settings, execution_context, *, clock=time.monotonic):
        self.settings = settings
        self.execution_context = execution_context
        self.clock = clock
        self._lock = threading.Lock()
        self._pages = {}

    def snapshot(self, project_id, page=1):
        if (
            project_id not in self.settings.projects
            or type(page) is not int
            or not 1 <= page <= 100
        ):
            raise APIError(422, "invalid_fields", "Choose a configured project and bounded page.")
        with self._lock:
            context = self.execution_context()
            cached = self._pages.get((project_id, page))
            if context is not None:
                api, identity, epoch = context
                token = (identity.id, epoch)
                if cached and cached["token"] != token:
                    cached = None
                if cached is None or self.clock() - cached["checked"] >= 30:
                    try:
                        data = api.ready_issues(
                            project_id, identity.id, page=page, deadline=self.clock() + 5
                        )
                        items = [
                            self._project(row, project_id, identity.id) for row in data["items"]
                        ]
                        if len(items) > PAGE_SIZE:
                            raise ValueError("Oversized metadata page")
                        next_page = data.get("next_page")
                        if next_page is not None and (
                            type(next_page) is not int or next_page != page + 1 or next_page > 100
                        ):
                            raise ValueError("Invalid metadata continuation")
                        current = self.execution_context()
                        if current is None or (current[1].id, current[2]) != token:
                            return self._reply(project_id, page, cached, stale=True)
                        cached = {
                            "token": token,
                            "checked": self.clock(),
                            "owner_id": identity.id,
                            "items": items,
                            "next_page": next_page,
                            "gitlab_observed_at": timestamp(now=True),
                            "failed": False,
                        }
                        self._pages[(project_id, page)] = cached
                    except (GitLabError, KeyError, TypeError, ValueError, OSError):
                        cached = cached or {
                            "token": token,
                            "owner_id": identity.id,
                            "items": [],
                            "next_page": None,
                            "gitlab_observed_at": None,
                        }
                        cached["checked"] = self.clock()
                        cached["failed"] = True
                        self._pages[(project_id, page)] = cached
                        return self._reply(project_id, page, cached, stale=True)
            return self._reply(
                project_id,
                page,
                cached,
                stale=context is None or cached is None or cached.get("failed", False),
            )

    def _reply(self, project_id, page, cached, *, stale):
        observed = bool(cached and cached["gitlab_observed_at"])
        return {
            "items": copy.deepcopy(cached["items"]) if cached else [],
            "page": page,
            "page_size": PAGE_SIZE,
            "next_page": cached["next_page"] if cached else None,
            "owner_id": cached["owner_id"] if cached else self.settings.user_id,
            "availability": "cached"
            if stale and observed
            else "available"
            if observed
            else "unavailable",
            "stale": stale,
            "reason": "Issue data is stale; automation is held or GitLab is unavailable."
            if stale and observed
            else "Ready-issue snapshot unavailable; held or GitLab unavailable."
            if stale
            else None,
            "gitlab_observed_at": cached["gitlab_observed_at"] if cached else None,
            "observed_at": timestamp(now=True),
        }

    def _project(self, row, project_id, owner_id):
        if (
            not isinstance(row, dict)
            or row.get("project_id") != project_id
            or type(row.get("iid")) is not int
            or not 1 <= row["iid"] < 2**53
        ):
            raise ValueError("Untrusted ready-issue metadata")
        owner = Identity(owner_id, "configured-owner")
        ready = issue_ready(row, owner)
        if not ready:
            raise ValueError("Issue is not ready for the configured owner")
        project = self.settings.projects[project_id]
        created_at = _iso_timestamp(row.get("created_at"))
        updated_at = _iso_timestamp(row.get("updated_at"))
        raw_blockers = row.get("blocked_by", [])
        if not isinstance(raw_blockers, list) or len(raw_blockers) > 100:
            raise ValueError("Untrusted ready-issue blocker metadata")
        blocked_by = [self._project_blocker(item, project_id) for item in raw_blockers]
        return {
            "project_id": project_id,
            "issue_iid": row["iid"],
            "title": display_text(row.get("title"), self.settings, 512) or "",
            "assigned_owner_id": owner_id,
            "readiness": "ready",
            "created_at": created_at,
            "updated_at": updated_at,
            "blocked_by": blocked_by,
            "web_url": f"{self.settings.gitlab_url}/{project.path}/-/issues/{row['iid']}",
        }

    def _project_blocker(self, item, current_project_id):
        if not isinstance(item, dict):
            raise ValueError("Untrusted ready-issue blocker metadata")
        blocker_project_id = item.get("project_id")
        blocker_iid = item.get("iid", item.get("issue_iid"))
        if (
            type(blocker_project_id) is not int
            or not 1 <= blocker_project_id < 2**53
            or type(blocker_iid) is not int
            or not 1 <= blocker_iid < 2**53
        ):
            raise ValueError("Untrusted ready-issue blocker identifier")
        if blocker_project_id == current_project_id:
            reference = f"#{blocker_iid}"
        elif blocker_project_id in self.settings.projects:
            reference = f"{self.settings.projects[blocker_project_id].path}#{blocker_iid}"
        else:
            refs = item.get("references")
            raw_ref = (
                refs.get("full") or refs.get("relative")
                if isinstance(refs, dict)
                else item.get("reference")
            )
            reference = (
                display_text(raw_ref, self.settings, 255)
                or f"project #{blocker_project_id} issue #{blocker_iid}"
            )
        web_url = None
        if blocker_project_id in self.settings.projects:
            blocker_project = self.settings.projects[blocker_project_id]
            web_url = f"{self.settings.gitlab_url}/{blocker_project.path}/-/issues/{blocker_iid}"
        else:
            raw_url = item.get("web_url")
            if isinstance(raw_url, str) and len(raw_url) <= 4096:
                parsed = urlsplit(raw_url)
                base = urlsplit(self.settings.gitlab_url)
                if (
                    (parsed.scheme, parsed.netloc) == (base.scheme, base.netloc)
                    and parsed.scheme in {"http", "https"}
                    and not parsed.username
                    and not parsed.password
                    and not parsed.query
                    and not parsed.fragment
                    and ISSUE_WEB_PATH.fullmatch(parsed.path)
                ):
                    web_url = raw_url
        return {
            "project_id": blocker_project_id,
            "issue_iid": blocker_iid,
            "reference": reference,
            "title": display_text(item.get("title"), self.settings, 512) or "",
            "web_url": web_url,
        }
