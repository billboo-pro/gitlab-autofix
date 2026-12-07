"""Shared Automation Hold and execution authority, never an HTTP resume interface."""

import fcntl
import hashlib
import json
import os
import re
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass

from autofix.models import DEFAULT_ISSUE_LABEL, Event, Job
from autofix.monitoring_types import timestamp

SCHEMA_KEY = "schema:automation:1"
SCHEMA = """
CREATE TABLE IF NOT EXISTS automation_state (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1), runtime_id TEXT,
    owner_uid INTEGER, enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)),
    release_id TEXT, config_digest TEXT, policy_digest TEXT, authorization_id TEXT,
    scope TEXT, hold_serial INTEGER NOT NULL DEFAULT 0,
    reason_code TEXT NOT NULL DEFAULT 'startup_hold', observed REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS automation_jobs (
    job_id INTEGER PRIMARY KEY, runtime_id TEXT NOT NULL, authorization_id TEXT NOT NULL,
    release_id TEXT NOT NULL, config_digest TEXT NOT NULL, policy_digest TEXT NOT NULL,
    intake_source TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS automation_jobs_epoch ON automation_jobs(runtime_id,job_id);
CREATE TABLE IF NOT EXISTS automation_owner_requests (
    id TEXT PRIMARY KEY, runtime_id TEXT NOT NULL, owner_uid INTEGER NOT NULL,
    kind TEXT NOT NULL, input TEXT NOT NULL, hold_serial INTEGER NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending', reason_code TEXT, requested REAL NOT NULL,
    completed REAL
);
CREATE TABLE IF NOT EXISTS automation_effects (
    id TEXT PRIMARY KEY, runtime_id TEXT NOT NULL, job_id INTEGER, kind TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'admitted', reason_code TEXT,
    created REAL NOT NULL, completed REAL
);
CREATE TABLE IF NOT EXISTS automation_dispositions (
    job_id INTEGER PRIMARY KEY, decision TEXT NOT NULL,
    approval_ref TEXT NOT NULL, owner_uid INTEGER NOT NULL, observed REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS automation_pending_owners (
    kind TEXT NOT NULL, id TEXT NOT NULL, runtime_id TEXT,
    PRIMARY KEY(kind,id)
);
"""

HASH = re.compile(r"^[a-f0-9]{64}$")
REFERENCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")


def _opencode_control_settings(settings) -> dict:
    """Extract only non-secret OpenCode execution-control settings for config digesting."""
    source = getattr(settings, "opencode_config", None) or (settings.root / "config/opencode.json")
    try:
        content = json.loads(source.read_text())
    except (OSError, ValueError, AttributeError):
        return {}
    if not isinstance(content, dict):
        return {}
    controls = {}
    agents = content.get("agents")
    if isinstance(agents, dict):
        build = agents.get("build")
        if isinstance(build, dict) and type(build.get("steps")) is int and build["steps"] > 0:
            controls["build_steps"] = build["steps"]
        compaction_agent = agents.get("compaction")
        if isinstance(compaction_agent, dict) and isinstance(compaction_agent.get("model"), str):
            controls["compaction_model"] = compaction_agent["model"]
    compaction = content.get("compaction")
    if isinstance(compaction, dict):
        allowed = {}
        if type(compaction.get("auto")) is bool:
            allowed["auto"] = compaction["auto"]
        if type(compaction.get("background")) is bool:
            allowed["background"] = compaction["background"]
        if isinstance(compaction.get("buffer"), (str, int, float)) and not isinstance(
            compaction.get("buffer"), bool
        ):
            allowed["buffer"] = compaction["buffer"]
        keep = compaction.get("keep")
        if isinstance(keep, dict) and type(keep.get("tokens")) is int and keep["tokens"] >= 0:
            allowed["keep"] = {"tokens": keep["tokens"]}
        if allowed:
            controls["compaction"] = allowed
    return controls


def configuration_digest(settings):
    """Execution-control identity only; never retain/hash credentials or raw state."""
    from autofix.model_selection import selection_policy

    values = {
        "gitlab_url": settings.gitlab_url,
        "owner_id": settings.user_id,
        "projects": [
            {
                "id": project.id,
                "path": project.path,
                "default_branch": project.default_branch,
                **(
                    {"automation_owner_id": project.automation_owner_id}
                    if project.automation_owner_id is not None
                    else {}
                ),
                **(
                    {"issue_label": project.issue_label}
                    if project.issue_label != DEFAULT_ISSUE_LABEL
                    else {}
                ),
            }
            for project in sorted(settings.projects.values(), key=lambda project: project.id)
        ],
        "dry_run": settings.dry_run,
        "manual_banter": settings.manual_banter,
        "review_remediation": getattr(settings, "review_remediation", False),
        "model": settings.model,
        "model_selection_policy": selection_policy(settings),
        "max_agents": settings.max_agents,
        "max_mr_attempts": settings.max_mr_attempts,
        "agent_memory_mb": settings.agent_memory_mb,
        "check_memory_mb": getattr(settings, "check_memory_mb", 4096),
        "agent_runtime_seconds": getattr(settings, "agent_runtime_seconds", 5400),
        "min_available_mb": settings.min_available_mb,
        "systemd_scope": settings.systemd_scope,
        "vitest_workers": settings.vitest_workers,
        "monitoring_origins": settings.monitoring_origins,
        "private_origin": settings.monitoring_private_origin,
        "audit_retention_days": settings.audit_retention_days,
        "release_manifest_file": str(settings.release_manifest_file)
        if settings.release_manifest_file
        else None,
    }
    if settings.execution_runtime_file is not None:
        from autofix.verification_runtimes import runtime_identity

        values["execution_runtime"] = {
            "path": str(settings.execution_runtime_file),
            "sha256": runtime_identity(settings.execution_runtime_file),
        }
    if getattr(settings, "compose_evidence_projects", None):
        values["compose_evidence_projects"] = sorted(settings.compose_evidence_projects)
    opencode_controls = _opencode_control_settings(settings)
    if opencode_controls:
        values["opencode_controls"] = opencode_controls
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def install(connection):
    for statement in SCHEMA.split(";"):
        if statement.strip():
            connection.execute(statement)
    connection.execute("INSERT OR IGNORE INTO automation_state(singleton,observed) VALUES (1,0)")
    connection.execute("INSERT OR REPLACE INTO meta VALUES (?, 'complete')", (SCHEMA_KEY,))


