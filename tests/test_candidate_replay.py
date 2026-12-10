"""Offline integration tests for $0 preserved-candidate replay and bounded 60-step resume."""

import json
from dataclasses import replace
from pathlib import Path

import pytest
from general_automation_helpers import Candidate, claim_manual, policy_worker
from monitoring_helpers import assert_contract, sign_in
from test_monitoring_auth import ORIGIN

from autofix.candidate_replay import RESUME_MAX_STEPS
from autofix.cli import parser as cli_parser
from autofix.controls import OperatorControls, local_actor
from autofix.monitoring import MonitoringQueries
from autofix.monitoring_types import APIError
from autofix.runner import Runner
from autofix.workspaces import git, safe_environment


def _fail_first_publication_worker(settings, store, tmp_path, *, kind="issue_new"):
    """Helper context yielding a policy_worker whose first delivery fails after creating a clean candidate."""
    return policy_worker(settings, store, tmp_path, kind=kind)


@pytest.mark.parametrize("kind", ["issue_new", "pipeline_repair"])
def test_replay_candidate_verifies_and_publishes_preserved_commit_with_zero_llm_calls(
    settings, store, tmp_path, kind
):
    """Simulate a job whose agent produced a valid commit, failed late before publication,
    then gets replayed via replay_candidate with Runner.run() completely forbidden."""
    with _fail_first_publication_worker(settings, store, tmp_path, kind=kind) as fixture:
        # Step 1: First run creates a real candidate commit in a preserved workspace,
        # but fails late during publication (simulating an infra/network outage).
        original_deliver = fixture.worker.publication.deliver
        deliver_calls = []

        def fail_once(*args, **kwargs):
            deliver_calls.append("fail")
            raise RuntimeError("Simulated transient GitLab outage during publication")

        fixture.worker.publication.deliver = fail_once
        first_job = claim_manual(fixture, key=f"orig-{kind}")
        fixture.worker.process(first_job, 1)
        first_report = store.report(first_job.id)
        assert first_report["outcome"] == "needs_human"
        assert first_report["publication"]["verified"] is False
        assert Path(first_report["workspace"]).is_dir()

        # Monitoring exposes can_replay=True and validates against OpenAPI contract.
        queries = MonitoringQueries(fixture.settings, store)
        detail = queries.job(first_job.id)
        assert_contract("JobDetail", detail)
        assert detail["job"]["can_replay"] is True

        # Step 2: Queue $0 replay via OperatorControls (validates ControlReceipt contract).
        controls = OperatorControls(fixture.settings, store, fixture.api)
        receipt = controls.apply(
            "replay_candidate",
            {"job_id": first_job.id},
            key=f"replay-{kind}-1",
            actor=local_actor(),
        )
        assert receipt.status == 202
        assert_contract("ControlReceipt", receipt.body)
        replay_job_id = receipt.body["job_id"]
        assert replay_job_id is not None and replay_job_id != first_job.id

        # Step 3: Restore publication AND replace Runner.run with a bomb that fails if LLM is invoked.
        fixture.worker.publication.deliver = original_deliver

        def forbid_llm(*_args, **_kwargs):
            raise AssertionError("LLM Runner.run() MUST NOT be called during $0 candidate replay")

        fixture.runs.runner.run = forbid_llm

        replay_job = store.claim()
        assert replay_job is not None and replay_job.id == replay_job_id
        assert replay_job.event.replay_from_job_id == first_job.id

        fixture.worker.process(replay_job, 1)
        replay_report = store.report(replay_job.id)

        # Independent RepairChecks ran and real mocked publication succeeded with $0 LLM calls!
        assert replay_report["outcome"] == "published", replay_report.get("reason")
        assert replay_report["publication"]["verified"] is True
        assert replay_report["worker_verification"]["verified"] is True
        assert replay_report["replayed_from_job_id"] == first_job.id
        assert "usage" not in replay_report
        assert (
            replay_report["publication"]["commit"]
            == replay_report["worker_verification"]["commit"]
        )
        if kind == "issue_new":
            assert len(fixture.api.created) == 1

        # Replaying an already-published job must fail closed with 409 replay_unavailable.
        with pytest.raises(APIError) as already_pub:
            controls.apply(
                "replay_candidate",
                {"job_id": replay_job.id},
                key=f"replay-published-{kind}",
                actor=local_actor(),
            )
        assert already_pub.value.status == 409
        assert already_pub.value.code == "replay_unavailable"


