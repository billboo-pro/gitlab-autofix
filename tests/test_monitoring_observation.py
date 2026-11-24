import pytest
from monitoring_helpers import assert_contract
from test_agent_runs import claimed, executable, manager
from test_managed_repairs import managed as managed
from test_worker import queued

from autofix.models import Event
from autofix.monitoring import MonitoringQueries
from autofix.runtime import Runtime
from autofix.targets import ExecutionTarget

pytestmark = pytest.mark.skip(
    reason="Legacy one-shot/helper-based observation suite; superseded by the "
    "general-automation and manual V1 worker suites. Retired."
)


def test_offline_worker_records_only_observed_phases_and_no_invented_agent_or_context(settings):
    runtime = Runtime(settings, offline=True)
    runtime.store.enqueue(Event("issue_fix", 123, 10, branch="fix/issue-10"), "one")
    job = runtime.store.claim()
    runtime.worker.process(job, 1)
    detail = MonitoringQueries(settings, runtime.store).job(job.id)
    assert_contract("JobDetail", detail)
    assert detail["job"]["lifecycle"] == "finished"
    assert detail["job"]["outcome"] == "dry_run"
    assert detail["job"]["execution_mode"] == "dry_run"
    assert detail["job"]["progress"]["phase"] == "finalizing"
    assert detail["job"]["progress"]["process_started_at"] is None
    assert detail["job"]["progress"]["last_output_at"] is None
    assert detail["job"]["context"] is None
    assert detail["execution_target"]["observed_at"] is not None


def test_canceled_publication_and_required_check_gaps_are_independent(settings, store):
    store.enqueue(Event("mr_fix", 123, 45, 900, branch="fix/example"), "manual:mr:123:45:one")
    job = store.claim()
    store.bind_target(
        job, ExecutionTarget(123, "fix/example", "main", "pipeline_repair", mr_iid=45)
    )
    store.request_cancel(job.id)
    store.finish(
        job,
        "published",
        {
            "root_cause": "Delivered before cancellation finished",
            "agent_claim": {"outcome": "prepared"},
            "verification": "Agent says everything passed",
            "worker_verification": {
                "owner": "worker",
                "verified": False,
                "commit": "a" * 40,
                "checks": [
                    {"kind": "unit", "path": "unit.test.ts", "passed": True, "exit": 0},
                    {"kind": "browser", "path": "browser.spec.cjs", "passed": False, "exit": None},
                ],
            },
            "publication": {
                "verified": True,
                "commit": "b" * 40,
                "branch": "fix/example",
                "push": {"verified": True},
                "merge_request": {
                    "verified": True,
                    "iid": 45,
                    "url": "https://gitlab.example.com/team/service/-/merge_requests/45",
                },
            },
        },
    )
    detail = MonitoringQueries(settings, store).job(job.id)
    assert_contract("JobDetail", detail)
    assert detail["job"]["outcome"] == "canceled"
    assert detail["publication"]["status"] == "verified"
    assert detail["verification"]["status"] == "incomplete"
    assert [check["status"] for check in detail["verification"]["checks"]] == [
        "passed",
        "unavailable",
    ]
    assert detail["report"]["agent_claim"]["outcome"] == "prepared"


def test_real_owned_process_captures_agent_phase_and_display_log_without_an_llm(
    settings, store, tmp_path
):
    runs = manager(settings, store, executable(tmp_path))
    job, target = claimed(store)
    runs.execute(job, target, 1)
    queries = MonitoringQueries(settings, store)
    progress = queries.job(job.id)["job"]["progress"]
    assert progress["phase"] == "agent"
    assert progress["process_started_at"] is not None and progress["last_output_at"] is not None
    chunk = queries.logs(job.id, {"position": "beginning"})
    assert chunk["capture_state"] == "finished"
    assert "<autofix_result>" in chunk["text"]


def test_worker_owned_checks_register_native_evidence_without_exposing_private_paths(
    managed, store
):
    executor, _api, _runner, _profile, _base, _observations, _verdict, _pushes = managed
    job = queued(store)
    executor.process(job, 1)
    queries = MonitoringQueries(executor.settings, store)
    detail = queries.job(job.id)
    artifacts = queries.artifacts(job.id)
    assert_contract("JobDetail", detail)
    assert_contract("ArtifactPage", artifacts)
    assert {artifact["role"] for artifact in artifacts["items"]} == {"check_log", "check_result"}
    assert len(detail["verification"]["checks"][0]["artifact_ids"]) == 2
    result = next(artifact for artifact in artifacts["items"] if artifact["role"] == "check_result")
    content = queries.artifact(job.id, result["id"]).content
    assert str(executor.settings.workspace_dir).encode() not in content
    assert b'"success": true' in content
    assert detail["publication"]["method"] == "worker_managed"


def test_new_issue_delivery_does_not_rewrite_the_original_observed_execution_target(
    settings, store
):
    store.enqueue(Event("issue_fix", 123, 10, branch="fix/issue-10"), "new-issue")
    job = store.claim()
    store.bind_target(job, ExecutionTarget(123, "fix/issue-10", "main", "issue_new"))
    store.finish(
        job,
        "published",
        {
            "publication": {
                "verified": True,
                "commit": "a" * 40,
                "branch": "fix/issue-10",
                "push": {"verified": True},
                "merge_request": {"verified": True, "iid": 45},
            }
        },
    )
    detail = MonitoringQueries(settings, store).job(job.id)
    assert detail["execution_target"]["merge_request_iid"] is None
    assert detail["publication"]["merge_request"]["resource_iid"] == 45
