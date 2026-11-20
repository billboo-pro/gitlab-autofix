from dataclasses import replace
from threading import Event as Signal

import pytest
from automation_helpers import (
    POLICY,
    RELEASE,
    FixtureAPI,
    FixtureExecutionFactory,
    request_fixture_enable,
)
from monitoring_helpers import sign_in
from test_mr_only_admission import mr_qualification
from test_owned_merge_requests import InventoryAPI

from autofix.app import create_app
from autofix.browser_auth import BrowserAuthentication
from autofix.controls import OperatorControls, local_actor
from autofix.models import Event
from autofix.monitoring import MonitoringQueries
from autofix.monitoring_app import create_monitoring_app
from autofix.monitoring_types import APIError
from autofix.runtime import Runtime
from autofix.security_audit import AuditError


def switch_qualification(request):
    return replace(mr_qualification(request), pipeline_switch=True)


@pytest.fixture(autouse=True)
def no_live_process_inventory(monkeypatch):
    monkeypatch.setattr("autofix.controls.tagged_pids", lambda *_: [], raising=False)


def test_old_switch_observation_cannot_arm_a_new_owner_activation(settings, store):
    runtime = Runtime(
        settings,
        release_id=RELEASE,
        policy_digest=POLICY,
        qualifier=switch_qualification,
        execution_factory=FixtureExecutionFactory(),
        memory_available=lambda: 8192,
    )
    try:
        runtime.start()
        request_fixture_enable(runtime)
        runtime.process_owner_requests()
        old = runtime.automation.pipeline_snapshot()
        runtime.automation.hold(runtime.automation.runtime_id)
        request_fixture_enable(runtime)
        runtime.process_owner_requests()

        with pytest.raises(APIError) as refused:
            OperatorControls(settings, store).apply(
                "pipeline_switch",
                {"runtime_id": old["runtime_id"], "epoch": old["epoch"], "enabled": True},
                key="stale-previous-owner-activation",
                actor=local_actor(),
            )

        assert refused.value.code == "pipeline_state_changed"
        assert runtime.automation.pipeline_snapshot()["enabled"] is False
    finally:
        runtime.stop()


def test_owner_activation_leaves_pipeline_off_but_read_only_monitoring_available(settings, store):
    factory = FixtureExecutionFactory()
    runtime = Runtime(
        settings,
        release_id=RELEASE,
        policy_digest=POLICY,
        qualifier=switch_qualification,
        execution_factory=factory,
        memory_available=lambda: 8192,
    )
    try:
        runtime.start()
        request_id = request_fixture_enable(runtime)
        runtime.process_owner_requests()
        assert runtime.automation.request_status(request_id)["state"] == "applied"

        snapshot = runtime.automation.pipeline_snapshot()

        assert snapshot["state"] == "off"
        assert snapshot["enabled"] is False
        assert snapshot["can_turn_on"] is True
        assert runtime.automation.enabled() is True
        assert runtime.inventory_context() is not None
        assert (
            store.enqueue(Event("mr_fix", 123, 45, 900, pipeline_status="failed"), "off-work")
            is False
        )
        assert store.claim() is None
        assert factory.worker.jobs == []
    finally:
        runtime.stop()


def test_arming_enables_only_new_eligible_webhook_work(settings, store, pipeline_payload):
    factory = FixtureExecutionFactory()
    runtime = Runtime(settings, release_id=RELEASE, policy_digest=POLICY,
                      qualifier=switch_qualification, execution_factory=factory,
                      memory_available=lambda: 8192)
    try:
        runtime.start()
        request_fixture_enable(runtime)
        runtime.process_owner_requests()
        state = runtime.automation.pipeline_snapshot()
        OperatorControls(settings, store).apply("pipeline_switch",
            {"runtime_id": state["runtime_id"], "epoch": state["epoch"], "enabled": True},
            key="accept-future-webhooks", actor=local_actor())
        client = create_app(settings, runtime.intake).test_client()

        response = client.post("/gitlab-webhook", json=pipeline_payload,
                               headers={"X-Gitlab-Token": settings.webhook_secret})

        assert response.status_code == 200
        assert response.json["status"] == "queued"
        assert factory.worker.entered.wait(5)
        assert len(factory.worker.jobs) == 1
        assert factory.worker.jobs[0].event.pipeline_status == "failed"
    finally:
        runtime.stop()


