"""Owner-supplied standing scope and immutable, fresh per-run authorization.

Policy validity is not Live Readiness, a runtime execution grant or activation.
"""

import hashlib
import json
import os
import re
from dataclasses import asdict, dataclass, replace
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath

from autofix.automation import (
    REVIEW_GATE_JOBS,
    is_deferred_ci_job,
    is_non_code_ci_job,
)
from autofix.config import project_owner_id
from autofix.models import Identity, Job
from autofix.repair_checks import (
    CHECK_KINDS,
    GO_KINDS,
    RepairError,
    RepairProfile,
    RequiredCheck,
    check_path_supported,
    relative_path,
)
from autofix.targets import ExecutionTarget

FIELDS = {"version", "id", "project_id", "project_path", "automation_owner_id", "rules"}
RULE_FIELDS = {
    "id",
    "intake_sources",
    "event_classes",
    "target_classes",
    "target_branches",
    "source_branches",
    "scope",
    "allowed_changes",
    "checks",
    "human_gates",
    "delivery",
}
KINDS = CHECK_KINDS
TARGETS = {"pipeline_repair", "pipeline_report", "issue_new", "issue_existing"}
ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


def _object(value, fields, *, optional=frozenset()):
    if not isinstance(value, dict) or not fields <= set(value) <= (fields | set(optional)):
        raise RepairError("Standing policy has missing or unsupported fields")


