import json
import threading
from dataclasses import replace

import pytest
from automation_helpers import (
    FixtureAPI,
    FixtureExecutionFactory,
    fixture_qualification,
    historical_job,
    request_fixture_enable,
)

from autofix.automation import AutomationError
from autofix.cli import dispatch, parser
from autofix.controls import OperatorControls, local_actor
from autofix.models import Event
from autofix.monitoring import MonitoringQueries
from autofix.monitoring_types import APIError
from autofix.runtime import Runtime
from autofix.store import Store

RELEASE = "a" * 64
POLICY = "b" * 64


def enable_request(runtime, automation=None):
    snapshot = runtime.automation.snapshot()
    return (automation or runtime.automation).request_enable(
        runtime_id=snapshot["runtime_id"],
        release_id=RELEASE,
        config_digest=snapshot["config_digest"],
        policy_digest=POLICY,
        readiness_ref="fixture-readiness-evidence",
        reconciliation_ref="fixture-reconciliation-evidence",
    )


def test_production_enable_request_stays_held_without_qualified_release(settings, store):
    runtime = Runtime(
        settings, release_id=RELEASE, policy_digest=POLICY, memory_available=lambda: 8192
    )
    try:
        runtime.start()
        owner = Store(settings.db_path).automation
        request_id = enable_request(runtime, owner)
        runtime.process_owner_requests()

        result = owner.request_status(request_id)
        assert result["state"] == "rejected"
        assert result["reason_code"] == "qualification_required"
        assert runtime.automation.snapshot()["state"] == "held"
        assert store.status()["jobs"] == []
    finally:
        runtime.stop()


def test_explicit_fixture_enable_is_epoch_bound_and_restart_cannot_resume(settings, store):
    factory = FixtureExecutionFactory()
    first = Runtime(
        settings,
        release_id=RELEASE,
        policy_digest=POLICY,
        memory_available=lambda: 8192,
        qualifier=fixture_qualification,
        execution_factory=factory,
    )
    try:
        first.start()
        assert factory.calls == 0
        request_id = enable_request(first, Store(settings.db_path).automation)
        first.process_owner_requests()
        assert first.automation.request_status(request_id)["state"] == "applied"
        assert first.automation.snapshot()["state"] == "enabled"
        assert factory.calls == 1
        old_runtime_id = first.automation.snapshot()["runtime_id"]
    finally:
        first.stop()

    second = Runtime(
        settings,
        release_id=RELEASE,
        policy_digest=POLICY,
        memory_available=lambda: 8192,
        qualifier=fixture_qualification,
        execution_factory=factory,
    )
    try:
        second.start()
        second.process_owner_requests()
        assert second.automation.snapshot()["state"] == "held"
        assert second.automation.snapshot()["runtime_id"] != old_runtime_id
        assert factory.calls == 1
    finally:
        second.stop()


def test_a_hold_during_qualification_prevents_execution_adapter_construction(settings, store):
    factory = FixtureExecutionFactory()
    owner = Store(settings.db_path).automation

    def qualification(request):
        owner.hold(request["runtime_id"])
        return fixture_qualification(request)

    runtime = Runtime(
        settings,
        release_id=RELEASE,
        policy_digest=POLICY,
        memory_available=lambda: 8192,
        qualifier=qualification,
        execution_factory=factory,
    )
    try:
        runtime.start()
        request_id = request_fixture_enable(runtime, owner)
        runtime.process_owner_requests()
        assert owner.request_status(request_id)["reason_code"] == "automation_held"
        assert runtime.automation.snapshot()["state"] == "held"
        assert factory.calls == 0
    finally:
        runtime.stop()


def test_non_owner_cannot_issue_enable_or_maintenance_authority(settings, store, monkeypatch):
    runtime = Runtime(
        settings, release_id=RELEASE, policy_digest=POLICY, memory_available=lambda: 8192
    )
    try:
        runtime.start()
        owner = Store(settings.db_path).automation
        actual_uid = owner.store.path.stat().st_uid
        with monkeypatch.context() as changed:
            changed.setattr("autofix.automation.os.getuid", lambda: actual_uid + 1)
            with pytest.raises(AutomationError, match="owner"):
                request_fixture_enable(runtime, owner)
            with pytest.raises(AutomationError, match="owner"):
                owner.review_backlog(1, approval_ref="fixture-no-foreign-authority")
        assert runtime.automation.snapshot()["state"] == "held"
        assert store.status()["jobs"] == []
    finally:
        runtime.stop()


def test_local_status_does_not_implicitly_prepare_missing_state(settings, tmp_path):
    configuration = replace(settings, state_dir=tmp_path / "unprepared")
    with pytest.raises(RuntimeError, match="preparation"):
        dispatch(configuration, parser().parse_args(["status"]))
    assert not configuration.state_dir.exists()


