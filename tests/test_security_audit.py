import json
from dataclasses import replace

import pytest
from automation_helpers import (
    FixtureExecutionFactory,
    fixture_qualification,
    request_fixture_enable,
)

from autofix.browser_auth import BrowserAuthentication, digest
from autofix.controls import OperatorControls
from autofix.monitoring import MonitoringQueries
from autofix.monitoring_types import APIError
from autofix.runtime import Runtime
from autofix.security_audit import AuditError, AuditEvent, SecurityAudit
from autofix.store import Store

OPERATOR = "00000000-0000-4000-8000-000000000001"


def test_audit_records_only_typed_metadata_and_survives_passive_reopen(store):
    audit = SecurityAudit(store, clock=lambda: 1793836801.0)
    audit.record(
        AuditEvent(
            "artifact_download",
            principal_kind="dashboard_operator",
            principal_id=OPERATOR,
            audience="private",
            resource_kind="artifact",
            resource_id="00000000-0000-4000-8000-000000000002",
        )
    )

    events = SecurityAudit(Store(store.path), clock=lambda: 1793836802.0).events()
    assert len(events) == 1
    assert events[0]["kind"] == "artifact_download"
    assert events[0]["principal_id"] == OPERATOR
    assert events[0]["resource_kind"] == "artifact"
    assert events[0]["count"] == 1
    assert events[0]["first_observed"] == events[0]["last_observed"] == 1793836801.0
    assert len(json.dumps(events[0]).encode()) <= 1024
    assert not set(events[0]) & {"password", "token_hash", "csrf_token", "key_hash", "content"}


def test_routine_polling_aggregates_only_the_same_actor_resource_outcome_and_minute(store):
    clock = [1793836801.0]
    audit = SecurityAudit(store, clock=lambda: clock[0])
    event = AuditEvent(
        "access_poll",
        principal_kind="dashboard_operator",
        principal_id=OPERATOR,
        resource_kind="logs",
        resource_id=10,
    )
    for observed in (1793836801.0, 1793836820.0, 1793836859.0):
        clock[0] = observed
        audit.record(event)
    audit.record(AuditEvent("access_poll", resource_kind="logs", resource_id=10))
    audit.record(AuditEvent("access_poll", resource_kind="logs", resource_id=11))
    audit.record(AuditEvent("access_poll", resource_kind="logs", resource_id=10, outcome="refused"))
    clock[0] = 1793836860.0
    audit.record(event)

    events = audit.events()
    assert len(events) == 5
    combined = next(item for item in events if item["count"] == 3)
    assert combined["principal_id"] == OPERATOR and combined["resource_id"] == "10"
    assert combined["window_started"] == 1793836800
    assert combined["first_observed"] == 1793836801.0
    assert combined["last_observed"] == 1793836859.0
    assert sum(item["count"] for item in events) == 7


def test_authentication_and_selected_admin_results_exclude_credential_and_name_material(store):
    authentication = BrowserAuthentication(store)
    username, password = "confidential-account-name", "confidential-fixture-password"
    account = authentication.provision(username, password)
    bootstrap = authentication.session()
    session = authentication.login(bootstrap.cookie, bootstrap.csrf_token, username, password)
    other = authentication.session()
    with pytest.raises(APIError):
        authentication.login(
            other.cookie, other.csrf_token, username, "confidential-wrong-password"
        )
    authentication.logout(session.cookie, session.csrf_token)
    authentication.reset_password("replacement-fixture-password", username=username)
    authentication.revoke_sessions(username)
    authentication.disable(username)
    with pytest.raises(APIError):
        authentication.revoke_sessions("unknown-confidential-account")

    events = SecurityAudit(store).events()
    assert {event["kind"] for event in events} >= {
        "account_create",
        "login",
        "logout",
        "password_reset",
        "session_revoke",
        "account_disable",
    }
    denied_login = next(
        event for event in events if event["kind"] == "login" and event["outcome"] == "refused"
    )
    assert denied_login["principal_kind"] == "anonymous" and denied_login["principal_id"] is None
    assert any(
        event["kind"] == "session_revoke" and event["outcome"] == "refused" for event in events
    )
    assert any(
        event["kind"] == "login" and event["principal_id"] == account["id"] for event in events
    )
    encoded = json.dumps(events)
    assert all(
        value not in encoded
        for value in (
            username,
            password,
            "confidential-wrong-password",
            "unknown-confidential-account",
            session.cookie,
            digest(session.cookie),
            session.csrf_token,
            bootstrap.csrf_token,
        )
    )


