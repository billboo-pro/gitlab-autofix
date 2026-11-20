from dataclasses import replace
from threading import Event as Signal

import pytest
from automation_helpers import (
    POLICY,
    RELEASE,
    FixtureExecutionFactory,
    fixture_qualification,
    request_fixture_enable,
)
from test_mr_release_qualification import arm_runtime_pipeline, qualification_fixture

from autofix.automation import AutomationError
from autofix.automation_policies import StandingAutomationPolicies
from autofix.models import Event, Identity
from autofix.release_qualification import MRReleaseQualification
from autofix.runtime import ExecutionAdapters, Runtime
from autofix.targets import ExecutionTarget
from autofix.worker import Worker


def mr_qualification(request):
    return replace(
        fixture_qualification(request),
        events=("mr_fix",),
        target_classes=("pipeline_repair",),
        pipeline_statuses=("failed",),
    )


def test_canceled_webhook_is_not_admitted_by_failed_only_runtime(settings, store, pipeline_payload):
    factory = FixtureExecutionFactory()
    runtime = Runtime(
        settings,
        release_id=RELEASE,
        policy_digest=POLICY,
        qualifier=mr_qualification,
        execution_factory=factory,
        memory_available=lambda: 8192,
    )
    try:
        runtime.start()
        request_id = request_fixture_enable(runtime)
        runtime.process_owner_requests()
        assert runtime.automation.request_status(request_id)["state"] == "applied"
        pipeline_payload["object_attributes"]["status"] = "canceled"

        queued, _reason = runtime.intake.accept(pipeline_payload)

        assert queued is False
        assert store.status()["jobs"] == []
        assert factory.worker.jobs == []
    finally:
        runtime.stop()


def test_actual_worker_reports_unsupported_failure_without_agent_or_pipeline_claim(
    settings, store, tmp_path
):
    configuration, package, _request, _evidence = qualification_fixture(settings, tmp_path)
    qualification = MRReleaseQualification(configuration, package_dir=package)
    identities = qualification.identities()
    completed = Signal()

    class FailureAPI:
        def mr(self, project, iid):
            return {
                "project_id": project,
                "iid": iid,
                "state": "opened",
                "author": {"id": 7},
                "source_project_id": project,
                "source_branch": "fix/example",
                "target_branch": "main",
                "sha": "d" * 40,
                "diff_refs": {"head_sha": "d" * 40},
                "title": "Owned code repair",
            }

        def pipeline(self, project, pipeline_id):
            return {
                "id": pipeline_id,
                "project_id": project,
                "source": "merge_request_event",
                "sha": "d" * 40,
                "status": "failed",
            }

        def pipeline_has_running_jobs(self, *_):
            return False

        def mr_pipelines(self, *_):
            return [{"id": 900}]

        def pipeline_covers_head(self, *_):
            return True

        def failed_jobs(self, project, pipeline_id):
            return {
                "jobs": [
                    {
                        "name": "deployment",
                        "status": "failed",
                        "allow_failure": False,
                        "pipeline": {"id": pipeline_id, "project_id": project, "sha": "d" * 40},
                    }
                ],
                "bridges": [],
            }

    class ForbiddenRuns:
        def __init__(self):
            self.policies = StandingAutomationPolicies.load(configuration, Identity(7, "owner"))
            self.launched = False

        def execute(self, *_args, **_kwargs):
            self.launched = True
            raise AssertionError("Unsupported CI failure must not launch an agent")

        def close(self):
            pass

    class ObservedWorker(Worker):
        def process(self, *args, **kwargs):
            try:
                return super().process(*args, **kwargs)
            finally:
                completed.set()

    runs = ForbiddenRuns()

    def factory(settings, store, stop, automation):
        api, identity = FailureAPI(), Identity(7, "owner")
        return ExecutionAdapters(
            api, identity, runs, ObservedWorker(settings, store, api, identity, runs, stop)
        )

    runtime = Runtime(
        configuration,
        qualifier=qualification.qualify,
        execution_factory=factory,
        release_id=identities["release_id"],
        policy_digest=identities["policy_digest"],
        memory_available=lambda: 8192,
    )
    try:
        runtime.start()
        state = runtime.automation.snapshot()
        runtime.automation.request_enable(
            runtime_id=state["runtime_id"],
            release_id=state["release_id"],
            config_digest=state["config_digest"],
            policy_digest=state["policy_digest"],
            readiness_ref="approved",
            reconciliation_ref="reconciled",
        )
        runtime.process_owner_requests()
        arm_runtime_pipeline(runtime)
        assert store.enqueue(
            Event("mr_fix", 123, 45, 900, "d" * 40, "fix/example", "failed"), "worker-unsupported"
        )
        assert completed.wait(5)
    finally:
        runtime.stop()
    job = store.status()["jobs"][0]
    assert job["status"] == "needs_human"
    assert "qualified code repair coverage" in store.report(job["id"])["reason"]
    assert runs.launched is False
    assert not store.pipeline_claimed(123, 900)
    assert store.status()["attempts"] == {}


def test_fresh_canceled_target_cannot_reach_execution_in_failed_only_scope(settings, store):
    factory = FixtureExecutionFactory(blocked=True)
    runtime = Runtime(
        settings,
        release_id=RELEASE,
        policy_digest=POLICY,
        qualifier=mr_qualification,
        execution_factory=factory,
        memory_available=lambda: 8192,
    )
    try:
        runtime.start()
        request_fixture_enable(runtime)
        runtime.process_owner_requests()
        assert store.enqueue(Event("mr_fix", 123, 45, 900, pipeline_status="failed"), "mr-race")
        assert factory.worker.entered.wait(5)
        job = factory.worker.jobs[0]
        target = ExecutionTarget(
            123, "fix/example", "main", "pipeline_repair", "c" * 40, 45, "canceled", True
        )
        assert store.bind_target(job, target)

        with pytest.raises(AutomationError) as refused:
            runtime.automation.require_execution(job, target)

        assert refused.value.code == "pipeline_not_failed"
    finally:
        if factory.worker:
            factory.worker.release.set()
        runtime.stop()