def test_owner_cli_enable_is_a_local_request_and_cannot_bypass_qualification(
    settings, store, capsys
):
    runtime = Runtime(
        settings, release_id=RELEASE, policy_digest=POLICY, memory_available=lambda: 8192
    )
    try:
        runtime.start()
        snapshot = runtime.automation.snapshot()
        arguments = parser().parse_args(
            [
                "automation",
                "enable",
                "--runtime-id",
                snapshot["runtime_id"],
                "--release-id",
                RELEASE,
                "--config-digest",
                snapshot["config_digest"],
                "--policy-digest",
                POLICY,
                "--readiness-ref",
                "fixture-readiness",
                "--reconciliation-ref",
                "fixture-reconciliation",
            ]
        )
        dispatch(settings, arguments)
        reply = json.loads(capsys.readouterr().out)
        runtime.process_owner_requests()
        assert (
            runtime.automation.request_status(reply["request_id"])["reason_code"]
            == "qualification_required"
        )
        assert runtime.automation.snapshot()["state"] == "held"
        dispatch(
            settings,
            parser().parse_args(["automation", "hold", "--runtime-id", snapshot["runtime_id"]]),
        )
        assert json.loads(capsys.readouterr().out)["result"]["effect"] == "hold_requested"
    finally:
        runtime.stop()


def test_hold_and_shutdown_drain_admitted_work_without_cancel_or_early_unlock(settings, store):
    factory = FixtureExecutionFactory(blocked=True)
    runtime = Runtime(
        settings,
        release_id=RELEASE,
        policy_digest=POLICY,
        memory_available=lambda: 8192,
        qualifier=fixture_qualification,
        execution_factory=factory,
    )
    stopped = None
    second = None
    try:
        runtime.start()
        request_fixture_enable(runtime)
        runtime.process_owner_requests()
        assert store.enqueue(Event("mr_fix", 123, 45, 900), "fixture-admitted-work")
        assert factory.worker.entered.wait(2)
        store.reserve_attempt("mr:123:45", 3)
        store.claim_pipeline(factory.worker.jobs[0])
        Store(settings.db_path).automation.hold(runtime.automation.runtime_id)
        assert runtime.automation.snapshot()["state"] == "draining"
        assert runtime.store.claim() is None
        stopped = threading.Thread(target=runtime.stop)
        stopped.start()
        for _ in range(100):
            if runtime.health_snapshot()["status"] == "stopping":
                break
            threading.Event().wait(0.01)
        assert runtime.health_snapshot()["status"] == "stopping"
        assert stopped.is_alive()
        second = Runtime(settings, memory_available=lambda: 8192)
        with pytest.raises(RuntimeError, match="owns this state"):
            second.start()
    finally:
        if factory.worker:
            factory.worker.release.set()
        if stopped:
            stopped.join(5)
        runtime.stop()
        if second:
            second.stop()
    assert not stopped.is_alive()
    assert store.status()["jobs"][0]["status"] == "reported"
    assert store.status()["attempts"] == {"mr:123:45": 1}
    assert store.pipeline_claimed(123, 900)


def test_reviewed_historical_work_stays_fenced_until_one_explicit_disposition(settings, store):
    selected = historical_job(store, iid=10)
    other = historical_job(store, iid=11)
    with store.transaction() as connection:
        connection.execute("INSERT INTO attempts VALUES ('mr:123:45',2)")
        connection.execute("INSERT INTO pipeline_claims VALUES (123,900,?,1)", (selected,))
    factory = FixtureExecutionFactory()
    runtime = Runtime(
        settings,
        release_id=RELEASE,
        policy_digest=POLICY,
        memory_available=lambda: 8192,
        qualifier=fixture_qualification,
        execution_factory=factory,
    )
    try:
        runtime.start()
        refused = request_fixture_enable(runtime)
        runtime.process_owner_requests()
        assert (
            runtime.automation.request_status(refused)["reason_code"] == "backlog_review_required"
        )
        assert factory.calls == 0
        owner = Store(settings.db_path).automation
        owner.review_backlog(selected, approval_ref="fixture-keep-selected-held")
        owner.review_backlog(other, approval_ref="fixture-keep-other-held")
        request_fixture_enable(runtime, owner)
        runtime.process_owner_requests()
        assert runtime.automation.snapshot()["state"] == "enabled"
        assert runtime.store.claim() is None
        assert [row["status"] for row in store.status()["jobs"]] == ["queued", "queued"]
        snapshot = runtime.automation.snapshot()
        owner.release_backlog(
            selected,
            runtime_id=snapshot["runtime_id"],
            release_id=RELEASE,
            config_digest=snapshot["config_digest"],
            policy_digest=POLICY,
            approval_ref="fixture-release-only-selected",
        )
        assert factory.worker.entered.wait(2)
        runtime.stop()
        assert {row["id"]: row["status"] for row in store.status()["jobs"]} == {
            selected: "reported",
            other: "queued",
        }
        assert store.status()["attempts"] == {"mr:123:45": 2}
        assert store.pipeline_claimed(123, 900)
    finally:
        runtime.stop()


