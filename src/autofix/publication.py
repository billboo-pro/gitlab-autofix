"""Publication is one conclusion from local Git, remote commits and current MR authority."""

import time
from dataclasses import dataclass, replace
from pathlib import Path

from autofix.gitlab import GitLab, GitLabError
from autofix.models import AgentResult, Identity, Job, Project
from autofix.repair_checks import CheckedCandidate, RepairError
from autofix.rules import issue_ready
from autofix.targets import ExecutionTarget, eligible_mr
from autofix.workspaces import WorkspaceError, git, safe_environment


@dataclass(frozen=True)
class PublicationResult:
    outcome: str
    evidence: dict
    reason: str = ""


class PublicationVerifier:
    def __init__(self, api: GitLab, owner: Identity, *, observation=None):
        self.api = api
        self.owner = owner
        self.observation = observation

    @staticmethod
    def _mr_head(mr: dict) -> str:
        return (mr.get("diff_refs") or {}).get("head_sha") or str(mr.get("sha", ""))

    def _mr_after_push(
        self, project_id: int, mr_iid: int, head: str, attempts: int = 6, delay: float = 2.0
    ) -> dict:
        """Read the MR, allowing for GitLab's asynchronous head refresh after a push.

        `diff_refs`/`sha` are updated by a background job, not by the push
        itself, so a read taken immediately after `git push` can still report
        the previous head. That is a propagation lag, not contradictory
        evidence: the branch (already verified above) is authoritative, and the
        MR catches up within a few seconds. Retry briefly instead of failing a
        successful publication; if it never catches up, the caller still fails
        closed on the mismatch.
        """
        mr = self.api.mr(project_id, mr_iid)
        for _ in range(max(0, attempts - 1)):
            if self._mr_head(mr) == head:
                return mr
            time.sleep(delay)
            mr = self.api.mr(project_id, mr_iid)
        return mr

    def deliver(
        self,
        job: Job,
        target: ExecutionTarget,
        project: Project,
        workspace: Path,
        base: str,
        claim: AgentResult,
        checked: CheckedCandidate,
        stop,
        marker: str,
    ) -> PublicationResult:
        evidence = {
            "verified": False,
            "owner": "worker",
            "branch": target.branch,
            "push": {"verified": False},
            "merge_request": {"verified": False},
        }
        try:
            if claim.outcome != "prepared" or target.report_only or target.create_mr:
                raise RepairError("Worker publication requires an authorized existing-MR candidate")
            checked.assert_current(job, target, workspace, base)
            if stop.is_set():
                raise RepairError("Canceled before worker-controlled publication")
            mr = self.api.mr(project.id, target.mr_iid)
            if (
                not eligible_mr(mr, project.id, self.owner.id)
                or mr.get("source_branch") != target.branch
                or mr.get("target_branch") != target.target_branch
            ):
                raise RepairError("MR eligibility or branch authority changed before publication")
            if job.event.kind == "issue_fix" and not issue_ready(
                self.api.issue(project.id, job.event.iid), self.owner
            ):
                raise RepairError("Originating issue eligibility changed before publication")
            if self.api.branch(project.id, target.branch).get("commit", {}).get("id") != base:
                raise RepairError("Remote source branch advanced; worker push refused")
            remote = self.api.validate_clone_url(
                project.clone_url or self.api.project(project)["ssh_url_to_repo"], project
            )
            checked.assert_current(job, target, workspace, base)
            if stop.is_set():
                raise RepairError("Canceled before worker push")
            env = safe_environment()
            env["AUTOFIX_JOB_ID"] = marker
            if self.observation:
                self.observation.phase(job, "publishing")
            git(
                workspace,
                "-c",
                "core.hooksPath=/dev/null",
                "push",
                "--",
                remote,
                f"{checked.revision.commit}:refs/heads/{target.branch}",
                env=env,
            )
            result = self.conclude(
                job, target, project, workspace, base, replace(claim, outcome="published")
            )
            result.evidence["owner"] = "worker"
            if stop.is_set():
                return PublicationResult(
                    "canceled",
                    result.evidence,
                    "Canceled after delivery; observed publication is preserved",
                )
            return result
        except (RepairError, GitLabError, WorkspaceError, OSError) as exc:
            return PublicationResult("needs_human", evidence, str(exc))

    def conclude(
        self,
        job: Job,
        target: ExecutionTarget,
        project: Project,
        workspace: Path,
        base: str,
        claim: AgentResult,
    ) -> PublicationResult:
        evidence = {
            "verified": False,
            "branch": target.branch,
            "push": {"verified": False},
            "merge_request": {"verified": False},
        }
        if target.report_only:
            if claim.outcome == "published":
                return PublicationResult(
                    "needs_human", evidence, "Report-only agent claimed an unauthorized publication"
                )
            return PublicationResult(claim.outcome, evidence)
        if claim.outcome != "published":
            if claim.outcome == "prepared":
                return PublicationResult(
                    "needs_human",
                    evidence,
                    "Prepared repair has no worker-owned publication conclusion",
                )
            return PublicationResult(claim.outcome, evidence)
        if self.observation:
            self.observation.phase(job, "verifying_publication")
        try:
            env = safe_environment()
            head = git(workspace, "rev-parse", "HEAD", env=env)
            evidence["commit"] = head
            push = evidence["push"]
            push["local_commit"] = head
            if git(workspace, "branch", "--show-current", env=env) != target.branch:
                return PublicationResult(
                    "needs_human", evidence, "Source branch changed; push not verified"
                )
            if git(workspace, "status", "--porcelain", env=env):
                return PublicationResult(
                    "needs_human", evidence, "Uncommitted changes remain; push not verified"
                )
            if head == base:
                return PublicationResult(
                    "needs_human", evidence, "No new commit; push not verified"
                )
            remote = self.api.branch(project.id, target.branch)
            push["remote_commit"] = str(remote.get("commit", {}).get("id", ""))
            if push["remote_commit"] != head:
                return PublicationResult(
                    "needs_human", evidence, "Remote branch does not match local HEAD"
                )
            push["verified"] = True

            if job.event.kind == "issue_fix":
                if not issue_ready(self.api.issue(project.id, job.event.iid), self.owner):
                    return PublicationResult(
                        "needs_human",
                        evidence,
                        "Issue eligibility was withdrawn before publication verification",
                    )
            mr_iid = target.mr_iid
            if target.create_mr:
                candidates = [
                    mr
                    for mr in self.api.existing_issue_mrs(project.id, target.branch)
                    if eligible_mr(mr, project.id, self.owner.id)
                    and mr.get("source_branch") == target.branch
                    and mr.get("target_branch") == target.target_branch
                ]
                if len(candidates) != 1:
                    return PublicationResult(
                        "needs_human",
                        evidence,
                        "The required new MR could not be uniquely verified",
                    )
                mr_iid = int(candidates[0]["iid"])
            if mr_iid is None:
                return PublicationResult(
                    "needs_human", evidence, "Publication has no required MR identity"
                )
            mr = self._mr_after_push(project.id, mr_iid, head)
            mr_evidence = evidence["merge_request"]
            mr_evidence.update(
                {
                    "iid": mr_iid,
                    "state": mr.get("state"),
                    "url": self.api.link(project, "mr_fix", mr_iid),
                }
            )
            if (
                not eligible_mr(mr, project.id, self.owner.id)
                or mr.get("source_branch") != target.branch
                or mr.get("target_branch") != target.target_branch
            ):
                return PublicationResult(
                    "needs_human",
                    evidence,
                    "The required MR is closed, foreign or targets a different branch",
                )
            # GitLab's MR head can briefly lag the branch; do not certify contradictory evidence.
            mr_head = self._mr_head(mr)
            if mr_head != head:
                return PublicationResult(
                    "needs_human",
                    evidence,
                    "MR source revision does not match the published commit",
                )
            mr_evidence["verified"] = True
            evidence["verified"] = True
            return PublicationResult("published", evidence)
        except (GitLabError, WorkspaceError, OSError) as exc:
            return PublicationResult("needs_human", evidence, str(exc))
