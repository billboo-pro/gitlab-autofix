"""Deterministic Layer-1 auto-recovery for unambiguous `needs_human` failures.

Zero LLM calls and strictly bounded per job chain:
- Auto `$0` replay (max 1 per chain): when a coding run committed cleanly ahead
  of base and only stopped before emitting its structured summary (before worker
  verification ran).
- Auto-resume (max 2 per chain): when a coding run hit its `step_limit` or was
  killed by OOM/SIGTERM (exit 143) with preserved uncommitted/unverified work and
  remaining `repair_attempt` budget.

Security boundaries (`candidate_guard`, changed-file scope, Automation Hold,
already-pushed/uncertain publications, missing PG leases) are never bypassed.
"""

import json
import logging

from autofix.candidate_replay import CandidateReplayError, inspect_preserved_candidate
from autofix.controls import OperatorControls
from autofix.monitoring_types import APIError
from autofix.store import decode_report

log = logging.getLogger(__name__)

MAX_AUTO_REPLAYS_PER_CHAIN = 1
MAX_AUTO_RESUMES_PER_CHAIN = 2
MAX_CHAIN_DEPTH = 16

AUTO_RECOVERY_ACTOR = {
    "kind": "local_cli",
    "id": "auto-recovery",
    "label": "Auto-recovery",
}

HARD_STOP_PHRASES = (
    "changed-file scope",
    "candidate guard",
    "protected",
    "prohibited",
    "outside the approved",
    "outstanding test leases",
    "attempt budget exhausted",
    "automation hold",
    "reconcile",
    "mr source revision does not match",
    "canceled",
    "cancelled",
)


def _is_hard_stop(reason: str, report: dict) -> bool:
    lower = (reason or "").lower()
    if any(phrase in lower for phrase in HARD_STOP_PHRASES):
        return True
    pub = report.get("publication")
    if isinstance(pub, dict):
        if pub.get("verified") is True:
            return True
        push = pub.get("push")
        if isinstance(push, dict) and push.get("verified") is True:
            return True
    verification = report.get("worker_verification")
    if isinstance(verification, dict) and verification.get("verified") is False:
        v_reason = str(verification.get("reason") or "").lower()
        if any(phrase in v_reason for phrase in HARD_STOP_PHRASES):
            return True
    return False


def _chain_auto_counts(store, start_job_id: int) -> tuple[int, int]:
    """Count prior auto-replays and auto-resumes along this job's provenance chain."""
    replays = 0
    resumes = 0
    seen: set[int] = set()
    current_id: int | None = start_job_id
    with store.snapshot() as connection:
        for _ in range(MAX_CHAIN_DEPTH):
            if current_id is None or current_id in seen:
                break
            seen.add(current_id)
            row = connection.execute(
                "SELECT event, result FROM jobs WHERE id=?", (current_id,)
            ).fetchone()
            if row is None:
                break
            report = decode_report(row["result"])
            auto = report.get("auto_recovery")
            if isinstance(auto, dict):
                if auto.get("action") == "replay_candidate":
                    replays += 1
                elif auto.get("action") == "resume_from_job":
                    resumes += 1
            try:
                event = json.loads(row["event"]) if row["event"] else {}
            except ValueError:
                event = {}
            parent = event.get("resume_from_job_id") or event.get("replay_from_job_id")
            current_id = parent if isinstance(parent, int) else None
    return replays, resumes


def _step_limit_reached(report: dict, reason: str) -> bool:
    usage = report.get("usage")
    if isinstance(usage, dict):
        steps = usage.get("steps_used")
        limit = usage.get("step_limit")
        if type(steps) is int and type(limit) is int and limit > 0 and steps >= limit:
            return True
    return "maximum number of steps" in (reason or "").lower()


def _oom_sigterm(reason: str) -> bool:
    return "exited with code 143" in (reason or "").lower()


def _attempts_remaining(store, settings, job, report: dict, limit: int) -> bool:
    budget_resource = report.get("budget_resource") or job.event.resource
    with store.snapshot() as connection:
        row = connection.execute(
            "SELECT count FROM attempts WHERE resource=?", (budget_resource,)
        ).fetchone()
    used = int(row[0]) if row else 0
    return used < limit


