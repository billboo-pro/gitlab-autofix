import hashlib
import os
from dataclasses import replace

import pytest
from automation_helpers import historical_job

from autofix.browser_auth import BrowserAuthentication
from autofix.models import Event
from autofix.runtime import Runtime
from autofix.serving import HTTPServing
from autofix.store import Store


def test_passive_store_refuses_unprepared_state_without_creating_a_database(tmp_path):
    path = tmp_path / "unprepared" / "autofix.sqlite3"

    with pytest.raises(RuntimeError, match="explicit.*upgrade|prepar|compatible"):
        Store(path)

    assert not path.parent.exists()


def test_held_runtime_construction_and_start_never_probe_or_recover(settings, store):
    historical_job(store)
    historical_job(store, kind="mr_fix", iid=45, pipeline_id=900, status="running")
    before = store.status()
    configuration = replace(settings, systemd_scope="on")

    runtime = Runtime(configuration, memory_available=lambda: 8192)
    try:
        runtime.start()
        assert runtime.healthy()
        health = runtime.health_snapshot()
        assert health["worker_threads_alive"] == 0
        assert health["worker_threads_expected"] == 0
        assert health["available_slots"] == 0
        assert store.status() == before
    finally:
        runtime.stop()


def test_compatible_held_monitoring_assembly_does_not_initialize_metadata(settings, store):
    authentication = BrowserAuthentication(store)
    authentication.provision("operator", "disposable-operator-password")
    configuration = replace(
        settings, monitoring_enabled=True, monitoring_origins=("http://localhost:5173",)
    )
    with store.snapshot() as connection:
        before = hashlib.sha256("\n".join(connection.iterdump()).encode()).hexdigest()
    directories = {path.name for path in settings.state_dir.iterdir() if path.is_dir()}

    runtime = Runtime(configuration, memory_available=lambda: 8192)
    HTTPServing.for_runtime(runtime)

    with store.snapshot() as connection:
        after = hashlib.sha256("\n".join(connection.iterdump()).encode()).hexdigest()
    assert after == before
    assert {path.name for path in settings.state_dir.iterdir() if path.is_dir()} == directories


def test_every_start_is_held_and_cannot_enqueue_or_claim_historical_work(settings, store):
    historical_job(store)
    first = Runtime(settings, memory_available=lambda: 8192)
    try:
        first.start()
        snapshot = first.automation.snapshot()
        assert snapshot["state"] == "held"
        assert snapshot["historical_backlog"] == 1
        assert store.enqueue(Event("issue_fix", 123, 11), "new-held-work") is False
        assert first.store.claim() is None
        assert [row["resource"] for row in store.status()["jobs"]] == ["issue:123:10"]
    finally:
        first.stop()

    second = Runtime(settings, memory_available=lambda: 8192)
    try:
        second.start()
        assert second.automation.snapshot()["state"] == "held"
        assert second.automation.snapshot()["runtime_id"] != snapshot["runtime_id"]
        assert second.store.claim() is None
    finally:
        second.stop()


@pytest.mark.parametrize(
    "damage",
    ["missing_table", "invalid_cursor_key", "missing_hold_state", "missing_admission_column"],
)
def test_passive_open_refuses_incompatible_state_without_repair_or_writes(store, damage):
    with store.transaction() as connection:
        if damage == "missing_table":
            connection.execute("DROP TABLE control_requests")
        elif damage == "missing_hold_state":
            connection.execute("DELETE FROM automation_state")
        elif damage == "missing_admission_column":
            connection.execute("ALTER TABLE automation_jobs DROP COLUMN intake_source")
        else:
            connection.execute(
                "UPDATE meta SET value='malformed' WHERE key='monitoring:cursor_key'"
            )
    with store.snapshot() as connection:
        before = hashlib.sha256("\n".join(connection.iterdump()).encode()).hexdigest()

    with pytest.raises(RuntimeError, match="compatible|prepar|maintenance"):
        Store(store.path)

    with store.snapshot() as connection:
        after = hashlib.sha256("\n".join(connection.iterdump()).encode()).hexdigest()
    assert after == before


def test_explicit_upgrade_rejects_non_owner_before_migration_or_backup(store, monkeypatch):
    with store.transaction() as connection:
        connection.execute("DELETE FROM meta WHERE key='schema:automation:1'")
    with store.snapshot() as connection:
        before = hashlib.sha256("\n".join(connection.iterdump()).encode()).hexdigest()
    owner_uid = os.getuid()
    with monkeypatch.context() as changed:
        changed.setattr("autofix.store.os.getuid", lambda: owner_uid + 1)
        with pytest.raises(RuntimeError, match="owner|owned"):
            Store.upgrade(store.path)
    with store.snapshot() as connection:
        after = hashlib.sha256("\n".join(connection.iterdump()).encode()).hexdigest()
    assert after == before
    assert not (store.path.parent / "backups").exists()
