"""Offline tests for Layer-1 deterministic auto-recovery."""

import json
from dataclasses import replace
from pathlib import Path

from automation_helpers import active_store

from autofix.auto_recovery import attempt_auto_recovery
from autofix.controls import local_actor
from autofix.models import Event
from autofix.workspaces import git, safe_environment


def _seed_workspace(settings, tmp_path, *, commit_change: bool, dirty: bool) -> tuple[Path, str]:
    env = {
        **safe_environment(),
        "GIT_AUTHOR_NAME": "Fixture",
        "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
        "GIT_COMMITTER_NAME": "Fixture",
        "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
    }
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "--bare", "-b", "main", str(origin), env=env)
    settings.workspace_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    ws = settings.workspace_dir / f"123-team-app-1-autofix-{'a' * 32}"
    git(tmp_path, "clone", str(origin), str(ws), env=env)
    (ws / "app.ts").write_text("export const x = 1;\n")
    git(ws, "add", "app.ts", env=env)
    git(ws, "commit", "-m", "init", env=env)
    git(ws, "push", "origin", "HEAD:main", env=env)
    base = git(ws, "rev-parse", "HEAD", env=env)
    if commit_change:
        (ws / "app.ts").write_text("export const x = 2;\n")
        git(ws, "add", "app.ts", env=env)
        git(ws, "commit", "-m", "feat: candidate fix", env=env)
    if dirty:
        (ws / "wip.ts").write_text("export const wip = true;\n")
    return ws, base


def _finish_job(store, event: Event, report: dict, *, status: str = "needs_human", key: str):
    store.enqueue(event, key)
    job = store.claim()
    store.finish(job, status, report)
    return job


def test_auto_replay_queues_zero_cost_replay_for_clean_commit_missing_summary(
    settings, store, tmp_path
):
    live = replace(settings, dry_run=False)
    ws, base = _seed_workspace(live, tmp_path, commit_change=True, dirty=False)
    with active_store(store) as active:
        event = Event("issue_fix", 123, 10, branch="fix/issue-10", target_branch="main")
        report = {
            "workspace": str(ws),
            "execution_target": {"kind": "issue_new", "base_branch_sha": base},
            "usage": {"steps_used": 80, "step_limit": 80},
            "reason": "Agent finished but its structured summary is missing",
        }
        job = _finish_job(active, event, report, key="auto-replay-src")

        result = attempt_auto_recovery(
            live,
            active,
            None,
            job,
            "needs_human",
            report,
            report["reason"],
        )

        assert result is not None
        assert result["action"] == "replay_candidate"
        followup_id = result["followup_job_id"]
        followup = active.job_row(followup_id)
        assert followup["status"] == "queued"
        assert json.loads(followup["event"])["replay_from_job_id"] == job.id
        assert active.report(job.id)["auto_recovery"]["followup_job_id"] == followup_id


def test_auto_resume_triggers_on_step_limit_and_oom_and_respects_toggle_and_chain_cap(
    settings, store, tmp_path
):
    live = replace(settings, dry_run=False)
    ws, base = _seed_workspace(live, tmp_path, commit_change=False, dirty=True)
    with active_store(store) as active:
        event = Event("issue_fix", 123, 11, branch="fix/issue-11", target_branch="main")
        report = {
            "workspace": str(ws),
            "execution_target": {"kind": "issue_new", "base_branch_sha": base},
            "usage": {"steps_used": 150, "step_limit": 150},
            "budget_resource": "issue:123:11",
            "reason": "Agent finished but its structured summary is missing",
        }
        job1 = _finish_job(active, event, report, key="step-limit-1")

        # 1. Disabled via Settings toggle -> no auto-recovery queued.
        active.execution_limits.set_limits(
            150, 60, 5, 0, local_actor(), auto_recovery_enabled=False, settings=live
        )
        assert (
            attempt_auto_recovery(
                live, active, None, job1, "needs_human", report, report["reason"]
            )
            is None
        )

        # 2. Re-enable -> queues auto-resume job2.
        active.execution_limits.set_limits(
            150, 60, 5, 1, local_actor(), auto_recovery_enabled=True, settings=live
        )
        res1 = attempt_auto_recovery(
            live, active, None, job1, "needs_human", report, report["reason"]
        )
        assert res1 is not None and res1["action"] == "resume_from_job"
        assert res1["trigger"] == "step_limit_reached"

        # Claim and finish job2 with OOM (exit 143) -> queues 2nd auto-resume job3.
        job2 = active.claim()
        assert job2.id == res1["followup_job_id"]
        oom_report = {
            "workspace": str(ws),
            "execution_target": {"kind": "issue_new", "base_branch_sha": base},
            "usage": {"steps_used": 45, "step_limit": 60},
            "budget_resource": "issue:123:11",
            "reason": "OpenCode exited with code 143; inspect the private job log",
        }
        active.finish(job2, "needs_human", oom_report)
        res2 = attempt_auto_recovery(
            live, active, None, job2, "needs_human", oom_report, oom_report["reason"]
        )
        assert res2 is not None and res2["action"] == "resume_from_job"
        assert res2["trigger"] == "oom_sigterm"

        # Claim and finish job3 with step limit -> chain cap (2) stops further auto-resumes!
        job3 = active.claim()
        assert job3.id == res2["followup_job_id"]
        active.finish(job3, "needs_human", report)
        assert (
            attempt_auto_recovery(
                live, active, None, job3, "needs_human", report, report["reason"]
            )
            is None
        )


def test_auto_recovery_never_bypasses_hard_stops(settings, store, tmp_path):
    live = replace(settings, dry_run=False)
    ws, base = _seed_workspace(live, tmp_path, commit_change=True, dirty=False)
    with active_store(store) as active:
        event = Event("issue_fix", 123, 12, branch="fix/issue-12", target_branch="main")
        scope_report = {
            "workspace": str(ws),
            "execution_target": {"kind": "issue_new", "base_branch_sha": base},
            "worker_verification": {
                "verified": False,
                "reason": "Candidate history exceeds the approved changed-file scope",
            },
            "reason": "Candidate history exceeds the approved changed-file scope",
        }
        job_scope = _finish_job(active, event, scope_report, key="hard-stop-scope")
        assert (
            attempt_auto_recovery(
                live, active, None, job_scope, "needs_human", scope_report, scope_report["reason"]
            )
            is None
        )

        # Already pushed commit (MR lag) must never auto-retry.
        pushed_report = {
            "workspace": str(ws),
            "execution_target": {"kind": "issue_new", "base_branch_sha": base},
            "publication": {"verified": False, "push": {"verified": True}},
            "reason": "MR source revision does not match the published commit",
        }
        job_pushed = _finish_job(active, event, pushed_report, key="hard-stop-pushed")
        assert (
            attempt_auto_recovery(
                live,
                active,
                None,
                job_pushed,
                "needs_human",
                pushed_report,
                pushed_report["reason"],
            )
            is None
        )
