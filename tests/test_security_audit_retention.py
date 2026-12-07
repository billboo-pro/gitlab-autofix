import hashlib
import sqlite3

import pytest
from automation_helpers import historical_job

from autofix.browser_auth import BrowserAuthentication
from autofix.controls import OperatorControls
from autofix.monitoring import MonitoringQueries
from autofix.monitoring_types import APIError
from autofix.runtime import Runtime
from autofix.security_audit import AuditEvent, SecurityAudit
from autofix.store import Store


def test_audit_expiry_has_exact_cutoff_bounded_batches_and_preserves_work(store):
    clock = [1793836800.0]
    audit = SecurityAudit(store, clock=lambda: clock[0])
    historical_job(store, iid=10)
    before = store.status()
    for _ in range(501):
        audit.record(AuditEvent("artifact_download"))
    clock[0] += 1
    audit.record(AuditEvent("logout"))
    clock[0] += 30 * 86400

    assert [event["kind"] for event in audit.events(limit=1000)] == ["logout"]
    assert audit.prune() == 500
    assert audit.prune() == 1
    assert audit.prune() == 0
    assert [event["kind"] for event in audit.events()] == ["logout"]
    assert store.status() == before


def test_an_explicit_longer_policy_is_not_shortened_by_another_audit_adapter(store):
    clock = [1793836800.0]
    longer = SecurityAudit(store, retention_days=60, clock=lambda: clock[0])
    longer.record(AuditEvent("artifact_download"))
    clock[0] += 40 * 86400
    default = SecurityAudit(store, clock=lambda: clock[0])
    default.record(AuditEvent("login"))

    assert {event["kind"] for event in longer.events()} == {"login", "artifact_download"}
    assert {event["kind"] for event in default.events()} == {"login", "artifact_download"}
    assert default.prune() == 0


@pytest.mark.parametrize("days", [0, 1, 29, True, 30.0, 2**31])
def test_audit_retention_cannot_be_disabled_shortened_or_malformed(store, days):
    with pytest.raises(ValueError):
        SecurityAudit(store, retention_days=days)


def test_audit_only_maintenance_requires_stopped_owner_without_startup_pruning(settings, store):
    clock = [1793836800.0]
    audit = SecurityAudit(store, clock=lambda: clock[0])
    audit.record(AuditEvent("login"))
    clock[0] += 40 * 86400
    retained = SecurityAudit(store, retention_days=90, clock=lambda: clock[0])
    runtime = Runtime(settings, memory_available=lambda: 8192)
    try:
        runtime.start()
        assert len(retained.events()) == 1
        with pytest.raises(RuntimeError, match="stopped"):
            audit.prune()
        assert len(retained.events()) == 1
    finally:
        runtime.stop()
    assert audit.prune() == 1


def test_audit_expiry_preserves_sessions_account_identity_history_budgets_claims_and_request_bindings(
    settings, store
):
    authentication = BrowserAuthentication(store)
    account = authentication.provision("owner", "owned-retention-fixture-password")
    bootstrap = authentication.session()
    session = authentication.login(
        bootstrap.cookie, bootstrap.csrf_token, "owner", "owned-retention-fixture-password"
    )
    job_id = historical_job(store, iid=45, kind="mr_fix", pipeline_id=900)
    with store.transaction() as connection:
        connection.execute("INSERT INTO attempts VALUES ('mr:123:45',2)")
        connection.execute("INSERT INTO pipeline_claims VALUES (123,900,?,1)", (job_id,))
    base_time = 1793836800.0
    controls = OperatorControls(
        settings, store, audit=SecurityAudit(store, clock=lambda: base_time)
    )
    data = {"project_id": 123, "resource_type": "issue", "resource_iid": 10}
    with pytest.raises(APIError) as original:
        controls.apply("start", data, key="preserved-retention-intent", actor=session)
    before = store.status()
    actions = MonitoringQueries(settings, store).actions()["items"]
    ownership = store.control_request_ownership()
    audit = SecurityAudit(store, clock=lambda: base_time + 40 * 86400)
    assert audit.prune() > 0
    assert authentication.require(session.cookie).operator == account
    assert store.status() == before and store.control_request_ownership() == ownership
    assert MonitoringQueries(settings, store).actions()["items"] == actions
    with pytest.raises(APIError) as replay:
        controls.apply("start", data, key="preserved-retention-intent", actor=session)
    assert (
        replay.value.action_id == original.value.action_id
        and replay.value.code == "automation_held"
    )
    assert store.status() == before and store.pipeline_claimed(123, 900)


