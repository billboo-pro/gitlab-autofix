import pytest
from automation_helpers import (
    POLICY,
    RELEASE,
    FixtureAPI,
    FixtureExecutionFactory,
    fixture_qualification,
    request_fixture_enable,
)

from autofix.app import create_app
from autofix.controls import OperatorControls, local_actor
from autofix.models import Event
from autofix.monitoring import MonitoringQueries
from autofix.monitoring_types import APIError
from autofix.runtime import Runtime
from autofix.store import Store


class ForbiddenGitLab:
    def mr(self, *_):
        raise AssertionError("Held manual selection must not contact GitLab")

    def mr_pipelines(self, *_):
        raise AssertionError("Held manual selection must not contact GitLab")


@pytest.mark.parametrize("once", ["selected_event", "manual_selector"])
def test_held_one_shot_cannot_contact_dependencies_or_admit_work(settings, store, once):
    runtime = Runtime(settings, memory_available=lambda: 8192)
    try:
        with pytest.raises(RuntimeError, match="Hold"):
            if once == "selected_event":
                runtime.run_once(Event("mr_fix", 123, 45, 900), "manual:mr:123:45:fixture")
            else:
                runtime.run_manual_once(123, 45)
        assert store.status()["jobs"] == []
        assert store.status()["attempts"] == {}
    finally:
        runtime.stop()


def test_held_manual_start_refuses_before_dependency_selection(settings, store):
    runtime = Runtime(settings, memory_available=lambda: 8192)
    try:
        runtime.start()
        controls = OperatorControls(settings, store, ForbiddenGitLab())
        with pytest.raises(APIError) as refused:
            controls.apply(
                "start",
                {"project_id": 123, "resource_type": "merge_request", "resource_iid": 45},
                key="held-manual-intent",
                actor=local_actor(),
            )
        assert refused.value.code == "automation_held"
        assert refused.value.status == 409
        assert store.status()["jobs"] == []
        assert store.status()["attempts"] == {}
    finally:
        runtime.stop()


def test_hold_winning_dependency_selection_fences_the_final_enqueue(settings, store):
    class Selection(FixtureAPI):
        def mr(self, project, iid):
            snapshot = Store(settings.db_path).automation.snapshot()
            Store(settings.db_path).automation.hold(snapshot["runtime_id"])
            return super().mr(project, iid)

    factory = FixtureExecutionFactory(api=Selection())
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
        with pytest.raises(APIError) as refused:
            controls.apply(
                "start",
                {"project_id": 123, "resource_type": "merge_request", "resource_iid": 45},
                key="fixture-hold-wins-selection",
                actor=local_actor(),
            )
        assert refused.value.code == "automation_held"
        assert store.status()["jobs"] == []
        assert store.status()["attempts"] == {}
        assert not store.pipeline_claimed(123, 900)
        assert MonitoringQueries(settings, store).actions()["items"][0]["state"] == "rejected"
    finally:
        runtime.stop()


@pytest.mark.parametrize("payload_fixture", ["pipeline_payload", "issue_payload"])
def test_held_webhook_explicitly_refuses_without_creating_work(
    settings, store, request, payload_fixture
):
    payload = request.getfixturevalue(payload_fixture)
    runtime = Runtime(settings, memory_available=lambda: 8192)
    try:
        runtime.start()
        client = create_app(settings, runtime.intake, runtime.healthy).test_client()
        response = client.post(
            "/gitlab-webhook", json=payload, headers={"X-Gitlab-Token": settings.webhook_secret}
        )
        assert response.status_code == 409
        assert response.json == {"status": "refused", "reason_code": "automation_held"}
        assert store.status()["jobs"] == []
        receipt = MonitoringQueries(settings, store).receipts()["items"][0]
        assert receipt["reason_code"] == "automation_held"
        assert receipt["job_id"] is None
        with store.snapshot() as connection:
            assert connection.execute("SELECT count(*) FROM issues").fetchone()[0] == 0
            assert connection.execute("SELECT count(*) FROM deliveries").fetchone()[0] == 0
    finally:
        runtime.stop()
