import threading
from dataclasses import replace
from types import SimpleNamespace

import pytest
from automation_helpers import FixtureExecutionFactory
from test_general_automation_checks import Reporter
from test_standing_automation_policies import policy_data, write_policy

from autofix.agent_runs import AgentRuns
from autofix.automation import ActivationGrant
from autofix.automation_policies import StandingAutomationPolicies
from autofix.models import AgentResult, Event, Identity
from autofix.runner import Runner, RunResult
from autofix.runtime import Runtime
from autofix.worker import Worker
from autofix.workspaces import Workspaces, git, safe_environment


class FixtureGitLab:
    def __init__(self, remote, kind):
        self.remote, self.kind, self.created = remote, kind, []
        self.initial = git(remote, "rev-parse", "refs/heads/main", env=safe_environment())

    def identity(self):
        return Identity(7, "fixture-owner")

    def project(self, project):
        return {
            "path_with_namespace": project.path,
            "default_branch": "main",
            "ssh_url_to_repo": str(self.remote),
        }

    def validate_clone_url(self, value, project):
        assert value == str(self.remote)
        return value

    def branch(self, project, branch):
        return {
            "commit": {
                "id": git(self.remote, "rev-parse", f"refs/heads/{branch}", env=safe_environment())
            },
            "protected": branch == "main",
        }

    def branch_exists(self, project, branch):
        return bool(git(self.remote, "branch", "--list", branch, env=safe_environment()))

    def branch_protected(self, _project, branch):
        return branch == "main"

    def mr(self, project, iid):
        branch = "fix/issue-10" if self.kind == "issue_new" else "fix/example"
        return {
            "iid": iid,
            "project_id": 123,
            "source_project_id": 123,
            "state": "opened",
            "author": {"id": 7},
            "source_branch": branch,
            "target_branch": "main",
            "diff_refs": {"head_sha": self.branch(project, branch)["commit"]["id"]},
        }

    def pipeline(self, *_):
        return {
            "id": 900,
            "sha": self.initial,
            "status": "success" if self.kind == "pipeline_report" else "failed",
            "source": "merge_request_event",
        }

    def pipeline_has_running_jobs(self, *_):
        return False

    def mr_pipelines(self, *_):
        return [{"id": 900, "sha": self.initial, "status": "failed"}]

    def pipeline_covers_head(self, project, pipeline, head):
        return pipeline["sha"] == head

    def issue(self, *_):
        return {"state": "opened", "assignee_ids": [7], "labels": ["ready-for-agent"]}

    def existing_issue_mrs(self, project, branch):
        return [self.mr(project, 45)] if self.kind == "issue_existing" or self.created else []

    def issue_open_mrs(self, project, iid):
        return self.existing_issue_mrs(project, "unused")

    def create_worker_mr(self, project, **values):
        self.created.append(values)
        return self.mr(project.id, 45)

    def link(self, project, kind, iid):
        return f"https://gitlab.example.test/{project.path}/-/merge_requests/{iid}"


class Candidate:
    def __init__(self, settings):
        self.settings = settings

    def preflight(self, *_, **kwargs):
        if _[1].create_mr:
            assert kwargs["issue_iid"] == 10
        return {"verified": True, "fixture_only": True}

    def prompt_for(self, *args, **kwargs):
        return Runner(self.settings).prompt_for(*args, **kwargs)

    def run(self, job, project, path, prompt, marker, stop, **kwargs):
        if kwargs.get("report_only"):
            log = self.settings.state_dir / "logs" / "fixture-report.log"
            log.write_text("owned reporting fixture\n")
            return RunResult(AgentResult("reported", "fixture", "fixture", "", "fixture"), 0, log)
        assert kwargs["managed_publication"] is True
        assert '"outcome": "prepared"' in prompt
        if job.event.kind == "issue_fix":
            assert f"Issue: #{job.event.iid}" in prompt
        (path / "src/example.ts").write_text("owned prepared fixture\n")
        git(path, "add", "src/example.ts", env=safe_environment())
        git(path, "config", "user.name", "Fixture", env=safe_environment())
        git(path, "config", "user.email", "fixture@example.invalid", env=safe_environment())
        git(path, "commit", "-m", "fix: fixture candidate", env=safe_environment())
        log = self.settings.state_dir / "logs" / "fixture-candidate.log"
        log.write_text("owned fixture, no model\n")
        return RunResult(
            AgentResult("prepared", "fixture", "fixture", "fixture", "fixture"), 0, log
        )


