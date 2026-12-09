"""Bounded retention of run-specific workspaces and orphaned execution runtimes.

Active (`queued`/`running`) jobs and workspaces referenced by active replay/resume
jobs are never removed. Shared per-slot workspaces without a run marker are never
removed. Ownership is verified through symlink-free directory descriptors before
any deletion.
"""

import json
import logging
import os
import re
import shutil
import stat
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from autofix.evidence import directory_fd
from autofix.store import decode_report

log = logging.getLogger(__name__)

PUBLISHED_GRACE_DAYS = 7
BACKSTOP_DAYS = 30
DEFAULT_MAX_ITEMS = 50
MAX_OWNER_FILE_BYTES = 64 * 1024

ACTIVE_STATUSES = frozenset({"queued", "running"})
DELETE_NEWEST_STATUSES = frozenset({"skipped", "reported", "dry_run", "not_a_code_issue"})

RUN_WORKSPACE = re.compile(r"^[^/\\]+-(autofix-[a-f0-9]{32})$")
EXECUTION_DIR = re.compile(r"^(autofix-[a-f0-9]{32})-execution$")


@dataclass(frozen=True)
class RetentionReport:
    workspaces_removed: int = 0
    execution_dirs_removed: int = 0
    bytes_reclaimed: int = 0
    skipped: int = 0
    failed: int = 0


@dataclass(frozen=True)
class _FinishedJob:
    job_id: int
    resource: str
    status: str
    created: float
    finished: float | None
    run_marker: str | None
    workspace_names: tuple[str, ...]

    @property
    def completed_at(self) -> float:
        return self.finished if self.finished is not None else self.created


def _make_writable_relative_dir(root_fd: int, root_path: Path, relative: Path) -> None:
    if relative.is_absolute() or ".." in relative.parts or not relative.parts:
        return
    uid = os.getuid()
    fd = os.dup(root_fd)
    try:
        for index, part in enumerate(relative.parts):
            try:
                child = os.open(
                    part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd
                )
            except PermissionError:
                if index == len(relative.parts) - 1:
                    info = os.stat(part, dir_fd=fd, follow_symlinks=False)
                    if stat.S_ISDIR(info.st_mode) and info.st_uid == uid:
                        os.chmod(root_path / relative, 0o700)
                return
            except OSError:
                return
            os.close(fd)
            fd = child
            info = os.fstat(fd)
            if info.st_uid != uid:
                return
        os.fchmod(fd, 0o700)
    except OSError:
        return
    finally:
        os.close(fd)


def _directory_bytes_fd(dir_fd: int, name: str) -> int:
    total = 0
    uid = os.getuid()
    try:
        fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
    except OSError:
        return 0
    stack = [fd]
    try:
        while stack:
            current = stack.pop()
            try:
                if os.fstat(current).st_uid != uid:
                    continue
                with os.scandir(current) as entries:
                    for entry in entries:
                        try:
                            info = entry.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        if stat.S_ISDIR(info.st_mode):
                            try:
                                child = os.open(
                                    entry.name,
                                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                    dir_fd=current,
                                )
                            except OSError:
                                continue
                            stack.append(child)
                        elif stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode):
                            total += info.st_size
            except OSError:
                continue
            finally:
                os.close(current)
    finally:
        for remaining in stack:
            try:
                os.close(remaining)
            except OSError:
                pass
    return total


def _remove_owned_dir_fd(root_fd: int, root_path: Path, name: str) -> None:
    target = Path(name)
    if target.is_absolute() or ".." in target.parts or target.parts != (name,):
        raise OSError(f"Refusing unsafe relative directory name: {name}")
    info = os.stat(name, dir_fd=root_fd, follow_symlinks=False)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise OSError(f"Refusing non-owned or symlinked directory: {name}")

    def _onexc(func, failed_path, exc):
        if isinstance(exc, FileNotFoundError):
            return
        if isinstance(exc, PermissionError) and func in (os.unlink, os.rmdir):
            rel = Path(failed_path)
            if rel.parent != Path("."):
                _make_writable_relative_dir(root_fd, root_path, rel.parent)
            _make_writable_relative_dir(root_fd, root_path, rel)
            func(failed_path, dir_fd=root_fd)
            return
        raise exc

    _make_writable_relative_dir(root_fd, root_path, target)
    try:
        shutil.rmtree(name, dir_fd=root_fd, onexc=_onexc)
    except FileNotFoundError:
        return
    except OSError:
        for current, dirs, _files in os.walk(root_path / name, followlinks=False):
            rel_current = Path(current).relative_to(root_path)
            _make_writable_relative_dir(root_fd, root_path, rel_current)
            for child in dirs:
                _make_writable_relative_dir(root_fd, root_path, rel_current / child)
        shutil.rmtree(name, dir_fd=root_fd, onexc=_onexc)