def test_replay_candidate_rejects_dirty_or_escaped_workspace_while_resume_accepts_dirty_diff(
    settings, store, tmp_path
):
    """Dirty preserved workspace is refused by $0 replay_candidate, but accepted by bounded 60-step resume."""
    with policy_worker(settings, store, tmp_path, kind="issue_new") as fixture:
        # First job fails late after committing a candidate; then dirty its workspace.
        def fail_deliver(*_args, **_kwargs):
            raise RuntimeError("Transient publish failure")

        original_deliver = fixture.worker.publication.deliver
        fixture.worker.publication.deliver = fail_deliver
        first_job = claim_manual(fixture, key="orig-dirty")
        fixture.worker.process(first_job, 1)
        first_report = store.report(first_job.id)
        preserved_ws = Path(first_report["workspace"])
        assert preserved_ws.is_dir()

        # Add an uncommitted tracked edit in the preserved workspace.
        (preserved_ws / "src/example.ts").write_text("owned prepared fixture\n// dirty wip\n")

        controls = OperatorControls(fixture.settings, store, fixture.api)
        with pytest.raises(APIError) as refused:
            controls.apply(
                "replay_candidate",
                {"job_id": first_job.id},
                key="replay-dirty-1",
                actor=local_actor(),
            )
        assert refused.value.status == 409
        assert refused.value.code == "replay_unavailable"
        assert MonitoringQueries(fixture.settings, store).job(first_job.id)["job"]["can_replay"] is False

        # Now start a bounded 60-step resume run from that same dirty preserved job.
        seen = {}

        class InspectingResumeRunner(Candidate):
            def run(self, job, project, path, prompt, marker, stop, **kwargs):
                seen["max_steps"] = kwargs.get("max_steps")
                seen["prompt"] = prompt
                seen["content_at_start"] = (path / "src/example.ts").read_text()
                env = {
                    **safe_environment(),
                    "GIT_AUTHOR_NAME": "Fixture",
                    "GIT_AUTHOR_EMAIL": "fixture@example.com",
                    "GIT_COMMITTER_NAME": "Fixture",
                    "GIT_COMMITTER_EMAIL": "fixture@example.com",
                }
                git(path, "add", "src/example.ts", env=env)
                git(path, "commit", "-m", "fix: finish resumed work", env=env)
                commit = git(path, "rev-parse", "HEAD", env=env)
                from autofix.models import AgentResult
                from autofix.runner import RunResult

                return RunResult(
                    AgentResult(
                        "prepared",
                        "resumed fix",
                        "",
                        "completed remaining edit",
                        "unit check",
                        branch=job.event.branch,
                        commit=commit,
                    ),
                    12,
                    self.settings.state_dir / "logs" / "resumed.log",
                )

        fixture.runs.runner = InspectingResumeRunner(fixture.settings)
        fixture.worker.publication.deliver = original_deliver

        resumed = controls.apply(
            "start",
            {
                "project_id": 123,
                "resource_type": "issue",
                "resource_iid": 10,
                "resume_from_job_id": first_job.id,
            },
            key="resume-issue-10",
            actor=local_actor(),
        )
        assert resumed.status == 202
        assert_contract("ControlReceipt", resumed.body)

        job2 = store.claim()
        assert job2 is not None and job2.event.resume_from_job_id == first_job.id
        fixture.worker.process(job2, 1)
        report2 = store.report(job2.id)
        assert report2["outcome"] == "published", report2.get("reason")
        assert report2["resumed_from_job_id"] == first_job.id
        assert report2["resume_max_steps"] == RESUME_MAX_STEPS
        assert seen["max_steps"] == RESUME_MAX_STEPS
        assert "RESUMED RUN" in seen["prompt"]
        assert "// dirty wip" in seen["content_at_start"]


