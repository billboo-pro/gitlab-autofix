import threading
from fnmatch import fnmatchcase
from urllib.parse import quote, urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from autofix.models import Identity, Project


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

    def issue(self, project_id: int, iid: int) -> dict:
        return self.get(f"projects/{project_id}/issues/{iid}")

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
        return any(job.get("status") == "running" for job in jobs + bridges)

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
    ):
        """One bounded publisher-owned create; no generic write/merge/retry interface."""
        if source_branch in {project.default_branch, target_branch} or issue_iid < 1:
            raise GitLabError("Worker MR delivery scope is invalid")
        payload = {
            "source_branch": source_branch,
            "target_branch": target_branch,
            "title": f"Issue #{issue_iid}: prepared delivery",
            "description": f"Related to #{issue_iid}.\n\nWorker-verified candidate `{candidate}`. "
            "Required local checks and publication are not post-publication CI "
            "or complete issue acceptance.",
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
