"""Own an Agent Run from pre-launch preparation through cancellation and teardown."""

import logging
import re
import threading
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

from autofix.automation import AutomationError
from autofix.candidate_replay import (
    CandidateReplayError,
    inspect_preserved_candidate,
    materialize_preserved_candidate,
    synthesized_claim,
)
from autofix.config import Settings
from autofix.evidence_pack import EvidenceLease, EvidencePackError
from autofix.models import Job
from autofix.observation import ExecutionObservation
from autofix.processes import Supervisor, kill_tagged, stop_scope
from autofix.publication import PublicationResult
from autofix.repair_checks import RepairChecks, RepairError
from autofix.review_comments import ReviewBriefing
from autofix.runner import AgentError, Runner, RunResult
from autofix.store import Store
from autofix.targets import ExecutionTarget
from autofix.test_databases import TestDatabases
from autofix.verification_runtimes import VerificationRuntimes
from autofix.workspaces import Workspaces

log = logging.getLogger(__name__)


class RunStopped(RuntimeError):
    pass


class RunRejected(RuntimeError):
    pass


class AgentRunError(RuntimeError):
    def __init__(self, message: str, details: dict):
        super().__init__(message)
        self.details = details


@dataclass(frozen=True)
class CompletedRun:
    output: RunResult
    workspace: Path
    base: str
    details: dict
    publication: PublicationResult | None = None


class _Resources:
    def __init__(self, marker: str, supervisor: Supervisor):
        self.marker = marker
        self.supervisor = supervisor
        self.process = None
        self.database = None
        self.execution_runtime = None
        self.evidence_lease = None
        self.closed = False
        self.cleanup_failed = False
        self.lock = threading.RLock()

    def attach(self, process) -> None:
        with self.lock:
            self.process = process
            if self.closed:
                # Cancellation can win between the pre-launch check and Popen.
                self.supervisor.cleanup(self.marker, process)

    def close(self, process=None) -> None:
        with self.lock:
            if self.closed:
                return
            self.closed = True
            try:
                try:
                    self.stop_processes(process)
                finally:
                    try:
                        self.close_database()
                    finally:
                        try:
                            if self.evidence_lease is not None:
                                self.evidence_lease.close()
                                self.evidence_lease = None
                        finally:
                            if self.execution_runtime is not None:
                                self.execution_runtime.close()
            except Exception:
                self.cleanup_failed = True
                raise

    def stop_processes(self, process=None) -> None:
        with self.lock:
            try:
                self.supervisor.cleanup(self.marker, process or self.process)
            except Exception:
                self.cleanup_failed = True
                raise
            self.process = None

    def close_database(self) -> None:
        with self.lock:
            if self.database:
                try:
                    self.database.close()
                except Exception:
                    self.cleanup_failed = True
                    raise
                self.database = None

    def attach_database(self, lease) -> None:
        with self.lock:
            self.database = lease
            if self.closed:
                lease.close()

    def attach_runtime(self, lease) -> None:
        with self.lock:
            self.execution_runtime = lease
            if self.closed:
                lease.close()

    def attach_evidence(self, lease) -> None:
        with self.lock:
            self.evidence_lease = lease
            if self.closed:
                lease.close()


class _StopSignal:
    def __init__(self, manager: "AgentRuns", job_id: int):
        self.manager = manager
        self.job_id = job_id

    def is_set(self) -> bool:
        return self.manager.stopped or self.manager.store.cancel_requested(self.job_id)


