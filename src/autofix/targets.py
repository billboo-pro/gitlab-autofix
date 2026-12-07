"""Resolve one authorized execution target without changing its original trigger."""

import re
from dataclasses import asdict, dataclass
from typing import Literal

from autofix.gitlab import GitLab, GitLabError
from autofix.models import Identity, Job, Project
from autofix.rules import issue_ready

TargetKind = Literal["pipeline_report", "pipeline_repair", "issue_new", "issue_existing"]


@dataclass(frozen=True)
class ExecutionTarget:
    project_id: int
    branch: str
    target_branch: str
    kind: TargetKind
    source_sha: str = ""
    mr_iid: int | None = None
    pipeline_status: str = ""
    pipeline_current: bool | None = None
    base_branch_sha: str = ""
    source_branch_exists: bool | None = None
    issue_iid: int | None = None

    @property
    def report_only(self) -> bool:
        return self.kind == "pipeline_report"

    @property
    def create_mr(self) -> bool:
        return self.kind == "issue_new"

    @property
    def repair_resource(self) -> str | None:
        if self.mr_iid and not self.report_only:
            return f"mr:{self.project_id}:{self.mr_iid}"
        if self.kind == "issue_new" and self.issue_iid:
            return f"issue:{self.project_id}:{self.issue_iid}"
        return None

    def budget_resource(self, issue_iid: int | None = None) -> str | None:
        if self.repair_resource:
            return self.repair_resource
        if self.kind == "issue_new" and issue_iid:
            return f"issue:{self.project_id}:{issue_iid}"
        return None

    @property
    def branch_key(self) -> str:
        return f"{self.project_id}:{self.branch}"

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class TargetDecision:
    target: ExecutionTarget | None = None
    outcome: str = "skipped"
    reason: str = ""


def eligible_mr(mr: dict, project_id: int, owner_id: int) -> bool:
    return (
        mr.get("state") == "opened"
        and int(mr.get("project_id", project_id)) == project_id
        and int(mr.get("author", {}).get("id", 0)) == owner_id
        and int(mr.get("source_project_id", project_id)) == project_id
        and bool(mr.get("source_branch"))
    )


class TargetResolver:
    def __init__(self, api: GitLab, owner: Identity, *, observe=None):
        self.api = api
        self.owner = owner
        self.observe = observe

    def _project_owner(self, project: Project) -> Identity:
        return Identity(project.automation_owner_id or self.owner.id, self.owner.username)

    def resolve(self, job: Job, project: Project) -> TargetDecision:
        return (
            self._issue(job, project)
            if job.event.kind == "issue_fix"
            else self._pipeline(job, project)
        )

    def _pipeline(self, job: Job, project: Project) -> TargetDecision:
        event = job.event
        mr = self.api.mr(project.id, event.iid)
        if self.observe:
            self.observe(job, project, mr)
        if not eligible_mr(mr, project.id, self._project_owner(project).id):
            return TargetDecision(reason="MR is closed, foreign, forked or not owned by you")
        pipeline = self.api.pipeline(project.id, event.pipeline_id)
        status = pipeline.get("status")
        if pipeline.get("source") != "merge_request_event" or status not in {
            "success",
            "failed",
            "canceled",
        }:
            return TargetDecision(reason="Pipeline is not a supported terminal MR event")
        if event.sha and event.sha != pipeline.get("sha"):
            return TargetDecision(reason="Webhook and API pipeline SHA do not match")
        if self.api.pipeline_has_running_jobs(project.id, event.pipeline_id):
            return TargetDecision(
                reason="Individual pipeline jobs are still running; ID not claimed"
            )
        source_sha = (mr.get("diff_refs") or {}).get("head_sha") or mr.get("sha", "")
        pipelines = self.api.mr_pipelines(project.id, event.iid)
        latest = max(pipelines, key=lambda item: int(item["id"])) if pipelines else None
        current = bool(latest and int(latest["id"]) == event.pipeline_id)
        current = current and self.api.pipeline_covers_head(project, pipeline, source_sha)
        return TargetDecision(
            ExecutionTarget(
                project.id,
                mr["source_branch"],
                mr.get("target_branch", project.default_branch),
                "pipeline_report" if status == "success" or not current else "pipeline_repair",
                source_sha,
                event.iid,
                status,
                current,
            )
        )

    def _issue(self, job: Job, project: Project) -> TargetDecision:
        event = job.event
        owner = self._project_owner(project)
        issue = self.api.issue(project.id, event.iid)
        if self.observe:
            self.observe(job, project, issue)
        if not issue_ready(issue, owner, project.issue_label):
            return TargetDecision(
                reason=(
                    "Issue is no longer open, assigned to you and labelled "
                    f"{project.issue_label}"
                )
            )
        found = self.api.existing_issue_mrs(project.id, event.branch)
        found += self.api.issue_open_mrs(project.id, event.iid)
        unique = {(int(mr.get("project_id", project.id)), int(mr["iid"])): mr for mr in found}
        if unique:
            eligible = [mr for mr in unique.values() if eligible_mr(mr, project.id, owner.id)]
            if len(unique) != 1 or len(eligible) != 1:
                return TargetDecision(
                    outcome="needs_human",
                    reason="Existing issue MRs are ambiguous or not owned by you",
                )
            mr = self.api.mr(project.id, int(eligible[0]["iid"]))
            if not eligible_mr(mr, project.id, owner.id):
                return TargetDecision(
                    outcome="needs_human", reason="The selected existing MR is no longer eligible"
                )
            mr_target = mr.get("target_branch", project.default_branch)
            if event.target_branch and mr_target != event.target_branch:
                return TargetDecision(
                    outcome="needs_human",
                    reason=(
                        f"Existing open MR !{mr['iid']} targets '{mr_target}', "
                        f"not requested '{event.target_branch}'"
                    ),
                )
            return TargetDecision(
                ExecutionTarget(
                    project.id,
                    mr["source_branch"],
                    mr_target,
                    "issue_existing",
                    (mr.get("diff_refs") or {}).get("head_sha") or mr.get("sha", ""),
                    int(mr["iid"]),
                )
            )
        if self.api.branch_exists(project.id, event.branch):
            return TargetDecision(
                outcome="needs_human",
                reason="Issue branch exists without an unambiguous eligible MR; refusing overwrite",
            )
        desired_target = event.target_branch or project.default_branch
        try:
            base = self.api.branch(project.id, desired_target).get("commit", {}).get("id", "")
        except GitLabError as exc:
            if exc.status == 404:
                return TargetDecision(
                    outcome="needs_human",
                    reason=f"Requested target branch '{desired_target}' does not exist in GitLab",
                )
            raise
        if not isinstance(base, str) or not re.fullmatch(r"[a-f0-9]{40}", base):
            return TargetDecision(
                outcome="needs_human",
                reason="New issue branch has no observed target-base authority",
            )
        return TargetDecision(
            ExecutionTarget(
                project.id,
                event.branch,
                desired_target,
                "issue_new",
                base_branch_sha=base,
                source_branch_exists=False,
                issue_iid=event.iid,
            )
        )
