import json
import time
from pathlib import Path

import pytest
from automation_helpers import (
    POLICY,
    RELEASE,
    FixtureExecutionFactory,
    fixture_qualification,
    request_fixture_enable,
)

from autofix.runtime import Runtime
from autofix.storage_retention import RetentionReport, WorkspaceRetention

NOW = 1_800_000_000.0
DAY = 86_400.0


def _marker(index: int) -> str:
    return f"autofix-{index:032x}"


def _make_workspace(
    root: Path,
    name: str,
    *,
    owned: bool = True,
    project_id: int = 123,
    payload: bytes = b"workspace-content\n",
) -> Path:
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    ws = root / name
    ws.mkdir(mode=0o700)
    git_dir = ws / ".git"
    git_dir.mkdir(mode=0o700)
    if owned:
        owner = git_dir / "autofix-owner.json"
        owner.write_text(
            json.dumps(
                {
                    "project_id": project_id,
                    "instance": "https://gitlab.example.invalid",
                    "remote": "git@gitlab.example.invalid:team/app.git",
                }
            )
        )
        owner.chmod(0o600)
    (ws / "data.bin").write_bytes(payload)
    return ws


def _insert_job(
    store,
    *,
    resource: str,
    status: str,
    finished: float | None,
    created: float | None = None,
    marker: str | None = None,
    workspace: Path | str | None = None,
    event: dict | None = None,
    dedupe_key: str | None = None,
) -> int:
    created_at = created if created is not None else (finished - 60.0 if finished else NOW - 60.0)
    result = json.dumps({"workspace": str(workspace)}) if workspace is not None else None
    event_data = event or {
        "kind": "issue_fix",
        "project_id": 123,
        "iid": 10,
        "branch": "fix/issue-10",
    }
    key = dedupe_key or f"key-{resource}-{marker or ''}-{created_at}-{status}"
    with store.transaction() as connection:
        cursor = connection.execute(
            "INSERT INTO jobs("
            "dedupe_key, resource, kind, event, status, created, started, finished, result, "
            "run_marker"
            ") VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                key,
                resource,
                event_data.get("kind", "issue_fix"),
                json.dumps(event_data),
                status,
                created_at,
                created_at + 1.0,
                finished,
                result,
                marker,
            ),
        )
        return int(cursor.lastrowid)


@pytest.mark.parametrize(
    ("status", "position", "age_days", "expect_deleted"),
    [
        # Newest job for a resource: recent (0–2 days old; default published_grace_days=0)
        ("published", "newest", 0, True),
        ("published", "newest", 2, True),
        ("needs_human", "newest", 2, False),
        ("canceled", "newest", 2, False),
        ("skipped", "newest", 2, True),
        ("reported", "newest", 2, True),
        ("dry_run", "newest", 2, True),
        ("not_a_code_issue", "newest", 2, True),
        # Newest job for a resource: mid-age, inside 30-day backstop (10 days old)
        ("published", "newest", 10, True),
        ("needs_human", "newest", 10, False),
        ("canceled", "newest", 10, False),
        ("skipped", "newest", 10, True),
        ("reported", "newest", 10, True),
        ("dry_run", "newest", 10, True),
        ("not_a_code_issue", "newest", 10, True),
        # Newest job for a resource: outside 30-day backstop (35 days old) -> delete any status
        ("published", "newest", 35, True),
        ("needs_human", "newest", 35, True),
        ("canceled", "newest", 35, True),
        ("skipped", "newest", 35, True),
        ("reported", "newest", 35, True),
        ("dry_run", "newest", 35, True),
        ("not_a_code_issue", "newest", 35, True),
        # Older job for a resource (superseded by a newer job): always delete regardless of grace
        ("published", "older", 2, True),
        ("needs_human", "older", 2, True),
        ("canceled", "older", 2, True),
        ("skipped", "older", 2, True),
        ("reported", "older", 2, True),
        ("dry_run", "older", 2, True),
        ("not_a_code_issue", "older", 2, True),
        ("published", "older", 10, True),
        ("needs_human", "older", 10, True),
        ("canceled", "older", 10, True),
    ],
)
def test_workspace_retention_policy_matrix(
    settings, store, status, position, age_days, expect_deleted
):
    resource = "issue:123:42"
    target_marker = _marker(1)
    target_ws = _make_workspace(settings.workspace_dir, f"123-team-app-1-{target_marker}")
    _insert_job(
        store,
        resource=resource,
        status=status,
        finished=NOW - age_days * DAY,
        marker=target_marker,
        workspace=target_ws,
        dedupe_key="target-job",
    )
    if position == "older":
        newer_marker = _marker(2)
        newer_ws = _make_workspace(settings.workspace_dir, f"123-team-app-1-{newer_marker}")
        _insert_job(
            store,
            resource=resource,
            status="needs_human",
            finished=NOW - 1 * DAY,
            marker=newer_marker,
            workspace=newer_ws,
            dedupe_key="newer-job",
        )

    report = WorkspaceRetention(settings, store, now=lambda: NOW).prune()

    assert target_ws.exists() is (not expect_deleted)
    if expect_deleted:
        assert report.workspaces_removed == 1
        assert report.bytes_reclaimed > 0
    else:
        assert report.workspaces_removed == 0


