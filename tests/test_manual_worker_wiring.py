"""Step 5: manual MR repair and issue fixing through the normal worker."""

from dataclasses import replace

from general_automation_helpers import claim_manual, policy_worker
from test_general_automation_worker import FixtureGitLab


def manual_grant(grant):
    """Production V1 shape: manual-only intake, issues + failed MRs, no reporting."""
    return replace(
        grant,
        events=("mr_fix", "issue_fix"),
        intake_sources=("manual",),
        target_classes=("pipeline_repair", "issue_new", "issue_existing"),
        pipeline_statuses=("failed",),
        failure_jobs=(),
        pipeline_switch=False,
    )


def manual_worker(settings, store, tmp_path, *, kind, **kwargs):
    return policy_worker(
        settings,
        store,
        tmp_path,
        kind=kind,
        intake_sources=("manual",),
        grant_transform=manual_grant,
        **kwargs,
    )


def test_manual_failed_mr_repair_publishes_the_candidate_to_its_source_branch(settings, store, tmp_path):
    with manual_worker(settings, store, tmp_path, kind="pipeline_repair") as fixture:
        job = claim_manual(fixture, key="manual-mr-repair")
        assert store.execution_intake(job.id) == "manual"

        fixture.worker.process(job, 1)
        report = store.report(job.id)

        assert report["outcome"] == "published"
        assert report["publication"]["verified"] is True
        commit = report["publication"]["commit"]
        assert isinstance(commit, str) and len(commit) == 40
        assert fixture.api.branch(123, "fix/example")["commit"]["id"] == commit
        assert report["execution_target"]["branch"] == "fix/example"
        assert report["execution_target"]["kind"] == "pipeline_repair"
        assert store.status()["claimed_pipelines"] == 1
        assert store.status()["attempts"] == {"mr:123:45": 1}


def test_manual_ready_issue_publishes_one_new_unambiguous_mr(settings, store, tmp_path):
    with manual_worker(settings, store, tmp_path, kind="issue_new") as fixture:
        job = claim_manual(fixture, key="manual-issue-new")

        fixture.worker.process(job, 1)
        report = store.report(job.id)

        assert report["outcome"] == "published"
        assert report["publication"]["verified"] is True
        assert len(fixture.api.created) == 1
        commit = report["publication"]["commit"]
        assert fixture.api.branch(123, "fix/issue-10")["commit"]["id"] == commit
        assert store.status()["attempts"] == {"issue:123:10": 1}


def test_manual_ready_issue_reuses_one_owned_existing_mr_without_duplicating(settings, store, tmp_path):
    with manual_worker(settings, store, tmp_path, kind="issue_existing") as fixture:
        job = claim_manual(fixture, key="manual-issue-existing")

        fixture.worker.process(job, 1)
        report = store.report(job.id)

        assert report["outcome"] == "published"
        assert report["publication"]["verified"] is True
        assert fixture.api.created == []
        assert report["mr_iid"] == 45
        assert store.status()["attempts"] == {"mr:123:45": 1}


def test_manual_ambiguous_issue_mr_is_review_required_and_never_overwrites(settings, store, tmp_path):
    class AmbiguousMR(FixtureGitLab):
        def issue_open_mrs(self, project, iid):
            return [self.mr(project, 45), self.mr(project, 46)]

    with manual_worker(
        settings, store, tmp_path, kind="issue_existing", api_factory=AmbiguousMR
    ) as fixture:
        job = claim_manual(fixture, key="manual-ambiguous")

        fixture.worker.process(job, 1)
        report = store.report(job.id)

        assert report["outcome"] == "needs_human"
        assert report["publication"]["verified"] is False
        assert fixture.api.created == []
        assert fixture.api.branch(123, "fix/example")["commit"]["id"] == fixture.api.initial