def test_surviving_owned_process_keeps_on_blocked_for_reconciliation(settings, store, monkeypatch):
    monkeypatch.setattr("autofix.controls.stop_scope", lambda *_: None)
    monkeypatch.setattr("autofix.controls.kill_tagged", lambda *_: None)
    monkeypatch.setattr("autofix.controls.tagged_pids", lambda *_: [123456])
    factory = FixtureExecutionFactory(blocked=True)
    runtime = Runtime(
        settings,
        release_id=RELEASE,
        policy_digest=POLICY,
        qualifier=switch_qualification,
        execution_factory=factory,
        memory_available=lambda: 8192,
    )
    try:
        runtime.start()
        request_fixture_enable(runtime)
        runtime.process_owner_requests()
        controls = OperatorControls(settings, store)
        state = runtime.automation.pipeline_snapshot()
        controls.apply(
            "pipeline_switch",
            {"runtime_id": state["runtime_id"], "epoch": state["epoch"], "enabled": True},
            key="arm-survivor-case",
            actor=local_actor(),
        )
        assert store.enqueue(
            Event("mr_fix", 123, 45, 900, pipeline_status="failed"), "survivor-run"
        )
        assert factory.worker.entered.wait(5)
        store.set_run_marker(factory.worker.jobs[0].id, "autofix-" + "c" * 32)
        state = runtime.automation.pipeline_snapshot()

        with pytest.raises(APIError) as blocked:
            controls.apply(
                "pipeline_switch",
                {"runtime_id": state["runtime_id"], "epoch": state["epoch"], "enabled": False},
                key="stop-surviving-process",
                actor=local_actor(),
            )

        assert blocked.value.code == "pipeline_stop_failed"
        assert runtime.automation.work_enabled() is False
        assert runtime.automation.pipeline_snapshot()["can_turn_on"] is False
        assert runtime.automation.snapshot()["reconciliation_required"] is True
    finally:
        if factory.worker:
            factory.worker.release.set()
        runtime.stop()


def test_restart_defaults_off_and_dashboard_on_cannot_perform_global_activation(settings, store):
    first = Runtime(
        settings,
        release_id=RELEASE,
        policy_digest=POLICY,
        qualifier=switch_qualification,
        execution_factory=FixtureExecutionFactory(),
        memory_available=lambda: 8192,
    )
    first.start()
    try:
        request_fixture_enable(first)
        first.process_owner_requests()
        state = first.automation.pipeline_snapshot()
        OperatorControls(settings, store).apply(
            "pipeline_switch",
            {"runtime_id": state["runtime_id"], "epoch": state["epoch"], "enabled": True},
            key="on-before-restart",
            actor=local_actor(),
        )
        assert first.automation.pipeline_snapshot()["enabled"] is True
    finally:
        first.stop()
    second = Runtime(
        settings,
        release_id=RELEASE,
        policy_digest=POLICY,
        qualifier=switch_qualification,
        execution_factory=FixtureExecutionFactory(),
        memory_available=lambda: 8192,
    )
    try:
        second.start()
        state = second.automation.pipeline_snapshot()

        assert state["state"] == "off"
        assert state["can_turn_on"] is False
        assert second.automation.enabled() is False
        with pytest.raises(APIError):
            OperatorControls(settings, store).apply(
                "pipeline_switch",
                {"runtime_id": state["runtime_id"], "epoch": state["epoch"], "enabled": True},
                key="not-global-activation",
                actor=local_actor(),
            )
        assert second.automation.enabled() is False
    finally:
        second.stop()


def test_on_waits_for_native_stop_even_if_the_job_report_finishes_first(
    settings, store, monkeypatch
):
    completed = Signal()

    class Factory(FixtureExecutionFactory):
        def __call__(self, *args):
            adapters = super().__call__(*args)
            original = adapters.worker.process

            def finish(*values, **kwargs):
                original(*values, **kwargs)
                completed.set()

            adapters.worker.process = finish
            return adapters

    factory = Factory(blocked=True)
    runtime = Runtime(
        settings,
        release_id=RELEASE,
        policy_digest=POLICY,
        qualifier=switch_qualification,
        execution_factory=factory,
        memory_available=lambda: 8192,
    )
    controls = OperatorControls(settings, store)
    monkeypatch.setattr("autofix.controls.stop_scope", lambda *_: None)

    def stopping_native_processes(_marker):
        factory.worker.release.set()
        assert completed.wait(5)
        state = runtime.automation.pipeline_snapshot()
        with pytest.raises(APIError) as refused:
            controls.apply(
                "pipeline_switch",
                {"runtime_id": state["runtime_id"], "epoch": state["epoch"], "enabled": True},
                key="arm-during-native-stop",
                actor=local_actor(),
            )
        assert refused.value.code == "pipeline_stopping"

    monkeypatch.setattr("autofix.controls.kill_tagged", stopping_native_processes)
    try:
        runtime.start()
        request_fixture_enable(runtime)
        runtime.process_owner_requests()
        state = runtime.automation.pipeline_snapshot()
        controls.apply(
            "pipeline_switch",
            {"runtime_id": state["runtime_id"], "epoch": state["epoch"], "enabled": True},
            key="arm-stop-race",
            actor=local_actor(),
        )
        assert store.enqueue(
            Event("mr_fix", 123, 45, 900, pipeline_status="failed"), "native-stop-race"
        )
        assert factory.worker.entered.wait(5)
        store.set_run_marker(factory.worker.jobs[0].id, "autofix-" + "b" * 32)
        state = runtime.automation.pipeline_snapshot()

        controls.apply(
            "pipeline_switch",
            {"runtime_id": state["runtime_id"], "epoch": state["epoch"], "enabled": False},
            key="stop-race",
            actor=local_actor(),
        )

        assert runtime.automation.pipeline_snapshot()["state"] == "off"
        assert runtime.automation.pipeline_snapshot()["can_turn_on"] is True
    finally:
        if factory.worker:
            factory.worker.release.set()
        runtime.stop()