def test_runner_config_applies_explicit_max_steps_override_for_resume(settings):
    runner = Runner(settings)
    cfg_path = runner._config(
        "autofix-resume-steps",
        settings.projects[123],
        managed_publication=True,
        max_steps=RESUME_MAX_STEPS,
    )
    try:
        data = json.loads(cfg_path.read_text())
        assert data["agents"]["build"]["steps"] == RESUME_MAX_STEPS
    finally:
        cfg_path.unlink(missing_ok=True)


def test_http_replay_candidate_route_enforces_auth_csrf_and_returns_contract_error_for_unknown_job(
    settings, store
):
    from automation_helpers import active_store

    from autofix.browser_auth import BrowserAuthentication
    from autofix.monitoring_app import create_monitoring_app

    with active_store(store) as active:
        cfg = replace(settings, monitoring_enabled=True, monitoring_origins=(ORIGIN,))
        auth = BrowserAuthentication(active)
        auth.provision("operator", "a-new-local-fixture-password")
        app = create_monitoring_app(
            cfg, auth, MonitoringQueries(cfg, active), OperatorControls(cfg, active)
        )
        client = app.test_client()
        assert (
            client.post("/api/v1/jobs/999/replay-candidate", base_url=ORIGIN, json={}).status_code
            == 401
        )
        csrf = sign_in(client)
        res = client.post(
            "/api/v1/jobs/999/replay-candidate",
            base_url=ORIGIN,
            json={},
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf,
                "Idempotency-Key": "http-replay-missing",
            },
        )
        assert res.status_code == 404
        assert_contract("ErrorResponse", res.json)


def test_cli_parses_replay_candidate_and_resume_from_job():
    p = cli_parser()
    a1 = p.parse_args(["replay-candidate", "--job-id", "42"])
    assert a1.command == "replay-candidate" and a1.job_id == 42
    a2 = p.parse_args(["run", "issue", "10", "--resume-from-job", "42"])
    assert a2.command == "run" and a2.kind == "issue" and a2.iid == 10 and a2.resume_from_job == 42


def test_issue_new_replay_cleanly_cherry_picks_when_main_advances(settings, store, tmp_path):
    """When main advances with an unrelated commit after a failed issue_new job,
    $0 replay cleanly cherry-picks the preserved commit onto new main and publishes."""
    with policy_worker(settings, store, tmp_path, kind="issue_new") as fixture:
        original_deliver = fixture.worker.publication.deliver
        fixture.worker.publication.deliver = lambda *_a, **_kw: (_ for _ in ()).throw(
            RuntimeError("Transient failure before publish")
        )
        first = claim_manual(fixture, key="orig-before-main-advance")
        fixture.worker.process(first, 1)
        assert store.report(first.id)["outcome"] == "needs_human"

        # Advance main on remote with an unrelated commit.
        adv = tmp_path / "advance-main"
        env = {
            **safe_environment(),
            "GIT_AUTHOR_NAME": "Other",
            "GIT_AUTHOR_EMAIL": "other@example.com",
            "GIT_COMMITTER_NAME": "Other",
            "GIT_COMMITTER_EMAIL": "other@example.com",
        }
        git(tmp_path, "clone", str(fixture.api.remote), str(adv), env=env)
        (adv / "README.md").write_text("unrelated main advance\n")
        git(adv, "add", "README.md", env=env)
        git(adv, "commit", "-m", "docs: advance main", env=env)
        new_main = git(adv, "rev-parse", "HEAD", env=env)
        git(adv, "push", "origin", "main", env=env)

        # Now replay with LLM forbidden — cherry-picks cleanly onto new_main and publishes!
        fixture.worker.publication.deliver = original_deliver
        fixture.runs.runner.run = lambda *_a, **_kw: (_ for _ in ()).throw(
            AssertionError("LLM must not run during $0 replay")
        )
        controls = OperatorControls(fixture.settings, store, fixture.api)
        receipt = controls.apply(
            "replay_candidate",
            {"job_id": first.id},
            key="replay-after-main-advance",
            actor=local_actor(),
        )
        assert receipt.status == 202
        job2 = store.claim()
        assert job2 is not None and job2.id == receipt.body["job_id"]
        fixture.worker.process(job2, 1)
        report2 = store.report(job2.id)
        assert report2["outcome"] == "published", report2.get("reason")
        assert report2["replay_candidate"]["rebased_onto_base"] is True
        published_commit = report2["publication"]["commit"]
        assert (
            git(fixture.api.remote, "rev-parse", f"{published_commit}^", env=safe_environment())
            == new_main
        )