def test_selected_stopped_owner_recovery_preserves_other_work_and_unknown_effects(settings, store):
    selected = historical_job(store, kind="mr_fix", iid=45, pipeline_id=900, status="running")
    other = historical_job(store, kind="mr_fix", iid=46, pipeline_id=901, status="running")
    with store.transaction() as connection:
        connection.execute("INSERT INTO attempts VALUES ('mr:123:45',2)")
        connection.execute("INSERT INTO pipeline_claims VALUES (123,900,?,1)", (selected,))
    reply = store.automation.recover("job", selected, approval_ref="fixture-selected-interruption")
    assert reply["requires_reconciliation"] is True
    assert {row["id"]: row["status"] for row in store.status()["jobs"]} == {
        selected: "needs_human",
        other: "running",
    }
    assert store.report(selected)["unknown_effects"] is True
    assert store.status()["attempts"] == {"mr:123:45": 2}
    assert store.pipeline_claimed(123, 900)
    assert store.automation.snapshot()["reconciliation_required"] is True


def test_pending_controls_survive_restart_until_one_owner_selected_recovery(settings, store):
    class InterruptedSelection(FixtureAPI):
        def mr(self, *_):
            raise KeyboardInterrupt("Owned source fixture interruption")

    factory = FixtureExecutionFactory(api=InterruptedSelection())
    runtime = Runtime(
        settings,
        release_id=RELEASE,
        policy_digest=POLICY,
        memory_available=lambda: 8192,
        qualifier=fixture_qualification,
        execution_factory=factory,
    )
    try:
        runtime.start()
        request_fixture_enable(runtime)
        runtime.process_owner_requests()
        controls = OperatorControls(settings, store, factory.api)
        for iid in (45, 46):
            with pytest.raises(KeyboardInterrupt):
                controls.apply(
                    "start",
                    {"project_id": 123, "resource_type": "merge_request", "resource_iid": iid},
                    key=f"fixture-interrupted-{iid}",
                    actor=local_actor(),
                )
    finally:
        runtime.stop()
    pending = MonitoringQueries(settings, store).actions()["items"]
    assert [action["state"] for action in pending] == ["pending", "pending"]
    restarted = Runtime(settings, memory_available=lambda: 8192)
    try:
        restarted.start()
        assert [
            action["state"] for action in MonitoringQueries(settings, store).actions()["items"]
        ] == ["pending", "pending"]
        assert restarted.automation.snapshot()["reconciliation_required"] is True
    finally:
        restarted.stop()
    before = store.control_request_ownership()
    store.automation.recover(
        "action", pending[0]["id"], approval_ref="fixture-only-selected-action"
    )
    states = {
        action["id"]: action["state"]
        for action in MonitoringQueries(settings, store).actions()["items"]
    }
    assert states == {pending[0]["id"]: "interrupted", pending[1]["id"]: "pending"}
    assert store.control_request_ownership() == before
    assert store.status()["jobs"] == []


def test_held_maintenance_is_owner_local_and_exact_subject_not_a_control_bypass(settings, store):
    with store.transaction() as connection:
        connection.executemany(
            "INSERT INTO attempts VALUES (?,2)", [("mr:123:45",), ("mr:123:46",)]
        )
    controls = OperatorControls(settings, store)
    with pytest.raises(APIError, match="Hold"):
        controls.apply(
            "reset_budget",
            {"project_id": 123, "mr_iid": 45},
            key="fixture-held-reset",
            actor=local_actor(),
        )
    reply = controls.apply_maintenance(
        "reset_budget",
        {"project_id": 123, "mr_iid": 45},
        key="fixture-maintenance-reset",
        approval_ref="fixture-reviewed-mr45-budget",
    )
    assert reply.body["result"]["effect"] == "budget_reset"
    assert store.status()["attempts"] == {"mr:123:46": 2}
    assert store.automation.enabled() is False
    with pytest.raises(APIError):
        controls.apply_maintenance(
            "start",
            {"project_id": 123, "resource_type": "issue", "resource_iid": 10},
            key="fixture-no-maintenance-start",
            approval_ref="fixture-reviewed-no-work",
        )
    with pytest.raises(APIError, match="Hold"):
        controls.apply(
            "reset_budget",
            {"project_id": 123, "mr_iid": 46},
            key="fixture-no-global-bypass",
            actor=local_actor(),
        )
    assert store.status()["jobs"] == []