def test_audit_failure_cannot_leave_pipeline_armed_after_an_off_request(
    settings, store, monkeypatch
):
    factory = FixtureExecutionFactory(blocked=True)
    runtime = Runtime(
        settings,
        release_id=RELEASE,
        policy_digest=POLICY,
        qualifier=switch_qualification,
        execution_factory=factory,
        memory_available=lambda: 8192,
    )
    try:
        runtime.start()
        request_fixture_enable(runtime)
        runtime.process_owner_requests()
        controls = OperatorControls(settings, store)
        state = runtime.automation.pipeline_snapshot()
        controls.apply(
            "pipeline_switch",
            {"runtime_id": state["runtime_id"], "epoch": state["epoch"], "enabled": True},
            key="arm-before-audit-gap",
            actor=local_actor(),
        )
        assert store.enqueue(
            Event("mr_fix", 123, 45, 900, pipeline_status="failed"), "audit-gap-run"
        )
        assert factory.worker.entered.wait(5)
        state = runtime.automation.pipeline_snapshot()

        def missing_audit(*args, **kwargs):
            raise AuditError()

        monkeypatch.setattr(controls.audit, "record", missing_audit)
        with pytest.raises(AuditError):
            controls.apply(
                "pipeline_switch",
                {"runtime_id": state["runtime_id"], "epoch": state["epoch"], "enabled": False},
                key="off-without-audit",
                actor=local_actor(),
            )

        assert runtime.automation.work_enabled() is False
        assert store.cancel_requested(factory.worker.jobs[0].id) is True
        assert runtime.automation.snapshot()["reconciliation_required"] is True
    finally:
        if factory.worker:
            factory.worker.release.set()
        runtime.stop()


def test_off_requests_termination_of_only_owned_running_agent_marker(settings, store, monkeypatch):
    calls = []
    monkeypatch.setattr(
        "autofix.controls.stop_scope", lambda marker: calls.append(("scope", marker))
    )
    monkeypatch.setattr(
        "autofix.controls.kill_tagged", lambda marker: calls.append(("processes", marker))
    )
    factory = FixtureExecutionFactory(blocked=True)
    runtime = Runtime(
        settings,
        release_id=RELEASE,
        policy_digest=POLICY,
        qualifier=switch_qualification,
        execution_factory=factory,
        memory_available=lambda: 8192,
    )
    try:
        runtime.start()
        request_fixture_enable(runtime)
        runtime.process_owner_requests()
        controls = OperatorControls(settings, store)
        state = runtime.automation.pipeline_snapshot()
        controls.apply(
            "pipeline_switch",
            {"runtime_id": state["runtime_id"], "epoch": state["epoch"], "enabled": True},
            key="arm-owned-agent",
            actor=local_actor(),
        )
        assert store.enqueue(Event("mr_fix", 123, 45, 900, pipeline_status="failed"), "owned-agent")
        assert factory.worker.entered.wait(5)
        marker = "autofix-" + "e" * 32
        store.set_run_marker(factory.worker.jobs[0].id, marker)
        state = runtime.automation.pipeline_snapshot()

        controls.apply(
            "pipeline_switch",
            {"runtime_id": state["runtime_id"], "epoch": state["epoch"], "enabled": False},
            key="close-owned-agent",
            actor=local_actor(),
        )

        assert calls == [("scope", marker), ("processes", marker)]
        assert runtime.automation.pipeline_snapshot()["state"] == "stopping"
        assert runtime.inventory_context() is not None
    finally:
        if factory.worker:
            factory.worker.release.set()
        runtime.stop()


