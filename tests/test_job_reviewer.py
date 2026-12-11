"""Offline tests for Layer-2 job_reviewer (visual evidence gate & failure triage)."""

import json
from dataclasses import replace

from automation_helpers import active_store
from test_auto_recovery import _finish_job, _seed_workspace
from test_evidence_pack import VALID_PNG

from autofix.auto_recovery import attempt_auto_recovery
from autofix.controls import local_actor
from autofix.evidence_pack import EvidenceClaim, ValidatedEvidencePack
from autofix.job_reviewer import review_evidence_pack
from autofix.models import Event
from autofix.monitoring import MonitoringQueries


class FakeResponse:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, reply_json: dict, *, status_code: int = 200):
        self.reply_json = reply_json
        self.status_code = status_code
        self.calls: list[dict] = []

    def post(self, url, *, headers, json: dict, timeout):
        self.calls.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        return FakeResponse(
            self.status_code,
            {"choices": [{"message": {"content": __import__("json").dumps(self.reply_json)}}]},
        )

    def close(self):
        pass


def _configured_settings(settings, tmp_path):
    oc = tmp_path / "opencode-gateway.json"
    oc.write_text(
        json.dumps(
            {
                "providers": {
                    "litellm": {
                        "settings": {"baseURL": "https://gateway.example.invalid/v1"},
                    }
                }
            }
        )
    )
    return replace(
        settings,
        dry_run=False,
        opencode_config=oc,
        provider_api_key="fixture-gateway-key",
    )


def test_review_evidence_pack_approves_and_rejects_screenshots_and_respects_toggle(
    settings, store, tmp_path
):
    cfg = _configured_settings(settings, tmp_path)
    png = tmp_path / "forgot-password.png"
    png.write_bytes(VALID_PNG)
    pack = ValidatedEvidencePack(
        seed="s8",
        claims=(
            EvidenceClaim(
                claim="Forgot-password form renders",
                result="PASS",
                level="5",
                record="hydrated form",
                files=("forgot-password.png",),
            ),
        ),
        files={"forgot-password.png": png},
    )

    # 1. Approve path
    approve_session = FakeSession(
        {"verdict": "approve", "reason": "Form clearly rendered.", "rejected_files": []}
    )
    approved = review_evidence_pack(
        cfg, store, pack, job_id=159, commit_sha="a" * 40, session_factory=lambda: approve_session
    )
    assert approved is not None
    assert approved["verdict"] == "approve"
    assert approved["model"] == "litellm/gpt-6.1-sol"
    assert approve_session.calls[0]["json"]["model"] == "gpt-6.1-sol"
    # Verify base64 PNG image_url part was included
    user_content = approve_session.calls[0]["json"]["messages"][1]["content"]
    assert any(
        part.get("type") == "image_url"
        and part["image_url"]["url"].startswith("data:image/png;base64,")
        for part in user_content
    )

    # 2. Reject path
    reject_session = FakeSession(
        {
            "verdict": "reject",
            "reason": "Shows loading spinner instead of form.",
            "rejected_files": ["forgot-password.png"],
        }
    )
    rejected = review_evidence_pack(
        cfg, store, pack, job_id=159, commit_sha="a" * 40, session_factory=lambda: reject_session
    )
    assert rejected is not None
    assert rejected["verdict"] == "reject"
    assert rejected["rejected_files"] == ["forgot-password.png"]

    # 3. Disabled via Settings -> returns None without calling gateway
    store.execution_limits.set_limits(
        150, 60, 5, 0, local_actor(), job_reviewer_enabled=False, settings=cfg
    )
    disabled_session = FakeSession({"verdict": "reject", "reason": "should not run"})
    assert (
        review_evidence_pack(
            cfg, store, pack, job_id=159, commit_sha="a" * 40, session_factory=lambda: disabled_session
        )
        is None
    )
    assert disabled_session.calls == []


def test_reviewer_triage_queues_resume_with_hint_and_records_summary(settings, store, tmp_path):
    cfg = _configured_settings(settings, tmp_path)
    ws, base = _seed_workspace(cfg, tmp_path, commit_change=False, dirty=True)
    with active_store(store) as active:
        event = Event("issue_fix", 123, 55, branch="fix/issue-55", target_branch="main")
        # Non-step-limit failure (steps_used < step_limit) -> Layer 1 does not trigger, Layer 2 triages.
        report = {
            "workspace": str(ws),
            "execution_target": {"kind": "issue_new", "base_branch_sha": base},
            "usage": {"steps_used": 42, "step_limit": 150},
            "budget_resource": "issue:123:55",
            "reason": "Verification failed: 1 test assertion mismatch in wip.ts",
        }
        job = _finish_job(active, event, report, key="triage-src-1")
        session = FakeSession(
            {
                "action": "resume",
                "hint": "Fix the UUID cast in wip.ts, rerun pnpm typecheck, and commit.",
                "summary": "Single test failure remains in wip.ts; workspace is ready to finish.",
            }
        )
        result = attempt_auto_recovery(
            cfg,
            active,
            None,
            job,
            "needs_human",
            report,
            report["reason"],
            session_factory=lambda: session,
        )

        assert result is not None
        assert result["action"] == "resume_from_job"
        assert result["trigger"] == "job_reviewer"
        saved_report = active.report(job.id)
        assert saved_report["job_reviewer"]["hint"] == (
            "Fix the UUID cast in wip.ts, rerun pnpm typecheck, and commit."
        )
        # Monitoring surfaces reviewer summary & auto-recovery in JobDetail report.limitations
        detail = MonitoringQueries(cfg, active).job(job.id)
        limitations = detail["report"]["limitations"]
        assert any("Auto-recovery queued resume_from_job" in line for line in limitations)
        assert any("Job reviewer (litellm/gpt-6.1-sol, action=resume)" in line for line in limitations)


def test_reviewer_triage_needs_human_records_diagnosis_without_queuing(settings, store, tmp_path):
    cfg = _configured_settings(settings, tmp_path)
    ws, base = _seed_workspace(cfg, tmp_path, commit_change=False, dirty=True)
    with active_store(store) as active:
        event = Event("issue_fix", 123, 56, branch="fix/issue-56", target_branch="main")
        report = {
            "workspace": str(ws),
            "execution_target": {"kind": "issue_new", "base_branch_sha": base},
            "usage": {"steps_used": 30, "step_limit": 150},
            "budget_resource": "issue:123:56",
            "reason": "Missing third-party OAuth secret for integration test",
        }
        job = _finish_job(active, event, report, key="triage-src-2")
        session = FakeSession(
            {
                "action": "needs_human",
                "hint": "",
                "summary": "Requires operator-provisioned OAuth secret before retrying.",
            }
        )
        result = attempt_auto_recovery(
            cfg,
            active,
            None,
            job,
            "needs_human",
            report,
            report["reason"],
            session_factory=lambda: session,
        )

        assert result is None
        saved = active.report(job.id)
        assert saved["job_reviewer"]["action"] == "needs_human"
        assert "OAuth secret" in saved["job_reviewer"]["summary"]
        assert active.claim() is None
