"""Inspect and materialize preserved candidate workspaces for $0 replay or bounded resume."""

import json
import os
import re
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path

from autofix.config import Settings
from autofix.models import AgentResult, Event
from autofix.workspaces import WorkspaceError, git, safe_environment

RESUME_MAX_STEPS = 60
MAX_UNTRACKED_FILES = 256
MAX_UNTRACKED_FILE_BYTES = 8 * 1024 * 1024
MAX_UNTRACKED_TOTAL_BYTES = 32 * 1024 * 1024
_SHA40 = re.compile(r"^[a-f0-9]{40}$")


class CandidateReplayError(RuntimeError):
    pass


@dataclass(frozen=True)
class PreservedCandidate:
    job_id: int
    event: Event
    workspace: Path
    commit: str
    dirty: bool
    report: dict


def _safe_workspace(settings: Settings, raw_path: object) -> Path:
    if not isinstance(raw_path, str) or not raw_path:
        raise CandidateReplayError("Preserved job has no recorded workspace")
    candidate = Path(raw_path)
    if not candidate.is_absolute() or ".." in candidate.parts:
        raise CandidateReplayError("Preserved workspace path is invalid")
    root = settings.workspace_dir.resolve()
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise CandidateReplayError("Preserved workspace is no longer present on disk") from exc
    if not resolved.is_relative_to(root) or resolved == root:
        raise CandidateReplayError("Preserved workspace is outside the managed workspace root")
    # Refuse symlinks on the workspace directory itself or any segment beneath workspace_dir.
    current = candidate
    while True:
        if current.is_symlink():
            raise CandidateReplayError("Refusing a symlinked preserved workspace")
        if current == root or current == current.parent:
            break
        current = current.parent
    info = resolved.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise CandidateReplayError("Preserved workspace must be an owned directory")
    git_dir = resolved / ".git"
    if not git_dir.is_dir() or git_dir.is_symlink():
        raise CandidateReplayError("Preserved workspace is not a valid Git checkout")
    return resolved


def inspect_preserved_candidate(
    settings: Settings,
    row: dict | None,
    *,
    require_clean: bool = True,
) -> PreservedCandidate:
    """Validate that a finished job has an owned, replayable or resumable preserved workspace."""
    if not row:
        raise CandidateReplayError("Source job was not found")
    status = row.get("status")
    if status not in {"needs_human", "canceled"}:
        raise CandidateReplayError(
            "Only finished needs_human or canceled jobs can be replayed or resumed"
        )
    try:
        raw_event = json.loads(row["event"])
        event = Event(**raw_event)
    except (KeyError, ValueError, TypeError) as exc:
        raise CandidateReplayError("Source job event metadata is invalid") from exc
    if event.kind not in {"issue_fix", "mr_fix"} or event.project_id not in settings.projects:
        raise CandidateReplayError("Source job is outside replayable coding projects")
    try:
        report = json.loads(row["result"]) if row.get("result") else {}
    except ValueError:
        report = {}
    if not isinstance(report, dict):
        report = {}
    publication = report.get("publication")
    if isinstance(publication, dict) and publication.get("verified") is True:
        raise CandidateReplayError("Source job was already verified as published")

    workspace = _safe_workspace(settings, report.get("workspace"))
    env = safe_environment()
    try:
        commit = git(workspace, "rev-parse", "HEAD", env=env, quiet=True)
        dirty = bool(git(workspace, "status", "--porcelain", env=env, quiet=True))
    except WorkspaceError as exc:
        raise CandidateReplayError("Could not inspect preserved Git workspace") from exc
    if not _SHA40.fullmatch(commit):
        raise CandidateReplayError("Preserved workspace has no valid HEAD commit")
    if require_clean and dirty:
        raise CandidateReplayError(
            "Preserved workspace has uncommitted changes; inspect it or use --resume-from-job"
        )

    target = report.get("execution_target")
    expected_base = ""
    if isinstance(target, dict):
        expected_base = (
            target.get("base_branch_sha")
            if target.get("kind") == "issue_new"
            else target.get("source_sha")
        ) or ""
    if require_clean and expected_base and commit == expected_base:
        raise CandidateReplayError("Preserved workspace has no candidate commits ahead of base")

    return PreservedCandidate(
        job_id=int(row["id"]),
        event=event,
        workspace=workspace,
        commit=commit,
        dirty=dirty,
        report=report,
    )