def test_authenticated_switch_and_read_only_inventory_work_independently(settings, store):
    configuration = replace(
        settings, user_id=7, monitoring_enabled=True, monitoring_origins=("http://localhost:5173",)
    )
    api = InventoryAPI()
    runtime = Runtime(
        configuration,
        release_id=RELEASE,
        policy_digest=POLICY,
        qualifier=switch_qualification,
        execution_factory=FixtureExecutionFactory(api=api),
        memory_available=lambda: 8192,
    )
    authentication = BrowserAuthentication(store)
    authentication.provision("operator", "a-new-local-fixture-password")
    client = create_monitoring_app(
        configuration,
        authentication,
        MonitoringQueries(configuration, store, runtime),
        OperatorControls(configuration, store, api),
    ).test_client()
    csrf = sign_in(client)
    try:
        runtime.start()
        request_fixture_enable(runtime)
        runtime.process_owner_requests()

        health = client.get("/api/v1/health", base_url="http://localhost:5173").json

        assert health["pipeline_automation"]["state"] == "off"
        inventory = client.get(
            "/api/v1/projects/123/merge-requests", base_url="http://localhost:5173"
        ).json
        assert inventory["stale"] is False
        assert inventory["items"][0]["can_run"] is False
        assert api.inventory_reads == 1
        response = client.post(
            "/api/v1/automation/pipeline-switch",
            base_url="http://localhost:5173",
            json={
                "runtime_id": health["pipeline_automation"]["runtime_id"],
                "epoch": health["pipeline_automation"]["epoch"],
                "enabled": True,
            },
            headers={
                "Origin": "http://localhost:5173",
                "X-CSRF-Token": csrf,
                "Idempotency-Key": "operator-arm",
            },
        )

        assert response.status_code == 200
        assert runtime.automation.work_enabled() is True
        assert response.json["result"]["effect"] == "pipeline_armed"
    finally:
        runtime.stop()


def test_new_owner_activation_and_arm_do_not_claim_a_prior_activation_queue(settings, store):
    completed = Signal()

    class Factory(FixtureExecutionFactory):
        def __call__(self, *args):
            adapters = super().__call__(*args)
            original = adapters.worker.process

            def process(*values, **kwargs):
                original(*values, **kwargs)
                completed.set()

            adapters.worker.process = process
            return adapters

    factory = Factory(blocked=True)
    runtime = Runtime(
        settings,
        release_id=RELEASE,
        policy_digest=POLICY,
        qualifier=switch_qualification,
        execution_factory=factory,
        memory_available=lambda: 8192,
    )
    try:
        runtime.start()
        request_fixture_enable(runtime)
        runtime.process_owner_requests()
        controls = OperatorControls(settings, store)

        def arm(key):
            state = runtime.automation.pipeline_snapshot()
            controls.apply(
                "pipeline_switch",
                {"runtime_id": state["runtime_id"], "epoch": state["epoch"], "enabled": True},
                key=key,
                actor=local_actor(),
            )

        arm("old-owner-arm")
        assert store.enqueue(Event("mr_fix", 123, 45, 900, pipeline_status="failed"), "old-running")
        assert factory.worker.entered.wait(5)
        assert store.enqueue(
            Event("mr_fix", 123, 46, 901, pipeline_status="failed"), "prior-owner-queue"
        )
        runtime.automation.hold(runtime.automation.runtime_id)
        factory.worker.release.set()
        assert completed.wait(5)
        request_fixture_enable(runtime)
        runtime.process_owner_requests()

        arm("new-owner-arm")

        assert runtime.store.claim(key="prior-owner-queue") is None
        assert factory.worker.jobs == []
        assert (
            next(row for row in store.status()["jobs"] if row["resource"] == "mr:123:46")["status"]
            == "queued"
        )
    finally:
        if factory.worker:
            factory.worker.release.set()
        runtime.stop()


def test_off_acknowledges_pipeline_webhooks_without_recording_or_claiming_work(
    settings, store, pipeline_payload
):
    factory = FixtureExecutionFactory()
    runtime = Runtime(
        settings,
        release_id=RELEASE,
        policy_digest=POLICY,
        qualifier=switch_qualification,
        execution_factory=factory,
        memory_available=lambda: 8192,
    )
    try:
        runtime.start()
        request_fixture_enable(runtime)
        runtime.process_owner_requests()
        client = create_app(settings, runtime.intake).test_client()

        response = client.post(
            "/gitlab-webhook",
            json=pipeline_payload,
            headers={"X-Gitlab-Token": settings.webhook_secret},
        )

        assert response.status_code == 200
        assert response.json == {"status": "ignored", "reason_code": "pipeline_automation_off"}
        receipt = MonitoringQueries(settings, store).receipts()["items"][0]
        assert receipt["reason_code"] == "pipeline_automation_off"
        assert receipt["job_id"] is None
        assert store.status()["jobs"] == []
        assert not store.pipeline_claimed(123, 900)
    finally:
        runtime.stop()


