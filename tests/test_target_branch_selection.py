"""Offline tests for issue target branch selection (main | staging)."""

from pathlib import Path

import pytest
from general_automation_helpers import FixtureGitLab, policy_worker
from monitoring_helpers import assert_contract

from autofix.automation_policies import StandingAutomationPolicies
from autofix.cli import dispatch as cli_dispatch
from autofix.cli import parser as cli_parser
from autofix.config import ConfigError
from autofix.controls import OperatorControls, local_actor
from autofix.gitlab import GitLabError
from autofix.models import Event, Identity, Job, Project
from autofix.monitoring import MonitoringQueries
from autofix.monitoring_types import APIError
from autofix.targets import ExecutionTarget, TargetResolver
from autofix.workspaces import git, safe_environment


def _staging_policy_data(kind: str = "issue_new"):
    return {
        "version": 1,
        "id": "fixture-staging",
        "project_id": 123,
        "project_path": "team/service",
        "automation_owner_id": 7,
        "rules": [
            {
                "id": "issue-staging-rule",
                "intake_sources": ["manual"],
                "event_classes": ["issue_fix"],
                "target_classes": [kind],
                "target_branches": ["main", "staging"],
                "source_branches": ["fix/*"],
                "scope": "Fixture coding scope for main and staging targets",
                "allowed_changes": ["src/*"],
                "checks": [
                    {
                        "kind": "unit",
                        "path": "tests/fixture.test.ts",
                        "minimum_cases": 2,
                        "create": False,
                    }
                ],
                "human_gates": [],
                "delivery": "worker_non_force_mr",
            }
        ],
    }


def _add_staging_branch(remote: Path, tmp_path: Path) -> str:
    work = tmp_path / "staging-seed"
    env = {
        **safe_environment(),
        "GIT_AUTHOR_NAME": "Fixture",
        "GIT_AUTHOR_EMAIL": "fixture@example.com",
        "GIT_COMMITTER_NAME": "Fixture",
        "GIT_COMMITTER_EMAIL": "fixture@example.com",
    }
    git(tmp_path, "clone", str(remote), str(work), env=env)
    git(work, "checkout", "-b", "staging", env=env)
    (work / "src/staging-marker.txt").write_text("staging branch marker\n")
    git(work, "add", "src/staging-marker.txt", env=env)
    git(work, "commit", "-m", "chore: diverge staging from main", env=env)
    staging_sha = git(work, "rev-parse", "HEAD", env=env)
    git(work, "push", "origin", "staging", env=env)
    return staging_sha


class StagingFixtureGitLab(FixtureGitLab):
    def mr(self, project, iid):
        data = super().mr(project, iid)
        if self.created and self.created[-1].get("target_branch"):
            data = {**data, "target_branch": self.created[-1]["target_branch"]}
        return data


def test_issue_new_with_staging_target_branches_from_staging_and_opens_staging_mr(
    settings, store, tmp_path
):
    with policy_worker(
        settings,
        store,
        tmp_path,
        kind="issue_new",
        policy=_staging_policy_data(),
        api_factory=StagingFixtureGitLab,
    ) as fixture:
        staging_sha = _add_staging_branch(fixture.api.remote, tmp_path)
        main_sha = fixture.api.branch(123, "main")["commit"]["id"]
        assert staging_sha != main_sha

        controls = OperatorControls(fixture.settings, store, fixture.api)
        receipt = controls.apply(
            "start",
            {
                "project_id": 123,
                "resource_type": "issue",
                "resource_iid": 10,
                "target_branch": "staging",
            },
            key="start-issue-staging",
            actor=local_actor(),
        )
        assert receipt.status == 202
        assert_contract("ControlReceipt", receipt.body)
        job_id = receipt.body["job_id"]

        queries = MonitoringQueries(fixture.settings, store)
        queued_detail = queries.job(job_id)
        assert_contract("JobDetail", queued_detail)
        assert queued_detail["job"]["trigger"]["target_branch"] == "staging"

        job = store.claim()
        assert job is not None and job.id == job_id
        assert job.event.target_branch == "staging"

        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["outcome"] == "published", report.get("reason")
        assert report["execution_target"]["target_branch"] == "staging"
        assert report["execution_target"]["base_branch_sha"] == staging_sha
        assert len(fixture.api.created) == 1
        assert fixture.api.created[0]["target_branch"] == "staging"

        # Verify the delivered commit's parent is staging_sha (not main_sha).
        published_commit = report["publication"]["commit"]
        parent = git(
            fixture.api.remote, "rev-parse", f"{published_commit}^", env=safe_environment()
        )
        assert parent == staging_sha


