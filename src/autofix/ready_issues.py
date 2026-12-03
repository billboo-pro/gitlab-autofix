"""Shared read-only ready-issue snapshots; held callers never construct dependencies."""

import copy
import re
import threading
import time
from datetime import datetime
from urllib.parse import urlsplit

from autofix.config import project_issue_label, project_owner_id
from autofix.gitlab import GitLabError
from autofix.models import Identity
from autofix.monitoring_types import APIError, display_text, timestamp
from autofix.rules import issue_ready

PAGE_SIZE = 10
ISSUE_WEB_PATH = re.compile(r"/([A-Za-z0-9_./-]+?)/-/(?:issues|work_items)/([1-9][0-9]*)")
HEADING_BLOCKED_BY = re.compile(
    r"^\s*#{1,6}\s*\*{0,2}\s*blocked\s+by\s*\*{0,2}\s*:?\s*(.*)$", re.IGNORECASE
)
ANY_HEADING = re.compile(r"^\s*#{1,6}\s+\S")
HORIZONTAL_RULE = re.compile(r"^\s*(?:---+|\*\*\*+|___+)\s*$")
INLINE_BLOCKED_BY = re.compile(
    r"^\s*(?:[-*+]\s+)?\*{0,2}\s*blocked\s+by\s*\*{0,2}\s*:\s*(.+)$", re.IGNORECASE
)
CODE_FENCE = re.compile(r"^\s*(?:```|~~~)")
LIST_PREFIX = re.compile(r"^\s*(?:(?:[-*+]|\d+[.)])\s+)?(?:\[[ xX]\]\s+)?[*_`~]*\s*")
NONE_PREFIX = re.compile(
    r"^(?:none|nothing|n/a|nil|no\s+blockers?|not\s+blocked|unblocked)\b", re.IGNORECASE
)
MARKDOWN_LINK = re.compile(r"\[([^\]]*)\]\((https?://[^)\s]+)\)")
BARE_URL = re.compile(r"https?://[^\s)>\]\"']+")
ISSUE_REF = re.compile(
    r"(?<![A-Za-z0-9_/!-])([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+)?#([1-9][0-9]*)\b"
)
BARE_REF_LABEL = re.compile(r"^(?:issue\s+)?(?:[A-Za-z0-9_./-]+)?#[1-9][0-9]*$", re.IGNORECASE)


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
                owner_id = project_owner_id(self.settings, project_id)
                issue_label = project_issue_label(self.settings, project_id)
                token = (identity.id, epoch, owner_id, issue_label)
                if cached and cached["token"] != token:
                    cached = None
                if cached is None or self.clock() - cached["checked"] >= 30:
                    try:
                        deadline = self.clock() + 5
                        try:
                            data = api.ready_issues(
                                project_id,
                                owner_id,
                                page=page,
                                deadline=deadline,
                                label=issue_label,
                            )
                        except TypeError:
                            if issue_label != "ready-for-agent":
                                raise
                            data = api.ready_issues(
                                project_id,
                                owner_id,
                                page=page,
                                deadline=deadline,
                            )
                        items = [
                            self._project(row, project_id, owner_id, issue_label)
                            for row in data["items"]
                        ]
                        if len(items) > PAGE_SIZE:
                            raise ValueError("Oversized metadata page")
                        self._resolve_blocker_states(items, api, deadline=deadline)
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
                            "issue_label": issue_label,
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
                            "issue_label": issue_label,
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
            "reason": "Issue data is stale; automation is held or GitLab is unavailable."
            if stale and observed
            else "Ready-issue snapshot unavailable; held or GitLab unavailable."
            if stale
            else None,
            "gitlab_observed_at": cached["gitlab_observed_at"] if cached else None,
            "observed_at": timestamp(now=True),
        }

    def _project(self, row, project_id, owner_id, issue_label):
        if (
            not isinstance(row, dict)
            or row.get("project_id") != project_id
            or type(row.get("iid")) is not int
            or not 1 <= row["iid"] < 2**53
        ):
            raise ValueError("Untrusted ready-issue metadata")
        owner = Identity(owner_id, "configured-owner")
        ready = issue_ready(row, owner, issue_label)
        if not ready:
            raise ValueError("Issue is not ready for the configured owner")
        project = self.settings.projects[project_id]
        created_at = _iso_timestamp(row.get("created_at"))
        updated_at = _iso_timestamp(row.get("updated_at"))
        inspected = self.inspect_issue(row, project_id)
        return {
            "project_id": project_id,
            "issue_iid": row["iid"],
            "title": display_text(row.get("title"), self.settings, 512) or "",
            "assigned_owner_id": owner_id,
            "readiness": "ready",
            "created_at": created_at,
            "updated_at": updated_at,
            "blocker_status": inspected["blocker_status"],
            "blocked_by": inspected["blocked_by"],
            "web_url": f"{self.settings.gitlab_url}/{project.path}/-/issues/{row['iid']}",
        }

    def inspect_issue(self, row, project_id, api=None, *, deadline=None):
        raw_blockers = row.get("blocked_by", [])
        if not isinstance(raw_blockers, list) or len(raw_blockers) > 100:
            raise ValueError("Untrusted ready-issue blocker metadata")
        blocked_by = []
        seen = set()
        for item in raw_blockers:
            projected = self._project_blocker(item, project_id)
            if projected["project_id"] == project_id and projected["issue_iid"] == row["iid"]:
                continue
            key = (projected["project_id"] or projected["reference"], projected["issue_iid"])
            if key not in seen:
                seen.add(key)
                blocked_by.append(projected)
        for projected in self._description_blockers(row.get("description"), project_id, row["iid"]):
            key = (projected["project_id"] or projected["reference"], projected["issue_iid"])
            if key not in seen and len(blocked_by) < 100:
                seen.add(key)
                blocked_by.append(projected)
        probe = {"blocked_by": blocked_by, "blocker_status": self._blocker_status(blocked_by)}
        if api is not None and blocked_by:
            self._resolve_blocker_states(
                [probe], api, deadline=deadline if deadline is not None else self.clock() + 5
            )
        return probe

    @staticmethod
    def _blocker_state(raw_state):
        if raw_state == "closed":
            return "closed"
        if raw_state in {"opened", "open"}:
            return "opened"
        return "unknown"

    @staticmethod
    def _blocker_status(blocked_by):
        if not blocked_by:
            return "none"
        if all(blocker.get("state") == "closed" for blocker in blocked_by):
            return "unblocked"
        return "blocked"

    def _resolve_blocker_states(self, items, api, *, deadline):
        lookup = getattr(api, "issues_by_iids", None)
        if lookup is not None:
            iids_by_project = {}
            for item in items:
                for blocker in item["blocked_by"]:
                    target_pid = blocker["project_id"]
                    if target_pid in self.settings.projects:
                        iids_by_project.setdefault(target_pid, set()).add(blocker["issue_iid"])
            resolved_by_project = {}
            for target_pid, iids in sorted(iids_by_project.items()):
                if len(iids) > 100:
                    raise ValueError("Ready-issue blocker lookup exceeds bounded batch size")
                resolved_by_project[target_pid] = lookup(
                    target_pid, sorted(iids), deadline=deadline
                )
            for item in items:
                for blocker in item["blocked_by"]:
                    target_pid = blocker["project_id"]
                    if target_pid not in resolved_by_project:
                        continue
                    found = resolved_by_project[target_pid].get(blocker["issue_iid"])
                    if found is None:
                        blocker["state"] = "unknown"
                        continue
                    blocker["state"] = self._blocker_state(found.get("state"))
                    if not blocker["title"]:
                        blocker["title"] = (
                            display_text(found.get("title"), self.settings, 512) or ""
                        )
        for item in items:
            item["blocker_status"] = self._blocker_status(item["blocked_by"])

    def _description_blockers(self, description, current_project_id, current_iid):
        if not isinstance(description, str) or not description:
            return []
        lines = []
        in_fence = False
        in_section = False
        for raw_line in description[:65536].splitlines():
            if CODE_FENCE.match(raw_line):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            heading = HEADING_BLOCKED_BY.match(raw_line)
            if heading:
                in_section = True
                if heading.group(1).strip():
                    lines.append(heading.group(1).strip())
                continue
            if in_section:
                if ANY_HEADING.match(raw_line) or HORIZONTAL_RULE.match(raw_line):
                    in_section = False
                else:
                    lines.append(raw_line)
                    continue
            inline = INLINE_BLOCKED_BY.match(raw_line)
            if inline:
                lines.append(inline.group(1).strip())
        if not lines:
            return []
        current_project = self.settings.projects[current_project_id]
        by_path = {proj.path: proj for proj in self.settings.projects.values()}
        base = urlsplit(self.settings.gitlab_url)
        found = []

        def make_entry(ns_path, iid, title, trusted_host=True):
            clean_title = "" if BARE_REF_LABEL.fullmatch(title.strip()) else title.strip()
            if not ns_path or ns_path == current_project.path:
                if iid == current_iid:
                    return None
                return {
                    "project_id": current_project_id,
                    "issue_iid": iid,
                    "reference": f"#{iid}",
                    "title": display_text(clean_title, self.settings, 512) or "",
                    "state": "unknown",
                    "web_url": f"{self.settings.gitlab_url}/{current_project.path}/-/issues/{iid}",
                }
            if ns_path in by_path:
                proj = by_path[ns_path]
                return {
                    "project_id": proj.id,
                    "issue_iid": iid,
                    "reference": f"{proj.path}#{iid}",
                    "title": display_text(clean_title, self.settings, 512) or "",
                    "state": "unknown",
                    "web_url": f"{self.settings.gitlab_url}/{proj.path}/-/issues/{iid}",
                }
            return {
                "project_id": None,
                "issue_iid": iid,
                "reference": display_text(f"{ns_path}#{iid}", self.settings, 255) or f"#{iid}",
                "title": display_text(clean_title, self.settings, 512) or "",
                "state": "unknown",
                "web_url": f"{self.settings.gitlab_url}/{ns_path}/-/issues/{iid}"
                if trusted_host
                else None,
            }

        def parse_issue_url(url_value, label=""):
            if len(url_value) > 4096:
                return None
            parsed = urlsplit(url_value)
            match = ISSUE_WEB_PATH.fullmatch(parsed.path.rstrip("/"))
            if not match or parsed.username or parsed.password:
                return None
            ns_path, iid_text = match.group(1), match.group(2)
            iid = int(iid_text)
            if not 1 <= iid < 2**53:
                return None
            same_host = (parsed.scheme, parsed.netloc) == (
                base.scheme,
                base.netloc,
            ) and parsed.scheme in {"http", "https"}
            if not same_host:
                return None
            return make_entry(ns_path, iid, label, trusted_host=True)

        for line in lines:
            stripped = LIST_PREFIX.sub("", line).strip()
            if not stripped or NONE_PREFIX.match(stripped):
                continue
            line_entries = []

            def consume_markdown_link(match, entries=line_entries):
                label, url_value = match.group(1).strip(), match.group(2).strip()
                entry = parse_issue_url(url_value, label)
                if entry is not None:
                    entries.append(entry)
                    return " "
                return label

            remaining = MARKDOWN_LINK.sub(consume_markdown_link, stripped)

            def consume_bare_url(match, entries=line_entries):
                url_value = match.group(0).rstrip(".,;:)")
                entry = parse_issue_url(url_value)
                if entry is not None:
                    entries.append(entry)
                    return " "
                return match.group(0)

            remaining = BARE_URL.sub(consume_bare_url, remaining)
            ref_matches = list(ISSUE_REF.finditer(remaining))
            summary = ""
            if not line_entries and len(ref_matches) == 1:
                m = ref_matches[0]
                before = remaining[: m.start()].rstrip(" (\t:-—–")
                after = remaining[m.end() :].lstrip(" )\t:-—–")
                prose = f"{before} {after}".strip().strip("().:-—–")
                summary = prose
            for ref_match in ref_matches:
                ns_path, iid_text = ref_match.group(1), ref_match.group(2)
                iid = int(iid_text)
                if not 1 <= iid < 2**53:
                    continue
                entry = make_entry(ns_path, iid, summary)
                if entry is not None:
                    line_entries.append(entry)
            found.extend(line_entries)
        return found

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
            "state": self._blocker_state(item.get("state")),
            "web_url": web_url,
        }