def _copy_untracked_files(
    source_workspace: Path, dest_workspace: Path, env: dict
) -> list[str]:
    """Copy non-ignored untracked regular files from a preserved workspace to a fresh clone."""
    proc = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard", "-z"],
        cwd=source_workspace,
        capture_output=True,
        env=env,
        timeout=60,
    )
    if proc.returncode != 0:
        raise CandidateReplayError("Could not enumerate preserved untracked files")
    raw_names = [entry for entry in proc.stdout.split(b"\x00") if entry]
    if len(raw_names) > MAX_UNTRACKED_FILES:
        raise CandidateReplayError("Preserved workspace has too many untracked files to resume")

    uid = os.getuid()
    total_bytes = 0
    copied: list[str] = []
    for raw in raw_names:
        try:
            relative_str = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise CandidateReplayError("Preserved untracked filename is not valid UTF-8") from exc
        rel = Path(relative_str)
        if (
            not rel.parts
            or rel.is_absolute()
            or ".." in rel.parts
            or rel.parts[0] == ".git"
        ):
            raise CandidateReplayError("Refusing unsafe preserved untracked file path")

        # Verify no ancestor or leaf inside source_workspace is a symlink.
        current_src = source_workspace
        for part in rel.parts:
            current_src = current_src / part
            try:
                info = current_src.lstat()
            except OSError as exc:
                raise CandidateReplayError("Could not inspect preserved untracked file") from exc
            if stat.S_ISLNK(info.st_mode):
                raise CandidateReplayError(
                    "Refusing symlinked untracked path in preserved workspace"
                )

        try:
            src_fd = os.open(current_src, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(src_fd, "rb") as handle:
                st = os.fstat(handle.fileno())
                if not stat.S_ISREG(st.st_mode) or st.st_uid != uid:
                    raise CandidateReplayError(
                        "Preserved untracked entry must be an owned regular file"
                    )
                if st.st_size > MAX_UNTRACKED_FILE_BYTES:
                    raise CandidateReplayError(
                        "Preserved untracked file exceeds resume size bound"
                    )
                data = handle.read(MAX_UNTRACKED_FILE_BYTES + 1)
                if len(data) > MAX_UNTRACKED_FILE_BYTES:
                    raise CandidateReplayError(
                        "Preserved untracked file exceeds resume size bound"
                    )
                total_bytes += len(data)
                if total_bytes > MAX_UNTRACKED_TOTAL_BYTES:
                    raise CandidateReplayError(
                        "Preserved untracked files exceed total resume size bound"
                    )
                executable = bool(st.st_mode & 0o111)
        except CandidateReplayError:
            raise
        except OSError as exc:
            raise CandidateReplayError("Could not read preserved untracked file") from exc

        # Create destination parent directories safely without traversing symlinks.
        current_dst = dest_workspace
        for part in rel.parts[:-1]:
            current_dst = current_dst / part
            if current_dst.exists() or current_dst.is_symlink():
                dst_info = current_dst.lstat()
                if stat.S_ISLNK(dst_info.st_mode) or not stat.S_ISDIR(dst_info.st_mode):
                    raise CandidateReplayError(
                        "Destination path conflicts with non-directory during resume"
                    )
            else:
                current_dst.mkdir(mode=0o700)
        dest_file = current_dst / rel.parts[-1]
        if dest_file.exists() or dest_file.is_symlink():
            raise CandidateReplayError(
                "Preserved untracked file conflicts with an existing file in fresh workspace"
            )
        mode = 0o700 if executable else 0o600
        try:
            dst_fd = os.open(
                dest_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode
            )
            with os.fdopen(dst_fd, "wb") as out:
                out.write(data)
        except OSError as exc:
            raise CandidateReplayError(
                "Could not write preserved untracked file into fresh workspace"
            ) from exc
        copied.append(relative_str)
    return copied


def materialize_preserved_candidate(
    candidate: PreservedCandidate,
    workspace: Path,
    base: str,
    *,
    allow_dirty: bool = False,
) -> dict:
    """Copy the preserved commit (and optional tracked diff for resume) onto a fresh clone."""
    if not _SHA40.fullmatch(base):
        raise CandidateReplayError("Authorized workspace base revision is invalid")
    env = safe_environment()
    try:
        git(
            workspace,
            "fetch",
            "--no-tags",
            str(candidate.workspace),
            candidate.commit,
            env=env,
            timeout=120,
            quiet=True,
        )
    except WorkspaceError as exc:
        raise CandidateReplayError("Could not fetch preserved commit into fresh workspace") from exc
    rebased = False
    effective_commit = candidate.commit
    try:
        git(
            workspace,
            "merge-base",
            "--is-ancestor",
            base,
            candidate.commit,
            env=env,
            quiet=True,
        )
        ancestor = True
    except WorkspaceError:
        ancestor = False

    if ancestor:
        if candidate.commit != base:
            try:
                git(workspace, "merge", "--ff-only", candidate.commit, env=env, quiet=True)
            except WorkspaceError as exc:
                raise CandidateReplayError(
                    "Could not fast-forward fresh workspace to candidate"
                ) from exc
        elif not allow_dirty:
            raise CandidateReplayError(
                "Preserved candidate has no commits ahead of authorized base"
            )
    else:
        # For unpublished new-issue branches (issue_new), allow a clean conflict-free
        # cherry-pick onto an advanced target branch (e.g. main moved while awaiting replay).
        # Existing MR branches must never silently rebase over new remote commits.
        target = candidate.report.get("execution_target")
        orig_base = (
            target.get("base_branch_sha", "")
            if isinstance(target, dict) and target.get("kind") == "issue_new"
            else ""
        )
        if not isinstance(orig_base, str) or not _SHA40.fullmatch(orig_base):
            raise CandidateReplayError(
                "Preserved candidate is not based on the current authorized head; "
                "branch may have advanced"
            )
        try:
            git(
                workspace,
                "merge-base",
                "--is-ancestor",
                orig_base,
                candidate.commit,
                env=env,
                quiet=True,
            )
        except WorkspaceError as exc:
            raise CandidateReplayError(
                "Preserved candidate is not based on the current authorized head; "
                "branch may have advanced"
            ) from exc
        if candidate.commit == orig_base:
            if not allow_dirty:
                raise CandidateReplayError(
                    "Preserved candidate has no commits ahead of authorized base"
                )
            effective_commit = base
        else:
            author_name = (
                git(workspace, "log", "-1", "--format=%an", candidate.commit, env=env, quiet=True)
                or "Autofix"
            )
            author_email = (
                git(workspace, "log", "-1", "--format=%ae", candidate.commit, env=env, quiet=True)
                or "autofix@local.invalid"
            )
            cp_env = {
                **env,
                "GIT_COMMITTER_NAME": author_name,
                "GIT_COMMITTER_EMAIL": author_email,
            }
            try:
                git(
                    workspace,
                    "cherry-pick",
                    f"{orig_base}..{candidate.commit}",
                    env=cp_env,
                    quiet=True,
                )
            except WorkspaceError as exc:
                try:
                    git(workspace, "cherry-pick", "--abort", env=cp_env, quiet=True)
                except WorkspaceError:
                    pass
                raise CandidateReplayError(
                    "Preserved candidate conflicts with current authorized base; "
                    "branch advanced"
                ) from exc
            effective_commit = git(workspace, "rev-parse", "HEAD", env=env, quiet=True)
            rebased = True

    applied_dirty = False
    copied_untracked: list[str] = []
    if allow_dirty and candidate.dirty:
        try:
            patch = git(candidate.workspace, "diff", "HEAD", env=env, strip=False, quiet=True)
        except WorkspaceError as exc:
            raise CandidateReplayError("Could not read preserved workspace diff") from exc
        if patch.strip():
            proc = subprocess.run(
                ["git", "apply", "--whitespace=nowarn", "-"],
                cwd=workspace,
                input=patch,
                text=True,
                capture_output=True,
                env=env,
                timeout=60,
            )
            if proc.returncode != 0:
                raise CandidateReplayError(
                    "Could not apply preserved uncommitted changes onto fresh workspace"
                )
            applied_dirty = True
        copied_untracked = _copy_untracked_files(candidate.workspace, workspace, env)
        if copied_untracked:
            applied_dirty = True
    return {
        "source_job_id": candidate.job_id,
        "candidate_commit": effective_commit,
        "rebased_onto_base": rebased,
        "applied_dirty_diff": applied_dirty,
        "copied_untracked_files": len(copied_untracked),
    }


def synthesized_claim(
    candidate: PreservedCandidate, branch: str, *, commit: str | None = None
) -> AgentResult:
    """Project preserved job narrative into an AgentResult for $0 replay publication."""
    report = candidate.report
    resolved_commit = commit or candidate.commit
    attempted = report.get("attempted_solutions")
    solutions = (
        tuple(item for item in attempted[:10] if isinstance(item, str))
        if isinstance(attempted, list)
        else ()
    )
    return AgentResult(
        outcome="prepared",
        root_cause=str(
            report.get("root_cause")
            or f"Replayed preserved candidate from job #{candidate.job_id}"
        ),
        discussions=str(report.get("discussions") or ""),
        fix_applied=str(
            report.get("fix_applied")
            or f"Verified and published preserved commit {resolved_commit[:12]}"
        ),
        verification=str(
            report.get("verification")
            or f"Replayed from job #{candidate.job_id}; worker checks authoritative"
        ),
        branch=branch,
        commit=resolved_commit,
        attempted_solutions=solutions,
    )