@pytest.mark.parametrize(
    "kind", ["pipeline_repair", "issue_new", "issue_existing", "pipeline_report"]
)
@pytest.mark.parametrize("blocked", [False, True])
def test_general_class_uses_policy_fake_candidate_real_worker_checks_and_local_delivery(
    settings, store, tmp_path, kind, blocked
):
    seed = tmp_path / "seed"
    seed.mkdir()
    env = safe_environment()
    git(seed, "init", "-b", "main", env=env)
    git(seed, "config", "user.name", "Fixture", env=env)
    git(seed, "config", "user.email", "fixture@example.invalid", env=env)
    (seed / "src").mkdir()
    (seed / "tests").mkdir()
    (seed / "src/example.ts").write_text("base\n")
    (seed / "tests/repair.test.ts").write_text("owned fixture selectors\n")
    git(seed, "add", ".", env=env)
    git(seed, "commit", "-m", "test: fixture base", env=env)
    if kind != "issue_new":
        git(seed, "branch", "fix/example", env=env)
    remote = tmp_path / "remote.git"
    git(tmp_path, "clone", "--bare", str(seed), str(remote), env=env)
    api = FixtureGitLab(remote, kind)
    data = policy_data()
    event_kind = (
        "issue_fix"
        if kind.startswith("issue_")
        else "mr_success"
        if kind == "pipeline_report"
        else "mr_fix"
    )
    data["rules"][0].update(
        {"intake_sources": ["manual"], "event_classes": [event_kind], "target_classes": [kind]}
    )
    if kind == "pipeline_report":
        data["rules"][0].update({"allowed_changes": [], "checks": [], "delivery": "none"})
    if blocked:
        data["rules"][0]["human_gates"] = ["Fixture mandatory human acceptance remains unavailable"]
    write_policy(settings, data)
    policies = StandingAutomationPolicies.load(settings, api.identity())
    settings = replace(settings, dry_run=False)
    factory = FixtureExecutionFactory(blocked=True)

    def qualify(request):
        return ActivationGrant(
            request["runtime_id"],
            request["release_id"],
            request["config_digest"],
            request["policy_digest"],
            7,
            (123,),
            ("issue_fix", "mr_fix", "mr_success"),
            ("manual",),
            (kind,),
            True,
            policies.coverage(),
        )

    runtime = Runtime(
        settings,
        release_id="a" * 64,
        policy_digest=policies.digest,
        memory_available=lambda: 8192,
        qualifier=qualify,
        execution_factory=factory,
    )
    runtime.start()
    try:
        runtime.automation.request_enable(
            runtime_id=runtime.automation.runtime_id,
            release_id="a" * 64,
            config_digest=runtime.config_digest,
            policy_digest=policies.digest,
            readiness_ref="fixture-only",
            reconciliation_ref="fixture-only",
        )
        runtime.process_owner_requests()
        branch = "fix/issue-10" if kind == "issue_new" else "fix/example"
        event = Event(
            event_kind,
            123,
            10 if kind.startswith("issue_") else 45,
            0 if kind.startswith("issue_") else 900,
            api.initial,
            branch,
        )
        assert store.enqueue(event, "fixture-general")
        assert factory.worker.entered.wait(2)
        job = factory.worker.jobs[0]
        supervisor = SimpleNamespace(scoped=False, cleanup=lambda *_: None)
        runs = AgentRuns(
            settings,
            runtime.store,
            Candidate(settings),
            Workspaces(settings, api),
            threading.Event(),
            supervisor=supervisor,
            test_databases=SimpleNamespace(acquire=lambda *_: None),
            policies=policies,
            check_supervisor=Reporter(),
        )
        worker = Worker(
            settings, runtime.store, api, api.identity(), runs, threading.Event(), policies=policies
        )
        worker.process(job, 1)
        report = store.report(job.id)
        if kind == "pipeline_report":
            assert report["outcome"] == "reported"
            assert report["publication"]["verified"] is False
            assert not api.created
            assert api.branch(123, "fix/example")["commit"]["id"] == api.initial
            assert store.status()["attempts"] == {}
            runs.close()
            return
        if blocked:
            assert report["outcome"] == "needs_human"
            assert report["publication"]["verified"] is False
            assert not api.created
            assert not api.branch_exists(123, "fix/issue-10")
            if kind != "issue_new":
                assert api.branch(123, "fix/example")["commit"]["id"] == api.initial
            runs.close()
            return
        assert report["outcome"] == "published", report.get("reason")
        assert report["publication"]["verified"] is True
        assert report["worker_verification"]["standing_policy_id"] == "fixture-123"
        assert report["worker_verification"]["checks"][0]["executed_cases"] == 2
        assert report["agent_claim"]["outcome"] == "prepared"
        assert len(api.created) == (1 if kind == "issue_new" else 0)
        runs.close()
    finally:
        if factory.worker:
            factory.worker.release.set()
        runtime.stop()