def test_newer_needs_human_survives_earlier_published_job(settings, store):
    """Caveat C1: never delete jobs newer than an older published job for the same resource."""
    resource = "issue:7971:300"
    history = [
        ("needs_human", 10),
        ("needs_human", 9),
        ("published", 8),
        ("needs_human", 5),
        ("needs_human", 3),
        ("needs_human", 1),
    ]
    workspaces = []
    for index, (status, age_days) in enumerate(history, start=1):
        marker = _marker(index)
        ws = _make_workspace(settings.workspace_dir, f"7971-radar-1-{marker}")
        _insert_job(
            store,
            resource=resource,
            status=status,
            finished=NOW - age_days * DAY,
            marker=marker,
            workspace=ws,
            dedupe_key=f"c1-{index}",
        )
        workspaces.append(ws)

    report = WorkspaceRetention(settings, store, now=lambda: NOW).prune()

    assert report.workspaces_removed == 5
    for older in workspaces[:-1]:
        assert not older.exists()
    assert workspaces[-1].exists()


def test_workspaceless_skipped_webhook_does_not_clobber_newest_needs_human(settings, store):
    resource = "mr:7718:1256"
    marker = _marker(10)
    ws = _make_workspace(settings.workspace_dir, f"7718-banter-1-{marker}")
    _insert_job(
        store,
        resource=resource,
        status="needs_human",
        finished=NOW - 2 * DAY,
        marker=marker,
        workspace=ws,
        dedupe_key="candidate",
    )
    _insert_job(
        store,
        resource=resource,
        status="skipped",
        finished=NOW - 1 * DAY,
        marker=None,
        workspace=None,
        dedupe_key="duplicate-webhook",
    )

    report = WorkspaceRetention(settings, store, now=lambda: NOW).prune()

    assert report.workspaces_removed == 0
    assert ws.exists()


def test_active_jobs_and_replay_sources_are_never_removed(settings, store):
    resource = "issue:123:99"
    # Active running & queued jobs (even with very old created timestamps)
    running_marker = _marker(20)
    running_ws = _make_workspace(settings.workspace_dir, f"123-team-app-1-{running_marker}")
    _insert_job(
        store,
        resource="issue:123:100",
        status="running",
        created=NOW - 45 * DAY,
        finished=None,
        marker=running_marker,
        workspace=running_ws,
        dedupe_key="active-running",
    )

    queued_marker = _marker(21)
    queued_ws = _make_workspace(settings.workspace_dir, f"123-team-app-1-{queued_marker}")
    _insert_job(
        store,
        resource="issue:123:101",
        status="queued",
        created=NOW - 45 * DAY,
        finished=None,
        marker=queued_marker,
        workspace=queued_ws,
        dedupe_key="active-queued",
    )

    # An old (>30d) needs_human workspace currently referenced by a queued replay job
    source_marker = _marker(22)
    source_ws = _make_workspace(settings.workspace_dir, f"123-team-app-1-{source_marker}")
    source_id = _insert_job(
        store,
        resource=resource,
        status="needs_human",
        finished=NOW - 40 * DAY,
        marker=source_marker,
        workspace=source_ws,
        dedupe_key="replay-source",
    )
    _insert_job(
        store,
        resource=resource,
        status="queued",
        created=NOW - 10.0,
        finished=None,
        event={
            "kind": "issue_fix",
            "project_id": 123,
            "iid": 99,
            "branch": "fix/issue-99",
            "replay_from_job_id": source_id,
        },
        dedupe_key="queued-replay",
    )

    report = WorkspaceRetention(settings, store, now=lambda: NOW).prune()

    assert report == RetentionReport()
    assert running_ws.exists()
    assert queued_ws.exists()
    assert source_ws.exists()