def test_materialize_preserved_candidate_copies_untracked_files_and_skips_ignored(tmp_path):
    from autofix.candidate_replay import (
        CandidateReplayError,
        PreservedCandidate,
        materialize_preserved_candidate,
    )
    from autofix.models import Event

    env = {
        **safe_environment(),
        "GIT_AUTHOR_NAME": "Fixture",
        "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
        "GIT_COMMITTER_NAME": "Fixture",
        "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
    }
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "--bare", "-b", "main", str(origin), env=env)

    src = tmp_path / "preserved"
    git(tmp_path, "clone", str(origin), str(src), env=env)
    (src / ".gitignore").write_text("ignored.tmp\nnode_modules/\n")
    (src / "tracked.ts").write_text("export const v = 1;\n")
    git(src, "add", ".gitignore", "tracked.ts", env=env)
    git(src, "commit", "-m", "init", env=env)
    git(src, "push", "origin", "HEAD:main", env=env)
    base = git(src, "rev-parse", "HEAD", env=env)

    # Simulate an unfinished run: tracked edit + new nested untracked files + ignored debris.
    (src / "tracked.ts").write_text("export const v = 2;\n")
    nested = src / "packages" / "app" / "new-feature.ts"
    nested.parent.mkdir(parents=True, mode=0o700)
    nested.write_text("export const sweep = true;\n")
    script = src / "bin-helper.sh"
    script.write_text("#!/bin/sh\necho ok\n")
    script.chmod(0o700)
    (src / "ignored.tmp").write_text("do not copy\n")
    (src / "node_modules").mkdir(mode=0o700)
    (src / "node_modules" / "pkg.js").write_text("ignored module\n")

    fresh = tmp_path / "fresh"
    git(tmp_path, "clone", str(origin), str(fresh), env=env)

    candidate = PreservedCandidate(
        job_id=138,
        event=Event("issue_fix", 123, 3036, branch="fix/issue-3036"),
        workspace=src,
        commit=base,
        dirty=True,
        report={"execution_target": {"kind": "issue_new", "base_branch_sha": base}},
    )
    info = materialize_preserved_candidate(candidate, fresh, base, allow_dirty=True)

    assert info["applied_dirty_diff"] is True
    assert info["copied_untracked_files"] == 2
    assert (fresh / "tracked.ts").read_text() == "export const v = 2;\n"
    assert (fresh / "packages" / "app" / "new-feature.ts").read_text() == "export const sweep = true;\n"
    assert (fresh / "bin-helper.sh").read_text() == "#!/bin/sh\necho ok\n"
    assert (fresh / "bin-helper.sh").stat().st_mode & 0o100
    assert not (fresh / "ignored.tmp").exists()
    assert not (fresh / "node_modules").exists()

    # Symlinked untracked files must be refused cleanly.
    outside = tmp_path / "outside.txt"
    outside.write_text("secret\n")
    (src / "escape-link.ts").symlink_to(outside)
    fresh2 = tmp_path / "fresh2"
    git(tmp_path, "clone", str(origin), str(fresh2), env=env)
    with pytest.raises(CandidateReplayError, match="symlinked untracked"):
        materialize_preserved_candidate(candidate, fresh2, base, allow_dirty=True)
