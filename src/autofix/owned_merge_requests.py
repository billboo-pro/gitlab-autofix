"""Shared read-only owned-MR snapshots; held callers never construct dependencies."""

import copy
import re
import threading
import time
from datetime import datetime

from autofix.config import project_owner_id
from autofix.failure_class import classify_jobs
from autofix.gitlab import GitLabError
from autofix.monitoring_types import APIError, display_text, timestamp

PAGE_SIZE = 10
SHA = re.compile(r"[a-f0-9]{40}$")
STATUSES = {
    "created",
    "waiting_for_resource",
    "preparing",
    "pending",
    "running",
    "success",
    "failed",
    "canceled",
    "canceling",
    "skipped",
    "manual",
    "scheduled",
    "waiting_for_callback",
}


class OwnedMergeRequests:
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
                owner_id = project_owner_id(self.settings, project_id)
                token = (identity.id, epoch, owner_id)
                if cached and cached["token"] != token:
                    cached = None
                if cached is None or self.clock() - cached["checked"] >= 30:
                    try:
                        extra = (
                            {"include_failures": True}
                            if getattr(self.settings, "review_remediation", False)
                            else {}
                        )
                        try:
                            data = api.owned_merge_requests(
                                project_id,
                                owner_id,
                                page=page,
                                deadline=self.clock() + 5,
                                **extra,
                            )
                        except TypeError:
                            data = api.owned_merge_requests(
                                project_id, owner_id, page=page, deadline=self.clock() + 5
                            )
                        items = [
                            self._project(row, project_id, owner_id) for row in data["items"]
                        ]
                        if len(items) > PAGE_SIZE:
                            raise ValueError("Oversized metadata page")
                        next_page = data.get("next_page")
                        if next_page is not None and (
                            type(next_page) is not int or next_page != page + 1 or next_page > 100
                        ):
                            raise ValueError("Invalid metadata continuation")
                        current = self.execution_context()
                        if current is None or (current[1].id, current[2]) != token[:2]:
                            return self._reply(project_id, page, cached, stale=True)
                        cached = {
                            "token": token,
                            "checked": self.clock(),
                            "owner_id": owner_id,
                            "items": items,
                            "next_page": next_page,
                            "gitlab_observed_at": timestamp(now=True),
                            "failed": False,
                        }
                        self._pages[(project_id, page)] = cached
                    except (GitLabError, KeyError, TypeError, ValueError, OSError):
                        cached = cached or {
                            "token": token,
                            "owner_id": owner_id,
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
            "owner_id": cached["owner_id"]
            if cached
            else project_owner_id(self.settings, project_id),
            "availability": "cached"
            if stale and observed
            else "available"
            if observed
            else "unavailable",
            "stale": stale,
            "reason": "MR data is stale; automation is held or GitLab is unavailable."
            if stale and observed
            else "Owned MR snapshot unavailable; held or GitLab unavailable."
            if stale
            else None,
            "gitlab_observed_at": cached["gitlab_observed_at"] if cached else None,
            "observed_at": timestamp(now=True),
        }

    def _project(self, row, project_id, owner_id):
        if (
            not isinstance(row, dict)
            or row.get("project_id") != project_id
            or row.get("state") != "opened"
            or not isinstance(row.get("author"), dict)
            or row["author"].get("id") != owner_id
            or type(row.get("iid")) is not int
            or not 1 <= row["iid"] < 2**53
        ):
            raise ValueError("Untrusted owned MR metadata")
        pipeline = row.get("head_pipeline") or {}
        source = row.get("sha")
        source = source if isinstance(source, str) and SHA.fullmatch(source) else None
        pipeline_sha = pipeline.get("sha") if isinstance(pipeline, dict) else None
        pipeline_sha = (
            pipeline_sha if isinstance(pipeline_sha, str) and SHA.fullmatch(pipeline_sha) else None
        )
        pipeline_id = pipeline.get("id") if isinstance(pipeline, dict) else None
        pipeline_id = pipeline_id if type(pipeline_id) is int and 0 < pipeline_id < 2**53 else None
        status = pipeline.get("status") if isinstance(pipeline, dict) else None
        project = self.settings.projects[project_id]
        updated_at = None
        try:
            updated = datetime.fromisoformat(row.get("updated_at", ""))
            if updated.tzinfo is not None:
                updated_at = timestamp(updated.timestamp())
        except (ValueError, TypeError, OverflowError):
            pass
        classification = None
        if status == "failed" and isinstance(row.get("failed_jobs"), list):
            classification = classify_jobs(row["failed_jobs"]).classification
        return {
            "project_id": project_id,
            "mr_iid": row["iid"],
            "title": display_text(row.get("title"), self.settings, 512),
            "source_branch": display_text(row.get("source_branch"), self.settings, 255) or None,
            "target_branch": display_text(row.get("target_branch"), self.settings, 255) or None,
            "source_sha": source,
            "pipeline_sha": pipeline_sha,
            "pipeline_id": pipeline_id,
            "pipeline_status": status if status in STATUSES else None,
            "pipeline_current": source == pipeline_sha if source and pipeline_sha else None,
            "failure_classification": classification,
            "same_project": row.get("source_project_id") == project_id
            and row.get("target_project_id") == project_id,
            "web_url": f"{self.settings.gitlab_url}/{project.path}/-/merge_requests/{row['iid']}",
            "updated_at": updated_at,
        }