def _verify_owned_workspace(root_fd: int, name: str) -> bool:
    uid = os.getuid()
    try:
        ws_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd)
    except OSError:
        return False
    try:
        if os.fstat(ws_fd).st_uid != uid:
            return False
        git_fd = os.open(".git", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=ws_fd)
        try:
            if os.fstat(git_fd).st_uid != uid:
                return False
            owner_fd = os.open(
                "autofix-owner.json", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=git_fd
            )
            with os.fdopen(owner_fd, "rb") as source:
                info = os.fstat(source.fileno())
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_nlink != 1
                    or info.st_uid != uid
                    or info.st_size > MAX_OWNER_FILE_BYTES
                ):
                    return False
                raw = source.read(MAX_OWNER_FILE_BYTES + 1)
            if len(raw) > MAX_OWNER_FILE_BYTES:
                return False
            owner = json.loads(raw.decode("utf-8"))
            return isinstance(owner, dict) and "project_id" in owner and "remote" in owner
        finally:
            os.close(git_fd)
    except (OSError, ValueError):
        return False
    finally:
        os.close(ws_fd)


class WorkspaceRetention:
    def __init__(
        self,
        settings,
        store,
        *,
        published_grace_days: int = PUBLISHED_GRACE_DAYS,
        backstop_days: int = BACKSTOP_DAYS,
        max_items: int = DEFAULT_MAX_ITEMS,
        now=None,
        stop_event=None,
    ):
        self.settings = settings
        self.store = store
        self.published_grace_days = published_grace_days
        self.backstop_days = backstop_days
        self.max_items = max(1, int(max_items))
        self._now = now or time.time
        self._stop_event = stop_event

    def _workspace_roots(self) -> tuple[Path, ...]:
        raw = Path(self.settings.workspace_dir)
        roots = [raw]
        try:
            resolved = raw.resolve()
        except OSError:
            resolved = None
        if resolved is not None and resolved != raw:
            roots.append(resolved)
        return tuple(roots)

    def _relative_workspace_name(self, value) -> str | None:
        if not isinstance(value, str) or not value:
            return None
        path = Path(value)
        if ".." in path.parts:
            return None
        if not path.is_absolute():
            return None
        for root in self._workspace_roots():
            try:
                relative = path.relative_to(root)
            except ValueError:
                continue
            if len(relative.parts) == 1 and RUN_WORKSPACE.fullmatch(relative.name):
                return relative.name
        return None

    def _scan_run_workspaces(self) -> tuple[set[str], dict[str, list[str]]]:
        existing: set[str] = set()
        by_marker: dict[str, list[str]] = defaultdict(list)
        root = Path(self.settings.workspace_dir)
        if not root.exists():
            return existing, by_marker
        try:
            with directory_fd(root) as root_fd:
                with os.scandir(root_fd) as entries:
                    for entry in entries:
                        match = RUN_WORKSPACE.fullmatch(entry.name)
                        if not match:
                            continue
                        try:
                            info = entry.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        if stat.S_ISDIR(info.st_mode):
                            existing.add(entry.name)
                            by_marker[match.group(1)].append(entry.name)
        except OSError:
            log.warning("Could not scan workspace directory for retention: %s", root)
        return existing, by_marker

    def _load_job_state(self, marker_to_names: dict[str, list[str]]):
        active_markers: set[str] = set()
        active_names: set[str] = set()
        protected_job_ids: set[int] = set()
        by_resource: dict[str, list[_FinishedJob]] = defaultdict(list)
        status_by_marker: dict[str, tuple[int, str]] = {}

        with self.store.transaction() as connection:
            rows = connection.execute(
                "SELECT id, resource, status, created, finished, result, run_marker, event "
                "FROM jobs ORDER BY COALESCE(finished, created) DESC, id DESC"
            ).fetchall()

        for row in rows:
            job_id = int(row["id"])
            status = str(row["status"])
            marker = row["run_marker"]
            if isinstance(marker, str) and marker:
                status_by_marker[marker] = (job_id, status)

            report = decode_report(row["result"])
            recorded_name = self._relative_workspace_name(report.get("workspace"))

            if status in ACTIVE_STATUSES:
                if isinstance(marker, str) and marker:
                    active_markers.add(marker)
                    active_names.update(marker_to_names.get(marker, ()))
                if recorded_name:
                    active_names.add(recorded_name)
                try:
                    event = json.loads(row["event"]) if row["event"] else {}
                except ValueError:
                    event = {}
                if isinstance(event, dict):
                    for key in ("replay_from_job_id", "resume_from_job_id"):
                        source_id = event.get(key)
                        if isinstance(source_id, int):
                            protected_job_ids.add(source_id)
                continue

            names: list[str] = []
            if recorded_name:
                names.append(recorded_name)
            if isinstance(marker, str) and marker:
                for candidate in marker_to_names.get(marker, ()):
                    if candidate not in names:
                        names.append(candidate)
            by_resource[str(row["resource"])].append(
                _FinishedJob(
                    job_id=job_id,
                    resource=str(row["resource"]),
                    status=status,
                    created=float(row["created"]),
                    finished=float(row["finished"]) if row["finished"] is not None else None,
                    run_marker=marker if isinstance(marker, str) and marker else None,
                    workspace_names=tuple(names),
                )
            )
        return active_markers, active_names, protected_job_ids, by_resource, status_by_marker

    def _select_workspace_deletions(
        self,
        now: float,
        existing_names: set[str],
        active_markers: set[str],
        active_names: set[str],
        protected_job_ids: set[int],
        by_resource: dict[str, list[_FinishedJob]],
    ) -> list[tuple[int, str, str, str]]:
        published_cutoff = now - self.published_grace_days * 86400
        backstop_cutoff = now - self.backstop_days * 86400
        planned: list[tuple[int, str, str, str]] = []
        seen_names: set[str] = set()

        def schedule(job: _FinishedJob, reason: str) -> None:
            if job.job_id in protected_job_ids:
                return
            if job.run_marker and job.run_marker in active_markers:
                return
            for name in job.workspace_names:
                if name in active_names or name in seen_names or name not in existing_names:
                    continue
                match = RUN_WORKSPACE.fullmatch(name)
                if not match or match.group(1) in active_markers:
                    continue
                seen_names.add(name)
                planned.append((job.job_id, job.resource, name, reason))

        for _resource, jobs in by_resource.items():
            # Include finished jobs that have an associated workspace or represent a
            # publication (so a newer published job always supersedes older workspaces,
            # while a workspace-less duplicate `skipped` webhook never wipes out a
            # replayable `needs_human` workspace).
            relevant = [
                job for job in jobs if job.workspace_names or job.status == "published"
            ]
            if not relevant:
                continue
            keep = relevant[0]
            for older in relevant[1:]:
                schedule(older, "superseded")

            completed = keep.completed_at
            if completed < backstop_cutoff:
                schedule(keep, "backstop_expired")
            elif keep.status in DELETE_NEWEST_STATUSES:
                schedule(keep, f"status_{keep.status}")
            elif keep.status == "published" and completed < published_cutoff:
                schedule(keep, "published_grace_expired")

        return planned

    def _remove_workspace(self, name: str) -> tuple[str, int]:
        """Return (outcome, bytes_reclaimed) where outcome is 'removed' | 'skipped' | 'failed'."""
        path = Path(name)
        if (
            path.is_absolute()
            or ".." in path.parts
            or path.parts != (name,)
            or not RUN_WORKSPACE.fullmatch(name)
        ):
            return "skipped", 0
        root = Path(self.settings.workspace_dir)
        try:
            with directory_fd(root) as root_fd:
                if not _verify_owned_workspace(root_fd, name):
                    log.warning("Skipping unowned workspace during retention: %s", name)
                    return "skipped", 0
                reclaimed = _directory_bytes_fd(root_fd, name)
                _remove_owned_dir_fd(root_fd, root, name)
                return "removed", reclaimed
        except FileNotFoundError:
            return "skipped", 0
        except OSError:
            log.warning("Failed to remove workspace during retention: %s", name, exc_info=True)
            return "failed", 0

    def _prune_terminal_execution_dirs(
        self,
        status_by_marker: dict[str, tuple[int, str]],
        budget: int,
    ) -> tuple[int, int, int]:
        if budget <= 0:
            return 0, 0, 0
        runtime_dir = Path(self.settings.state_dir) / "runtime"
        if not runtime_dir.exists():
            return 0, 0, 0
        removed = 0
        bytes_reclaimed = 0
        failed = 0
        try:
            with directory_fd(runtime_dir) as runtime_fd:
                with os.scandir(runtime_fd) as entries:
                    candidates = sorted(entry.name for entry in entries)
                for name in candidates:
                    if removed + failed >= budget:
                        break
                    if self._stop_event is not None and self._stop_event.is_set():
                        break
                    match = EXECUTION_DIR.fullmatch(name)
                    if not match:
                        continue
                    marker = match.group(1)
                    recorded = status_by_marker.get(marker)
                    if recorded is None:
                        continue
                    job_id, status = recorded
                    if status in ACTIVE_STATUSES:
                        continue
                    try:
                        info = os.stat(name, dir_fd=runtime_fd, follow_symlinks=False)
                        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
                            continue
                        reclaimed = _directory_bytes_fd(runtime_fd, name)
                        _remove_owned_dir_fd(runtime_fd, runtime_dir, name)
                    except FileNotFoundError:
                        continue
                    except OSError:
                        failed += 1
                        log.warning(
                            "Failed to remove orphaned execution runtime %s (job=%s)",
                            name,
                            job_id,
                            exc_info=True,
                        )
                        continue
                    removed += 1
                    bytes_reclaimed += reclaimed
                    log.info(
                        "Removed orphaned execution runtime %s (job=%s status=%s bytes=%s)",
                        name,
                        job_id,
                        status,
                        reclaimed,
                    )
        except OSError:
            log.warning("Could not inspect runtime directory for retention: %s", runtime_dir)
        return removed, bytes_reclaimed, failed

    def prune(self) -> RetentionReport:
        now = float(self._now())
        existing_names, marker_to_names = self._scan_run_workspaces()
        (
            active_markers,
            active_names,
            protected_job_ids,
            by_resource,
            status_by_marker,
        ) = self._load_job_state(marker_to_names)

        deletions = self._select_workspace_deletions(
            now,
            existing_names,
            active_markers,
            active_names,
            protected_job_ids,
            by_resource,
        )

        workspaces_removed = 0
        bytes_reclaimed = 0
        skipped = 0
        failed = 0
        processed = 0

        for job_id, resource, name, reason in deletions:
            if processed >= self.max_items:
                break
            if self._stop_event is not None and self._stop_event.is_set():
                break
            outcome, reclaimed = self._remove_workspace(name)
            processed += 1
            if outcome == "removed":
                workspaces_removed += 1
                bytes_reclaimed += reclaimed
                log.info(
                    "Removed workspace %s (job=%s resource=%s reason=%s bytes=%s)",
                    name,
                    job_id,
                    resource,
                    reason,
                    reclaimed,
                )
            elif outcome == "skipped":
                skipped += 1
            else:
                failed += 1

        remaining_budget = max(0, self.max_items - processed)
        exec_removed, exec_bytes, exec_failed = self._prune_terminal_execution_dirs(
            status_by_marker, remaining_budget
        )
        return RetentionReport(
            workspaces_removed=workspaces_removed,
            execution_dirs_removed=exec_removed,
            bytes_reclaimed=bytes_reclaimed + exec_bytes,
            skipped=skipped,
            failed=failed + exec_failed,
        )