def test_off_on_cycle_during_manual_selection_does_not_admit_the_old_intent(settings, store):
    runtime = None

    class Selection(FixtureAPI):
        def mr(self, project, iid):
            switches = OperatorControls(settings, store)
            for enabled, key in ((False, "off-during-selection"), (True, "on-after-selection")):
                snapshot = runtime.automation.pipeline_snapshot()
                switches.apply(
                    "pipeline_switch",
                    {
                        "runtime_id": snapshot["runtime_id"],
                        "epoch": snapshot["epoch"],
                        "enabled": enabled,
                    },
                    key=key,
                    actor=local_actor(),
                )
            return super().mr(project, iid)

    factory = FixtureExecutionFactory(api=Selection())
    runtime = Runtime(
        settings,
        release_id=RELEASE,
        policy_digest=POLICY,
        qualifier=switch_qualification,
        execution_factory=factory,
        memory_available=lambda: 8192,
    )
    try:
        runtime.start()
        request_fixture_enable(runtime)
        runtime.process_owner_requests()
        state = runtime.automation.pipeline_snapshot()
        controls = OperatorControls(settings, store, factory.api)
        controls.apply(
            "pipeline_switch",
            {"runtime_id": state["runtime_id"], "epoch": state["epoch"], "enabled": True},
            key="initial-arm",
            actor=local_actor(),
        )

        with pytest.raises(APIError) as refused:
            controls.apply(
                "start",
                {"project_id": 123, "resource_type": "merge_request", "resource_iid": 45},
                key="old-manual-start",
                actor=local_actor(),
            )

        assert refused.value.code == "pipeline_state_changed"
        assert store.status()["jobs"] == []
        assert runtime.automation.pipeline_snapshot()["state"] == "on"
    finally:
        runtime.stop()


def test_off_cancels_running_and_queued_work_and_on_never_restarts_them(settings, store):
    completed = Signal()

    class Factory(FixtureExecutionFactory):
        def __call__(self, *args):
            adapters = super().__call__(*args)
            process = adapters.worker.process

            def observed(*values, **kwargs):
                process(*values, **kwargs)
                completed.set()

            adapters.worker.process = observed
            return adapters

    factory = Factory(blocked=True)
    runtime = Runtime(
        settings,
        release_id=RELEASE,
        policy_digest=POLICY,
        qualifier=switch_qualification,
        execution_factory=factory,
        memory_available=lambda: 8192,
    )
    try:
        runtime.start()
        request_fixture_enable(runtime)
        runtime.process_owner_requests()
        controls = OperatorControls(settings, store, factory.api)

        def switch(enabled, key):
            state = runtime.automation.pipeline_snapshot()
            return controls.apply(
                "pipeline_switch",
                {"runtime_id": state["runtime_id"], "epoch": state["epoch"], "enabled": enabled},
                key=key,
                actor=local_actor(),
            )

        switch(True, "first-arm")
        assert store.enqueue(Event("mr_fix", 123, 45, 900, pipeline_status="failed"), "running-mr")
        assert factory.worker.entered.wait(5)
        assert store.enqueue(Event("mr_fix", 123, 46, 901, pipeline_status="failed"), "queued-mr")

        switch(False, "stop-pipeline")

        assert runtime.automation.enabled() is True
        assert runtime.automation.pipeline_snapshot()["state"] == "stopping"
        assert (
            MonitoringQueries(settings, store).job(factory.worker.jobs[0].id)["job"][
                "cancel_requested"
            ]
            is True
        )
        assert (
            next(row for row in store.status()["jobs"] if row["resource"] == "mr:123:46")["status"]
            == "canceled"
        )
        with pytest.raises(APIError) as stopped:
            switch(True, "too-early-arm")
        assert stopped.value.code == "pipeline_stopping"
        factory.worker.release.set()
        assert completed.wait(5)

        switch(True, "future-arm")

        assert runtime.automation.pipeline_snapshot()["state"] == "on"
        assert len(factory.worker.jobs) == 1
        assert store.claim() is None
        assert runtime.inventory_context() is not None
        assert store.status()["attempts"] == {}
    finally:
        if factory.worker:
            factory.worker.release.set()
        runtime.stop()