def _unique(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise RepairError("Standing policy has duplicate fields")
        result[name] = value
    return result


def _list(value, maximum, *, choices=None, empty=False):
    if not isinstance(value, list) or not (0 if empty else 1) <= len(value) <= maximum:
        raise RepairError("Standing policy requires bounded explicit coverage")
    if any(not isinstance(item, str) or not item.strip() for item in value):
        raise RepairError("Standing policy contains an invalid bounded selector")
    if len(set(value)) != len(value) or (choices is not None and set(value) - choices):
        raise RepairError("Standing policy has duplicate or unsupported selectors")
    return tuple(value)


@dataclass(frozen=True)
class PolicyRule:
    id: str
    intake_sources: tuple[str, ...]
    event_classes: tuple[str, ...]
    target_classes: tuple[str, ...]
    target_branches: tuple[str, ...]
    source_branches: tuple[str, ...]
    scope: str
    allowed_changes: tuple[str, ...]
    checks: tuple[RequiredCheck, ...]
    human_gates: tuple[str, ...]
    delivery: str
    failure_jobs: tuple[str, ...] = ()

    @classmethod
    def parse(cls, data):
        _object(data, RULE_FIELDS, optional={"failure_jobs"})
        if not isinstance(data["id"], str) or not ID.fullmatch(data["id"]):
            raise RepairError("Standing rule identity is invalid")
        intake = _list(data["intake_sources"], 2, choices={"webhook", "manual"})
        events = _list(data["event_classes"], 3, choices={"mr_fix", "mr_success", "issue_fix"})
        targets = _list(data["target_classes"], 4, choices=TARGETS)
        target_branches = _list(data["target_branches"], 16)
        source_branches = _list(data["source_branches"], 32)
        for pattern in target_branches + source_branches:
            if (
                len(pattern) > 255
                or pattern.startswith(("-", "/"))
                or any(char.isspace() or ord(char) < 32 or char in "\\:~^[]{}" for char in pattern)
                or ".." in pattern
            ):
                raise RepairError("Standing policy branch constraint is unsafe")
        scope = data["scope"]
        if not isinstance(scope, str) or not scope.strip() or len(scope) > 8000:
            raise RepairError("Standing rule requires bounded approved scope")
        changes = _list(data["allowed_changes"], 64, empty=True)
        changes = tuple(relative_path(name) for name in changes)
        if any(len(name) > 512 or "\x7f" in name for name in changes):
            raise RepairError("Standing changed-file scope must be bounded and control-free")
        gates = _list(data["human_gates"], 16, empty=True)
        if any(len(value) > 800 for value in gates):
            raise RepairError("Standing human gates must be bounded")
        if not isinstance(data["checks"], list) or len(data["checks"]) > 32:
            raise RepairError("Standing checks must be a bounded explicit list")
        checks = []
        for item in data["checks"]:
            allowed = {"kind", "path", "minimum_cases", "create", "required_if_changed"}
            if (
                not isinstance(item, dict)
                or set(item) - allowed
                or not {"kind", "path", "minimum_cases", "create"} <= set(item)
            ):
                raise RepairError("Standing check has missing or unsupported fields")
            required_if_changed = ()
            if "required_if_changed" in item:
                required_if_changed = _list(item["required_if_changed"], 32, empty=True)
                if any(
                    len(pattern) > 255
                    or pattern.startswith(("/", "-"))
                    or "\\" in pattern
                    or any(ord(char) < 32 for char in pattern)
                    or ".." in PurePosixPath(pattern).parts
                    for pattern in required_if_changed
                ):
                    raise RepairError("Required check change selector is unsafe")
            path = relative_path(item["path"])
            if (
                len(path) > 512
                or "\x7f" in path
                or any(part in {"", "."} for part in path.split("/"))
            ):
                raise RepairError("Standing check file must be bounded and canonical")
            if item["kind"] not in KINDS or any(char in path for char in "*?[]{}"):
                raise RepairError("Standing check runner/file is unsupported")
            if (
                type(item["minimum_cases"]) is not int
                or not 1 <= item["minimum_cases"] <= 1000000
                or type(item["create"]) is not bool
            ):
                raise RepairError(
                    "Standing check needs a positive case count and explicit create flag"
                )
            if item["kind"] == "e2e" and (
                not path.startswith("apps/web/e2e/") or not path.endswith(".spec.ts")
            ):
                raise RepairError("E2E check must select an apps/web/e2e/*.spec.ts file")
            if not check_path_supported(item["kind"], path):
                raise RepairError("Check must select its exact supported file or package")
            if item["kind"] in GO_KINDS and item["create"]:
                raise RepairError(
                    "Standing Go package checks cannot create a directory deliverable"
                )
            if item["create"] and not any(fnmatchcase(path, value) for value in changes):
                raise RepairError("Required check creation exceeds standing changed-file scope")
            checks.append(
                RequiredCheck(
                    item["kind"],
                    path,
                    item["minimum_cases"],
                    item["create"],
                    required_if_changed,
                )
            )
        if len({(check.kind, check.path) for check in checks}) != len(checks):
            raise RepairError("Standing check selectors are ambiguous")
        reporting = targets == ("pipeline_report",)
        if "pipeline_report" in targets and not reporting:
            raise RepairError("Reporting and coding rules must be separate")
        failure_jobs: tuple[str, ...] = ()
        if "failure_jobs" in data:
            if reporting or "mr_fix" not in events or "pipeline_repair" not in targets:
                raise RepairError("Standing failure_jobs applies only to failed-MR repair rules")
            failure_jobs = _list(data["failure_jobs"], 32)
            has_review_gate = any(name in REVIEW_GATE_JOBS for name in failure_jobs)
            if any(
                len(name) > 255
                or any(ord(char) < 32 or ord(char) == 127 for char in name)
                or (is_non_code_ci_job(name) and name not in REVIEW_GATE_JOBS)
                or is_deferred_ci_job(name)
                for name in failure_jobs
            ) or (has_review_gate and set(failure_jobs) != set(REVIEW_GATE_JOBS)):
                raise RepairError(
                    "Standing failure_jobs cannot authorize non-code or deferred CI jobs"
                )
        if reporting:
            if checks or changes or data["delivery"] != "none":
                raise RepairError("Reporting policy cannot authorize coding/publication")
        elif not checks or not changes or data["delivery"] != "worker_non_force_mr":
            raise RepairError(
                "Coding policy requires scope, checks and worker-owned non-force delivery"
            )
        return cls(
            data["id"],
            intake,
            events,
            targets,
            target_branches,
            source_branches,
            scope,
            changes,
            tuple(checks),
            gates,
            data["delivery"],
            failure_jobs,
        )

    def matches(self, job, target, source, *, failed_jobs=None):
        if not (
            source in self.intake_sources
            and job.event.kind in self.event_classes
            and target.kind in self.target_classes
            and any(fnmatchcase(target.branch, pattern) for pattern in self.source_branches)
            and any(fnmatchcase(target.target_branch, pattern) for pattern in self.target_branches)
        ):
            return False
        if self.failure_jobs and target.kind == "pipeline_repair":
            return bool(failed_jobs) and set(failed_jobs) <= set(self.failure_jobs)
        return True


@dataclass(frozen=True)
class StandingPolicy:
    path: Path
    digest: str
    id: str
    project_id: int
    project_path: str
    owner_id: int
    rules: tuple[PolicyRule, ...]


@dataclass(frozen=True)
class RunAuthorization:
    catalog: "StandingAutomationPolicies"
    policy_id: str
    rule_id: str
    policy_digest: str
    policy_set_digest: str
    job_id: int
    target: ExecutionTarget
    intake_source: str
    verification: RepairProfile
    supplemental: RepairProfile | None = None
    failed_jobs: tuple[str, ...] = ()

    def assert_current(self):
        current = StandingAutomationPolicies.load(self.catalog.settings, self.catalog.owner)
        if current.digest != self.policy_set_digest:
            raise RepairError("Standing policy changed after run authorization")
        supplemental = RepairProfile.load(self.catalog.settings, self.target)
        if (supplemental.digest if supplemental else None) != (
            self.supplemental.digest if self.supplemental else None
        ):
            raise RepairError("Supplemental repair profile changed after authorization")


class StandingAutomationPolicies:
    def __init__(self, settings, owner, policies):
        self.settings = settings
        self.owner = owner
        self.policies = tuple(policies)
        identity = [(policy.project_id, policy.id, policy.digest) for policy in self.policies]
        self.digest = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()

    @classmethod
    def load(cls, settings, owner: Identity):
        directory = settings.state_dir / "automation-policies"
        if (
            directory.is_symlink()
            or not directory.is_dir()
            or directory.stat().st_uid != os.getuid()
            or directory.stat().st_mode & 0o077
        ):
            raise RepairError("Standing policies require a private locally owned directory")
        paths = sorted(directory.glob("*.json"))
        if not 1 <= len(paths) <= 64:
            raise RepairError("Standing policy set is missing or unbounded")
        policies = []
        for path in paths:
            if (
                path.is_symlink()
                or not path.is_file()
                or path.stat().st_uid != os.getuid()
                or path.stat().st_mode & 0o077
                or path.stat().st_size > 65536
            ):
                raise RepairError("Standing policy must be a bounded private owner-supplied file")
            body = path.read_bytes()
            try:
                data = json.loads(body, object_pairs_hook=_unique)
                _object(data, FIELDS)
                if (
                    type(data["version"]) is not int
                    or data["version"] != 1
                    or not isinstance(data["id"], str)
                    or not ID.fullmatch(data["id"])
                ):
                    raise RepairError("Standing policy version/identity is unsupported")
                if (
                    type(data["project_id"]) is not int
                    or not 1 <= data["project_id"] <= 9007199254740991
                    or type(data["automation_owner_id"]) is not int
                    or not 1 <= data["automation_owner_id"] <= 9007199254740991
                ):
                    raise RepairError("Standing policy project/owner identity is invalid")
                project = settings.projects.get(data["project_id"])
                configured_owner = project_owner_id(settings, data["project_id"]) or owner.id
                if (
                    not project
                    or data["project_path"] != project.path
                    or data["automation_owner_id"] != configured_owner
                ):
                    raise RepairError("Standing policy does not match configured project/owner")
                if not isinstance(data["rules"], list) or not 1 <= len(data["rules"]) <= 32:
                    raise RepairError("Standing policy needs bounded explicit rules")
                rules = tuple(PolicyRule.parse(value) for value in data["rules"])
                if len({rule.id for rule in rules}) != len(rules):
                    raise RepairError("Standing rule identities are ambiguous")
                repair_rules = [
                    rule
                    for rule in rules
                    if "mr_fix" in rule.event_classes
                    and "pipeline_repair" in rule.target_classes
                    and rule.failure_jobs
                ]
                for index, first in enumerate(repair_rules):
                    for second in repair_rules[index + 1 :]:
                        if (
                            set(first.intake_sources) & set(second.intake_sources)
                            and set(first.failure_jobs) & set(second.failure_jobs)
                        ):
                            raise RepairError("Standing rule failure_jobs overlap")
            except (KeyError, ValueError, TypeError, UnicodeError) as exc:
                raise RepairError("Malformed standing policy") from exc
            policies.append(
                StandingPolicy(
                    path,
                    hashlib.sha256(body).hexdigest(),
                    data["id"],
                    project.id,
                    project.path,
                    data["automation_owner_id"],
                    rules,
                )
            )
        if len({policy.id for policy in policies}) != len(policies) or len(
            {policy.project_id for policy in policies}
        ) != len(policies):
            raise RepairError("Standing policy identities/projects are ambiguous")
        return cls(settings, owner, policies)

    def requires_failed_jobs(self, target: ExecutionTarget) -> bool:
        if target.kind != "pipeline_repair":
            return False
        return any(
            bool(rule.failure_jobs)
            for policy in self.policies
            if policy.project_id == target.project_id
            for rule in policy.rules
            if "pipeline_repair" in rule.target_classes
        )

    def authorize(
        self, job: Job, target: ExecutionTarget, *, intake_source, failed_jobs=None
    ):
        if job.event.project_id != target.project_id:
            raise RepairError("Execution target differs from the authorized project")
        observed_failures = tuple(failed_jobs or ())
        matches = [
            (policy, rule)
            for policy in self.policies
            if policy.project_id == target.project_id
            for rule in policy.rules
            if rule.matches(job, target, intake_source, failed_jobs=observed_failures)
        ]
        if len(matches) != 1:
            raise RepairError("Standing policy coverage is missing or ambiguous")
        policy, rule = matches[0]
        project = self.settings.projects[target.project_id]
        if not target.report_only and (
            target.branch == project.default_branch or target.branch == target.target_branch
        ):
            raise RepairError("Standing policy cannot authorize default/target branch delivery")
        base = target.base_branch_sha if target.create_mr else target.source_sha
        if not target.report_only and not re.fullmatch(r"[a-f0-9]{40}", base):
            raise RepairError("Run authorization requires fresh immutable base authority")
        verification = RepairProfile(
            policy.path,
            policy.digest,
            project.id,
            target.mr_iid,
            target.branch,
            target.target_branch,
            base,
            rule.scope,
            rule.allowed_changes,
            rule.checks,
            human_gates=rule.human_gates,
        )
        supplemental = RepairProfile.load(self.settings, target)
        if supplemental is not None:
            if handoff := supplemental.handoff:
                names = (
                    *handoff.files,
                    *handoff.implementation_files,
                    *handoff.deletions,
                    *(name for name, _path, _digest in handoff.resolutions),
                )
                if any(
                    not any(fnmatchcase(name, pattern) for pattern in rule.allowed_changes)
                    for name in names
                ):
                    raise RepairError("Supplemental handoff exceeds standing changed-file scope")
            checks = {(check.kind, check.path): check for check in verification.checks}
            for check in supplemental.checks:
                previous = checks.get((check.kind, check.path))
                checks[(check.kind, check.path)] = replace(
                    check,
                    minimum_cases=max(check.minimum_cases, previous.minimum_cases)
                    if previous
                    else check.minimum_cases,
                    create=check.create and previous.create if previous else check.create,
                    required_if_changed=()
                    if previous and not previous.required_if_changed
                    else check.required_if_changed,
                )
            verification = replace(
                verification,
                checks=tuple(checks.values()),
                handoff=supplemental.handoff,
                human_gates=tuple(
                    dict.fromkeys(verification.human_gates + supplemental.human_gates)
                ),
            )
        bound = RunAuthorization(
            self,
            policy.id,
            rule.id,
            policy.digest,
            self.digest,
            job.id,
            target,
            intake_source,
            verification,
            supplemental,
            observed_failures if rule.failure_jobs else (),
        )
        bound.assert_current()
        return bound

    def coverage(self):
        items = []
        for policy in self.policies:
            for rule in policy.rules:
                serialized = json.loads(json.dumps(asdict(rule)))
                if not rule.failure_jobs:
                    serialized.pop("failure_jobs", None)
                items.append(
                    {
                        "project_id": policy.project_id,
                        "policy_id": policy.id,
                        "policy_sha256": policy.digest,
                        **serialized,
                    }
                )
        return tuple(items)