def test_controls_audit_symmetric_refusals_results_and_replays_without_request_keys(
    settings, store
):
    authentication = BrowserAuthentication(store)
    sessions = []
    for username in ("confidential-owner-name", "confidential-invitee-name"):
        authentication.provision(username, "owned-fixture-password")
        bootstrap = authentication.session()
        sessions.append(
            authentication.login(
                bootstrap.cookie, bootstrap.csrf_token, username, "owned-fixture-password"
            )
        )
    runtime = Runtime(settings, memory_available=lambda: 8192)
    controls = OperatorControls(settings, store)
    keys = [
        "confidential-owner-request-key",
        "confidential-invitee-request-key",
        "confidential-hold-request-key",
    ]
    try:
        runtime.start()
        for session, key in zip(sessions, keys, strict=False):
            with pytest.raises(APIError) as denied:
                controls.apply(
                    "start",
                    {"project_id": 123, "resource_type": "issue", "resource_iid": 10},
                    key=key,
                    actor=session,
                )
            assert denied.value.code == "automation_held"
        data = {"runtime_id": runtime.automation.runtime_id}
        held = controls.apply("hold", data, key=keys[2], actor=sessions[0])
        replay = controls.apply("hold", data, key=keys[2], actor=sessions[0])
        assert held.body["action_id"] == replay.body["action_id"] and replay.body["replayed"]
        events = SecurityAudit(store).events()
        results = [event for event in events if event["kind"] == "control_result"]
        assert len(results) == 3
        assert {event["principal_id"] for event in results if event["outcome"] == "refused"} == {
            session.operator["id"] for session in sessions
        }
        assert sum(event["kind"] == "control_replay" for event in events) == 1
        assert len(MonitoringQueries(settings, store).actions()["items"]) == 3
        assert store.status()["jobs"] == []
        encoded = json.dumps(events)
        assert all(key not in encoded and digest(key) not in encoded for key in keys)
    finally:
        runtime.stop()


def test_audit_failure_rolls_back_ordinary_intent_but_new_hold_still_fences_execution(
    settings, store
):
    runtime = Runtime(
        settings,
        release_id="a" * 64,
        policy_digest="b" * 64,
        memory_available=lambda: 8192,
        qualifier=fixture_qualification,
        execution_factory=FixtureExecutionFactory(),
    )
    from autofix.controls import local_actor

    try:
        runtime.start()
        request_fixture_enable(runtime)
        runtime.process_owner_requests()
        assert runtime.automation.snapshot()["state"] == "enabled"
        with store.transaction() as connection:
            connection.execute("""
                CREATE TRIGGER deny_control_audit BEFORE INSERT ON security_audit_events
                WHEN NEW.kind LIKE 'control_%'
                BEGIN SELECT RAISE(ABORT,'confidential-store-diagnostic'); END
            """)
        controls = OperatorControls(settings, store)
        with pytest.raises(AuditError) as failed:
            controls.apply(
                "start",
                {"project_id": 123, "resource_type": "issue", "resource_iid": 10},
                key="failed-start",
                actor=local_actor(),
            )
        assert "confidential-store-diagnostic" not in str(failed.value)
        assert (
            store.status()["jobs"] == []
            and store.control_request_ownership()["principal_owned"] == 0
        )
        with pytest.raises(AuditError):
            controls.apply(
                "hold",
                {"runtime_id": runtime.automation.runtime_id},
                key="safety-hold",
                actor=local_actor(),
            )
        snapshot = runtime.automation.snapshot()
        assert snapshot["state"] == "held" and snapshot["reconciliation_required"]
        assert snapshot["reason_code"] == "audit_unavailable"
        with store.transaction() as connection:
            connection.execute("DROP TRIGGER deny_control_audit")
        request_id = request_fixture_enable(runtime)
        runtime.process_owner_requests()
        assert (
            runtime.automation.request_status(request_id)["reason_code"] == "audit_review_required"
        )
        assert runtime.automation.snapshot()["state"] == "held"
    finally:
        runtime.stop()


