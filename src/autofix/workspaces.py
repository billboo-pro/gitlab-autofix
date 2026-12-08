import json
import logging
import os
import re
import signal
import subprocess
from pathlib import Path

from autofix.config import Settings
from autofix.gitlab import GitLab
from autofix.models import Project

log = logging.getLogger(__name__)


class WorkspaceError(RuntimeError):
    pass


def git(
    cwd: Path,
    *args: str,
    env: dict | None = None,
    strip: bool = True,
    timeout: int = 120,
    quiet: bool = False,
) -> str:
    """Run one git command. `quiet` suppresses the error log for a failure the
    caller EXPECTS and handles (e.g. an integration merge whose conflict is
    resolved from a recorded manifest) so operators never see a handled case
    rendered as an error. `timeout` is the whole-command bound: raise it for
    network-heavy operations (clone/fetch of a large repository)."""
    process = None
    try:
        process = subprocess.Popen(
            ["git", *args],
            cwd=cwd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise WorkspaceError(
            f"Git {args[0]} exceeded its {timeout}s bound (operation, not authentication)"
        ) from exc
    except OSError as exc:
        raise WorkspaceError("Git operation failed or timed out") from exc
    finally:
        if process:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait(timeout=5)
            process.stdout.close()
            process.stderr.close()
    if process.returncode:
        # Remote stderr stays in private logs, not the structured execution report.
        if not quiet:
            log.error("Git %s failed: %s", args[0], stderr[:2000])
        detail = stderr.strip().splitlines()
        hint = detail[-1][:300] if detail else "no stderr"
        raise WorkspaceError(
            f"Git {args[0]} failed ({hint}); check the private log for the full output"
        )
    return stdout.strip() if strip else stdout


def safe_environment() -> dict[str, str]:
    allowed = {
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "XDG_RUNTIME_DIR",
        "DBUS_SESSION_BUS_ADDRESS",
        "SSH_AUTH_SOCK",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "NODE_EXTRA_CA_CERTS",
        "PNPM_HOME",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "http_proxy",
        "https_proxy",
        "no_proxy",
    }
    env = {key: value for key, value in os.environ.items() if key in allowed}
    env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    env["HOME"] = str(Path.home())
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_SSH_COMMAND"] = "ssh -o BatchMode=yes -o ConnectTimeout=15"
    return env


class Workspaces:
    def __init__(self, settings: Settings, api: GitLab):
        self.settings = settings
        self.api = api

    def prepare(
        self,
        project: Project,
        slot: int,
        branch: str,
        *,
        issue: bool,
        marker: str = "",
        fresh: bool = False,
        base_branch: str | None = None,
        base_sha: str | None = None,
    ) -> tuple[Path, str]:
        if not branch or branch.startswith("-") or branch == project.default_branch:
            raise WorkspaceError("Refusing an unsafe or default source branch")
        root = self.settings.workspace_dir.resolve()
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = root / f"{project.id}-{project.path.replace('/', '-')}-{slot}"
        if fresh:
            if not re.fullmatch(r"autofix-[a-f0-9]{32}", marker):
                raise WorkspaceError("A fresh owned clone requires a valid execution marker")
            path = path.with_name(path.name + "-" + marker)
            if path.exists():
                raise WorkspaceError("Refusing to reuse an existing run-specific clone")
        if path.is_symlink():
            raise WorkspaceError("Refusing a symlinked workspace")
        env = safe_environment()
        if marker:
            env["AUTOFIX_JOB_ID"] = marker
        details = self.api.project(project)
        remote = self.api.validate_clone_url(
            project.clone_url or details["ssh_url_to_repo"], project
        )
        owner = {"project_id": project.id, "instance": self.settings.gitlab_url, "remote": remote}
        marker = path / ".git/autofix-owner.json"
        if path.exists():
            try:
                recorded = json.loads(marker.read_text())
            except (OSError, ValueError) as exc:
                raise WorkspaceError(f"Refusing an existing, unowned workspace: {path}") from exc
            if recorded != owner:
                raise WorkspaceError(f"Workspace ownership mismatch: {path}")
            if git(path, "remote", "get-url", "origin", env=env) != remote:
                raise WorkspaceError("Workspace origin changed; refusing to fetch or push")
            if git(path, "status", "--porcelain", env=env):
                raise WorkspaceError(
                    f"Workspace has uncommitted work; inspect and clean it manually: {path}"
                )
        else:
            # A full clone of a large application repository routinely exceeds
            # two minutes on this laptop; the bound covers a genuinely hung
            # transfer, not normal cloning.
            git(
                root,
                "clone",
                "--no-hardlinks",
                "--",
                remote,
                str(path),
                env=env,
                timeout=1800,
            )
            marker.write_text(json.dumps(owner))
            marker.chmod(0o600)
            git(path, "config", "core.hooksPath", "/dev/null", env=env)
        git(path, "check-ref-format", "--branch", branch, env=env)
        git(path, "fetch", "--prune", "origin", env=env, timeout=900)
        # Even committed work from a crashed run must not be silently overwritten.
        if git(path, "log", "--oneline", "--branches", "--not", "--remotes", env=env):
            raise WorkspaceError(f"Workspace has unpublished commits; inspect it manually: {path}")
        base = (base_branch or project.default_branch) if issue else branch
        if issue and base_sha and re.fullmatch(r"[a-f0-9]{40}", base_sha):
            # Allow fast-forward target movement during clone while still refusing
            # force-pushed/rewritten target branches.
            try:
                git(
                    path,
                    "merge-base",
                    "--is-ancestor",
                    base_sha,
                    f"origin/{base}",
                    env=env,
                    quiet=True,
                )
            except WorkspaceError as exc:
                raise WorkspaceError(
                    f"Target branch origin/{base} no longer contains pinned base {base_sha[:12]}"
                ) from exc
            git(path, "checkout", "-B", branch, base_sha, env=env)
        else:
            git(path, "checkout", "-B", branch, f"origin/{base}", env=env)
        if issue and self._has_upstream(path, branch):
            git(path, "config", "--remove-section", f"branch.{branch}", env=env)
        return path, git(path, "rev-parse", "HEAD", env=env)

    @staticmethod
    def _has_upstream(path: Path, branch: str) -> bool:
        result = subprocess.run(
            ["git", "config", "--get", f"branch.{branch}.remote"],
            cwd=path,
            capture_output=True,
            timeout=5,
        )
        return result.returncode == 0
