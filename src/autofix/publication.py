"""Publication is one conclusion from local Git, remote commits and current MR authority."""

import time
import uuid
from dataclasses import dataclass, replace
from pathlib import Path

from autofix.automation import AutomationError
from autofix.gitlab import GitLab, GitLabError
from autofix.models import AgentResult, Identity, Job, Project
from autofix.publication_guard import assert_publication_hook, publication_hook
from autofix.repair_checks import CheckedCandidate, RepairError
from autofix.rules import issue_ready
from autofix.targets import ExecutionTarget, TargetResolver, eligible_mr
from autofix.workspaces import WorkspaceError, git, safe_environment


@dataclass(frozen=True)
class PublicationResult:
    outcome: str
    evidence: dict
    reason: str = ""


class PublicationVerifier:
    def __init__(
        self, api: GitLab, owner: Identity, *, observation=None, automation=None, git_command=None
    ):
        self.api = api
        self.owner = owner
        self.observation = observation
        self.automation = automation
        self._git = git_command or git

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
            if self.automation is None:
                raise AutomationError(
                    "automation_held", "Worker publication has no admitted automation authority"
                )
            self.automation.require_execution(
                job, target, authorization=getattr(checked, "authorization", None)
            )
            if claim.outcome != "prepared" or target.report_only:
                raise RepairError("Worker publication requires an authorized prepared candidate")
            if target.branch == project.default_branch or target.branch == target.target_branch:
                raise RepairError("Worker publication cannot deliver to a default/target branch")
            if self.automation.requires_failed_jobs():
                current = TargetResolver(self.api, self.owner).resolve(job, project).target
                if current != target or current.pipeline_status != "failed":
                    raise RepairError("Failed pipeline authority changed before publication")
                self.automation.require_failed_jobs(
                    job,
                    current,
                    getattr(checked, "authorization", None),
                    self.api.failed_jobs(project.id, job.event.pipeline_id),
                )
            checked.assert_current(job, target, workspace, base)
            if stop.is_set():
                raise RepairError("Canceled before worker-controlled publication")
            if getattr(checked, "authorization", None) is not None:
                current_owner = self.api.identity()
                if type(current_owner.id) is not int or current_owner.id != self.owner.id:
                    raise RepairError("Automation Owner identity changed before publication")
            if target.create_mr:
                if getattr(checked, "authorization", None) is None:
                    raise RepairError("New issue delivery requires standing authorization")
                if (
                    self.api.branch_exists(project.id, target.branch)
                    or self.api.existing_issue_mrs(project.id, target.branch)
                    or self.api.issue_open_mrs(project.id, job.event.iid)
                ):
                    raise RepairError("New issue branch/MR authority changed before publication")
                if (
                    target.source_branch_exists is not False
                    or self.api.branch(project.id, target.target_branch).get("commit", {}).get("id")
                    != base
                ):
                    raise RepairError("New issue target-base authority changed before publication")
            else:
                mr = self.api.mr(project.id, target.mr_iid)
                if (
                    not eligible_mr(mr, project.id, self.owner.id)
                    or mr.get("iid") != target.mr_iid
                    or self._mr_head(mr) != base
                    or mr.get("source_branch") != target.branch
                    or mr.get("target_branch") != target.target_branch
                ):
                    raise RepairError(
                        "MR eligibility or branch authority changed before publication"
                    )
            if job.event.kind == "issue_fix" and not issue_ready(
                self.api.issue(project.id, job.event.iid), self.owner
            ):
                raise RepairError("Originating issue eligibility changed before publication")
            if target.kind == "issue_existing":
                related = self.api.existing_issue_mrs(project.id, job.event.branch)
                related += self.api.issue_open_mrs(project.id, job.event.iid)
                identities = {(mr.get("project_id"), mr.get("iid")) for mr in related}
                if identities != {(project.id, target.mr_iid)}:
                    raise RepairError("Originating issue MR association changed before publication")
            if (
                not target.create_mr
                and self.api.branch(project.id, target.branch).get("commit", {}).get("id") != base
            ):
                raise RepairError("Remote source branch advanced; worker push refused")
            if getattr(checked, "authorization", None) is not None:
                metadata = self.api.project(project)
                if metadata.get("default_branch") != project.default_branch:
                    raise RepairError("Project default-branch authority changed")
                if (
                    not target.create_mr
                    and self.api.branch(project.id, target.branch).get("protected") is not False
                ):
                    raise RepairError("Protected/unknown source branch cannot be published")
                if (
                    target.create_mr
                    and self.api.branch_protected(project.id, target.branch) is not False
                ):
                    raise RepairError("New source branch protection is present or unverified")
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
            with self.automation.effect(job, "publication", target=target) as permit:
                if stop.is_set():
                    permit.complete(reason="not_started")
                    raise RepairError("Canceled before admitted worker push")
                hook = publication_hook(
                    self.automation.store.path.parent / "publication-guards" / uuid.uuid4().hex,
                    remote=remote,
                    branch=target.branch,
                    candidate=checked.revision.commit,
                    expected=None if target.create_mr else base,
                )
                assert_publication_hook(
                    hook, remote=remote, branch=target.branch, candidate=checked.revision.commit
                )
                self._git(
                    workspace,
                    "-c",
                    f"core.hooksPath={hook}",
                    "push",
                    "--",
                    remote,
                    f"{checked.revision.commit}:refs/heads/{target.branch}",
                    env=env,
                )
                observed_head = (
                    self.api.branch(project.id, target.branch).get("commit", {}).get("id")
                )
                if observed_head != checked.revision.commit:
                    raise RepairError(
                        "Delivered branch revision could not be independently observed"
                    )
                evidence["push"] = {"verified": True, "remote_commit": observed_head}
                evidence["commit"] = checked.revision.commit
                checked.assert_current(job, target, workspace, base)
                created_mr_iid = None
                if target.create_mr:
                    if self.api.existing_issue_mrs(
                        project.id, target.branch
                    ) or self.api.issue_open_mrs(project.id, job.event.iid):
                        raise RepairError(
                            "A competing issue MR appeared after branch delivery; "
                            "preserved for reconciliation"
                        )
                    if not issue_ready(self.api.issue(project.id, job.event.iid), self.owner):
                        raise RepairError(
                            "Issue authority changed after branch delivery; no MR created"
                        )
                    if (
                        self.api.branch(project.id, target.target_branch)
                        .get("commit", {})
                        .get("id")
                        != base
                    ):
                        raise RepairError(
                            "Target-base authority changed after branch delivery; no MR created"
                        )
                    current_owner = self.api.identity()
                    if type(current_owner.id) is not int or current_owner.id != self.owner.id:
                        raise RepairError(
                            "Automation Owner changed after branch delivery; no MR created"
                        )
                    if self.api.project(project).get("default_branch") != project.default_branch:
                        raise RepairError(
                            "Project default branch changed after delivery; no MR created"
                        )
                    if self.api.branch_protected(project.id, target.branch) is not False:
                        raise RepairError(
                            "Source branch protection changed after delivery; no MR created"
                        )
                    created = self.api.create_worker_mr(
                        project,
                        source_branch=target.branch,
                        target_branch=target.target_branch,
                        issue_iid=job.event.iid,
                        candidate=checked.revision.commit,
                    )
                    if (
                        not isinstance(created, dict)
                        or type(created.get("iid")) is not int
                        or not 1 <= created["iid"] < 2**63
                        or created.get("project_id") != project.id
                        or created.get("source_project_id") != project.id
                        or not isinstance(created.get("author"), dict)
                        or created["author"].get("id") != self.owner.id
                        or created.get("state") != "opened"
                        or created.get("source_branch") != target.branch
                        or created.get("target_branch") != target.target_branch
                    ):
                        raise RepairError(
                            "Worker MR creation returned unexpected authority; reconcile delivery"
                        )
                    created_mr_iid = created["iid"]
                    evidence["merge_request"].update({"iid": created_mr_iid, "state": "opened"})
                result = self.conclude(
                    job,
                    target,
                    project,
                    workspace,
                    base,
                    replace(claim, outcome="published"),
                    created_mr_iid=created_mr_iid,
                )
                permit.complete(
                    known=result.evidence["verified"],
                    reason="publication_verified"
                    if result.evidence["verified"]
                    else "publication_uncertain",
                )
            result.evidence["owner"] = "worker"
            if stop.is_set():
                return PublicationResult(
                    "canceled",
                    result.evidence,
                    "Canceled after delivery; observed publication is preserved",
                )
            return result
        except (AutomationError, RepairError, GitLabError, WorkspaceError, OSError) as exc:
            return PublicationResult("needs_human", evidence, str(exc))
        except (AttributeError, KeyError, TypeError, ValueError):
            return PublicationResult(
                "needs_human",
                evidence,
                "Publication authority observation is malformed; reconcile retained effects",
            )

    def conclude(
        self,
        job: Job,
        target: ExecutionTarget,
        project: Project,
        workspace: Path,
        base: str,
        claim: AgentResult,
        *,
        created_mr_iid: int | None = None,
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
            head = self._git(workspace, "rev-parse", "HEAD", env=env)
            evidence["commit"] = head
            push = evidence["push"]
            push["local_commit"] = head
            if self._git(workspace, "branch", "--show-current", env=env) != target.branch:
                return PublicationResult(
                    "needs_human", evidence, "Source branch changed; push not verified"
                )
            if self._git(workspace, "status", "--porcelain", env=env):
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
            if target.kind == "issue_existing":
                related = self.api.existing_issue_mrs(project.id, job.event.branch)
                related += self.api.issue_open_mrs(project.id, job.event.iid)
                if {(mr.get("project_id"), mr.get("iid")) for mr in related} != {
                    (project.id, target.mr_iid)
                }:
                    return PublicationResult(
                        "needs_human",
                        evidence,
                        "Originating issue MR association changed after delivery",
                    )
            if target.create_mr:
                related = self.api.existing_issue_mrs(project.id, target.branch)
                related += self.api.issue_open_mrs(project.id, job.event.iid)
                unique = {(mr.get("project_id"), mr.get("iid")): mr for mr in related}
                candidates = [
                    mr
                    for mr in unique.values()
                    if eligible_mr(mr, project.id, self.owner.id)
                    and mr.get("source_branch") == target.branch
                    and mr.get("target_branch") == target.target_branch
                ]
                if len(unique) != 1 or len(candidates) != 1:
                    return PublicationResult(
                        "needs_human",
                        evidence,
                        "The required new MR could not be uniquely verified",
                    )
                mr_iid = int(candidates[0]["iid"])
                if created_mr_iid is not None and mr_iid != created_mr_iid:
                    return PublicationResult(
                        "needs_human",
                        evidence,
                        "Observed new MR differs from the admitted creation identity",
                    )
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
                or mr.get("iid") != mr_iid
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
        except (AttributeError, KeyError, TypeError, ValueError):
            return PublicationResult(
                "needs_human",
                evidence,
                "Publication observation is malformed; reconcile retained effects",
            )