class AgentRuns:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        runner: Runner,
        workspaces: Workspaces,
        stop: threading.Event,
        *,
        supervisor: Supervisor | None = None,
        test_databases: TestDatabases | None = None,
        policies=None,
        check_supervisor=None,
    ):
        self.settings = settings
        self.store = store
        self.runner = runner
        self.workspaces = workspaces
        self.stop_event = stop
        self.supervisor = supervisor or Supervisor(settings.systemd_scope, settings.agent_memory_mb)
        self.test_databases = test_databases or TestDatabases(settings)
        self.policies = policies
        self.check_supervisor = check_supervisor
        self.verification_runtimes = VerificationRuntimes(settings)
        self._active: dict[int, _Resources] = {}
        self._lock = threading.RLock()
        self._closed = False
        self.observation = ExecutionObservation(settings, store)

    @property
    def stopped(self) -> bool:
        return self._closed or self.stop_event.is_set()

    @property
    def scoped(self) -> bool:
        return self.supervisor.scoped

    def execute(
        self,
        job: Job,
        target: ExecutionTarget,
        slot: int,
        *,
        publish=None,
        require_profile: bool = False,
        current_review: ReviewBriefing | None = None,
        authorization=None,
        prefetched_context: str = "",
    ) -> CompletedRun:
        marker = f"autofix-{uuid.uuid4().hex}"
        resources = _Resources(marker, self.supervisor)
        details: dict = {}
        execution_runtime = None
        if current_review is not None:
            details["current_review"] = current_review.evidence
        signal = _StopSignal(self, job.id)
        try:
            self.store.automation.require_execution(job, target)
        except AutomationError as exc:
            raise AgentRunError(str(exc), details) from exc
        with self._lock:
            if signal.is_set():
                raise AgentRunError("Stopped before creating an agent", details)
            self.store.set_run_marker(job.id, marker)
            self._active[job.id] = resources
        try:
            self.observation.phase(job, "preparing")
            project = self.settings.projects[target.project_id]
            if authorization is None and self.policies is not None:
                authorization = self.policies.authorize(
                    job, target, intake_source=self.store.execution_intake(job.id)
                )
            if authorization is not None:
                self.store.automation.require_execution(job, target, authorization=authorization)
                authorization.assert_current()
                if authorization.job_id != job.id or authorization.target != target:
                    raise RunRejected("Standing authorization differs from this job/target")
                profile = authorization.verification if not target.report_only else None
                details["standing_authorization"] = {
                    "policy_id": authorization.policy_id,
                    "rule_id": authorization.rule_id,
                    "policy_sha256": authorization.policy_digest,
                    "policy_set_sha256": authorization.policy_set_digest,
                }
            else:
                profile = None
            if authorization is None:
                raise RunRejected(
                    "Automatic coding requires independently qualified worker-controlled coverage; "
                    "legacy publication is blocked"
                )
            if profile:
                details.update(
                    {"managed_publication": True, "repair_profile_sha256": profile.digest}
                )
            replay_id = job.event.replay_from_job_id
            resume_id = job.event.resume_from_job_id
            if replay_id is not None and resume_id is not None:
                raise RunRejected("Job cannot specify both replay and resume")
            preserved = None
            materialized = None
            if replay_id is not None or resume_id is not None:
                if replay_id is not None and (target.report_only or not profile):
                    raise RunRejected(
                        "Candidate replay requires worker-controlled coding verification"
                    )
                source_id = replay_id if replay_id is not None else resume_id
                try:
                    preserved = inspect_preserved_candidate(
                        self.settings,
                        self.store.job_row(source_id),
                        require_clean=replay_id is not None,
                    )
                except CandidateReplayError as exc:
                    raise RunRejected(str(exc)) from exc
                if (
                    preserved.event.project_id != target.project_id
                    or preserved.event.resource != job.event.resource
                ):
                    raise RunRejected(
                        "Preserved candidate job does not match this project or resource"
                    )
            if not target.report_only:
                self.store.record_observation(
                    job.id, publication_method="worker_managed" if profile else "agent_legacy"
                )
            if target.report_only:
                if self.settings.execution_runtime_file is not None:
                    raise RunRejected("Prepared execution runtime requires approved coding checks")
                workspace = self.settings.state_dir / "runtime" / f"{marker}-workspace"
                workspace.mkdir(mode=0o700)
                base = ""
            else:
                workspace, base = self.workspaces.prepare(
                    project,
                    slot,
                    target.branch,
                    issue=target.create_mr,
                    marker=marker,
                    **(
                        {
                            "fresh": True,
                            "base_branch": target.target_branch,
                            **(
                                {"base_sha": target.base_branch_sha}
                                if target.create_mr and target.base_branch_sha
                                else {}
                            ),
                        }
                        if profile
                        else {}
                    ),
                )
                details["workspace"] = str(workspace)
                expected_base = target.base_branch_sha if target.create_mr else target.source_sha
                if not expected_base or base != expected_base:
                    raise RunRejected("Source branch advanced; stale repair refused")
                if profile:
                    handoff = profile.prepare(workspace, base)
                    if handoff:
                        details["repair_handoff"] = handoff
                    profile.preflight_files(workspace)
                if preserved is not None:
                    try:
                        materialized = materialize_preserved_candidate(
                            preserved,
                            workspace,
                            base,
                            allow_dirty=resume_id is not None,
                        )
                    except CandidateReplayError as exc:
                        raise RunRejected(str(exc)) from exc
                    if replay_id is not None:
                        details["replayed_from_job_id"] = preserved.job_id
                        details["replay_candidate"] = materialized
                    else:
                        resume_steps = self.store.execution_limits.get_limits(self.settings)[
                            "retry_step_limit"
                        ]
                        details["resumed_from_job_id"] = preserved.job_id
                        details["resume_candidate"] = materialized
                        details["resume_max_steps"] = resume_steps
                execution_runtime = self.verification_runtimes.prepare(
                    project, profile, workspace, marker
                )
                if execution_runtime is not None:
                    resources.attach_runtime(execution_runtime)
                    details["execution_runtime"] = execution_runtime.evidence
            if signal.is_set():
                raise RunStopped("Canceled during execution preparation")
            if profile:
                self.observation.register_private_file(
                    job.id, self.settings.state_dir / "logs" / f"{marker}-mcp-preflight.log"
                )
                proof = self.runner.preflight(
                    project,
                    target,
                    workspace,
                    marker,
                    signal,
                    **({"issue_iid": job.event.iid} if target.create_mr else {}),
                    **({"execution_runtime": execution_runtime} if execution_runtime else {}),
                )
                if proof.get("verified") is not True:
                    raise RunRejected("Worker MCP access was not verified; no agent launched")
                details["worker_mcp_access"] = proof
            lease = None
            capability = ""
            evidence_lease = None
            if replay_id is not None:
                # $0 LLM replay: skip agent launch and run independent worker checks + delivery.
                replay_log = self.settings.state_dir / "logs" / f"job-{job.id}-replay.log"
                summary = synthesized_claim(
                    preserved,
                    target.branch,
                    commit=(materialized or {}).get("candidate_commit"),
                )
                output = RunResult(summary, 0, replay_log, usage=None)
            else:
                if not target.report_only and (not profile or profile.needs_postgres):
                    lease = self.test_databases.acquire(target.project_id, marker, signal)
                    if lease:
                        resources.attach_database(lease)
                        capability = lease.prepare(
                            workspace,
                            self.settings.vitest_workers,
                            **({"browser": True} if profile and profile.has_browser else {}),
                        )
                        details["test_capability"] = lease.evidence
                    elif profile and profile.needs_postgres:
                        raise RunRejected(
                            "Required PostgreSQL test capability is unavailable; no agent launched"
                        )
                if not target.report_only and target.project_id in getattr(
                    self.settings, "compose_evidence_projects", ()
                ):
                    evidence_lease = EvidenceLease(
                        marker=marker,
                        minio_image=getattr(
                            self.settings, "compose_minio_image", "elestio/minio:latest"
                        ),
                        mailpit_image=getattr(
                            self.settings, "compose_mailpit_image", "axllent/mailpit:v1.21.8"
                        ),
                    )
                    resources.attach_evidence(evidence_lease)
                    capability += evidence_lease.prepare(workspace)
                if signal.is_set():
                    raise RunStopped("Canceled during test capability preparation")
                budget_resource = target.budget_resource(
                    job.event.iid if job.event.kind == "issue_fix" else None
                )
                limits = self.store.execution_limits.get_limits(self.settings)
                repair_attempt_limit = limits["repair_attempt_limit"]
                if budget_resource:
                    self.store.automation.require_execution(job, target)
                    details["previous_repairs"] = self.store.history(budget_resource, job.id)
                    attempt = self.store.reserve_attempt(
                        budget_resource, repair_attempt_limit, job=job
                    )
                    if attempt is None:
                        label = "Issue" if budget_resource.startswith("issue:") else "MR"
                        raise RunRejected(f"{label} repair attempt budget exhausted")
                    details.update(
                        {
                            "repair_attempt": attempt,
                            "repair_limit": repair_attempt_limit,
                            "budget_resource": budget_resource,
                        }
                    )
                prompt = self.runner.prompt_for(
                    job,
                    target,
                    workspace,
                    base=base,
                    previous_repairs=details.get("previous_repairs", []),
                    **({"current_review": current_review} if current_review is not None else {}),
                    **({"execution_runtime": execution_runtime} if execution_runtime else {}),
                    **({"prefetched_context": prefetched_context} if prefetched_context else {}),
                    **(
                        {"managed_publication": True, "repair_context": profile.briefing}
                        if profile
                        else {}
                    ),
                )
                step_limit = (
                    details.get("resume_max_steps", limits["retry_step_limit"])
                    if resume_id is not None
                    else limits["default_step_limit"]
                )
                if resume_id is not None and preserved is not None and materialized is not None:
                    reviewer_hint = ""
                    prior_review = preserved.report.get("job_reviewer")
                    if isinstance(prior_review, dict) and isinstance(prior_review.get("hint"), str):
                        cleaned_hint = prior_review["hint"].strip()
                        if cleaned_hint:
                            reviewer_hint = (
                                f"REVIEWER TRIAGE HINT (from job #{preserved.job_id}): "
                                f"{cleaned_hint}\n"
                            )
                    resume_note = (
                        f"RESUMED RUN (from preserved job #{preserved.job_id}, bounded to "
                        f"{step_limit} steps):\n"
                        f"{reviewer_hint}"
                        f"Preserved candidate work is already checked out on branch "
                        f"{target.branch} at commit {preserved.commit[:12]} "
                        f"(uncommitted_diff_applied={materialized['applied_dirty_diff']}).\n"
                        f"Start by inspecting `git status`, `git log -n 5 --oneline`, and "
                        f"`git diff {base}..HEAD` instead of restarting from scratch. "
                        "Complete remaining fixes/verification cleanly and report prepared.\n\n"
                    )
                    prompt = resume_note + prompt
                if capability:
                    prompt = capability + "\n" + prompt
                output = self.runner.run(
                    job,
                    project,
                    workspace,
                    prompt,
                    marker,
                    signal,
                    report_only=target.report_only,
                    supervisor=self.supervisor,
                    on_start=resources.attach,
                    on_exit=resources.stop_processes if profile else resources.close,
                    observation=self.observation,
                    target_kind=target.kind,
                    max_steps=step_limit,
                    **({"test_capability": lease} if lease else {}),
                    **({"managed_publication": True} if profile else {}),
                    **({"execution_runtime": execution_runtime} if execution_runtime else {}),
                )
            details.update(
                {
                    **{
                        key: value
                        for key, value in asdict(output.summary).items()
                        if key not in {"outcome", "branch", "commit"}
                    },
                    "agent_claim": {
                        "outcome": output.summary.outcome,
                        "branch": output.summary.branch,
                        "commit": output.summary.commit,
                    },
                    "log_path": str(output.log_path),
                    "peak_memory_mb": output.peak_mb,
                    **({"usage": output.usage} if output.usage is not None else {}),
                }
            )
            if profile and output.summary.outcome == "published":
                raise RunRejected(
                    "Unchecked agent-owned publication is not authorized for this repair"
                )
            if profile and output.summary.outcome == "prepared":
                if publish is None:
                    raise RunRejected("Prepared repair has no worker-owned publisher")
                # Runner callbacks are useful, but not the worker's teardown decision.
                # Refuse verification/delivery if the owned agent cleanup cannot complete.
                resources.stop_processes()
                details["agent_teardown"] = {"verified": True, "owner": "worker"}
                evidence_pack = None
                if evidence_lease is not None:
                    try:
                        evidence_pack = evidence_lease.collect()
                    except EvidencePackError as exc:
                        raise RunRejected(f"Invalid Compose evidence pack: {exc}") from exc
                    if evidence_lease.helper_path:
                        evidence_lease.helper_path.unlink(missing_ok=True)
                    if evidence_lease.js_helper_path:
                        evidence_lease.js_helper_path.unlink(missing_ok=True)
                    if evidence_pack is not None:
                        manifest_bytes = (
                            evidence_lease.artifacts_dir / "manifest.json"
                        ).read_bytes()
                        self.observation.register_artifact(
                            job.id,
                            "check_result",
                            manifest_bytes,
                            media_type="application/json",
                            display_name="Compose Level-5 evidence manifest",
                            secrets=self.settings.secrets,
                        )
                        details["compose_evidence"] = {
                            "seed": evidence_pack.seed,
                            "claims_count": len(evidence_pack.claims),
                            "files_count": len(evidence_pack.files),
                        }
                # The agent's fixture contents are not independent verification evidence.
                resources.close_database()
                verification_lease = None
                if profile.needs_postgres:
                    verification_lease = self.test_databases.acquire(
                        target.project_id, f"autofix-{uuid.uuid4().hex}", signal
                    )
                    if verification_lease:
                        resources.attach_database(verification_lease)
                self.observation.phase(job, "worker_checks")
                checked = RepairChecks(
                    self.settings, observation=self.observation, supervisor=self.check_supervisor
                ).run(
                    job,
                    target,
                    profile,
                    workspace,
                    base,
                    marker,
                    signal,
                    # Reviewed upstream integration is not agent-authored scope; the
                    # remote head must still be the authorized base for publication.
                    scope_base=(details.get("repair_handoff") or {}).get("commit")
                    if (details.get("repair_handoff") or {}).get("integration")
                    else None,
                    database=verification_lease,
                    on_start=resources.attach,
                    authorization=authorization,
                    **({"execution_runtime": execution_runtime} if execution_runtime else {}),
                )
                if execution_runtime is not None:
                    details["execution_runtime"] = execution_runtime.evidence
                details["worker_verification"] = checked.evidence
                if evidence_pack is not None and checked.evidence.get("verified") is True:
                    from autofix.job_reviewer import review_evidence_pack

                    ev_review = review_evidence_pack(
                        self.settings,
                        self.store,
                        evidence_pack,
                        job_id=job.id,
                        commit_sha=str(checked.evidence.get("commit") or ""),
                    )
                    if ev_review is not None:
                        details["evidence_review"] = ev_review
                        if ev_review["verdict"] == "reject":
                            log.warning(
                                "Job %s evidence pack rejected by job_reviewer (%s): %s",
                                job.id,
                                ev_review.get("model"),
                                ev_review.get("reason"),
                            )
                            evidence_pack = None
                try:
                    conclusion = publish(
                        job,
                        target,
                        project,
                        workspace,
                        base,
                        output.summary,
                        checked,
                        signal,
                        marker,
                        evidence_pack=evidence_pack,
                    )
                except TypeError:
                    conclusion = publish(
                        job,
                        target,
                        project,
                        workspace,
                        base,
                        output.summary,
                        checked,
                        signal,
                        marker,
                    )
                details["publication"] = conclusion.evidence
                return CompletedRun(output, workspace, base, details, conclusion)
            return CompletedRun(output, workspace, base, details)
        except Exception as exc:
            if isinstance(exc, AgentError):
                details.update(exc.details)
            if isinstance(exc, RepairError):
                details["worker_verification"] = exc.evidence or {
                    "verified": False,
                    "reason": str(exc),
                }
                if (
                    exc.evidence.get("process_teardown") == "not verified"
                    or exc.evidence.get("fixture_teardown") == "not verified"
                ):
                    resources.cleanup_failed = True
            raise AgentRunError(str(exc), details) from exc
        finally:
            cleanup_error = None
            try:
                resources.close()
            except Exception as exc:
                cleanup_error = exc
            finally:
                self._remove_files(marker)
                with self._lock:
                    self._active.pop(job.id, None)
            if resources.cleanup_failed:
                details["teardown"] = {"verified": False, "owner": "worker"}
                self.store.automation.record_cleanup_failure(job)
            if cleanup_error is not None:
                raise AgentRunError(
                    "Run teardown could not be verified", details
                ) from cleanup_error

    def _remove_files(self, marker: str) -> None:
        if not re.fullmatch(r"autofix-[a-f0-9]{32}", marker):
            return
        (self.settings.state_dir / "runtime" / f"{marker}.json").unlink(missing_ok=True)
        workspace = self.settings.state_dir / "runtime" / f"{marker}-workspace"
        try:
            workspace.rmdir()
        except OSError:
            pass  # Never recursively discard unexpected files or code workspaces.

    @staticmethod
    def cancel_job(store: Store, job_id: int) -> bool:
        canceled = store.request_cancel(job_id)
        if canceled is None:
            return False
        marker = canceled.get("run_marker")
        if marker:
            stop_scope(marker)
            kill_tagged(marker)
        return True

    def recover(self) -> None:
        for job in self.store.running_jobs():
            marker = job.get("run_marker")
            if marker:
                stop_scope(marker)
                kill_tagged(marker)
                self._remove_files(marker)
        for error in self.test_databases.recover():
            log.warning("Test PostgreSQL cleanup deferred: %s", error)
        self.store.recover()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self.stop_event.set()
            active = list(self._active.values())
        for resources in active:
            resources.close()
