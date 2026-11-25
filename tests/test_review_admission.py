from dataclasses import replace

import pytest
from automation_helpers import active_store

from autofix.controls import OperatorControls, local_actor
from autofix.models import Project
from autofix.monitoring_types import APIError

PROJECT = 123
REVIEWER = 3807
RESOURCE = {"project_id": PROJECT, "resource_type": "merge_request", "resource_iid": 45}


class API:
    def __init__(self, kind="code", *, expose_failed_jobs=True):
        self.kind = kind
        if expose_failed_jobs:
            self.failed_jobs = self._failed_jobs

    def mr(self, project, iid):
        return {
            "iid": iid,
            "project_id": project,
            "state": "opened",
            "author": {"id": 7},
            "source_project_id": project,
            "source_branch": "fix/example",
            "target_branch": "main",
        }

    def mr_pipelines(self, project, iid):
        return [{"id": 900, "status": "failed", "sha": "d" * 40}]

    def _failed_jobs(self, project, pipeline_id):
        if self.kind == "code":
            job = {"name": "banter:verify", "failure_reason": None}
        elif self.kind == "review":
            job = {"name": "ai-code-review", "failure_reason": None}
        else:
            job = {"name": "build", "failure_reason": "runner_system_failure"}
        return {
            "jobs": [{**job, "status": "failed", "allow_failure": False}],
            "bridges": [],
        }


def configuration(settings, *, review_remediation=False):
    project = Project(PROJECT, "team/service", reviewer_user_ids=(REVIEWER,))
    return replace(
        settings,
        review_remediation=review_remediation,
        projects={PROJECT: project},
    )


def start(settings, store, api, key="review"):
    controls = OperatorControls(settings, store, api)
    return controls.apply("start", RESOURCE, key=key, actor=local_actor())


@pytest.mark.parametrize("review_remediation", [False, True])
def test_code_check_failure_is_admissible_in_both_modes(settings, store, review_remediation):
    with active_store(store):
        reply = start(configuration(settings, review_remediation=review_remediation), store, API("code"))

        assert reply.status == 202
        assert len(store.status()["jobs"]) == 1


def test_review_failure_requires_the_remediation_mode(settings, store):
    with active_store(store):
        with pytest.raises(APIError) as refused:
            start(configuration(settings, review_remediation=False), store, API("review"))

        assert refused.value.code == "review_remediation_required"
        assert store.status()["jobs"] == []


def test_review_failure_is_admitted_in_remediation_mode_with_reviewer_ids(settings, store):
    with active_store(store):
        reply = start(configuration(settings, review_remediation=True), store, API("review"))

        assert reply.status == 202
        assert len(store.status()["jobs"]) == 1


def test_review_mode_without_reviewer_ids_is_refused(settings, store):
    configuration_without_reviewer = replace(
        configuration(settings, review_remediation=True),
        projects={PROJECT: Project(PROJECT, "team/service")},
    )
    with active_store(store):
        with pytest.raises(APIError) as refused:
            start(configuration_without_reviewer, store, API("review"))

        assert refused.value.code == "reviewer_required"


def test_infrastructure_failure_is_never_admitted(settings, store):
    with active_store(store):
        with pytest.raises(APIError) as refused:
            start(configuration(settings, review_remediation=True), store, API("infra"))

        assert refused.value.code == "pipeline_failure_not_repairable"


def test_api_without_failed_job_evidence_keeps_legacy_admission(settings, store):
    with active_store(store):
        reply = start(configuration(settings), store, API("review", expose_failed_jobs=False))

        assert reply.status == 202