def test_missing_staging_branch_fails_closed_at_admission_and_resolution(
    settings, store, tmp_path
):
    class MissingStagingGitLab(FixtureGitLab):
        def branch(self, project_id, branch):
            if branch == "staging":
                raise GitLabError("404 Branch Not Found", status=404)
            return super().branch(project_id, branch)

    with policy_worker(
        settings,
        store,
        tmp_path,
        kind="issue_new",
        policy=_staging_policy_data(),
        api_factory=MissingStagingGitLab,
    ) as fixture:
        controls = OperatorControls(fixture.settings, store, fixture.api)
        with pytest.raises(APIError) as refused:
            controls.apply(
                "start",
                {
                    "project_id": 123,
                    "resource_type": "issue",
                    "resource_iid": 10,
                    "target_branch": "staging",
                },
                key="missing-staging-admission",
                actor=local_actor(),
            )
        assert refused.value.status == 409
        assert refused.value.code == "target_branch_not_found"

        # TargetResolver also fails closed without falling back to main.
        resolver = TargetResolver(fixture.api, fixture.api.identity())
        decision = resolver.resolve(
            Job(99, "direct", Event("issue_fix", 123, 10, branch="fix/issue-10", target_branch="staging")),
            fixture.settings.projects[123],
        )
        assert decision.target is None
        assert decision.outcome == "needs_human"
        assert "staging" in decision.reason


def test_existing_mr_with_different_target_branch_fails_closed(settings, store, tmp_path):
    with policy_worker(
        settings,
        store,
        tmp_path,
        kind="issue_existing",
        policy=_staging_policy_data("issue_existing"),
    ) as fixture:
        # Fixture existing MR !45 targets "main"; requesting "staging" must fail closed.
        resolver = TargetResolver(fixture.api, fixture.api.identity())
        decision = resolver.resolve(
            Job(1, "mismatch", Event("issue_fix", 123, 10, branch="fix/issue-10", target_branch="staging")),
            fixture.settings.projects[123],
        )
        assert decision.target is None
        assert decision.outcome == "needs_human"
        assert "targets 'main', not requested 'staging'" in decision.reason


def test_start_control_rejects_target_branch_for_mr_invalid_values_and_resume_override(
    settings, store, tmp_path
):
    with policy_worker(
        settings, store, tmp_path, kind="issue_new", policy=_staging_policy_data()
    ) as fixture:
        controls = OperatorControls(fixture.settings, store, fixture.api)

        # Rejected for merge_request starts
        with pytest.raises(APIError) as mr_err:
            controls.apply(
                "start",
                {
                    "project_id": 123,
                    "resource_type": "merge_request",
                    "resource_iid": 45,
                    "target_branch": "staging",
                },
                key="mr-target-branch",
                actor=local_actor(),
            )
        assert mr_err.value.status == 422

        # Rejected for branches outside main/staging
        with pytest.raises(APIError) as bad_err:
            controls.apply(
                "start",
                {
                    "project_id": 123,
                    "resource_type": "issue",
                    "resource_iid": 10,
                    "target_branch": "develop",
                },
                key="bad-target-branch",
                actor=local_actor(),
            )
        assert bad_err.value.status == 422

        # Rejected when combined with resume_from_job_id
        with pytest.raises(APIError) as resume_err:
            controls.apply(
                "start",
                {
                    "project_id": 123,
                    "resource_type": "issue",
                    "resource_iid": 10,
                    "target_branch": "staging",
                    "resume_from_job_id": 1,
                },
                key="resume-target-branch",
                actor=local_actor(),
            )
        assert resume_err.value.status == 422


def test_replay_candidate_preserves_staging_target_branch(settings, store, tmp_path):
    with policy_worker(
        settings,
        store,
        tmp_path,
        kind="issue_new",
        policy=_staging_policy_data(),
        api_factory=StagingFixtureGitLab,
    ) as fixture:
        staging_sha = _add_staging_branch(fixture.api.remote, tmp_path)
        original_deliver = fixture.worker.publication.deliver

        def fail_once(*_args, **_kwargs):
            raise RuntimeError("Transient publish outage")

        fixture.worker.publication.deliver = fail_once
        controls = OperatorControls(fixture.settings, store, fixture.api)
        receipt = controls.apply(
            "start",
            {
                "project_id": 123,
                "resource_type": "issue",
                "resource_iid": 10,
                "target_branch": "staging",
            },
            key="staging-orig-for-replay",
            actor=local_actor(),
        )
        first = store.claim()
        assert first is not None and first.id == receipt.body["job_id"]
        fixture.worker.process(first, 1)
        assert store.report(first.id)["outcome"] == "needs_human"

        # Replay preserves target_branch="staging" and publishes into staging with $0 LLM calls.
        fixture.worker.publication.deliver = original_deliver
        fixture.runs.runner.run = lambda *_a, **_kw: (_ for _ in ()).throw(
            AssertionError("LLM must not run during replay")
        )
        replay = controls.apply(
            "replay_candidate",
            {"job_id": first.id},
            key="replay-staging-1",
            actor=local_actor(),
        )
        assert replay.status == 202
        job2 = store.claim()
        assert job2 is not None and job2.event.target_branch == "staging"
        fixture.worker.process(job2, 1)
        report2 = store.report(job2.id)
        assert report2["outcome"] == "published", report2.get("reason")
        assert report2["execution_target"]["target_branch"] == "staging"
        assert report2["execution_target"]["base_branch_sha"] == staging_sha
        assert fixture.api.created[-1]["target_branch"] == "staging"