@pytest.mark.parametrize(
    "damage",
    [
        "missing_events",
        "missing_state",
        "missing_column",
        "missing_marker",
        "incomplete_marker",
        "future_schema",
        "missing_expiry_index",
        "missing_action_index",
    ],
)
def test_passive_open_refuses_damaged_audit_schema_without_migration_backup_or_writes(
    store, damage
):
    with store.transaction() as connection:
        if damage == "missing_events":
            connection.execute("DROP TABLE security_audit_events")
        elif damage == "missing_state":
            connection.execute("DROP TABLE security_audit_state")
        elif damage == "missing_column":
            connection.execute("ALTER TABLE security_audit_events DROP COLUMN request_id")
        elif damage == "missing_marker":
            connection.execute("DELETE FROM meta WHERE key='schema:monitoring:4'")
        elif damage == "incomplete_marker":
            connection.execute("UPDATE meta SET value='pending' WHERE key='schema:monitoring:4'")
        elif damage == "future_schema":
            connection.execute("INSERT INTO meta VALUES ('schema:monitoring:5','complete')")
        elif damage == "missing_expiry_index":
            connection.execute("DROP INDEX security_audit_expiry")
        else:
            connection.execute("DROP INDEX security_audit_action")
    with store.snapshot() as connection:
        before = hashlib.sha256("\n".join(connection.iterdump()).encode()).hexdigest()
    with pytest.raises(RuntimeError, match="prepar|compatible|maintenance|newer"):
        Store(store.path)
    with store.snapshot() as connection:
        after = hashlib.sha256("\n".join(connection.iterdump()).encode()).hexdigest()
    assert before == after and not (store.path.parent / "backups").exists()


def synthetic_v2(store):
    # Owned fixture construction, not an operational downgrade or restored backup.
    with store.transaction() as connection:
        connection.execute("DROP TABLE security_audit_events")
        connection.execute("DROP TABLE security_audit_state")
        connection.execute("DELETE FROM meta WHERE key='schema:monitoring:4'")
        connection.execute("INSERT INTO meta VALUES ('schema:monitoring:2','complete')")


def test_explicit_synthetic_v2_upgrade_preserves_owner_sessions_history_and_old_request_ownership(
    settings, store
):
    authentication = BrowserAuthentication(store)
    account = authentication.provision("owner", "owned-migration-fixture-password")
    bootstrap = authentication.session()
    session = authentication.login(
        bootstrap.cookie, bootstrap.csrf_token, "owner", "owned-migration-fixture-password"
    )
    historical_job(store, iid=10)
    controls = OperatorControls(settings, store)
    with pytest.raises(APIError):
        controls.apply(
            "start",
            {"project_id": 123, "resource_type": "issue", "resource_iid": 11},
            key="owned-v2-binding",
            actor=session,
        )
    before = store.status()
    ownership = store.control_request_ownership()
    actions = MonitoringQueries(settings, store).actions()["items"]
    synthetic_v2(store)
    with pytest.raises(RuntimeError, match="preparation"):
        Store(store.path)
    upgraded = Store.upgrade(store.path)
    assert BrowserAuthentication(upgraded).require(session.cookie).operator == account
    assert upgraded.status() == before and upgraded.control_request_ownership() == ownership
    assert MonitoringQueries(settings, upgraded).actions()["items"] == actions
    assert SecurityAudit(upgraded).events() == []  # No fabricated historical auditing.
    assert (
        upgraded.migration_backup.is_file()
        and upgraded.migration_backup.stat().st_mode & 0o777 == 0o600
    )


def test_failed_synthetic_upgrade_rolls_back_new_audit_schema_and_preserves_old_state(store):
    historical_job(store, iid=10)
    synthetic_v2(store)
    with store.transaction() as connection:
        connection.execute("""
            CREATE TRIGGER deny_upgrade BEFORE INSERT ON meta
            WHEN NEW.key='schema:monitoring:4'
            BEGIN SELECT RAISE(ABORT,'Owned synthetic migration refusal'); END
        """)
    with store.snapshot() as connection:
        before = hashlib.sha256("\n".join(connection.iterdump()).encode()).hexdigest()
    with pytest.raises(sqlite3.Error):
        Store.upgrade(store.path)
    with store.snapshot() as connection:
        after = hashlib.sha256("\n".join(connection.iterdump()).encode()).hexdigest()
    assert before == after
    with pytest.raises(RuntimeError, match="preparation"):
        Store(store.path)
