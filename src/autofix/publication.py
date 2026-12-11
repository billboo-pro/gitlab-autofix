"""Publication is one conclusion from local Git, remote commits and current MR authority."""

import re
import time
import uuid
from dataclasses import dataclass, replace
from pathlib import Path

from autofix.automation import AutomationError
from autofix.evidence_pack import ValidatedEvidencePack
from autofix.gitlab import GitLab, GitLabError
from autofix.models import AgentResult, Identity, Job, Project
from autofix.publication_guard import assert_publication_hook, publication_hook
from autofix.repair_checks import CheckedCandidate, RepairError
from autofix.rules import issue_ready, label_names
from autofix.targets import ExecutionTarget, TargetResolver, eligible_mr
from autofix.text import summary_text
from autofix.workspaces import WorkspaceError, git, safe_environment

CC_PREFIX = re.compile(
    r"^(feat|fix|ci|test|refactor|perf|docs|chore|build)(?:\(([A-Za-z0-9_./-]+)\))?!?:\s*(.+)$",
    re.IGNORECASE,
)
AREA_TITLE_PREFIX = re.compile(
    r"^(web|mobile|pwa|api|worker|server|backend|frontend|webhooks|service[-\s]?desk|symphonyai|igris|admin|auth|ci|docs)\s*:\s*(.+)$",
    re.IGNORECASE,
)
SCOPE_TOKEN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
PRIVATE_PATH = re.compile(r"(?<![:/\w])/(?:home|tmp|etc|var|run|mnt|root)/[^\s\"'<>]+")
PRIORITY_SCOPES = (
    "web",
    "mobile",
    "pwa",
    "api",
    "worker",
    "server",
    "backend",
    "frontend",
    "webhooks",
    "service-desk",
    "symphonyai",
    "igris",
    "admin",
    "auth",
    "messaging",
    "notifications",
    "persistence",
    "contracts",
    "ci",
    "docs",
)
META_LABELS = frozenset(
    {
        "ready-for-agent",
        "enhancement",
        "feature",
        "feat",
        "bug",
        "fix",
        "regression",
        "hotfix",
        "defect",
        "design",
        "ui",
        "ux",
        "chore",
        "refactor",
        "test",
        "tests",
    }
)
BUG_LABELS = frozenset({"bug", "fix", "regression", "hotfix", "defect"})
FEAT_LABELS = frozenset({"enhancement", "feature", "feat"})
FEAT_WORDS = re.compile(
    r"^(?:add|implement|introduce|revamp|support|allow|enable|create|build|ship|expose)\b",
    re.IGNORECASE,
)


def _clean_mr_text(value: str, limit: int, secrets: tuple[str, ...] = ()) -> str:
    cleaned = summary_text(value or "", limit=limit, secrets=secrets)
    cleaned = PRIVATE_PATH.sub("[private path]", cleaned)
    return re.sub(r"(?<!\w)@([A-Za-z0-9_.-]+)", r"`@\1`", cleaned)


def _infer_scope_from_files(changed_files: list[str] | tuple[str, ...]) -> str:
    scopes = []
    for raw in changed_files:
        parts = [part for part in raw.strip("/").split("/") if part]
        if len(parts) >= 2 and parts[0] == "apps" and SCOPE_TOKEN.fullmatch(parts[1].lower()):
            scopes.append(parts[1].lower())
        elif len(parts) >= 2 and parts[0] == "packages" and SCOPE_TOKEN.fullmatch(parts[1].lower()):
            if parts[1].lower() not in {"testing", "test-assert"}:
                scopes.append(parts[1].lower())
        elif parts and parts[0] in {
            "backend",
            "frontend",
            "otelcol",
            "lidar",
            "mobile",
            "docs",
            "scripts",
        }:
            scopes.append(parts[0])
    for preferred in ("web", "mobile", "api", "worker", "backend", "frontend", "otelcol"):
        if preferred in scopes:
            return preferred
    return scopes[0] if scopes else ""


def _infer_scope(
    labels: set[str], commit_scope: str, changed_files: list[str] | tuple[str, ...]
) -> str:
    normalized = {label.strip().lower() for label in labels if isinstance(label, str)}
    for candidate in PRIORITY_SCOPES:
        if candidate in normalized:
            return candidate
    custom = sorted(
        label
        for label in normalized
        if SCOPE_TOKEN.fullmatch(label)
        and label not in META_LABELS
        and not label.startswith(("wayfinder", "priority", "severity", "status", "type"))
    )
    if custom:
        return custom[0]
    if commit_scope and SCOPE_TOKEN.fullmatch(commit_scope.lower()):
        return commit_scope.lower()
    return _infer_scope_from_files(changed_files)