@pytest.mark.parametrize(
    "values",
    [
        {"kind": "confidential-arbitrary-event"},
        {"kind": []},
        {"principal_id": "confidential-cookie"},
        {"principal_kind": "dashboard_operator", "principal_id": "unverified-account-name"},
        {"principal_kind": "untrusted_header", "principal_id": OPERATOR},
        {"audience": "https://confidential-authority.invalid"},
        {"resource_kind": "confidential-file-path"},
        {"resource_id": True},
        {"resource_id": 0},
        {"resource_id": 2**63},
        {"resource_kind": "account", "resource_id": "confidential-account-name"},
        {"resource_kind": "issue", "resource_id": "123:0"},
        {"resource_kind": "issue", "resource_id": "9223372036854775808:1"},
        {"reason_code": "confidential-diagnostic"},
        {"outcome": "unchecked-success"},
        {"request_id": "confidential-request-key"},
        {"action_id": "confidential-request-key"},
    ],
)
def test_audit_rejects_untrusted_metadata_without_persisting_it(store, values):
    audit = SecurityAudit(store)
    with pytest.raises(ValueError):
        audit.record(replace(AuditEvent("login"), **values))
    assert audit.events() == []


def test_downloads_are_individual_and_audit_transactions_rollback_without_fabricated_events(store):
    audit = SecurityAudit(store)
    event = AuditEvent("artifact_download", resource_kind="artifact", resource_id=OPERATOR)
    audit.record(event)
    audit.record(event)
    with pytest.raises(KeyboardInterrupt):
        with store.transaction() as connection:
            audit.record(AuditEvent("login"), connection=connection)
            raise KeyboardInterrupt("Owned fixture interruption")
    assert len(audit.events()) == 2
    assert all(
        item["kind"] == "artifact_download" and item["count"] == 1 for item in audit.events()
    )
    with pytest.raises(ValueError):
        audit.record({"kind": "login", "password": "confidential-password"})


def test_poll_counter_overflow_refuses_instead_of_wrapping_or_creating_another_record(store):
    audit = SecurityAudit(store, clock=lambda: 1793836801.0)
    event = AuditEvent("access_poll", resource_kind="health")
    record_id = audit.record(event)
    with store.transaction() as connection:
        connection.execute(
            "UPDATE security_audit_events SET count=9223372036854775807 WHERE id=?", (record_id,)
        )
    with pytest.raises(AuditError):
        audit.record(event)
    assert len(audit.events()) == 1 and audit.events()[0]["count"] == 9223372036854775807


def test_unbound_local_and_forged_dashboard_control_refusals_are_safe_audit_metadata(
    settings, store
):
    from autofix.controls import local_actor

    controls = OperatorControls(settings, store)
    data = {"project_id": 123, "resource_type": "issue", "resource_iid": 10}
    with pytest.raises(APIError) as missing_key:
        controls.apply("start", data, key=None, actor=local_actor())
    assert missing_key.value.code == "idempotency_key_required"
    with pytest.raises(APIError) as forged:
        controls.apply(
            "start",
            data,
            key="confidential-unbound-key",
            actor={
                "kind": "dashboard_operator",
                "id": OPERATOR,
                "label": "confidential-forged-label",
            },
        )
    assert forged.value.code == "authentication_required"
    events = SecurityAudit(store).events()
    assert len(events) == 2 and all(
        event["outcome"] == "refused" and event["action_id"] is None for event in events
    )
    assert {event["principal_kind"] for event in events} == {"anonymous", "local_cli"}
    assert "confidential" not in json.dumps(events)
    assert (
        store.control_request_ownership()["principal_owned"] == 0 and store.status()["jobs"] == []
    )


def test_local_maintenance_scope_refusal_is_audited_without_admitting_work(settings, store):
    controls = OperatorControls(settings, store)
    with pytest.raises(APIError) as refused:
        controls.apply_maintenance(
            "start",
            {"project_id": 123, "resource_type": "issue", "resource_iid": 10},
            key="owned-invalid-maintenance",
            approval_ref="owned-source-approval",
        )
    assert refused.value.code == "maintenance_scope_invalid"
    events = SecurityAudit(store).events()
    assert len(events) == 1 and events[0]["reason_code"] == "maintenance_scope_invalid"
    assert events[0]["principal_kind"] == "local_cli" and store.status()["jobs"] == []
