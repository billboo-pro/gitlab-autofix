"""An Automation Job coordinates deep target, Agent Run and Publication modules."""

import logging
import threading
import time
from dataclasses import asdict

from autofix.agent_runs import AgentRunError, AgentRuns
from autofix.automation import AutomationError, classify_pipeline_failures
from autofix.config import Settings
from autofix.failure_class import CODE_FAILURE, REVIEW_FAILURE, classify_pipeline
from autofix.gitlab import GitLab
from autofix.models import Identity, Job
from autofix.observation import ExecutionObservation
from autofix.publication import PublicationResult, PublicationVerifier
from autofix.review_comments import collect_current_review
from autofix.runner import Runner, prepare_issue_briefing, prepare_mr_briefing
from autofix.store import Store
from autofix.targets import ExecutionTarget, TargetResolver
from autofix.text import summary_text

log = logging.getLogger(__name__)


class Worker:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        api: GitLab,
        identity: Identity,
        runs: AgentRuns,
        stop: threading.Event,
        *,
        offline: bool = False,
        policies=None,
    ):
        self.settings = settings
        self.store = store
        self.api = api
        self.runs = runs
        self.stop = stop
        self.offline = offline
        self.policies = policies or getattr(runs, "policies", None)
        self.observation = ExecutionObservation(settings, store)
        self.resolver = TargetResolver(api, identity, observe=self.observation.context)
        self.publication = PublicationVerifier(
            api,
            identity,
            observation=self.observation,
            automation=store.automation,
            secrets=settings.secrets,
        )

    def process(self, job: Job, slot: int, *, supervised: bool = False) -> None:
        report = {
            "root_cause": "",
            "discussions": "",
            "fix_applied": "",
            "verification": "",
            "attempted_solutions": [],
            "publication": {"verified": False},
            "previous_executions": self.store.history(job.event.resource, job.id),
            "supervised": supervised,
        }
        log.info("Job %s started: %s", job.id, job.event.resource)
        try:
            self.store.automation.require_execution(job)
            self.observation.mode(job)
            self.observation.phase(job, "resolving_target")
            if self._stopped(job):
                self._finish(job, "canceled", report, "Stopped before execution")
                return
            project = self.settings.projects[job.event.project_id]
            if self.offline:
                target = ExecutionTarget(
                    project.id,
                    job.event.branch,
                    (job.event.target_branch or project.default_branch)
                    if job.event.kind == "issue_fix"
                    else project.default_branch,
                    "issue_new"
                    if job.event.kind == "issue_fix"
                    else (
                        "pipeline_report" if job.event.kind == "mr_success" else "pipeline_repair"
                    ),
                    mr_iid=job.event.iid if job.event.kind != "issue_fix" else None,
                    pipeline_status=job.event.pipeline_status,
                )
            else:
                decision = self.resolver.resolve(job, project)
                if decision.target is None:
                    self._finish(job, decision.outcome, report, decision.reason)
                    return
                target = decision.target
            if self.policies is None:
                raise AgentRunError("Standing automation policy coverage is required", {})
            if self.store.automation.snapshot()["policy_digest"] != self.policies.digest:
                raise AgentRunError(
                    "Standing policy set does not match the admitted runtime identity", {}
                )
            observations = None
            attribution = None
            admitted_jobs = None
            need_failures = False
            allow_review = bool(
                getattr(self.settings, "review_remediation", False) and project.reviewer_user_ids
            )
            if target.kind == "pipeline_repair":
                need_failures = self.store.automation.requires_failed_jobs(
                    project.id
                ) or self.policies.requires_failed_jobs(target)
                if need_failures and self.offline:
                    raise AgentRunError("MR-only execution needs observed CI failure metadata", {})
                if not self.offline and need_failures:
                    observations = self.api.failed_jobs(project.id, job.event.pipeline_id)
                    attribution = classify_pipeline_failures(
                        observations,
                        project_id=project.id,
                        pipeline_id=job.event.pipeline_id,
                        expected_sha=job.event.sha,
                    )
                    admitted_jobs = attribution.require_admitted_failures(allow_review=allow_review)
                    report["failure_attribution"] = asdict(attribution)
                elif not self.offline and callable(getattr(self.api, "failed_jobs", None)):
                    assessment = classify_pipeline(self.api, project.id, job.event.pipeline_id)
                    report["failure_classification"] = assessment.to_dict()
                    if assessment.classification not in {CODE_FAILURE, REVIEW_FAILURE}:
                        raise AutomationError(
                            "unsupported_pipeline_failure",
                            f"Unsupported CI failure ({assessment.reason}): "
                            + ", ".join(assessment.failed_jobs),
                        )
            authorization = self.policies.authorize(
                job,
                target,
                intake_source=self.store.execution_intake(job.id),
                failed_jobs=admitted_jobs,
            )
            if not self.store.bind_target(job, target):
                if self._stopped(job):
                    self._finish(job, "canceled", report, "Canceled while resolving the target")
                return
            self.store.automation.require_execution(job, target, authorization=authorization)
            if target.kind == "pipeline_repair" and need_failures:
                self.store.automation.require_failed_jobs(
                    job,
                    target,
                    authorization,
                    observations,
                    allow_review=allow_review,
                )
            report.update(
                {"report_only": target.report_only, "pipeline_current": target.pipeline_current}
            )
            if job.event.kind == "issue_fix":
                report["issue_iid"] = job.event.iid
                report["reused_mr"] = target.kind == "issue_existing"
                report["reused_mr"] = target.kind == "issue_existing"
            if target.mr_iid:
                report["mr_iid"] = target.mr_iid
                report["gitlab_url"] = self.api.link(project, "mr_fix", target.mr_iid)
            else:
                report["gitlab_url"] = self.api.link(project, "issue_fix", job.event.iid)
            if self.settings.dry_run:
                self._dry_run(job, target, slot, report)
                return
            if self._stopped(job):
                self._finish(job, "canceled", report, "Canceled before execution admission")
                return
            if job.event.pipeline_id:
                if not self.store.claim_pipeline(job):
                    self._finish(job, "skipped", report, "Pipeline ID was already claimed")
                    return
                report["pipeline_claimed"] = True
            review = None
            if job.event.kind == "mr_fix" and target.kind == "pipeline_repair":
                if (
                    not self.offline
                    and job.event.pipeline_id
                    and callable(getattr(self.api, "failed_jobs", None))
                ):
                    try:
                        report["failure_classification"] = classify_pipeline(
                            self.api, project.id, job.event.pipeline_id
                        ).to_dict()
                    except Exception:
                        log.warning("Could not classify failed pipeline for job %s", job.id)
                review = collect_current_review(
                    self.api,
                    project,
                    target.mr_iid,
                    job.event.pipeline_id,
                    target.source_sha,
                    secrets=self.settings.secrets,
                )
                report["current_review"] = review.evidence
            prefetched_context = self._prefetch_context(
                job, project, target, failed_observations=observations
            )
            completed = self.runs.execute(
                job,
                target,
                slot,
                publish=self.publication.deliver,
                require_profile=True,
                authorization=authorization,
                **({"current_review": review} if review is not None else {}),
                **({"prefetched_context": prefetched_context} if prefetched_context else {}),
            )
            report.update(completed.details)
            summary = completed.output.summary
            report.update(
                {
                    key: value
                    for key, value in asdict(summary).items()
                    if key not in {"outcome", "branch", "commit"}
                }
            )
            report["agent_claim"] = {
                "outcome": summary.outcome,
                "branch": summary.branch,
                "commit": summary.commit,
            }
            report.update(
                {
                    "log_path": str(completed.output.log_path),
                    "peak_memory_mb": completed.output.peak_mb,
                }
            )
            if (
                not target.report_only
                and completed.publication is None
                and summary.outcome in {"prepared", "published"}
            ):
                conclusion = PublicationResult(
                    "needs_human",
                    {"verified": False, "owner": "worker"},
                    "Coding has no admitted worker-controlled publication conclusion; "
                    "legacy fallback is blocked",
                )
            else:
                conclusion = completed.publication or self.publication.conclude(
                    job, target, project, completed.workspace, completed.base, summary
                )
            report["publication"] = conclusion.evidence
            if (
                conclusion.outcome == "published"
                and (report.get("failure_classification") or {}).get("classification")
                == REVIEW_FAILURE
            ):
                report["external_review_pending"] = True
            if conclusion.evidence.get("commit") or conclusion.evidence.get("owner") == "worker":
                self.store.record_observation(job.id, publication_observed=time.time())
            mr = conclusion.evidence.get("merge_request", {})
            if mr.get("verified"):
                report["mr_iid"] = mr["iid"]
                report["gitlab_url"] = mr["url"]
            self._finish(job, conclusion.outcome, report, conclusion.reason)
        except Exception as exc:
            log.exception("Job %s needs human review", job.id)
            if isinstance(exc, AgentRunError):
                report.update(exc.details)
            reason = summary_text(str(exc), 1500, self.settings.secrets)
            outcome = "canceled" if self._stopped(job) else "needs_human"
            self._finish(job, outcome, report, reason)

    def _prefetch_context(
        self, job: Job, project, target: ExecutionTarget, *, failed_observations=None
    ) -> str:
        """Best-effort worker pre-fetch of issue/MR context to save initial MCP round-trips."""
        if self.offline:
            return ""
        try:
            if job.event.kind == "issue_fix":
                issue = self.api.issue(project.id, job.event.iid)
                discussions = (
                    self.api.issue_discussions(project.id, job.event.iid)
                    if callable(getattr(self.api, "issue_discussions", None))
                    else []
                )
                return prepare_issue_briefing(
                    issue, discussions, secrets=self.settings.secrets
                )
            if target.mr_iid:
                mr = self.api.mr(project.id, target.mr_iid)
                failed = failed_observations
                if (
                    failed is None
                    and job.event.pipeline_id
                    and callable(getattr(self.api, "failed_jobs", None))
                ):
                    try:
                        failed = self.api.failed_jobs(project.id, job.event.pipeline_id)
                    except Exception:
                        failed = None
                return prepare_mr_briefing(mr, failed, secrets=self.settings.secrets)
        except Exception:
            log.warning("Could not pre-fetch GitLab context for job %s", job.id)
        return ""

    def _stopped(self, job: Job) -> bool:
        return self.stop.is_set() or self.store.cancel_requested(job.id)

    def _finish(self, job: Job, status: str, report: dict, reason: str = "") -> None:
        self.observation.phase(job, "finalizing")
        if reason:
            report["reason"] = reason
        report["requires_human_review"] = status in {"needs_human", "not_a_code_issue", "canceled"}
        self.store.finish(job, status, report)
        log.info("Job %s finished: %s (%s)", job.id, status, reason)
        if status == "needs_human" and not self.offline:
            try:
                from autofix.auto_recovery import attempt_auto_recovery

                attempt_auto_recovery(
                    self.settings, self.store, self.api, job, status, report, reason
                )
            except Exception:
                log.exception("Auto-recovery evaluation failed for job %s", job.id)

    def _dry_run(self, job: Job, target: ExecutionTarget, slot: int, report: dict) -> None:
        project = self.settings.projects[target.project_id]
        path = self.settings.workspace_dir / f"{project.id}-{project.path.replace('/', '-')}-{slot}"
        text = Runner(self.settings).prompt_for(job, target, path, base="DRY_RUN_NO_CHECKOUT")
        logfile = self.settings.state_dir / "logs" / f"job-{job.id}-dry-run.log"
        logfile.touch(mode=0o600)
        logfile.write_text(text)
        self.observation.register_private_file(job.id, logfile)
        report.update({"eligibility_verified": not self.offline, "prompt_path": str(logfile)})
        self._finish(
            job, "dry_run", report, "No agent, commit, push or pipeline claim was performed"
        )
