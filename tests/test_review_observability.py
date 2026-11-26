from dataclasses import replace

from automation_helpers import (
    POLICY,
    RELEASE,
    FixtureAPI,
    FixtureExecutionFactory,
    request_fixture_enable,
)
from general_automation_helpers import claim_manual, policy_worker
from monitoring_helpers import assert_contract
from test_general_automation_worker import FixtureGitLab
from test_mr_only_admission import mr_qualification

from autofix.models import Project
from autofix.monitoring import MonitoringQueries
from autofix.runtime import Runtime


class ClassifiedInventoryAPI(FixtureAPI):
    def __init__(self, jobs):
        self._jobs = jobs
        self.include_failures_calls = []

    def owned_merge_requests(self, project, owner, *, page, deadline, include_failures=False):
        self.include_failures_calls.append(include_failures)
        return {
            "items": [
                {
                    "iid": 45,
                    "project_id": project,
                    "source_project_id": project,
                    "target_project_id": project,
                    "author": {"id": owner},
                    "state": "opened",
                    "title": "Review-gated MR",
                    "source_branch": "fix/example",
                    "target_branch": "main",
                    "sha": "c" * 40,
                    "web_url": "https://gitlab.example.com/team/service/-/merge_requests/45",
                    "updated_at": "2026-11-26T00:00:00Z",
                    "head_pipeline": {"id": 900, "sha": "c" * 40, "status": "failed"},
                    "failed_jobs": self._jobs,
                }
            ],
            "next_page": None,
        }


def _inventory_item(settings, store, *, jobs, review_remediation, reviewer_ids=(3807,)):
    project = Project(123, "team/service", reviewer_user_ids=reviewer_ids)
    configuration = replace(
        settings,
        user_id=7,
        review_remediation=review_remediation,
        projects={123: project},
    )
    api = ClassifiedInventoryAPI(jobs)
    runtime = Runtime(
        configuration,
        release_id=RELEASE,
        policy_digest=POLICY,
        qualifier=mr_qualification,
        execution_factory=FixtureExecutionFactory(api=api),
        memory_available=lambda: 8192,
    )
    try:
        runtime.start()
        request_fixture_enable(runtime)
        runtime.process_owner_requests()
        page = MonitoringQueries(configuration, store, runtime).owned_merge_requests(123)
        assert_contract("OwnedMergeRequestPage", page)
        return page["items"][0], api.include_failures_calls
    finally:
        runtime.stop()


def test_owned_mr_snapshot_surfaces_review_failure_and_gates_can_run(settings, store):
    review_jobs = [{"name": "ai-code-review", "status": "failed", "allow_failure": False}]

    disabled_item, calls_off = _inventory_item(
        settings, store, jobs=review_jobs, review_remediation=False
    )
    assert calls_off == [False]
    assert disabled_item["failure_classification"] == "review_failure"
    assert disabled_item["can_run"] is False
    assert "review remediation is disabled" in disabled_item["run_block_reason"]

    enabled_item, calls_on = _inventory_item(
        settings, store, jobs=review_jobs, review_remediation=True
    )
    assert calls_on == [True]
    assert enabled_item["failure_classification"] == "review_failure"
    assert enabled_item["can_run"] is True
    assert enabled_item["run_block_reason"] is None


def test_owned_mr_snapshot_blocks_infra_failure_even_in_review_mode(settings, store):
    infra_jobs = [
        {
            "name": "build",
            "status": "failed",
            "allow_failure": False,
            "failure_reason": "runner_system_failure",
        }
    ]
    item, _ = _inventory_item(settings, store, jobs=infra_jobs, review_remediation=True)

    assert item["failure_classification"] == "infra_failure"
    assert item["can_run"] is False
    assert "infrastructure" in item["run_block_reason"]


def test_review_remediation_publication_projects_external_review_pending(
    settings, store, tmp_path
):
    class ReviewGateGitLab(FixtureGitLab):
        def failed_jobs(self, project_id, pipeline_id):
            return {
                "jobs": [{"name": "ai-code-review", "status": "failed", "allow_failure": False}],
                "bridges": [],
            }

    with policy_worker(
        settings, store, tmp_path, kind="pipeline_repair", api_factory=ReviewGateGitLab
    ) as fixture:
        job = claim_manual(fixture, key="review-remediation-publish")
        fixture.worker.process(job, 1)

        detail = MonitoringQueries(fixture.settings, store).job(job.id)
        assert_contract("JobDetail", detail)
        assert detail["job"]["outcome"] == "published"
        assert detail["job"]["external_review_pending"] is True
        assert detail["publication"]["status"] == "verified"
        assert detail["publication"]["external_review_pending"] is True


def test_code_failure_publication_does_not_mark_external_review_pending(
    settings, store, tmp_path
):
    class CodeGateGitLab(FixtureGitLab):
        def failed_jobs(self, project_id, pipeline_id):
            return {
                "jobs": [{"name": "banter:verify", "status": "failed", "allow_failure": False}],
                "bridges": [],
            }

    with policy_worker(
        settings, store, tmp_path, kind="pipeline_repair", api_factory=CodeGateGitLab
    ) as fixture:
        job = claim_manual(fixture, key="code-repair-publish")
        fixture.worker.process(job, 1)

        detail = MonitoringQueries(fixture.settings, store).job(job.id)
        assert_contract("JobDetail", detail)
        assert detail["job"]["outcome"] == "published"
        assert detail["job"]["external_review_pending"] is False
        assert detail["publication"]["external_review_pending"] is False