def _lowercase_lead(summary: str) -> str:
    if len(summary) >= 2 and summary[0].isupper() and summary[1].islower():
        return summary[0].lower() + summary[1:]
    return summary


def format_mr_title(
    *,
    issue_iid: int,
    issue: dict | None = None,
    commit_subject: str = "",
    changed_files: list[str] | tuple[str, ...] = (),
    secrets: tuple[str, ...] = (),
) -> str:
    issue = issue or {}
    labels = label_names(issue.get("labels", []))
    raw_issue_title = (
        _clean_mr_text(str(issue.get("title") or ""), 300, secrets)
        .replace("`", "")
        .replace("@", "")
    )
    raw_commit = (
        _clean_mr_text(commit_subject or "", 300, secrets).replace("`", "").replace("@", "")
    )
    suffix_re = re.compile(rf"(?:\s*-\s*|\s+)?\(#{issue_iid}\)\s*$")
    raw_issue_title = suffix_re.sub("", raw_issue_title).strip()
    raw_commit = suffix_re.sub("", raw_commit).strip()

    commit_match = CC_PREFIX.match(raw_commit)
    commit_type = commit_match.group(1).lower() if commit_match else ""
    commit_scope = (commit_match.group(2) or "").lower() if commit_match else ""

    cc_match = CC_PREFIX.match(raw_issue_title)
    if cc_match:
        cc_type = cc_match.group(1).lower()
        scope = (cc_match.group(2) or "").lower() or _infer_scope(
            labels, commit_scope, changed_files
        )
        summary = cc_match.group(3).strip()
    else:
        area_match = AREA_TITLE_PREFIX.match(raw_issue_title)
        area_scope = ""
        if area_match:
            area_scope = re.sub(r"\s+", "-", area_match.group(1).strip().lower())
            summary = area_match.group(2).strip()
        else:
            summary = raw_issue_title
        if not summary and commit_match:
            summary = commit_match.group(3).strip()
        summary = _lowercase_lead(summary) if summary else "resolve issue"

        lowered_labels = {label.strip().lower() for label in labels if isinstance(label, str)}
        if lowered_labels & BUG_LABELS:
            cc_type = "fix"
        elif lowered_labels & FEAT_LABELS:
            cc_type = "feat"
        elif commit_type in {"feat", "fix"}:
            cc_type = commit_type
        elif FEAT_WORDS.match(summary):
            cc_type = "feat"
        else:
            cc_type = "fix"
        scope = area_scope or _infer_scope(labels, commit_scope, changed_files)

    prefix = f"{cc_type}({scope}): " if scope else f"{cc_type}: "
    suffix = f" (#{issue_iid})"
    budget = 255 - len(prefix) - len(suffix)
    if len(summary) > budget:
        summary = summary[: max(1, budget - 1)].rstrip() + "…"
    return f"{prefix}{summary}{suffix}"


def _table_cell(value: str, limit: int, secrets: tuple[str, ...] = ()) -> str:
    return _clean_mr_text(value, limit, secrets).replace("|", r"\|")