def _record_report_fields(store, job_id: int, fields: dict) -> None:
    with store.transaction() as connection:
        row = connection.execute("SELECT result FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            return
        report = decode_report(row["result"])
        report.update(fields)
        connection.execute(
            "UPDATE jobs SET result=? WHERE id=?", (json.dumps(report), job_id)
        )


def attempt_auto_recovery(
    settings,
    store,
    api,
    job,
    status: str,
    report: dict,
    reason: str = "",
    *,
    session_factory=None,
) -> dict | None:
    """Evaluate a just-finished `needs_human` job (Layer 1 deterministic, then Layer 2 reviewer)."""
    if status != "needs_human" or settings.dry_run:
        return None
    if job.event.kind not in {"issue_fix", "mr_fix"}:
        return None
    if not store.automation.enabled():
        return None
    limits = store.execution_limits.get_limits(settings)
    layer1_enabled = bool(limits.get("auto_recovery_enabled", True))
    layer2_enabled = bool(limits.get("job_reviewer_enabled", True))
    if not layer1_enabled and not layer2_enabled:
        return None
    if _is_hard_stop(reason, report):
        return None

    job_row = store.job_row(job.id)
    if not job_row:
        return None

    auto_replays, auto_resumes = _chain_auto_counts(store, job.id)
    controls = OperatorControls(settings, store, api)
    resource_type = "issue" if job.event.kind == "issue_fix" else "merge_request"

    # Layer 1 Rule A: Auto `$0` replay when the agent produced a clean commit ahead of base
    # and stopped before emitting its structured summary (worker verification never ran).
    missing_summary = "structured summary is missing" in (reason or "").lower()
    if (
        layer1_enabled
        and job.event.replay_from_job_id is None
        and auto_replays < MAX_AUTO_REPLAYS_PER_CHAIN
        and report.get("worker_verification") is None
        and (missing_summary or _step_limit_reached(report, reason))
    ):
        try:
            inspect_preserved_candidate(settings, job_row, require_clean=True)
        except CandidateReplayError:
            pass
        else:
            try:
                receipt = controls.apply(
                    "replay_candidate",
                    {"job_id": job.id},
                    key=f"auto-replay-{job.id}",
                    actor=AUTO_RECOVERY_ACTOR,
                )
            except APIError as exc:
                log.info("Auto-replay skipped for job %s: %s (%s)", job.id, exc.code, exc.message)
                return None
            metadata = {
                "action": "replay_candidate",
                "trigger": "clean_commit_missing_summary",
                "followup_job_id": receipt.body.get("job_id"),
                "action_id": receipt.body.get("action_id"),
            }
            _record_report_fields(store, job.id, {"auto_recovery": metadata})
            log.info(
                "Auto-recovery queued $0 replay job %s from job %s",
                metadata["followup_job_id"],
                job.id,
            )
            return metadata

    # Layer 1 Rule B: Auto-resume on step-limit exhaustion or OOM/SIGTERM (exit 143) when
    # preserved uncommitted work exists and repair_attempt budget remains.
    step_hit = _step_limit_reached(report, reason)
    oom_hit = _oom_sigterm(reason)
    if layer1_enabled and (step_hit or oom_hit) and auto_resumes < MAX_AUTO_RESUMES_PER_CHAIN:
        if not _attempts_remaining(store, settings, job, report, limits["repair_attempt_limit"]):
            log.info("Auto-resume skipped for job %s: repair attempt budget exhausted", job.id)
            return None
        try:
            candidate = inspect_preserved_candidate(settings, job_row, require_clean=False)
        except CandidateReplayError as exc:
            log.info("Auto-resume skipped for job %s: %s", job.id, exc)
            return None
        if candidate.dirty:
            try:
                receipt = controls.apply(
                    "start",
                    {
                        "project_id": job.event.project_id,
                        "resource_type": resource_type,
                        "resource_iid": job.event.iid,
                        "resume_from_job_id": job.id,
                    },
                    key=f"auto-resume-{job.id}",
                    actor=AUTO_RECOVERY_ACTOR,
                )
            except APIError as exc:
                log.info("Auto-resume skipped for job %s: %s (%s)", job.id, exc.code, exc.message)
                return None
            metadata = {
                "action": "resume_from_job",
                "trigger": "step_limit_reached" if step_hit else "oom_sigterm",
                "followup_job_id": receipt.body.get("job_id"),
                "action_id": receipt.body.get("action_id"),
            }
            _record_report_fields(store, job.id, {"auto_recovery": metadata})
            log.info(
                "Auto-recovery queued resume job %s from job %s (trigger=%s)",
                metadata["followup_job_id"],
                job.id,
                metadata["trigger"],
            )
            return metadata

    # Layer 2: Bounded LLM job_reviewer triage-with-hint for non-trivial failures.
    if not layer2_enabled:
        return None

    can_replay = False
    if (
        job.event.replay_from_job_id is None
        and auto_replays < MAX_AUTO_REPLAYS_PER_CHAIN
        and not (
            isinstance(report.get("worker_verification"), dict)
            and report["worker_verification"].get("verified") is False
        )
    ):
        try:
            inspect_preserved_candidate(settings, job_row, require_clean=True)
            can_replay = True
        except CandidateReplayError:
            can_replay = False

    can_resume = False
    if auto_resumes < MAX_AUTO_RESUMES_PER_CHAIN and _attempts_remaining(
        store, settings, job, report, limits["repair_attempt_limit"]
    ):
        try:
            candidate = inspect_preserved_candidate(settings, job_row, require_clean=False)
            can_resume = bool(candidate.dirty or candidate.commit)
        except CandidateReplayError:
            can_resume = False

    from autofix.job_reviewer import triage_needs_human

    decision = triage_needs_human(
        settings,
        store,
        job,
        report,
        reason,
        can_replay=can_replay,
        can_resume=can_resume,
        session_factory=session_factory,
    )
    if decision is None:
        return None

    if decision["action"] == "replay" and can_replay:
        try:
            receipt = controls.apply(
                "replay_candidate",
                {"job_id": job.id},
                key=f"reviewer-replay-{job.id}",
                actor=AUTO_RECOVERY_ACTOR,
            )
        except APIError as exc:
            log.info("Reviewer replay skipped for job %s: %s (%s)", job.id, exc.code, exc.message)
            _record_report_fields(store, job.id, {"job_reviewer": decision})
            return None
        metadata = {
            "action": "replay_candidate",
            "trigger": "job_reviewer",
            "followup_job_id": receipt.body.get("job_id"),
            "action_id": receipt.body.get("action_id"),
        }
        _record_report_fields(store, job.id, {"job_reviewer": decision, "auto_recovery": metadata})
        log.info(
            "Job reviewer (%s) queued $0 replay job %s from job %s",
            decision["model"],
            metadata["followup_job_id"],
            job.id,
        )
        return metadata

    if decision["action"] == "resume" and can_resume:
        # Persist the reviewer hint BEFORE queuing the resume so the resumed run
        # immediately sees `preserved.report["job_reviewer"]["hint"]`.
        _record_report_fields(store, job.id, {"job_reviewer": decision})
        try:
            receipt = controls.apply(
                "start",
                {
                    "project_id": job.event.project_id,
                    "resource_type": resource_type,
                    "resource_iid": job.event.iid,
                    "resume_from_job_id": job.id,
                },
                key=f"reviewer-resume-{job.id}",
                actor=AUTO_RECOVERY_ACTOR,
            )
        except APIError as exc:
            log.info("Reviewer resume skipped for job %s: %s (%s)", job.id, exc.code, exc.message)
            return None
        metadata = {
            "action": "resume_from_job",
            "trigger": "job_reviewer",
            "followup_job_id": receipt.body.get("job_id"),
            "action_id": receipt.body.get("action_id"),
        }
        _record_report_fields(store, job.id, {"auto_recovery": metadata})
        log.info(
            "Job reviewer (%s) queued resume job %s from job %s",
            decision["model"],
            metadata["followup_job_id"],
            job.id,
        )
        return metadata

    _record_report_fields(store, job.id, {"job_reviewer": decision})
    log.info(
        "Job reviewer (%s) left job %s for human: %s",
        decision["model"],
        job.id,
        decision["summary"],
    )
    return None