class AutomationError(RuntimeError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


REVIEW_GATE_JOBS = frozenset({"ai-code-review"})
NON_CODE_CI_JOBS = frozenset(
    {
        "ai-review:size-gate",
        "ai-code-review",
        "sast_check",
        "semgrep-sast",
        "trivy-fs-vuln",
        "trivy-fs-secrets",
        "secret_check",
        "secret_detection",
        "sonarqube-scan",
        "build:prod",
        "build:nonprod",
    }
)
NON_CODE_CI_PREFIXES = ("ai-review:", "probe:", "buildahbuild:", "deploy:", "deploy-")
DEFERRED_CI_JOBS = frozenset({"radar-otelcol-rum:build-smoke", "radar:test:integration"})
DEFERRED_CI_PREFIXES = ("radar-lidar:", "radar-mobile:", "radar-otelcol:")
BRIDGE_SCRIPT_REASONS = frozenset(
    {None, "script_failure", "unknown_failure", "downstream_pipeline_failed"}
)


def is_non_code_ci_job(name: str) -> bool:
    return name in NON_CODE_CI_JOBS or name.startswith(NON_CODE_CI_PREFIXES)


def is_deferred_ci_job(name: str) -> bool:
    return name in DEFERRED_CI_JOBS or name.startswith(DEFERRED_CI_PREFIXES)


def _valid_ci_job_name(name) -> bool:
    return (
        isinstance(name, str)
        and 1 <= len(name) <= 255
        and not any(ord(char) < 32 or ord(char) == 127 for char in name)
    )


def _disjoint_failure_jobs(entries) -> bool:
    seen: set[str] = set()
    for entry in entries:
        jobs = entry.get("failure_jobs") or ()
        if not jobs or seen & set(jobs):
            return False
        seen.update(jobs)
    return bool(entries)


@dataclass(frozen=True)
class PipelineFailureAttribution:
    code_jobs: tuple[str, ...]
    non_code_jobs: tuple[str, ...] = ()
    infra_jobs: tuple[str, ...] = ()
    deferred_jobs: tuple[str, ...] = ()
    child_pipelines: tuple[int, ...] = ()

    @property
    def repairable(self) -> bool:
        return bool(
            self.code_jobs
            and not self.non_code_jobs
            and not self.infra_jobs
            and not self.deferred_jobs
        )

    def require_code_only(self) -> None:
        if self.infra_jobs:
            raise AutomationError(
                "unsupported_pipeline_failure",
                "Failed CI job failed on infrastructure rather than code ("
                + ", ".join(self.infra_jobs)
                + "); outside qualified code repair coverage",
            )
        if self.non_code_jobs:
            raise AutomationError(
                "unsupported_pipeline_failure",
                "Failed CI job is a non-code gate or scanner ("
                + ", ".join(self.non_code_jobs)
                + "); outside qualified code repair coverage",
            )
        if self.deferred_jobs:
            raise AutomationError(
                "unsupported_pipeline_failure",
                "Failed CI job requires a deferred toolchain capability ("
                + ", ".join(self.deferred_jobs)
                + "); outside qualified code repair coverage",
            )
        if not self.code_jobs:
            raise AutomationError(
                "unsupported_pipeline_failure",
                "Failed CI job is outside qualified code repair coverage",
            )

    def require_admitted_failures(self, *, allow_review: bool = False) -> tuple[str, ...]:
        """Return admitted failed job names; allow ai-code-review only when explicitly enabled."""
        if not allow_review:
            self.require_code_only()
            return self.code_jobs
        if self.infra_jobs:
            raise AutomationError(
                "unsupported_pipeline_failure",
                "Failed CI job failed on infrastructure rather than code ("
                + ", ".join(self.infra_jobs)
                + "); outside qualified code repair coverage",
            )
        review_jobs = tuple(name for name in self.non_code_jobs if name in REVIEW_GATE_JOBS)
        other_non_code = tuple(name for name in self.non_code_jobs if name not in REVIEW_GATE_JOBS)
        if other_non_code:
            raise AutomationError(
                "unsupported_pipeline_failure",
                "Failed CI job is a non-code gate or scanner ("
                + ", ".join(other_non_code)
                + "); outside qualified code repair coverage",
            )
        if self.deferred_jobs:
            raise AutomationError(
                "unsupported_pipeline_failure",
                "Failed CI job requires a deferred toolchain capability ("
                + ", ".join(self.deferred_jobs)
                + "); outside qualified code repair coverage",
            )
        admitted = self.code_jobs + review_jobs
        if not admitted:
            raise AutomationError(
                "unsupported_pipeline_failure",
                "Failed CI job is outside qualified code repair coverage",
            )
        return admitted


def _validate_failed_row(row, *, pipeline_id, project_id, expected_sha):
    if (
        not isinstance(row, dict)
        or row.get("status") != "failed"
        or not _valid_ci_job_name(row.get("name"))
    ):
        raise AutomationError("unsupported_pipeline_failure", "Unknown CI failure metadata")
    pipeline = row.get("pipeline") or {}
    if (
        not isinstance(pipeline, dict)
        or pipeline.get("id") != pipeline_id
        or (expected_sha and pipeline.get("sha") != expected_sha)
        or pipeline.get("project_id", project_id) != project_id
    ):
        raise AutomationError("unsupported_pipeline_failure", "CI failure revision mismatch")


def classify_pipeline_failures(
    observations, *, project_id: int, pipeline_id: int, expected_sha: str = ""
) -> PipelineFailureAttribution:
    """Resolve parent and child CI failures and separate code defects from gates/infra."""
    if not isinstance(observations, dict):
        raise AutomationError("unsupported_pipeline_failure", "CI failure coverage is missing")
    rows, bridges = observations.get("jobs"), observations.get("bridges")
    if (
        not isinstance(rows, list)
        or len(rows) > 100
        or not isinstance(bridges, list)
        or len(bridges) > 16
    ):
        raise AutomationError(
            "unsupported_pipeline_failure", "Unsupported or incomplete CI failure metadata"
        )
    leaf_rows: list[dict] = []
    infra: list[str] = []
    child_ids: list[int] = []
    for row in rows:
        _validate_failed_row(
            row,
            pipeline_id=pipeline_id,
            project_id=project_id,
            expected_sha=expected_sha,
        )
        if row.get("allow_failure") is not True:
            leaf_rows.append(row)

    children = observations.get("children")
    for bridge in bridges:
        _validate_failed_row(
            bridge,
            pipeline_id=pipeline_id,
            project_id=project_id,
            expected_sha=expected_sha,
        )
        if bridge.get("allow_failure") is True:
            continue
        reason = bridge.get("failure_reason")
        if reason not in BRIDGE_SCRIPT_REASONS:
            infra.append(bridge["name"])
            continue
        downstream = bridge.get("downstream_pipeline")
        child_id = downstream.get("id") if isinstance(downstream, dict) else None
        if (
            not isinstance(downstream, dict)
            or type(child_id) is not int
            or child_id < 1
            or child_id == pipeline_id
            or downstream.get("project_id", project_id) != project_id
            or downstream.get("status") not in (None, "failed")
            or not isinstance(children, dict)
            or str(child_id) not in children
        ):
            raise AutomationError(
                "unsupported_pipeline_failure", "Unsupported or incomplete CI failure metadata"
            )
        child_sha = downstream.get("sha") or ""
        if expected_sha and child_sha and child_sha != expected_sha:
            raise AutomationError("unsupported_pipeline_failure", "CI failure revision mismatch")
        child = children[str(child_id)]
        if (
            not isinstance(child, dict)
            or not isinstance(child.get("jobs"), list)
            or len(child["jobs"]) > 100
            or not isinstance(child.get("bridges"), list)
            or any(
                not isinstance(nested, dict) or nested.get("allow_failure") is not True
                for nested in child["bridges"]
            )
        ):
            raise AutomationError(
                "unsupported_pipeline_failure", "Unsupported or incomplete CI failure metadata"
            )
        child_failures = []
        for child_row in child["jobs"]:
            _validate_failed_row(
                child_row,
                pipeline_id=child_id,
                project_id=project_id,
                expected_sha=child_sha or expected_sha,
            )
            if child_row.get("allow_failure") is not True:
                child_failures.append(child_row)
        if not child_failures:
            infra.append(bridge["name"])
            continue
        child_ids.append(child_id)
        leaf_rows.extend(child_failures)

    code_jobs: list[str] = []
    non_code: list[str] = []
    deferred: list[str] = []
    for row in leaf_rows:
        name = row["name"]
        if row.get("failure_reason") not in (None, "script_failure"):
            infra.append(name)
        elif is_non_code_ci_job(name):
            non_code.append(name)
        elif is_deferred_ci_job(name):
            deferred.append(name)
        else:
            code_jobs.append(name)
    return PipelineFailureAttribution(
        code_jobs=tuple(dict.fromkeys(code_jobs)),
        non_code_jobs=tuple(dict.fromkeys(non_code)),
        infra_jobs=tuple(dict.fromkeys(infra)),
        deferred_jobs=tuple(dict.fromkeys(deferred)),
        child_pipelines=tuple(dict.fromkeys(child_ids)),
    )


@dataclass(frozen=True)
class ActivationGrant:
    runtime_id: str
    release_id: str
    config_digest: str
    policy_digest: str
    automation_owner_id: int
    projects: tuple[int, ...]
    events: tuple[str, ...]
    intake_sources: tuple[str, ...]
    target_classes: tuple[str, ...]
    worker_controlled: bool = False
    coverage: tuple[dict, ...] = ()
    pipeline_statuses: tuple[str, ...] = ()
    failure_jobs: tuple[dict, ...] = ()
    pipeline_switch: bool = False
    model_selection_policy: dict | None = None

    def validate(self, request):
        if self.model_selection_policy is not None:
            from autofix.model_selection import validate_selection_policy
            from autofix.monitoring_types import APIError

            try:
                validate_selection_policy(self.model_selection_policy)
            except APIError:
                raise AutomationError(
                    "invalid_authorization", "Invalid fixing-model selection capability"
                ) from None
        if (
            any(
                getattr(self, name) != request[name]
                for name in ("runtime_id", "release_id", "config_digest", "policy_digest")
            )
            or self.worker_controlled is not True
            or type(self.automation_owner_id) is not int
            or self.automation_owner_id < 1
        ):
            raise AutomationError(
                "invalid_authorization",
                "Qualification does not bind this exact Runtime/release/policy",
            )
        if not self.projects or any(type(value) is not int or value < 1 for value in self.projects):
            raise AutomationError(
                "invalid_authorization", "Qualification requires exact project coverage"
            )
        for values, supported in (
            (self.events, {"issue_fix", "mr_fix", "mr_success"}),
            (self.intake_sources, {"webhook", "manual"}),
            (
                self.target_classes,
                {"pipeline_repair", "pipeline_report", "issue_new", "issue_existing"},
            ),
        ):
            if not values or len(values) != len(set(values)) or set(values) - supported:
                raise AutomationError(
                    "invalid_authorization",
                    "Qualification has missing or unsupported flow coverage",
                )
        if self.pipeline_statuses and (
            self.pipeline_statuses != ("failed",)
            or "mr_fix" not in self.events
            or "mr_success" in self.events
            or "pipeline_repair" not in self.target_classes
        ):
            raise AutomationError(
                "invalid_authorization",
                "Failed-only MR scope requires failed mr_fix repair coverage without reporting",
            )
        if type(self.pipeline_switch) is not bool or (
            self.pipeline_switch and self.pipeline_statuses != ("failed",)
        ):
            raise AutomationError(
                "invalid_authorization", "Pipeline switch requires failed-only scope"
            )
        if self.coverage:
            fields = {
                "project_id",
                "policy_id",
                "policy_sha256",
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
            identities = set()
            for entry in self.coverage:
                if (
                    not isinstance(entry, dict)
                    or not fields <= set(entry) <= fields | {"failure_jobs"}
                    or entry["project_id"] not in self.projects
                    or not isinstance(entry["policy_sha256"], str)
                    or not HASH.fullmatch(entry["policy_sha256"])
                ):
                    raise AutomationError(
                        "invalid_authorization",
                        "Project/rule coverage is malformed or exceeds approved scope",
                    )
                identity = (entry["project_id"], entry["policy_id"], entry["id"])
                if identity in identities:
                    raise AutomationError(
                        "invalid_authorization", "Project/rule coverage is ambiguous"
                    )
                identities.add(identity)
                from autofix.automation_policies import PolicyRule

                rule = PolicyRule.parse(
                    {
                        key: value
                        for key, value in entry.items()
                        if key not in {"project_id", "policy_id", "policy_sha256"}
                    }
                )
                if (
                    set(rule.intake_sources) - set(self.intake_sources)
                    or set(rule.event_classes) - set(self.events)
                    or set(rule.target_classes) - set(self.target_classes)
                ):
                    raise AutomationError(
                        "invalid_authorization", "Project/rule coverage exceeds declared flow scope"
                    )
        if self.failure_jobs:
            if self.pipeline_statuses != ("failed",) or len(self.failure_jobs) != len(
                self.coverage
            ):
                raise AutomationError(
                    "invalid_authorization", "Failed-job coverage must match MR-only rules"
                )
            for descriptor in self.failure_jobs:
                if not isinstance(descriptor, dict) or set(descriptor) != {
                    "project_id",
                    "policy_id",
                    "rule_id",
                    "jobs",
                }:
                    raise AutomationError("invalid_authorization", "Invalid failed-job coverage")
                matches = [
                    entry
                    for entry in self.coverage
                    if entry["project_id"] == descriptor["project_id"]
                    and entry["policy_id"] == descriptor["policy_id"]
                    and entry["id"] == descriptor["rule_id"]
                ]
                names = descriptor["jobs"]
                if (
                    len(matches) != 1
                    or not isinstance(names, list)
                    or not 1 <= len(names) <= 32
                    or any(
                        not isinstance(name, str)
                        or not name
                        or len(name) > 255
                        or any(ord(char) < 32 for char in name)
                        for name in names
                    )
                    or len(names) != len(set(names))
                ):
                    raise AutomationError("invalid_authorization", "Invalid failed-job coverage")


class EffectAdmission:
    def __init__(self, automation, effect_id):
        self.automation = automation
        self.id = effect_id
        self.completed = False

    def complete(self, *, known=True, reason="safe_boundary"):
        if not self.completed:
            self.automation.finish_effect(
                self.id, state="complete" if known else "unknown", reason=reason
            )
            self.completed = True


def qualify_release(_request):
    raise AutomationError(
        "qualification_required",
        "General-policy and paired-release Live Readiness qualification is required",
    )


class Automation:
    def __init__(self, store):
        self.store = store
        self.runtime_id = None

    def _owner_present(self):
        try:
            with (self.store.path.parent / "service.lock").open("r") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return True
        except FileNotFoundError:
            pass
        return False

    @staticmethod
    def _state(connection):
        return connection.execute("SELECT * FROM automation_state WHERE singleton=1").fetchone()

    def begin_runtime(self, *, release_id=None, config_digest=None, policy_digest=None):
        """Only the Runtime that has acquired exclusive state ownership calls this."""
        if not self._owner_present() or self.store.path.parent.stat().st_uid != os.getuid():
            raise AutomationError("owner_required", "Exclusive local Runtime ownership is required")
        runtime_id = str(uuid.uuid4())
        with self.store.transaction() as connection:
            connection.execute(
                "UPDATE automation_state SET runtime_id=?,owner_uid=?,enabled=0,release_id=?,"
                "config_digest=?,policy_digest=?,authorization_id=NULL,scope=NULL,"
                "hold_serial=hold_serial+1,reason_code='startup_hold',observed=? WHERE singleton=1",
                (runtime_id, os.getuid(), release_id, config_digest, policy_digest, time.time()),
            )
        self.runtime_id = runtime_id
        return runtime_id

    def enabled(self, connection=None):
        if connection is None:
            with self.store.snapshot() as current:
                return self.enabled(current)
        state = self._state(connection)
        return bool(
            state
            and state["enabled"]
            and state["authorization_id"]
            and (self.runtime_id is None or self.runtime_id == state["runtime_id"])
            and self._owner_present()
        )

    def admits(self, connection, event, *, source="manual"):
        if not self.work_enabled(connection):
            return False
        state = self._state(connection)
        scope = json.loads(state["scope"] or "{}")
        # Failed-pipeline scope constrains MR repair only; it must never gate issue work
        # that carries no pipeline status in a mixed manual grant.
        if (
            scope.get("pipeline_statuses")
            and event.kind == "mr_fix"
            and event.pipeline_status not in scope["pipeline_statuses"]
        ):
            return False
        if scope.get("coverage"):
            return any(
                entry["project_id"] == event.project_id
                and source in entry["intake_sources"]
                and event.kind in entry["event_classes"]
                for entry in scope["coverage"]
            )
        return (
            event.project_id in scope.get("projects", [])
            and event.kind in scope.get("events", [])
            and source in scope.get("intake_sources", [])
        )

    def admitted_sources(self, connection=None):
        """Intake sources the current grant may admit; empty while disabled or unheld."""
        if connection is None:
            with self.store.snapshot() as current:
                return self.admitted_sources(current)
        if not self.enabled(connection):
            return set()
        scope = json.loads(self._state(connection)["scope"] or "{}")
        if scope.get("coverage"):
            sources = set()
            for entry in scope["coverage"]:
                sources |= set(entry["intake_sources"])
            return sources
        return set(scope.get("intake_sources", []))

    def work_enabled(self, connection=None):
        if connection is None:
            with self.store.snapshot() as current:
                return self.work_enabled(current)
        if not self.enabled(connection):
            return False
        scope = json.loads(self._state(connection)["scope"] or "{}")
        return not scope.get("pipeline_switch") or scope.get("pipeline_enabled") is True

    def pipeline_snapshot(self, connection=None):
        if connection is None:
            with self.store.snapshot() as current:
                return self.pipeline_snapshot(current)
        state = self._state(connection)
        scope = json.loads(state["scope"] or "{}")
        supported = scope.get("pipeline_switch") is True
        pending = connection.execute(
            "SELECT COUNT(*) FROM (SELECT j.id FROM jobs j JOIN automation_jobs a ON a.job_id=j.id "
            "WHERE a.runtime_id=? AND j.kind='mr_fix' AND j.status='running' "
            "AND j.cancel_requested=1 "
            "UNION SELECT job_id AS id FROM automation_effects WHERE runtime_id=? "
            "AND kind='pipeline_stop' AND state IN ('admitted','unknown'))",
            (state["runtime_id"], state["runtime_id"]),
        ).fetchone()[0]
        enabled = supported and self.enabled(connection) and scope.get("pipeline_enabled") is True
        return {
            "supported": supported,
            "runtime_id": state["runtime_id"],
            "epoch": scope.get("pipeline_epoch", 0),
            "enabled": enabled,
            "state": "stopping"
            if pending and scope.get("pipeline_enabled") is not True
            else "on"
            if enabled
            else "off",
            "pending_cancellations": pending,
            "can_turn_on": supported
            and self.enabled(connection)
            and not enabled
            and not pending
            and not self.snapshot(connection)["reconciliation_required"],
            "can_turn_off": supported
            and self._owner_present()
            and (enabled or pending > 0 or scope.get("pipeline_enabled") is True),
            "observed_at": timestamp(now=True),
        }

    def switch_pipeline(self, runtime_id, epoch, enabled, *, connection):
        state = self._require_owner(connection)
        if state["runtime_id"] != runtime_id or not self._owner_present():
            raise AutomationError("runtime_changed", "Select the current owned Runtime")
        scope = json.loads(state["scope"] or "{}")
        if scope.get("pipeline_switch") is not True:
            raise AutomationError(
                "pipeline_switch_unavailable", "This Runtime has no qualified pipeline switch"
            )
        if epoch != scope.get("pipeline_epoch", 0):
            raise AutomationError(
                "pipeline_state_changed", "Refresh the pipeline switch before changing it"
            )
        snapshot = self.pipeline_snapshot(connection)
        if enabled and not self.enabled(connection):
            raise AutomationError(
                "automation_held", "The local owner must activate this qualified Runtime first"
            )
        if enabled and snapshot["pending_cancellations"]:
            raise AutomationError(
                "pipeline_stopping", "MR work is still stopping; no queue or agent may resume"
            )
        if enabled and self.snapshot(connection)["reconciliation_required"]:
            raise AutomationError(
                "reconciliation_required",
                "Uncertain work must be reconciled before arming pipelines",
            )
        changed = scope.get("pipeline_enabled") is not enabled
        if changed:
            scope["pipeline_enabled"] = enabled
            scope["pipeline_epoch"] = scope.get("pipeline_epoch", 0) + 1
            connection.execute(
                "UPDATE automation_state SET scope=?,observed=? WHERE singleton=1",
                (json.dumps(scope), time.time()),
            )
        exports, markers = [], []
        if not enabled:
            rows = connection.execute(
                "SELECT j.* FROM jobs j JOIN automation_jobs a ON a.job_id=j.id "
                "WHERE a.runtime_id=? AND j.kind='mr_fix' AND j.status IN ('queued','running')",
                (runtime_id,),
            ).fetchall()
            for row in rows:
                job = Job(row["id"], row["dedupe_key"], Event(**json.loads(row["event"])))
                connection.execute("UPDATE jobs SET cancel_requested=1 WHERE id=?", (job.id,))
                if row["status"] == "queued":
                    report = self.store.finish_in_transaction(
                        connection,
                        job,
                        "canceled",
                        {
                            "reason": "Pipeline automation turned Off; no automatic resumption",
                            "requires_human_review": False,
                        },
                    )
                    if report is not None:
                        exports.append((job.id, report))
                elif row["run_marker"] and re.fullmatch(r"autofix-[a-f0-9]{32}", row["run_marker"]):
                    stopping = connection.execute(
                        "SELECT id FROM automation_effects WHERE runtime_id=? "
                        "AND job_id=? AND kind='pipeline_stop' AND state='admitted'",
                        (runtime_id, job.id),
                    ).fetchone()
                    if stopping is None:
                        effect_id = str(uuid.uuid4())
                        connection.execute(
                            "INSERT INTO automation_effects(id,runtime_id,job_id,kind,created) "
                            "VALUES (?,?,?,'pipeline_stop',?)",
                            (effect_id, runtime_id, job.id, time.time()),
                        )
                        markers.append((job, row["run_marker"], effect_id))
        return {
            "snapshot": self.pipeline_snapshot(connection),
            "exports": exports,
            "markers": markers,
            "changed": changed,
        }

    def bind_job(self, connection, job_id, *, source="manual", replace=False):
        state = self._state(connection)
        connection.execute(
            "INSERT "
            + ("OR REPLACE " if replace else "")
            + "INTO automation_jobs VALUES (?,?,?,?,?,?,?)",
            (
                job_id,
                state["runtime_id"],
                self._execution_binding(state),
                state["release_id"],
                state["config_digest"],
                state["policy_digest"],
                source,
            ),
        )

    def model_selection_policy(self, *, connection=None):
        if connection is None:
            with self.store.snapshot() as snapshot:
                return self.model_selection_policy(connection=snapshot)
        state = self._state(connection)
        scope = json.loads(state["scope"] or "{}") if state else {}
        return scope.get("model_selection_policy")

    def covers_target(self, event, target, *, source="manual"):
        """Read-only affordance; execution/publication still require their own fresh grants."""
        from fnmatch import fnmatchcase

        with self.store.snapshot() as connection:
            if not self.admits(connection, event, source=source):
                return False
            scope = json.loads(self._state(connection)["scope"])
        if target.project_id != event.project_id or target.kind not in scope["target_classes"]:
            return False
        if not scope.get("coverage"):
            return True
        matches = [
            entry
            for entry in scope["coverage"]
            if entry["project_id"] == event.project_id
            and source in entry["intake_sources"]
            and event.kind in entry["event_classes"]
            and target.kind in entry["target_classes"]
            and any(fnmatchcase(target.branch, pattern) for pattern in entry["source_branches"])
            and any(
                fnmatchcase(target.target_branch, pattern) for pattern in entry["target_branches"]
            )
        ]
        return len(matches) == 1 or (
            target.kind == "pipeline_repair"
            and len(matches) > 1
            and _disjoint_failure_jobs(matches)
        )

    def claim_identity(self, connection):
        if self.runtime_id is None or not self.work_enabled(connection):
            return None
        state = dict(self._state(connection))
        state["authorization_id"] = self._execution_binding(state)
        return state

    @staticmethod
    def _execution_binding(state):
        scope = json.loads(state["scope"] or "{}")
        if scope.get("pipeline_switch"):
            return f"{state['authorization_id']}:{scope.get('pipeline_epoch', 0)}"
        return state["authorization_id"]

    def requires_failed_jobs(self, project_id: int | None = None):
        with self.store.snapshot() as connection:
            if not self.enabled(connection):
                return False
            scope = json.loads(self._state(connection)["scope"])
            if scope.get("failure_jobs"):
                return True
            return any(
                bool(entry.get("failure_jobs"))
                for entry in scope.get("coverage", ())
                if project_id is None or entry.get("project_id") == project_id
            )

    def require_failed_jobs(
        self, job, target, authorization, observations, *, allow_review: bool = False
    ):
        """Missing/unknown CI failure classes never turn into unchecked agent launches."""
        with self.store.snapshot() as connection:
            self.require_execution(job, target, authorization=authorization, connection=connection)
            scope = json.loads(self._state(connection)["scope"])
        scope_jobs = None
        if scope.get("failure_jobs"):
            mappings = [
                entry
                for entry in scope.get("failure_jobs", [])
                if authorization is not None
                and (entry["project_id"], entry["policy_id"], entry["rule_id"])
                == (target.project_id, authorization.policy_id, authorization.rule_id)
            ]
            if len(mappings) != 1:
                raise AutomationError(
                    "unsupported_pipeline_failure", "CI failure coverage is missing"
                )
            scope_jobs = mappings[0]["jobs"]
        rule_jobs = None
        if authorization is not None:
            rule_entries = [
                entry
                for entry in scope.get("coverage", ())
                if (entry["project_id"], entry["policy_id"], entry["id"])
                == (target.project_id, authorization.policy_id, authorization.rule_id)
            ]
            if len(rule_entries) == 1 and rule_entries[0].get("failure_jobs"):
                rule_jobs = rule_entries[0]["failure_jobs"]
        if scope_jobs is None and rule_jobs is None and observations is None:
            return None
        attribution = classify_pipeline_failures(
            observations,
            project_id=target.project_id,
            pipeline_id=job.event.pipeline_id,
            expected_sha=job.event.sha,
        )
        admitted = attribution.require_admitted_failures(allow_review=allow_review)
        for allowed in (scope_jobs, rule_jobs):
            if allowed is not None and any(name not in allowed for name in admitted):
                raise AutomationError(
                    "unsupported_pipeline_failure",
                    "Failed CI job is outside qualified code repair coverage",
                )
        return attribution

    def record_intent(self, connection, kind, identifier):
        state = self._state(connection)
        connection.execute(
            "INSERT INTO automation_pending_owners VALUES (?,?,?)",
            (kind, identifier, state["runtime_id"]),
        )

    def require_execution(self, job, target=None, *, connection=None, authorization=None):
        if connection is None:
            with self.store.snapshot() as current:
                return self.require_execution(
                    job, target, connection=current, authorization=authorization
                )
        if not self.work_enabled(connection):
            raise AutomationError(
                "automation_held", "Automation Hold refuses a new execution effect"
            )
        state = self._state(connection)
        row = connection.execute(
            "SELECT j.*,a.runtime_id AS admitted_runtime,a.release_id,a.config_digest,"
            "a.policy_digest,a.intake_source,a.authorization_id AS admitted_authorization "
            "FROM jobs j JOIN automation_jobs a ON a.job_id=j.id WHERE j.id=?",
            (job.id,),
        ).fetchone()
        if (
            row is None
            or row["dedupe_key"] != job.key
            or row["status"] != "running"
            or row["cancel_requested"]
            or row["admitted_authorization"] != self._execution_binding(state)
            or any(
                row[column] != state[key]
                for column, key in (
                    ("admitted_runtime", "runtime_id"),
                    ("release_id", "release_id"),
                    ("config_digest", "config_digest"),
                    ("policy_digest", "policy_digest"),
                )
            )
            or json.loads(row["event"]) != job.event.to_dict()
        ):
            raise AutomationError(
                "execution_not_admitted", "This job has no current execution authority"
            )
        scope = json.loads(state["scope"])
        if (
            scope.get("pipeline_statuses")
            and job.event.kind == "mr_fix"
            and target is not None
            and (target.kind != "pipeline_repair" or target.pipeline_status != "failed")
        ):
            raise AutomationError(
                "pipeline_not_failed", "Qualified MR-only execution requires a failed pipeline"
            )
        if row["intake_source"] not in scope["intake_sources"] or not self.admits(
            connection, job.event, source=row["intake_source"]
        ):
            raise AutomationError("policy_not_covered", "Job intake/event scope is not qualified")
        bound = json.loads(row["target"]) if row["target"] else None
        if scope.get("coverage") and target is not None:
            from fnmatch import fnmatchcase

            allowed = [
                entry
                for entry in scope["coverage"]
                if entry["project_id"] == target.project_id
                and row["intake_source"] in entry["intake_sources"]
                and job.event.kind in entry["event_classes"]
                and target.kind in entry["target_classes"]
                and any(fnmatchcase(target.branch, pattern) for pattern in entry["source_branches"])
                and any(
                    fnmatchcase(target.target_branch, pattern)
                    for pattern in entry["target_branches"]
                )
            ]
            disjoint = (
                target.kind == "pipeline_repair"
                and len(allowed) > 1
                and _disjoint_failure_jobs(allowed)
            )
            if disjoint and authorization is not None:
                failed = getattr(authorization, "failed_jobs", ())
                allowed = [
                    entry
                    for entry in allowed
                    if failed and set(failed) <= set(entry.get("failure_jobs") or ())
                ]
                disjoint = False
            if len(allowed) != 1 and not disjoint:
                raise AutomationError(
                    "policy_not_covered",
                    "Project/rule-specific target authority is missing or ambiguous",
                )
        if authorization is not None:
            expected = [
                entry
                for entry in authorization.catalog.coverage()
                if entry["project_id"] == job.event.project_id
                and entry["policy_id"] == authorization.policy_id
                and entry["id"] == authorization.rule_id
            ]
            if (
                target is None
                or authorization.job_id != job.id
                or authorization.target != target
                or authorization.policy_set_digest != state["policy_digest"]
                or authorization.catalog.owner.id != scope["automation_owner_id"]
                or not scope.get("coverage")
                or len(expected) != 1
                or allowed != expected
            ):
                raise AutomationError(
                    "policy_not_covered", "Selected standing rule does not match qualified coverage"
                )
        if target is not None and (
            bound != target.to_dict() or target.kind not in scope["target_classes"]
        ):
            raise AutomationError(
                "policy_not_covered", "Fresh target binding is missing or unsupported"
            )

    @contextmanager
    def effect(self, job, kind, *, target=None):
        if kind not in {"agent_launch", "publication"}:
            raise ValueError("Only explicit agent launch/publication effect seams are supported")
        with self.store.transaction() as connection:
            self.require_execution(job, target, connection=connection)
            state = self._state(connection)
            effect_id = str(uuid.uuid4())
            connection.execute(
                "INSERT INTO automation_effects(id,runtime_id,job_id,kind,created) "
                "VALUES (?,?,?,?,?)",
                (effect_id, state["runtime_id"], job.id, kind, time.time()),
            )
        permit = EffectAdmission(self, effect_id)
        try:
            yield permit
        finally:
            if not permit.completed:
                permit.complete(known=False, reason="effect_interrupted")

    def hold(self, runtime_id, *, reason="operator_hold", connection=None):
        if connection is None:
            with self.store.transaction() as current:
                return self.hold(runtime_id, reason=reason, connection=current)
        state = self._state(connection)
        if not state or not runtime_id or state["runtime_id"] != runtime_id:
            raise AutomationError(
                "runtime_changed", "The observed Runtime changed; refresh before acting"
            )
        connection.execute(
            "UPDATE automation_state SET enabled=0,hold_serial=hold_serial+1,"
            "reason_code=?,observed=? WHERE singleton=1",
            (reason, time.time()),
        )
        return self.snapshot(connection)

    def _require_owner(self, connection):
        owner = self.store.path.parent.stat().st_uid
        state = self._state(connection)
        if owner != os.getuid() or self.store.path.stat().st_uid != owner:
            raise AutomationError("owner_required", "This operation requires the local OS owner")
        if state["runtime_id"] and state["owner_uid"] != owner:
            raise AutomationError(
                "owner_required", "Runtime ownership does not match this OS owner"
            )
        return state

    def owner_epoch(self, connection=None):
        if connection is None:
            with self.store.snapshot() as current:
                return self.owner_epoch(current)
        return self._require_owner(connection)["runtime_id"]

    @staticmethod
    def _approval_reference(value):
        if not isinstance(value, str) or not REFERENCE.fullmatch(value):
            raise AutomationError(
                "approval_reference_required",
                "Supply a bounded non-sensitive owner approval reference",
            )

    def review_backlog(self, job_id, *, approval_ref):
        self._approval_reference(approval_ref)
        with self.store.transaction() as connection:
            self._require_owner(connection)
            job = connection.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
            if job is None or job["status"] != "queued":
                raise AutomationError(
                    "disposition_unavailable",
                    "Only an individually reviewed queued job can remain fenced",
                )
            connection.execute(
                "INSERT INTO automation_dispositions VALUES (?,'keep_held',?,?,?) "
                "ON CONFLICT(job_id) DO UPDATE SET decision='keep_held',"
                "approval_ref=excluded.approval_ref,"
                "owner_uid=excluded.owner_uid,observed=excluded.observed",
                (job_id, approval_ref, os.getuid(), time.time()),
            )

    def release_backlog(
        self, job_id, *, runtime_id, release_id, config_digest, policy_digest, approval_ref
    ):
        self._approval_reference(approval_ref)
        with self.store.transaction() as connection:
            state = self._require_owner(connection)
            if not self.enabled(connection):
                raise AutomationError(
                    "automation_held",
                    "Historical release requires explicit qualified owner activation",
                )
            if any(
                state[name] != value
                for name, value in (
                    ("runtime_id", runtime_id),
                    ("release_id", release_id),
                    ("config_digest", config_digest),
                    ("policy_digest", policy_digest),
                )
            ):
                raise AutomationError(
                    "identity_mismatch",
                    "Historical release must select the current exact Runtime/release/policy",
                )
            row = connection.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            reviewed = connection.execute(
                "SELECT 1 FROM automation_dispositions WHERE job_id=?", (job_id,)
            ).fetchone()
            if not row or row["status"] != "queued" or row["cancel_requested"] or not reviewed:
                raise AutomationError(
                    "disposition_unavailable",
                    "Selected historical work needs a prior reviewed queued disposition",
                )
            event = Event(**json.loads(row["event"]))
            if not self.admits(connection, event, source="manual"):
                raise AutomationError(
                    "policy_not_covered",
                    "Standing policy does not cover the selected historical event",
                )
            self.bind_job(connection, job_id, source="manual", replace=True)
            connection.execute(
                "UPDATE automation_dispositions SET decision='release',approval_ref=?,"
                "owner_uid=?,observed=? WHERE job_id=?",
                (approval_ref, os.getuid(), time.time(), job_id),
            )

    @contextmanager
    def _maintenance(self):
        with self.store.snapshot() as connection:
            self._require_owner(connection)
        descriptor = os.open(
            self.store.path.parent / "service.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600
        )
        with os.fdopen(descriptor, "a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise AutomationError(
                    "maintenance_requires_stop",
                    "Selected recovery requires the Runtime to be stopped",
                ) from None
            with self.store.transaction() as connection:
                self._require_owner(connection)
                connection.execute(
                    "UPDATE automation_state SET enabled=0,hold_serial=hold_serial+1,"
                    "reason_code='maintenance_hold',observed=? WHERE singleton=1",
                    (time.time(),),
                )
            yield

    def recover(self, subject, identifier, *, approval_ref, recover_processes=None):
        """Selected stopped-owner recovery; never replay work or erase uncertainty."""
        self._approval_reference(approval_ref)
        if subject in {"action", "receipt"}:
            try:
                if not isinstance(identifier, str) or str(uuid.UUID(identifier)) != identifier:
                    raise ValueError
            except (ValueError, AttributeError):
                raise AutomationError(
                    "invalid_recovery_subject", "Select one exact interrupted subject"
                ) from None
            with self._maintenance():
                return self._recover_pending(subject, identifier, approval_ref)
        if subject != "job" or type(identifier) is not int or identifier < 1:
            raise AutomationError(
                "invalid_recovery_subject", "Select one supported recovery subject explicitly"
            )
        from autofix.store import decode_report

        with self._maintenance():
            with self.store.snapshot() as connection:
                row = connection.execute("SELECT * FROM jobs WHERE id=?", (identifier,)).fetchone()
            if row is None or row["status"] != "running":
                raise AutomationError(
                    "recovery_unavailable",
                    "Only the selected interrupted running job can be recovered",
                )
            marker = row["run_marker"]
            if marker:
                if not re.fullmatch(r"autofix-[a-f0-9]{32}", marker) or recover_processes is None:
                    raise AutomationError(
                        "native_recovery_required",
                        "Owned process recovery requires its separate exact capability",
                    )
                recover_processes(marker)
            job = Job(row["id"], row["dedupe_key"], Event(**json.loads(row["event"])))
            report = decode_report(row["result"])
            report.update(
                {
                    "reason": "Owner-selected interrupted-work recovery; "
                    "reconcile preserved effects before any retry",
                    "requires_human_review": True,
                    "unknown_effects": True,
                    "recovery": {"approval_ref": approval_ref, "owner_uid": os.getuid()},
                }
            )
            with self.store.transaction() as connection:
                state = self._require_owner(connection)
                connection.execute(
                    "UPDATE automation_effects SET state='unknown',"
                    "reason_code='interrupted_work',completed=? "
                    "WHERE job_id=? AND state='admitted'",
                    (time.time(), identifier),
                )
                connection.execute(
                    "INSERT INTO automation_effects"
                    "(id,runtime_id,job_id,kind,state,reason_code,created) "
                    "VALUES (?,?,?,'legacy_work','unknown','interrupted_work',?)",
                    (str(uuid.uuid4()), state["runtime_id"] or "legacy", identifier, time.time()),
                )
                data = self.store.finish_in_transaction(connection, job, "needs_human", report)
            if data is not None:
                try:
                    self.store._write_report(job.id, data)
                except OSError:
                    pass  # SQLite evidence remains durable; never restore an older backup.
        return {
            "subject": subject,
            "id": identifier,
            "state": "needs_human",
            "requires_reconciliation": True,
        }

    def _recover_pending(self, subject, identifier, approval_ref):
        from autofix.controls import action_result

        with self.store.transaction() as connection:
            state = self._require_owner(connection)
            if subject == "receipt":
                changed = connection.execute(
                    "UPDATE webhook_receipts SET decision='interrupted',"
                    "reason_code='intake_interrupted',"
                    "reason='Owner-selected interruption; no replay was authorized' "
                    "WHERE id=? AND decision='pending'",
                    (identifier,),
                ).rowcount
            else:
                row = connection.execute(
                    "SELECT * FROM operator_actions WHERE id=? AND state='pending'",
                    (identifier,),
                ).fetchone()
                changed = bool(row)
                if row:
                    result = action_result(
                        "interrupted",
                        "Owner-selected interruption; use a new deliberate intent if approved",
                        job_id=row["job_id"],
                        reason_code="action_interrupted",
                    )
                    error = {
                        "code": "action_interrupted",
                        "message": result["message"],
                        "fields": [],
                        "related_job_ids": [],
                    }
                    body = {
                        "action_id": identifier,
                        "state": "interrupted",
                        "job_id": row["job_id"],
                        "replayed": False,
                        "result": result,
                        "observed_at": timestamp(now=True),
                    }
                    connection.execute(
                        "UPDATE operator_actions SET state='interrupted',finished=?,"
                        "result=?,error=?,response_status=409 WHERE id=?",
                        (time.time(), json.dumps(result), json.dumps(error), identifier),
                    )
                    connection.execute(
                        "UPDATE control_requests SET state='interrupted',response=?,"
                        "response_status=409 WHERE action_id=? AND state='pending'",
                        (json.dumps({"body": body, "error": error, "status": 409}), identifier),
                    )
            if not changed:
                raise AutomationError(
                    "recovery_unavailable", "Only the selected pending subject can be interrupted"
                )
            values = {"subject": subject, "id": identifier, "approval_ref": approval_ref}
            connection.execute(
                "INSERT INTO automation_owner_requests"
                "(id,runtime_id,owner_uid,kind,input,hold_serial,state,requested,completed) "
                "VALUES (?,?,?,'recover',?,?,'applied',?,?)",
                (
                    str(uuid.uuid4()),
                    state["runtime_id"] or "legacy",
                    os.getuid(),
                    json.dumps(values),
                    state["hold_serial"],
                    time.time(),
                    time.time(),
                ),
            )
        return {
            "subject": subject,
            "id": identifier,
            "state": "interrupted",
            "requires_reconciliation": False,
        }

    def request_enable(self, **values):
        expected = {
            "runtime_id",
            "release_id",
            "config_digest",
            "policy_digest",
            "readiness_ref",
            "reconciliation_ref",
        }
        if (
            set(values) != expected
            or any(
                not isinstance(values.get(name), str) or not HASH.fullmatch(values[name])
                for name in ("release_id", "config_digest", "policy_digest")
            )
            or any(
                not isinstance(values.get(name), str) or not REFERENCE.fullmatch(values[name])
                for name in ("readiness_ref", "reconciliation_ref")
            )
        ):
            raise AutomationError(
                "invalid_authorization",
                "Supply exact identities and bounded non-sensitive evidence references",
            )
        request_id = str(uuid.uuid4())
        with self.store.transaction() as connection:
            state = self._require_owner(connection)
            if not self._owner_present() or state["runtime_id"] != values["runtime_id"]:
                raise AutomationError(
                    "runtime_changed", "The current owned Runtime must be explicitly selected"
                )
            if any(
                state[name] != values[name]
                for name in ("release_id", "config_digest", "policy_digest")
            ):
                raise AutomationError(
                    "identity_mismatch",
                    "Release/configuration/policy identity does not match this Runtime",
                )
            connection.execute(
                "INSERT INTO automation_owner_requests(id,runtime_id,owner_uid,kind,input,"
                "hold_serial,requested) VALUES (?,?,?,'enable',?,?,?)",
                (
                    request_id,
                    values["runtime_id"],
                    os.getuid(),
                    json.dumps(values),
                    state["hold_serial"],
                    time.time(),
                ),
            )
        return request_id

    def pending_enable_requests(self):
        if self.runtime_id is None:
            return []
        with self.store.snapshot() as connection:
            return [
                {"id": row["id"], "hold_serial": row["hold_serial"], **json.loads(row["input"])}
                for row in connection.execute(
                    "SELECT * FROM automation_owner_requests "
                    "WHERE kind='enable' AND state='pending' "
                    "AND runtime_id=? ORDER BY requested,id",
                    (self.runtime_id,),
                )
            ]

    def reject_enable_request(self, request_id, code):
        with self.store.transaction() as connection:
            connection.execute(
                "UPDATE automation_owner_requests SET state='rejected',reason_code=?,completed=? "
                "WHERE id=? AND state='pending' AND runtime_id=?",
                (code, time.time(), request_id, self.runtime_id),
            )

    def _check_enable(self, connection, request):
        state = self._require_owner(connection)
        row = connection.execute(
            "SELECT * FROM automation_owner_requests WHERE id=? AND state='pending'",
            (request["id"],),
        ).fetchone()
        if (
            not row
            or state["runtime_id"] != self.runtime_id
            or request["runtime_id"] != self.runtime_id
        ):
            raise AutomationError(
                "runtime_changed", "Owner permission does not belong to this Runtime"
            )
        if row["hold_serial"] != state["hold_serial"]:
            raise AutomationError("automation_held", "A newer hold fences this enable request")
        if state["enabled"] or not self._owner_present():
            raise AutomationError(
                "transition_unavailable", "Runtime is already enabled or no longer owned"
            )
        if any(
            state[name] != request[name]
            for name in ("release_id", "config_digest", "policy_digest")
        ):
            raise AutomationError("identity_mismatch", "Owner permission identities changed")
        return state

    def prepare_enable(self, request, grant):
        if not isinstance(grant, ActivationGrant):
            raise AutomationError(
                "invalid_authorization", "An independently qualified activation grant is required"
            )
        grant.validate(request)
        with self.store.transaction() as connection:
            self._check_enable(connection, request)
            if connection.execute(
                "SELECT gap_count FROM security_audit_state WHERE singleton=1"
            ).fetchone()[0]:
                raise AutomationError(
                    "audit_review_required", "Missing security audit evidence requires owner review"
                )
            snapshot = self.snapshot(connection)
            pending = connection.execute(
                "SELECT COUNT(*) FROM control_requests WHERE state='pending'"
            ).fetchone()[0]
            pending += connection.execute(
                "SELECT COUNT(*) FROM webhook_receipts WHERE decision='pending'"
            ).fetchone()[0]
            if snapshot["reconciliation_required"] or pending:
                raise AutomationError(
                    "reconciliation_required",
                    "Uncertain/pending work needs individually authorized reconciliation",
                )
            if snapshot["active_work"]:
                raise AutomationError("draining", "Admitted work has not reached its safe boundary")
            unreviewed = connection.execute(
                "SELECT COUNT(*) FROM jobs j LEFT JOIN automation_jobs a ON a.job_id=j.id "
                "LEFT JOIN automation_dispositions d ON d.job_id=j.id AND d.decision='keep_held' "
                "WHERE j.status='queued' AND (a.runtime_id IS NULL OR a.runtime_id<>?) "
                "AND d.job_id IS NULL",
                (self.runtime_id,),
            ).fetchone()[0]
            if unreviewed:
                raise AutomationError(
                    "backlog_review_required",
                    "Historical work needs an explicit reviewed disposition",
                )
            effect_id = str(uuid.uuid4())
            connection.execute(
                "INSERT INTO automation_effects(id,runtime_id,kind,created) "
                "VALUES (?,?,'activation',?)",
                (effect_id, self.runtime_id, time.time()),
            )
        return effect_id

    def finish_effect(self, effect_id, *, state="complete", reason="safe_boundary"):
        if state not in {"complete", "unknown"}:
            raise ValueError(
                "Effect completion must preserve a known boundary or explicit uncertainty"
            )
        with self.store.transaction() as connection:
            connection.execute(
                "UPDATE automation_effects SET state=?,reason_code=?,completed=? "
                "WHERE id=? AND state='admitted'",
                (state, reason, time.time(), effect_id),
            )
            if state == "unknown":
                connection.execute(
                    "UPDATE automation_state SET enabled=0,hold_serial=hold_serial+1,"
                    "reason_code='unknown_effect',observed=? WHERE runtime_id="
                    "(SELECT runtime_id FROM automation_effects WHERE id=?)",
                    (time.time(), effect_id),
                )

    def record_cleanup_failure(self, job):
        """Retain unresolved owned resources even after an execution becomes terminal."""
        with self.store.transaction() as connection:
            admitted = connection.execute(
                "SELECT a.runtime_id,j.event FROM automation_jobs a "
                "JOIN jobs j ON j.id=a.job_id WHERE j.id=?",
                (job.id,),
            ).fetchone()
            if admitted is None or json.loads(admitted["event"]) != job.event.to_dict():
                raise AutomationError("execution_not_admitted", "Cleanup has no bound execution")
            if not connection.execute(
                "SELECT 1 FROM automation_effects WHERE job_id=? AND kind='cleanup' "
                "AND state='unknown'",
                (job.id,),
            ).fetchone():
                connection.execute(
                    "INSERT INTO automation_effects"
                    "(id,runtime_id,job_id,kind,state,reason_code,created,completed) "
                    "VALUES (?,?,?,'cleanup','unknown','cleanup_not_verified',?,?)",
                    (str(uuid.uuid4()), admitted["runtime_id"], job.id, time.time(), time.time()),
                )
            connection.execute(
                "UPDATE automation_state SET enabled=0,hold_serial=hold_serial+1,"
                "reason_code='cleanup_not_verified',observed=? WHERE runtime_id=?",
                (time.time(), admitted["runtime_id"]),
            )

    def commit_enable(self, request, grant, effect_id):
        with self.store.transaction() as connection:
            state = self._check_enable(connection, request)
            effect = connection.execute(
                "SELECT * FROM automation_effects WHERE id=? AND kind='activation' "
                "AND runtime_id=? AND state='admitted'",
                (effect_id, self.runtime_id),
            ).fetchone()
            if effect is None:
                raise AutomationError(
                    "invalid_authorization", "Activation preparation is not admitted"
                )
            scope = asdict(grant)
            if grant.pipeline_switch:
                previous = json.loads(state["scope"] or "{}")
                epoch = previous.get("pipeline_epoch", 0) + 1 if previous else 0
                scope.update(pipeline_enabled=False, pipeline_epoch=epoch)
            connection.execute(
                "UPDATE automation_state SET enabled=1,authorization_id=?,scope=?,"
                "reason_code='owner_enabled',observed=? WHERE singleton=1",
                (request["id"], json.dumps(scope), time.time()),
            )
            connection.execute(
                "UPDATE automation_owner_requests SET state='applied',completed=? WHERE id=?",
                (time.time(), request["id"]),
            )
            connection.execute(
                "UPDATE automation_effects SET state='complete',"
                "reason_code='activation_ready',completed=? WHERE id=?",
                (time.time(), effect_id),
            )

    def request_status(self, request_id):
        with self.store.snapshot() as connection:
            row = connection.execute(
                "SELECT id,state,reason_code,runtime_id FROM automation_owner_requests WHERE id=?",
                (request_id,),
            ).fetchone()
        if row is None:
            raise AutomationError("request_missing", "Unknown owner-local request")
        return dict(row)

    def snapshot(self, connection=None):
        if connection is None:
            with self.store.snapshot() as current:
                return self.snapshot(current)
        state = self._state(connection)
        runtime_id = state["runtime_id"] if state else None
        active = connection.execute(
            "SELECT COUNT(*) FROM jobs j JOIN automation_jobs a ON a.job_id=j.id "
            "WHERE j.status='running' AND a.runtime_id=?",
            (runtime_id,),
        ).fetchone()[0]
        historical = connection.execute(
            "SELECT COUNT(*) FROM jobs j LEFT JOIN automation_jobs a ON a.job_id=j.id "
            "WHERE j.status IN ('queued','running') AND (a.runtime_id IS NULL OR a.runtime_id<>?)",
            (runtime_id,),
        ).fetchone()[0]
        uncertain = connection.execute(
            "SELECT COUNT(*) FROM jobs j LEFT JOIN automation_jobs a ON a.job_id=j.id "
            "WHERE j.status='running' AND (a.runtime_id IS NULL OR a.runtime_id<>?)",
            (runtime_id,),
        ).fetchone()[0]
        effects = connection.execute(
            "SELECT COUNT(*) FROM automation_effects WHERE runtime_id=? AND state='admitted'",
            (runtime_id,),
        ).fetchone()[0]
        publication = connection.execute(
            "SELECT COUNT(*) FROM automation_effects "
            "WHERE runtime_id=? AND kind='publication' AND state='admitted'",
            (runtime_id,),
        ).fetchone()[0]
        uncertain += connection.execute(
            "SELECT COUNT(*) FROM automation_effects "
            "WHERE state='unknown' OR (state='admitted' AND runtime_id<>?)",
            (runtime_id,),
        ).fetchone()[0]
        uncertain += connection.execute(
            "SELECT gap_count FROM security_audit_state WHERE singleton=1"
        ).fetchone()[0]
        for kind, table, status_column, status in (
            ("action", "operator_actions", "state", "pending"),
            ("receipt", "webhook_receipts", "decision", "pending"),
        ):
            uncertain += connection.execute(
                f"SELECT COUNT(*) FROM {table} p LEFT JOIN automation_pending_owners a "
                f"ON a.id=p.id AND a.kind=? WHERE p.{status_column}=? "
                "AND (a.runtime_id IS NULL OR a.runtime_id<>?)",
                (kind, status, runtime_id),
            ).fetchone()[0]
        enabled = self.enabled(connection)
        return {
            "state": "enabled" if enabled else "draining" if active or effects else "held",
            "runtime_id": runtime_id,
            "release_id": state["release_id"] if state else None,
            "config_digest": state["config_digest"] if state else None,
            "policy_digest": state["policy_digest"] if state else None,
            "active_work": active,
            "publication_in_flight": publication,
            "historical_backlog": historical,
            "reconciliation_required": bool(uncertain),
            "reason_code": state["reason_code"] if state else "state_unavailable",
            "observed_at": timestamp(now=True),
        }