def format_mr_description(
    *,
    issue_iid: int,
    candidate: str,
    branch: str = "",
    claim: AgentResult | None = None,
    checks: tuple[dict, ...] | list[dict] = (),
    evidence_pack: ValidatedEvidencePack | None = None,
    uploaded_files: dict[str, dict] | None = None,
    secrets: tuple[str, ...] = (),
) -> str:
    sections = [f"Closes #{issue_iid}", "", "## Summary", ""]
    summary_parts = []
    if claim is not None:
        for field in (claim.root_cause, claim.fix_applied):
            cleaned = _clean_mr_text(field, 1200, secrets)
            if cleaned and cleaned not in summary_parts:
                summary_parts.append(cleaned)
    if summary_parts:
        sections.append("\n\n".join(summary_parts))
    else:
        sections.append(f"Prepared delivery for issue #{issue_iid}.")

    if evidence_pack is not None and evidence_pack.claims:
        uploads = uploaded_files or {}
        seed_label = _table_cell(evidence_pack.seed, 120, secrets) or "seeded fixtures"
        branch_part = f"branch `{branch}` @ `{candidate[:12]}`" if branch else f"`{candidate[:12]}`"
        sections.extend(
            [
                "",
                "## Evidence (level 4–5, compose stack)",
                "",
                f"**Build identity**: {branch_part}; compose stack `http://127.0.0.1:3000` "
                f"({seed_label}, seeded fixtures only).",
                "",
                "| Claim | Result | Level | Record |",
                "|---|---|---|---|",
            ]
        )
        for item in evidence_pack.claims[:32]:
            claim_col = _table_cell(item.claim, 300, secrets)
            result_col = _table_cell(item.result, 32, secrets) or "PASS"
            level_col = _table_cell(item.level, 16, secrets) or "5"
            media_links = [uploads[fname]["markdown"] for fname in item.files if fname in uploads]
            record_prose = _table_cell(item.record, 400, secrets)
            if media_links and record_prose:
                record_col = f"{' · '.join(media_links)} · {record_prose}"
            elif media_links:
                record_col = " · ".join(media_links)
            else:
                record_col = record_prose or "verified"
            sections.append(f"| {claim_col} | {result_col} | {level_col} | {record_col} |")

    sections.extend(["", "## Verification", "", f"- Worker-verified candidate: `{candidate}`"])
    for check in checks[:32]:
        if not isinstance(check, dict):
            continue
        kind = check.get("kind", "check")
        path = check.get("path") or ("pnpm migrate" if kind == "migration" else "")
        cases = check.get("executed_cases", check.get("cases"))
        exit_code = check.get("exit", check.get("exit_code", 0))
        detail = f"{cases} cases, exit {exit_code}" if cases is not None else f"exit {exit_code}"
        label = f"`{kind}` `{path}`" if path else f"`{kind}`"
        sections.append(f"- {label}: passed ({detail})")
    if claim is not None and claim.verification:
        notes = _clean_mr_text(claim.verification, 1200, secrets)
        if notes:
            sections.append(f"- Agent verification summary: {notes}")
    return "\n".join(sections)


@dataclass(frozen=True)
class PublicationResult:
    outcome: str
    evidence: dict
    reason: str = ""