@pytest.mark.parametrize(
    "kind,path", [("pg", "tests/required.pg.test.ts"), ("browser", "tests/required.spec.cjs")]
)
def test_missing_required_test_capability_stops_before_agent_or_attempt_charge(
    settings, store, tmp_path, kind, path
):
    from general_automation_helpers import claim_manual, policy_worker

    class NoCoding(Candidate):
        def run(self, *_args, **_kwargs):
            pytest.fail("Missing mandatory capability must not launch a coding agent")

    checks = [{"kind": kind, "path": path, "minimum_cases": 2, "create": False}]
    with policy_worker(
        settings, store, tmp_path, checks=checks, runner=NoCoding(settings)
    ) as fixture:
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["outcome"] == "needs_human"
        assert "PostgreSQL test capability is unavailable" in report["reason"]
        assert report["publication"]["verified"] is False
        assert store.status()["attempts"] == {}
        assert store.pipeline_claimed(123, 900)


def test_missing_worker_mcp_read_proof_stops_before_capability_or_attempt_charge(
    settings, store, tmp_path
):
    from general_automation_helpers import claim_manual, policy_worker

    class NoAccess(Candidate):
        def preflight(self, *_args, **_kwargs):
            return {"verified": False, "fixture_only": True}

        def run(self, *_args, **_kwargs):
            pytest.fail("Missing MCP read proof must not launch a coding agent")

    with policy_worker(settings, store, tmp_path, runner=NoAccess(settings)) as fixture:
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["outcome"] == "needs_human"
        assert "MCP access was not verified" in report["reason"]
        assert report["publication"]["verified"] is False
        assert store.status()["attempts"] == {}
        assert store.pipeline_claimed(123, 900)


def test_running_pipeline_jobs_are_skipped_without_claim_or_attempt(settings, store, tmp_path):
    from general_automation_helpers import claim_manual, policy_worker

    class RunningJobs(FixtureGitLab):
        def pipeline_has_running_jobs(self, *_args):
            return True

    with policy_worker(settings, store, tmp_path, api_factory=RunningJobs) as fixture:
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        assert store.report(job.id)["outcome"] == "skipped"
        assert not store.pipeline_claimed(123, 900)
        assert store.status()["attempts"] == {}
        assert store.enqueue_pipeline(job.event)  # A later eligible delivery may reconsider the ID.


@pytest.mark.parametrize("stale", ["latest_id", "source_coverage"])
def test_stale_failed_pipeline_resolves_only_to_reporting_authority(
    settings, store, tmp_path, stale
):
    from general_automation_helpers import claim_manual, policy_worker

    from autofix.targets import TargetResolver

    class StalePipeline(FixtureGitLab):
        def mr_pipelines(self, *_args):
            return [
                {
                    "id": 901 if stale == "latest_id" else 900,
                    "sha": self.initial,
                    "status": "failed",
                }
            ]

        def pipeline_covers_head(self, *_args):
            return stale != "source_coverage"

    with policy_worker(settings, store, tmp_path, api_factory=StalePipeline) as fixture:
        job = claim_manual(fixture)
        target = (
            TargetResolver(fixture.api, fixture.api.identity())
            .resolve(job, fixture.settings.projects[123])
            .target
        )
        assert target.kind == "pipeline_report" and target.report_only is True
        assert target.pipeline_current is False
        assert store.status()["attempts"] == {}
        assert not store.pipeline_claimed(123, 900)


def test_agent_publication_claim_cannot_replace_worker_owned_delivery(settings, store, tmp_path):
    from general_automation_helpers import claim_manual, policy_worker

    class ClaimedPublication(Candidate):
        def run(self, *args, **kwargs):
            prepared = super().run(*args, **kwargs)
            return replace(prepared, summary=replace(prepared.summary, outcome="published"))

    with policy_worker(settings, store, tmp_path, runner=ClaimedPublication(settings)) as fixture:
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["outcome"] == "needs_human"
        assert report["agent_claim"]["outcome"] == "published"
        assert "Unchecked agent-owned publication" in report["reason"]
        assert report["publication"]["verified"] is False
        assert fixture.api.branch(123, "fix/example")["commit"]["id"] == fixture.api.initial
        assert store.status()["attempts"] == {"mr:123:45": 1}
