import json
import os
import re
import stat
import threading
import time
from fnmatch import fnmatchcase
from pathlib import Path
from urllib.parse import quote, urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from autofix.models import Identity, Project
from autofix.rules import label_names


class GitLabError(RuntimeError):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


class GitLab:
    def __init__(self, url: str, token: str):
        self.url = url.rstrip("/")
        self.token = token
        self._local = threading.local()

    def _session(self) -> requests.Session:
        if not hasattr(self._local, "session"):
            session = requests.Session()
            session.headers.update({"PRIVATE-TOKEN": self.token})
            retry = Retry(
                total=2,
                backoff_factor=0.5,
                status_forcelist=(500, 502, 503, 504),
                allowed_methods=frozenset({"GET"}),
                respect_retry_after_header=False,
            )
            session.mount("https://", HTTPAdapter(max_retries=retry))
            self._local.session = session
        return self._local.session

    def get(self, path: str, **params):
        try:
            response = self._session().get(
                f"{self.url}/api/v4/{path.lstrip('/')}",
                params=params,
                timeout=(5, 30),
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            # Do not forward response bodies, headers, or credential-bearing exception URLs.
            raise GitLabError("GitLab request failed; check connectivity and TLS") from exc
        if not 200 <= response.status_code < 300:
            raise GitLabError(f"GitLab returned HTTP {response.status_code}", response.status_code)
        try:
            return response.json()
        except ValueError as exc:
            raise GitLabError("GitLab returned invalid JSON") from exc

    def pages(self, path: str, **params) -> list[dict]:
        result = []
        for page in range(1, 101):
            rows = self.get(path, per_page=100, page=page, **params)
            if not isinstance(rows, list):
                raise GitLabError("GitLab returned an unexpected collection")
            result.extend(rows)
            if len(rows) < 100:
                return result
        raise GitLabError("GitLab pagination limit reached; refusing an incomplete snapshot")

    def identity(self) -> Identity:
        user = self.get("user")
        return Identity(int(user["id"]), user["username"])

    def project(self, project: Project) -> dict:
        result = self.get(f"projects/{project.id}")
        if result.get("path_with_namespace") != project.path:
            raise GitLabError("Configured project id and path do not match")
        return result

    def mr(self, project_id: int, iid: int) -> dict:
        return self.get(f"projects/{project_id}/merge_requests/{iid}")

    def owned_merge_requests(
        self, project_id, owner_id, *, page=1, deadline, include_failures: bool = False
    ):
        """One bounded read-only inventory page, never an execution/CI operation."""
        if (
            type(project_id) is not int
            or project_id < 1
            or type(owner_id) is not int
            or owner_id < 1
            or type(page) is not int
            or not 1 <= page <= 100
        ):
            raise GitLabError("Owned MR inventory requires explicit bounded identifiers")
        session = requests.Session()
        session.trust_env = False
        session.headers.update({"PRIVATE-TOKEN": self.token, "Accept": "application/json"})
        session.mount("https://", HTTPAdapter(max_retries=0))
        total = 0

        def metadata(path, **params):
            nonlocal total
            remaining = deadline - time.monotonic()
            if remaining <= 0 or total >= 2 * 1024**2:
                raise GitLabError("Owned MR metadata budget reached")
            response = None
            try:
                response = session.get(
                    f"{self.url}/api/v4/{path}",
                    params=params,
                    stream=True,
                    allow_redirects=False,
                    timeout=(min(3, remaining), min(3, remaining)),
                    verify=True,
                )
                if response.status_code != 200:
                    raise GitLabError("Owned MR metadata read failed", response.status_code)
                body = bytearray()
                while True:
                    room = min(512 * 1024 - len(body), 2 * 1024**2 - total)
                    if room <= 0 or time.monotonic() >= deadline:
                        raise GitLabError("Owned MR metadata budget reached")
                    chunk = response.raw.read(min(8192, room), decode_content=True)
                    if not chunk:
                        break
                    body.extend(chunk)
                    total += len(chunk)
                return json.loads(body), response.headers.get("X-Next-Page")
            except (requests.RequestException, ValueError, UnicodeError, RecursionError, OSError):
                raise GitLabError("Owned MR metadata is unavailable or invalid") from None
            finally:
                if response is not None:
                    response.close()

        try:
            rows, next_page = metadata(
                f"projects/{project_id}/merge_requests",
                author_id=owner_id,
                state="opened",
                scope="all",
                per_page=10,
                page=page,
                order_by="updated_at",
                sort="desc",
            )
            if not isinstance(rows, list) or len(rows) > 10:
                raise GitLabError("Owned MR inventory returned an invalid page")
            result = []
            for row in rows:
                if (
                    not isinstance(row, dict)
                    or row.get("project_id") != project_id
                    or not isinstance(row.get("author"), dict)
                    or row["author"].get("id") != owner_id
                    or row.get("state") != "opened"
                    or type(row.get("iid")) is not int
                    or row["iid"] < 1
                ):
                    raise GitLabError("Owned MR inventory identity mismatch")
                if "head_pipeline" not in row:
                    detail, _ = metadata(f"projects/{project_id}/merge_requests/{row['iid']}")
                    if not isinstance(detail, dict) or detail.get("iid") != row["iid"]:
                        raise GitLabError("Owned MR detail identity mismatch")
                    row = detail
                head_pipeline = row.get("head_pipeline")
                if (
                    include_failures
                    and isinstance(head_pipeline, dict)
                    and head_pipeline.get("status") == "failed"
                    and type(head_pipeline.get("id")) is int
                    and head_pipeline["id"] > 0
                    and "failed_jobs" not in row
                ):
                    failed_rows, _ = metadata(
                        f"projects/{project_id}/pipelines/{head_pipeline['id']}/jobs",
                        scope="failed",
                        per_page=100,
                        page=1,
                    )
                    if not isinstance(failed_rows, list) or len(failed_rows) >= 100:
                        raise GitLabError("Owned MR failure metadata exceeds its bounded page")
                    row = {**row, "failed_jobs": failed_rows}
                result.append(row)
            continuation = (
                int(next_page)
                if next_page and next_page.isdecimal()
                else (page + 1 if next_page is None and len(rows) == 10 else None)
            )
            if continuation is not None and (continuation != page + 1 or continuation > 100):
                raise GitLabError("Owned MR inventory exceeds its pagination bound")
            return {"items": result, "next_page": continuation}
        finally:
            session.close()

    def ready_issues(self, project_id, owner_id, *, page=1, deadline, label="ready-for-agent"):
        """One bounded read-only ready-issue inventory page, never an execution effect."""
        if (
            type(project_id) is not int
            or project_id < 1
            or type(owner_id) is not int
            or owner_id < 1
            or type(page) is not int
            or not 1 <= page <= 100
        ):
            raise GitLabError("Ready issue inventory requires explicit bounded identifiers")
        session = requests.Session()
        session.trust_env = False
        session.headers.update({"PRIVATE-TOKEN": self.token, "Accept": "application/json"})
        session.mount("https://", HTTPAdapter(max_retries=0))
        total = 0

        def metadata(path, **params):
            nonlocal total
            remaining = deadline - time.monotonic()
            if remaining <= 0 or total >= 2 * 1024**2:
                raise GitLabError("Ready issue metadata budget reached")
            response = None
            try:
                response = session.get(
                    f"{self.url}/api/v4/{path}",
                    params=params,
                    stream=True,
                    allow_redirects=False,
                    timeout=(min(3, remaining), min(3, remaining)),
                    verify=True,
                )
                if response.status_code != 200:
                    raise GitLabError("Ready issue metadata read failed", response.status_code)
                body = bytearray()
                while True:
                    room = min(512 * 1024 - len(body), 2 * 1024**2 - total)
                    if room <= 0 or time.monotonic() >= deadline:
                        raise GitLabError("Ready issue metadata budget reached")
                    chunk = response.raw.read(min(8192, room), decode_content=True)
                    if not chunk:
                        break
                    body.extend(chunk)
                    total += len(chunk)
                return json.loads(body), response.headers.get("X-Next-Page")
            except (requests.RequestException, ValueError, UnicodeError, RecursionError, OSError):
                raise GitLabError("Ready issue metadata is unavailable or invalid") from None
            finally:
                if response is not None:
                    response.close()

        try:
            rows, next_page = metadata(
                f"projects/{project_id}/issues",
                assignee_id=owner_id,
                labels=label,
                state="opened",
                scope="all",
                per_page=10,
                page=page,
                order_by="updated_at",
                sort="desc",
            )
            if not isinstance(rows, list) or len(rows) > 10:
                raise GitLabError("Ready issue inventory returned an invalid page")
            result = []
            for row in rows:
                if (
                    not isinstance(row, dict)
                    or row.get("project_id") != project_id
                    or row.get("state") not in {"opened", "open"}
                    or type(row.get("iid")) is not int
                    or row["iid"] < 1
                    or not isinstance(row.get("assignees"), list)
                    or not any(
                        isinstance(item, dict) and item.get("id") == owner_id
                        for item in row["assignees"]
                    )
                    or label not in label_names(row.get("labels", []))
                ):
                    raise GitLabError("Ready issue inventory identity mismatch")
                result.append(row)
            continuation = (
                int(next_page)
                if next_page and next_page.isdecimal()
                else (page + 1 if next_page is None and len(rows) == 10 else None)
            )
            if continuation is not None and (continuation != page + 1 or continuation > 100):
                raise GitLabError("Ready issue inventory exceeds its pagination bound")
            return {"items": result, "next_page": continuation}
        finally:
            session.close()

    def issues_by_iids(self, project_id, iids, *, deadline):
        """One bounded batched read-only lookup for blocker states on a snapshot page."""
        unique_iids = sorted(set(iids))
        if (
            type(project_id) is not int
            or project_id < 1
            or not unique_iids
            or len(unique_iids) > 100
            or any(type(iid) is not int or not 1 <= iid < 2**53 for iid in unique_iids)
        ):
            raise GitLabError("Batched issue lookup requires explicit bounded identifiers")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise GitLabError("Ready issue metadata budget reached")
        session = requests.Session()
        session.trust_env = False
        session.headers.update({"PRIVATE-TOKEN": self.token, "Accept": "application/json"})
        session.mount("https://", HTTPAdapter(max_retries=0))
        response = None
        try:
            response = session.get(
                f"{self.url}/api/v4/projects/{project_id}/issues",
                params={
                    "iids[]": unique_iids,
                    "state": "all",
                    "scope": "all",
                    "per_page": 100,
                    "page": 1,
                },
                stream=True,
                allow_redirects=False,
                timeout=(min(3, remaining), min(3, remaining)),
                verify=True,
            )
            if response.status_code != 200:
                raise GitLabError("Batched issue metadata read failed", response.status_code)
            body = bytearray()
            while True:
                room = 2 * 1024**2 - len(body)
                if room <= 0 or time.monotonic() >= deadline:
                    raise GitLabError("Ready issue metadata budget reached")
                chunk = response.raw.read(min(8192, room), decode_content=True)
                if not chunk:
                    break
                body.extend(chunk)
            rows = json.loads(body)
        except GitLabError:
            raise
        except (requests.RequestException, ValueError, UnicodeError, RecursionError, OSError):
            raise GitLabError("Batched issue metadata is unavailable or invalid") from None
        finally:
            if response is not None:
                response.close()
            session.close()
        if not isinstance(rows, list) or len(rows) > 100:
            raise GitLabError("Batched issue lookup returned an invalid collection")
        allowed = set(unique_iids)
        by_iid = {}
        for row in rows:
            if (
                not isinstance(row, dict)
                or row.get("project_id") != project_id
                or type(row.get("iid")) is not int
                or row["iid"] not in allowed
            ):
                raise GitLabError("Batched issue lookup identity mismatch")
            by_iid[row["iid"]] = row
        return by_iid

    def issue(self, project_id: int, iid: int) -> dict:
        return self.get(f"projects/{project_id}/issues/{iid}")

    def issue_discussions(self, project_id: int, iid: int) -> list[dict]:
        rows = self.get(
            f"projects/{project_id}/issues/{iid}/discussions",
            per_page=100,
            page=1,
        )
        return rows if isinstance(rows, list) else []

    def issue_open_mrs(self, project_id: int, iid: int) -> list[dict]:
        return [
            mr
            for mr in self.pages(f"projects/{project_id}/issues/{iid}/related_merge_requests")
            if mr.get("state") == "opened"
        ]

    def pipeline(self, project_id: int, pipeline_id: int) -> dict:
        return self.get(f"projects/{project_id}/pipelines/{pipeline_id}")

    def pipeline_has_running_jobs(self, project_id: int, pipeline_id: int) -> bool:
        jobs = self.pages(f"projects/{project_id}/pipelines/{pipeline_id}/jobs")
        bridges = self.pages(f"projects/{project_id}/pipelines/{pipeline_id}/bridges")
        if any(job.get("status") == "running" for job in jobs + bridges):
            return True
        downstream_ids = []
        for bridge in bridges:
            if not isinstance(bridge, dict):
                continue
            downstream = bridge.get("downstream_pipeline")
            if not isinstance(downstream, dict):
                continue
            if downstream.get("status") == "running":
                return True
            child_id = downstream.get("id")
            if (
                bridge.get("status") == "failed"
                and type(child_id) is int
                and child_id > 0
                and child_id != pipeline_id
                and downstream.get("project_id", project_id) == project_id
            ):
                downstream_ids.append(child_id)
        if len(downstream_ids) > 16:
            raise GitLabError("CI child pipeline metadata exceeds its bounded bridge limit")
        for child_id in dict.fromkeys(downstream_ids):
            child_jobs = self.pages(f"projects/{project_id}/pipelines/{child_id}/jobs")
            child_bridges = self.pages(f"projects/{project_id}/pipelines/{child_id}/bridges")
            if any(job.get("status") == "running" for job in child_jobs + child_bridges):
                return True
        return False

    def failed_jobs(self, project_id, pipeline_id):
        result = {}
        for kind in ("jobs", "bridges"):
            rows = self.get(
                f"projects/{project_id}/pipelines/{pipeline_id}/{kind}",
                scope="failed",
                per_page=100,
                page=1,
            )
            if not isinstance(rows, list) or len(rows) >= 100:
                raise GitLabError("CI failure metadata exceeds its bounded page")
            result[kind] = rows
        required = [
            bridge
            for bridge in result["bridges"]
            if isinstance(bridge, dict) and bridge.get("allow_failure") is not True
        ]
        if len(required) > 16:
            raise GitLabError("CI child pipeline metadata exceeds its bounded bridge limit")
        if required:
            children = {}
            for bridge in required:
                downstream = bridge.get("downstream_pipeline")
                child_id = downstream.get("id") if isinstance(downstream, dict) else None
                if (
                    type(child_id) is not int
                    or child_id < 1
                    or child_id == pipeline_id
                    or downstream.get("project_id", project_id) != project_id
                ):
                    continue
                key = str(child_id)
                if key in children:
                    continue
                child = {}
                for kind in ("jobs", "bridges"):
                    rows = self.get(
                        f"projects/{project_id}/pipelines/{child_id}/{kind}",
                        scope="failed",
                        per_page=100,
                        page=1,
                    )
                    if not isinstance(rows, list) or len(rows) >= 100:
                        raise GitLabError("CI failure metadata exceeds its bounded page")
                    child[kind] = rows
                children[key] = child
            result["children"] = children
        return result

    def pipeline_covers_head(self, project: Project, pipeline: dict, source_sha: str) -> bool:
        if not source_sha:
            return False
        if pipeline.get("sha") == source_sha:
            return True
        # A synthetic merged-results commit must directly include the CURRENT source head.
        # A merely 'latest' pipeline can still refer to an older source commit just after a push.
        if not self.project(project).get("merge_pipelines_enabled"):
            return False
        encoded_sha = quote(str(pipeline.get("sha", "")), safe="")
        commit = self.get(f"projects/{project.id}/repository/commits/{encoded_sha}")
        parents = commit.get("parent_ids", [])
        return len(parents) == 2 and source_sha in parents

    def mr_pipelines(self, project_id: int, iid: int) -> list[dict]:
        return self.get(f"projects/{project_id}/merge_requests/{iid}/pipelines", per_page=10)

    def branch_exists(self, project_id: int, branch: str) -> bool:
        try:
            self.branch(project_id, branch)
            return True
        except GitLabError as exc:
            if exc.status == 404:
                return False
            raise

    def branch(self, project_id: int, branch: str) -> dict:
        return self.get(f"projects/{project_id}/repository/branches/{quote(branch, safe='')}")

    def branch_protected(self, project_id: int, branch: str) -> bool:
        """Observe complete project/inherited protection, including absent branch names."""
        rules = self.pages(f"projects/{project_id}/protected_branches")
        for rule in rules:
            name = rule.get("name") if isinstance(rule, dict) else None
            if (
                not isinstance(name, str)
                or not name
                or len(name) > 255
                or any(ord(char) < 32 or char in "?[]{}" for char in name)
            ):
                raise GitLabError("Protected-branch authority is missing or unsupported")
        return any(fnmatchcase(branch, rule["name"]) for rule in rules)

    def existing_issue_mrs(self, project_id: int, branch: str) -> list[dict]:
        return self.pages(
            f"projects/{project_id}/merge_requests",
            state="opened",
            source_branch=branch,
            scope="all",
        )

    def create_worker_mr(
        self,
        project: Project,
        *,
        source_branch: str,
        target_branch: str,
        issue_iid: int,
        candidate: str,
        title: str | None = None,
        description: str | None = None,
    ):
        """One bounded publisher-owned create; no generic write/merge/retry interface."""
        if source_branch in {project.default_branch, target_branch} or issue_iid < 1:
            raise GitLabError("Worker MR delivery scope is invalid")
        mr_title = (title or "").strip() or f"fix: resolve issue (#{issue_iid})"
        mr_description = (description or "").strip() or (
            f"Closes #{issue_iid}\n\n"
            "## Summary\n\n"
            f"Prepared repair delivery for issue #{issue_iid}.\n\n"
            "## Verification\n\n"
            f"- Worker-verified candidate: `{candidate}`"
        )
        payload = {
            "source_branch": source_branch,
            "target_branch": target_branch,
            "title": mr_title[:255],
            "description": mr_description[:16384],
            "remove_source_branch": False,
            "allow_collaboration": False,
        }
        try:
            # GET retry policy must not apply even to connection attempts for this write.
            with requests.Session() as session:
                session.headers.update({"PRIVATE-TOKEN": self.token})
                session.mount("https://", HTTPAdapter(max_retries=0))
                response = session.post(
                    f"{self.url}/api/v4/projects/{project.id}/merge_requests",
                    json=payload,
                    timeout=(5, 30),
                    allow_redirects=False,
                )
        except requests.RequestException as exc:
            raise GitLabError(
                "Worker MR creation outcome is unknown; reconcile before retry"
            ) from exc
        if not 200 <= response.status_code < 300:
            raise GitLabError(
                f"Worker MR creation returned HTTP {response.status_code}; reconcile delivery",
                response.status_code,
            )
        try:
            return response.json()
        except ValueError as exc:
            raise GitLabError("Worker MR creation response is unknown; reconcile delivery") from exc

    def upload_project_file(self, project_id: int, file_path: Path) -> dict:
        """Upload one validated screenshot/recording to GitLab project markdown uploads."""
        path = Path(file_path)
        if type(project_id) is not int or project_id < 1:
            raise GitLabError("Project upload requires a valid project ID")
        try:
            info = path.lstat()
        except OSError as exc:
            raise GitLabError("Evidence upload file is missing") from exc
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or not 1 <= info.st_size <= 10 * 1024 * 1024
        ):
            raise GitLabError("Evidence upload file must be an owned regular file up to 10 MiB")
        name = path.name
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,120}\.(?:png|webm|mp4)", name):
            raise GitLabError("Unsupported evidence upload filename")
        mime = (
            "image/png"
            if name.endswith(".png")
            else "video/webm"
            if name.endswith(".webm")
            else "video/mp4"
        )
        content = path.read_bytes()
        if name.endswith(".png") and not content.startswith(b"\x89PNG\r\n\x1a\n"):
            raise GitLabError("Evidence PNG file failed header validation")
        if name.endswith(".webm") and not content.startswith(b"\x1a\x45\xdf\xa3"):
            raise GitLabError("Evidence WebM file failed header validation")
        if name.endswith(".mp4") and content[4:8] != b"ftyp":
            raise GitLabError("Evidence MP4 file failed header validation")
        try:
            with requests.Session() as session:
                session.trust_env = False
                session.headers.update({"PRIVATE-TOKEN": self.token})
                session.mount("https://", HTTPAdapter(max_retries=0))
                response = session.post(
                    f"{self.url}/api/v4/projects/{project_id}/uploads",
                    files={"file": (name, content, mime)},
                    timeout=(5, 60),
                    allow_redirects=False,
                )
        except requests.RequestException as exc:
            raise GitLabError("GitLab evidence file upload failed") from exc
        if not 200 <= response.status_code < 300:
            raise GitLabError(
                f"GitLab evidence file upload returned HTTP {response.status_code}",
                response.status_code,
            )
        try:
            data = response.json()
        except ValueError as exc:
            raise GitLabError("GitLab evidence upload returned invalid JSON") from exc
        rel_url = data.get("url") if isinstance(data, dict) else None
        if (
            not isinstance(rel_url, str)
            or not rel_url.startswith("/uploads/")
            or len(rel_url) > 1024
            or any(ch in rel_url for ch in (" ", ")", "(", "\n", "\r"))
        ):
            raise GitLabError("GitLab evidence upload returned an unexpected URL")
        alt = re.sub(r"[^A-Za-z0-9_.-]", "-", Path(name).stem)[:80] or "evidence"
        return {
            "filename": name,
            "url": rel_url,
            "markdown": f"![{alt}]({rel_url})",
        }

    def link(self, project: Project, kind: str, iid: int) -> str:
        path = quote(project.path, safe="/")
        section = {
            "issue_fix": "issues",
            "mr_fix": "merge_requests",
            "mr_success": "merge_requests",
        }[kind]
        return f"{self.url}/{path}/-/{section}/{iid}"

    def validate_clone_url(self, url: str, project: Project | None = None) -> str:
        # Clone only from this instance. Never use a URL supplied by a webhook or issue body.
        if "://" in url:
            parsed = urlsplit(url)
            host = parsed.hostname
            path = parsed.path
            if (
                parsed.scheme not in {"ssh", "https"}
                or parsed.password
                or parsed.query
                or parsed.fragment
                or (parsed.scheme == "https" and parsed.username)
            ):
                raise GitLabError("Unsupported clone URL")
        else:
            if not url.startswith("git@") or ":" not in url:
                raise GitLabError("Use a GitLab SSH or HTTPS clone URL")
            host = url.split("@", 1)[1].split(":", 1)[0]
            path = url.split(":", 1)[1]
        if host != urlsplit(self.url).hostname:
            raise GitLabError("Clone URL must use the configured GitLab host")
        if project:
            expected = project.path
            if url.startswith("https://"):
                expected = urlsplit(self.url).path.strip("/") + "/" + expected
            if path.strip("/").removesuffix(".git") != expected.strip("/"):
                raise GitLabError("Clone URL must address the configured project, not another repo")
        return url