def test_ownership_sandbox_shared_slot_and_readonly_tree_safety(settings, store, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir(mode=0o700)
    sentinel = outside / "sentinel.txt"
    sentinel.write_text("must remain\n")

    # 1. Shared slot workspace (no -autofix-<hex> marker) must never be deleted
    shared_ws = _make_workspace(settings.workspace_dir, "123-team-app-1")
    _insert_job(
        store,
        resource="issue:123:1",
        status="skipped",
        finished=NOW - 40 * DAY,
        workspace=shared_ws,
        dedupe_key="shared-slot",
    )

    # 2. Unowned workspace (missing .git/autofix-owner.json) must be skipped
    unowned_marker = _marker(30)
    unowned_ws = _make_workspace(
        settings.workspace_dir, f"123-team-app-1-{unowned_marker}", owned=False
    )
    _insert_job(
        store,
        resource="issue:123:2",
        status="skipped",
        finished=NOW - 40 * DAY,
        marker=unowned_marker,
        workspace=unowned_ws,
        dedupe_key="unowned",
    )

    # 3. Symlinked workspace directory must never follow or delete target
    symlink_marker = _marker(31)
    symlink_ws = settings.workspace_dir / f"123-team-app-1-{symlink_marker}"
    symlink_ws.symlink_to(outside, target_is_directory=True)
    _insert_job(
        store,
        resource="issue:123:3",
        status="skipped",
        finished=NOW - 40 * DAY,
        marker=symlink_marker,
        workspace=symlink_ws,
        dedupe_key="symlinked-ws",
    )

    # 4. Path traversal in result["workspace"] must be rejected
    _insert_job(
        store,
        resource="issue:123:4",
        status="skipped",
        finished=NOW - 40 * DAY,
        workspace=str(settings.workspace_dir / ".." / "outside"),
        dedupe_key="traversal",
    )

    # 5. Owned workspace with read-only (0o555) and unreadable (0o000) subdirs + external symlink
    readonly_marker = _marker(32)
    readonly_ws = _make_workspace(settings.workspace_dir, f"123-team-app-1-{readonly_marker}")
    ro_dir = readonly_ws / "vendor" / "cache"
    ro_dir.mkdir(parents=True, mode=0o700)
    ro_file = ro_dir / "mod.a"
    ro_file.write_text("readonly\n")
    ro_file.chmod(0o444)
    ro_dir.chmod(0o555)
    (readonly_ws / "vendor").chmod(0o555)
    locked_dir = readonly_ws / "locked"
    locked_dir.mkdir(mode=0o700)
    (locked_dir / "hidden.txt").write_text("hidden\n")
    locked_dir.chmod(0o000)
    (readonly_ws / "external-link").symlink_to(outside, target_is_directory=True)
    _insert_job(
        store,
        resource="issue:123:5",
        status="skipped",
        finished=NOW - 40 * DAY,
        marker=readonly_marker,
        workspace=readonly_ws,
        dedupe_key="readonly-owned",
    )

    report = WorkspaceRetention(settings, store, now=lambda: NOW).prune()

    assert report.workspaces_removed == 1
    assert report.skipped == 1
    assert shared_ws.exists()
    assert unowned_ws.exists()
    assert symlink_ws.is_symlink()
    assert sentinel.read_text() == "must remain\n"
    assert not readonly_ws.exists()


def test_run_marker_fallback_finds_workspace_after_report_compaction(settings, store):
    marker = _marker(40)
    ws = _make_workspace(settings.workspace_dir, f"123-team-app-1-{marker}")
    # Simulate a compacted result that no longer has the "workspace" key
    _insert_job(
        store,
        resource="issue:123:40",
        status="published",
        finished=NOW - 10 * DAY,
        marker=marker,
        workspace=None,
        dedupe_key="compacted",
    )

    report = WorkspaceRetention(settings, store, now=lambda: NOW).prune()

    assert report.workspaces_removed == 1
    assert not ws.exists()


def test_prunes_orphaned_terminal_execution_dirs_and_respects_active_and_unknown(settings, store):
    runtime_dir = settings.state_dir / "runtime"
    runtime_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    terminal_marker = _marker(50)
    terminal_exec = runtime_dir / f"{terminal_marker}-execution"
    (terminal_exec / "go-state" / "gocache").mkdir(parents=True, mode=0o700)
    cached = terminal_exec / "go-state" / "gocache" / "obj.a"
    cached.write_bytes(b"x" * 2048)
    cached.chmod(0o444)
    (terminal_exec / "go-state" / "gocache").chmod(0o555)
    _insert_job(
        store,
        resource="issue:123:50",
        status="published",
        finished=NOW - 1 * DAY,
        marker=terminal_marker,
        dedupe_key="terminal-exec",
    )

    active_marker = _marker(51)
    active_exec = runtime_dir / f"{active_marker}-execution"
    active_exec.mkdir(mode=0o700)
    _insert_job(
        store,
        resource="issue:123:51",
        status="running",
        finished=None,
        marker=active_marker,
        dedupe_key="active-exec",
    )

    unknown_exec = runtime_dir / f"{_marker(52)}-execution"
    unknown_exec.mkdir(mode=0o700)
    prepared_file = runtime_dir / "runtime.json"
    prepared_file.write_text("{}\n")

    report = WorkspaceRetention(settings, store, now=lambda: NOW).prune()

    assert report.execution_dirs_removed == 1
    assert report.bytes_reclaimed >= 2048
    assert not terminal_exec.exists()
    assert active_exec.exists()
    assert unknown_exec.exists()
    assert prepared_file.exists()


def test_max_items_bounds_each_pass_and_is_idempotent(settings, store):
    workspaces = []
    for index in range(1, 6):
        marker = _marker(60 + index)
        ws = _make_workspace(settings.workspace_dir, f"123-team-app-1-{marker}")
        _insert_job(
            store,
            resource=f"issue:123:{60 + index}",
            status="skipped",
            finished=NOW - 2 * DAY,
            marker=marker,
            workspace=ws,
            dedupe_key=f"bounded-{index}",
        )
        workspaces.append(ws)

    retention = WorkspaceRetention(settings, store, max_items=2, now=lambda: NOW)
    first = retention.prune()
    second = retention.prune()
    third = retention.prune()
    fourth = retention.prune()

    assert [
        first.workspaces_removed,
        second.workspaces_removed,
        third.workspaces_removed,
        fourth.workspaces_removed,
    ] == [2, 2, 1, 0]
    assert all(not ws.exists() for ws in workspaces)


def test_runtime_respects_automation_hold_and_runs_both_retentions_when_enabled(
    settings, store, monkeypatch
):
    marker = _marker(70)
    expired_ws = _make_workspace(settings.workspace_dir, f"123-team-app-1-{marker}")
    _insert_job(
        store,
        resource="issue:123:70",
        status="published",
        finished=time.time() - 10 * DAY,
        marker=marker,
        workspace=expired_ws,
        dedupe_key="runtime-ws",
    )
    # Seed an expired webhook receipt (>30 days old) to verify MonitoringRetention runs too.
    with store.transaction() as connection:
        connection.execute(
            "INSERT INTO webhook_receipts("
            "id, received, event_type, project_id, resource, decision, reason, job_id"
            ") VALUES (?,?,?,?,?,?,?,?)",
            (
                "old-receipt-1",
                time.time() - 40 * DAY,
                "issue",
                123,
                "issue:123:70",
                "accepted",
                "ok",
                1,
            ),
        )

    factory = FixtureExecutionFactory()
    runtime = Runtime(
        settings,
        release_id=RELEASE,
        policy_digest=POLICY,
        memory_available=lambda: 8192,
        qualifier=fixture_qualification,
        execution_factory=factory,
    )
    runtime.retention_interval_seconds = 0.05
    try:
        runtime.start()
        # While in Automation Hold, retention must NOT run (G3 hold invariant).
        runtime._run_retention_pass()
        assert expired_ws.exists()
        with store.transaction() as connection:
            assert connection.execute("SELECT COUNT(*) FROM webhook_receipts").fetchone()[0] == 1

        # Enabling General Automation starts the storage-retention thread and prunes both.
        request_fixture_enable(runtime)
        runtime.process_owner_requests()

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and expired_ws.exists():
            time.sleep(0.05)

        assert not expired_ws.exists()
        with store.transaction() as connection:
            assert connection.execute("SELECT COUNT(*) FROM webhook_receipts").fetchone()[0] == 0
        assert runtime.healthy() is True

        # An exception inside one retention pass must not kill the retention thread.
        monkeypatch.setattr(
            "autofix.runtime.WorkspaceRetention.prune",
            lambda _self: (_ for _ in ()).throw(RuntimeError("boom")),
        )
        time.sleep(0.15)
        assert runtime.healthy() is True
    finally:
        runtime.stop()


def test_directory_bytes_fd_uses_bounded_fds_on_wide_trees(tmp_path):
    from autofix.evidence import directory_fd
    from autofix.storage_retention import _directory_bytes_fd

    root = tmp_path / "wide-root"
    root.mkdir(mode=0o700)
    target = root / "node_modules"
    target.mkdir(mode=0o700)
    for index in range(1200):
        pkg = target / f"pkg-{index:04d}"
        pkg.mkdir(mode=0o700)
        (pkg / "index.js").write_bytes(b"1234567890")

    with directory_fd(root) as root_fd:
        size = _directory_bytes_fd(root_fd, "node_modules")

    assert size == 12_000


def test_explicit_published_grace_days_is_still_honored(settings, store):
    marker = _marker(80)
    ws = _make_workspace(settings.workspace_dir, f"123-team-app-1-{marker}")
    _insert_job(
        store,
        resource="issue:123:80",
        status="published",
        finished=NOW - 2 * DAY,
        marker=marker,
        workspace=ws,
        dedupe_key="published-grace",
    )

    kept = WorkspaceRetention(settings, store, published_grace_days=7, now=lambda: NOW).prune()
    assert kept.workspaces_removed == 0
    assert ws.exists()

    removed = WorkspaceRetention(settings, store, published_grace_days=0, now=lambda: NOW).prune()
    assert removed.workspaces_removed == 1
    assert not ws.exists()