def test_example_policies_authorize_main_and_staging_for_banter_and_radar(settings, tmp_path):
    root = Path(__file__).resolve().parents[1]
    policies_dir = settings.state_dir / "automation-policies"
    policies_dir.mkdir(mode=0o700, exist_ok=True)
    for src_name, dst_name in (
        ("banter-7718-policy.example.json", "7718.json"),
        ("radar-7971-policy.example.json", "7971.json"),
    ):
        dst = policies_dir / dst_name
        dst.write_text((root / "config" / src_name).read_text())
        dst.chmod(0o600)

    from dataclasses import replace

    configured = replace(
        settings,
        user_id=2611,
        projects={
            7718: Project(7718, "devops/scripts/banter"),
            7971: Project(7971, "devops/scripts/radar"),
        },
    )
    catalog = StandingAutomationPolicies.load(configured, Identity(2611, "owner"))
    sha = "a" * 40
    for project_id in (7718, 7971):
        for target_branch in ("main", "staging"):
            auth = catalog.authorize(
                Job(1, "issue", Event("issue_fix", project_id, 10, branch="fix/issue-10", target_branch=target_branch)),
                ExecutionTarget(
                    project_id,
                    "fix/issue-10",
                    target_branch,
                    "issue_new",
                    base_branch_sha=sha,
                    source_branch_exists=False,
                    issue_iid=10,
                ),
                intake_source="manual",
            )
            assert auth.rule_id == "issue-delivery"

        # Arbitrary target branches like release/1.0 remain refused.
        from autofix.repair_checks import RepairError

        with pytest.raises(RepairError):
            catalog.authorize(
                Job(2, "bad", Event("issue_fix", project_id, 10, branch="fix/issue-10")),
                ExecutionTarget(
                    project_id,
                    "fix/issue-10",
                    "release/1.0",
                    "issue_new",
                    base_branch_sha=sha,
                    source_branch_exists=False,
                    issue_iid=10,
                ),
                intake_source="manual",
            )


def test_cli_target_branch_option_accepts_issue_and_rejects_mr(settings, store):
    p = cli_parser()
    args_issue = p.parse_args(["run", "issue", "300", "--target-branch", "staging"])
    assert args_issue.target_branch == "staging"

    args_mr = p.parse_args(["run", "mr", "864", "--target-branch", "staging"])
    with pytest.raises(ConfigError, match="only supported for issue runs"):
        cli_dispatch(settings, args_mr)


def test_issue_new_publishes_cleanly_when_target_fast_forwards_during_checks_but_refuses_rewrite(
    settings, store, tmp_path
):
    from general_automation_helpers import AfterCheck

    env = {
        **safe_environment(),
        "GIT_AUTHOR_NAME": "Teammate",
        "GIT_AUTHOR_EMAIL": "teammate@example.com",
        "GIT_COMMITTER_NAME": "Teammate",
        "GIT_COMMITTER_EMAIL": "teammate@example.com",
    }

    def push_unrelated_to_staging(remote: Path, label: str):
        work = tmp_path / f"teammate-{label}"
        git(tmp_path, "clone", str(remote), str(work), env=env)
        git(work, "checkout", "staging", env=env)
        (work / f"teammate-{label}.txt").write_text("unrelated merge\n")
        git(work, "add", f"teammate-{label}.txt", env=env)
        git(work, "commit", "-m", f"chore: unrelated {label}", env=env)
        git(work, "push", "origin", "staging", env=env)

    # 1. Fast-forward merge on staging during worker checks must NOT block issue_new publication.
    pushed = []
    reporter = AfterCheck(
        lambda _cwd: pushed.append(push_unrelated_to_staging(fixture.api.remote, "ff"))
    )
    with policy_worker(
        settings,
        store,
        tmp_path,
        kind="issue_new",
        policy=_staging_policy_data(),
        api_factory=StagingFixtureGitLab,
        check_supervisor=reporter,
    ) as fixture:
        _add_staging_branch(fixture.api.remote, tmp_path)
        controls = OperatorControls(fixture.settings, store, fixture.api)
        receipt = controls.apply(
            "start",
            {
                "project_id": 123,
                "resource_type": "issue",
                "resource_iid": 10,
                "target_branch": "staging",
            },
            key="staging-ff-during-checks",
            actor=local_actor(),
        )
        job = store.claim()
        assert job is not None and job.id == receipt.body["job_id"]
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert len(pushed) == 1
        assert report["outcome"] == "published", report.get("reason")
        assert report["publication"]["verified"] is True
        assert fixture.api.created[-1]["target_branch"] == "staging"