class PublicationVerifier:
    def __init__(
        self,
        api: GitLab,
        owner: Identity,
        *,
        observation=None,
        automation=None,
        git_command=None,
        secrets: tuple[str, ...] = (),
    ):
        self.api = api
        self.owner = owner
        self.observation = observation
        self.automation = automation
        self._git = git_command or git
        self.secrets = secrets + ((api.token,) if getattr(api, "token", "") else ())

    def _project_owner(self, project: Project) -> Identity:
        return Identity(project.automation_owner_id or self.owner.id, self.owner.username)

    @staticmethod
    def _mr_head(mr: dict) -> str:
        return (mr.get("diff_refs") or {}).get("head_sha") or str(mr.get("sha", ""))

    def _mr_after_push(
        self, project_id: int, mr_iid: int, head: str, attempts: int = 10, delay: float = 3.0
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

    def _target_base_still_valid(
        self,
        workspace: Path,
        target_branch: str,
        base: str,
        candidate: str,
        current_head: object,
        env: dict[str, str],
    ) -> bool:
        """Allow fast-forward target advancement for issue_new while refusing rewrites."""
        if not isinstance(current_head, str) or not re.fullmatch(r"[a-f0-9]{40}", current_head):
            return False
        if current_head == base:
            return True
        if current_head == candidate:
            return False
        try:
            self._git(
                workspace,
                "fetch",
                "--no-tags",
                "origin",
                target_branch,
                env=env,
                timeout=120,
            )
            self._git(
                workspace,
                "merge-base",
                "--is-ancestor",
                base,
                current_head,
                env=env,
            )
            return True
        except WorkspaceError:
            return False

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
        *,
        evidence_pack: ValidatedEvidencePack | None = None,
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
            authorization_bound = getattr(checked, "authorization", None)
            if target.kind == "pipeline_repair" and (
                self.automation.requires_failed_jobs(project.id)
                or bool(getattr(authorization_bound, "failed_jobs", ()))
            ):
                current = TargetResolver(self.api, self.owner).resolve(job, project).target
                if current != target or current.pipeline_status != "failed":
                    raise RepairError("Failed pipeline authority changed before publication")
                self.automation.require_failed_jobs(
                    job,
                    current,
                    authorization_bound,
                    self.api.failed_jobs(project.id, job.event.pipeline_id),
                )
            checked.assert_current(job, target, workspace, base)
            if stop.is_set():
                raise RepairError("Canceled before worker-controlled publication")
            if getattr(checked, "authorization", None) is not None:
                current_owner = self.api.identity()
                if (
                    type(current_owner.id) is not int
                    or current_owner.id != self._project_owner(project).id
                ):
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
                    or not self._target_base_still_valid(
                        workspace,
                        target.target_branch,
                        base,
                        checked.revision.commit,
                        self.api.branch(project.id, target.target_branch)
                        .get("commit", {})
                        .get("id"),
                        safe_environment(),
                    )
                ):
                    raise RepairError("New issue target-base authority changed before publication")
            else:
                mr = self.api.mr(project.id, target.mr_iid)
                if (
                    not eligible_mr(mr, project.id, self._project_owner(project).id)
                    or mr.get("iid") != target.mr_iid
                    or self._mr_head(mr) != base
                    or mr.get("source_branch") != target.branch
                    or mr.get("target_branch") != target.target_branch
                ):
                    raise RepairError(
                        "MR eligibility or branch authority changed before publication"
                    )
            if job.event.kind == "issue_fix" and not issue_ready(
                self.api.issue(project.id, job.event.iid),
                self._project_owner(project),
                project.issue_label,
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
                    current_issue = self.api.issue(project.id, job.event.iid)
                    if not issue_ready(
                        current_issue,
                        self._project_owner(project),
                        project.issue_label,
                    ):
                        raise RepairError(
                            "Issue authority changed after branch delivery; no MR created"
                        )
                    if not self._target_base_still_valid(
                        workspace,
                        target.target_branch,
                        base,
                        checked.revision.commit,
                        self.api.branch(project.id, target.target_branch)
                        .get("commit", {})
                        .get("id"),
                        env,
                    ):
                        raise RepairError(
                            "Target-base authority changed after branch delivery; no MR created"
                        )
                    current_owner = self.api.identity()
                    if (
                        type(current_owner.id) is not int
                        or current_owner.id != self._project_owner(project).id
                    ):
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
                    commit_subject = ""
                    changed_files = []
                    try:
                        commit_subject = self._git(
                            workspace, "log", "-1", "--format=%s", checked.revision.commit, env=env
                        )
                        changed_files = self._git(
                            workspace, "diff", "--name-only", base, checked.revision.commit, env=env
                        ).splitlines()
                    except WorkspaceError:
                        pass
                    uploaded_files: dict[str, dict] = {}
                    if evidence_pack is not None and callable(
                        getattr(self.api, "upload_project_file", None)
                    ):
                        for fname, fpath in evidence_pack.files.items():
                            uploaded_files[fname] = self.api.upload_project_file(project.id, fpath)
                    mr_title = format_mr_title(
                        issue_iid=job.event.iid,
                        issue=current_issue if isinstance(current_issue, dict) else None,
                        commit_subject=commit_subject,
                        changed_files=changed_files,
                        secrets=self.secrets,
                    )
                    mr_description = format_mr_description(
                        issue_iid=job.event.iid,
                        candidate=checked.revision.commit,
                        branch=target.branch,
                        claim=claim,
                        checks=checked.checks,
                        evidence_pack=evidence_pack,
                        uploaded_files=uploaded_files,
                        secrets=self.secrets,
                    )
                    created = self.api.create_worker_mr(
                        project,
                        source_branch=target.branch,
                        target_branch=target.target_branch,
                        issue_iid=job.event.iid,
                        candidate=checked.revision.commit,
                        title=mr_title,
                        description=mr_description,
                    )
                    if (
                        not isinstance(created, dict)
                        or type(created.get("iid")) is not int
                        or not 1 <= created["iid"] < 2**63
                        or created.get("project_id") != project.id
                        or created.get("source_project_id") != project.id
                        or not isinstance(created.get("author"), dict)
                        or created["author"].get("id") != self._project_owner(project).id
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
                if not issue_ready(
                    self.api.issue(project.id, job.event.iid),
                    self._project_owner(project),
                    project.issue_label,
                ):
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
                    if eligible_mr(mr, project.id, self._project_owner(project).id)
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
                not eligible_mr(mr, project.id, self._project_owner(project).id)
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
