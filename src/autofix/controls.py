"""One durable operator-control interface for HTTP and local CLI adapters.

Request reservation precedes bounded dependency reads. Effects and historical results
commit in one SQLite transaction. A retry consults the durable binding BEFORE admission
guards or pipeline selection. Pending reservations are never automatically re-executed.
"""

import hashlib
import json
import logging
import os
import pwd
import re
import time
import uuid
from dataclasses import dataclass

from autofix.automation import AutomationError
from autofix.browser_auth import BrowserAuthentication, BrowserSession
from autofix.candidate_replay import CandidateReplayError, inspect_preserved_candidate
from autofix.config import project_issue_label, project_owner_id
from autofix.failure_class import CODE_FAILURE, REVIEW_FAILURE, classify_pipeline
from autofix.gitlab import GitLabError
from autofix.model_selection import model_reference
from autofix.models import ALLOWED_TARGET_BRANCHES, Event, Identity, Job
from autofix.monitoring_types import OUTCOMES, APIError, display_text, object_json, timestamp
from autofix.processes import kill_tagged, stop_scope, tagged_pids
from autofix.ready_issues import ReadyIssues
from autofix.rules import issue_ready
from autofix.security_audit import (
    AuditError,
    AuditEvent,
    SecurityAudit,
    audience_category,
    canonical_uuid,
    safe_reason,
)
from autofix.targets import eligible_mr

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ControlReply:
    status: int
    body: dict


@dataclass(frozen=True)
class _MaintenanceAuthority:
    kind: str
    fingerprint: str
    owner_uid: int
    runtime_id: str | None
    approval_ref: str


def action_result(effect, message, **values):
    result = {
        "effect": effect,
        "job_id": None,
        "attempts_before": None,
        "attempts_after": None,
        "acknowledged_at": None,
        "reason_code": None,
        "message": message,
        "applied_at": None,
    }
    result.update(values)
    return result


def local_actor():
    identity = pwd.getpwuid(os.getuid())
    return {"kind": "local_cli", "id": str(identity.pw_uid), "label": identity.pw_name}


class OperatorControls:
    def __init__(self, settings, store, api=None, *, audit=None):
        self.settings = settings
        self.store = store
        self.api = api
        self.audit = (
            audit
            if audit is not None
            else SecurityAudit(store, retention_days=settings.audit_retention_days)
        )

    def _audit_action(
        self, connection, action_id, kind, outcome, *, reason=None, actor=None, audience=None
    ):
        row = connection.execute(
            "SELECT actor,requested_resource,job_id,kind FROM operator_actions WHERE id=?",
            (action_id,),
        ).fetchone()
        actor = object_json(row["actor"]) if row else actor or {}
        principal_kind, principal_id = "anonymous", None
        if actor.get("kind") == "dashboard_operator" and canonical_uuid(actor.get("id")):
            principal_kind, principal_id = "dashboard_operator", actor["id"]
        elif actor.get("kind") == "local_cli":
            self.store.automation.owner_epoch(connection)
            principal_kind, principal_id = "local_cli", str(os.getuid())
        resource_kind, resource_id = "control", None
        resource = object_json(row["requested_resource"]) if row else {}
        if row and row["kind"] in {"hold", "pipeline_switch"}:
            resource_kind = "automation"
        elif row and row["job_id"] is not None:
            resource_kind, resource_id = "job", row["job_id"]
        elif (
            resource.get("resource_type") in {"issue", "merge_request"}
            and type(resource.get("project_id")) is int
            and 0 < resource["project_id"] < 2**63
            and type(resource.get("resource_iid")) is int
            and 0 < resource["resource_iid"] < 2**63
        ):
            resource_kind = resource["resource_type"]
            resource_id = f"{resource['project_id']}:{resource['resource_iid']}"
        self.audit.record(
            AuditEvent(
                kind,
                principal_kind=principal_kind,
                principal_id=principal_id,
                audience=audience or "unknown",
                resource_kind=resource_kind,
                resource_id=resource_id,
                outcome=outcome,
                reason_code=safe_reason(reason) if reason else None,
                action_id=action_id if canonical_uuid(action_id) else None,
            ),
            connection=connection,
        )

    def _validate(self, kind, data, key, actor):
        if not isinstance(key, str) or not re.fullmatch(r"[!-~]{1,128}", key):
            raise APIError(
                422,
                "idempotency_key_required",
                "Supply an opaque Idempotency-Key of 1 to 128 printable ASCII characters.",
            )
        expected = {
            "start": {"project_id", "resource_type", "resource_iid"},
            "reset_budget": {"project_id", "mr_iid"},
            "replay_candidate": {"job_id"},
            "cancel": {"job_id"},
            "acknowledge": {"job_id"},
            "hold": {"runtime_id"},
            "pipeline_switch": {"runtime_id", "enabled", "epoch"},
            "set_default_model": {"model", "revision"},
            "set_execution_limits": {
                "default_step_limit",
                "retry_step_limit",
                "repair_attempt_limit",
                "revision",
            },
        }
        if kind == "reset_budget":
            allowed_keys = [{"project_id", "mr_iid"}, {"project_id", "issue_iid"}]
        elif kind == "start":
            required = {"project_id", "resource_type", "resource_iid"}
            allowed_keys = [
                required | extra
                for extra in (
                    set(),
                    {"model"},
                    {"target_branch"},
                    {"model", "target_branch"},
                    {"resume_from_job_id"},
                    {"model", "resume_from_job_id"},
                )
            ]
        elif kind == "set_execution_limits":
            base = {"default_step_limit", "retry_step_limit", "repair_attempt_limit", "revision"}
            optional = ("auto_recovery_enabled", "job_reviewer_enabled", "job_reviewer_model")
            allowed_keys = [
                base | {k for idx, k in enumerate(optional) if mask & (1 << idx)}
                for mask in range(1 << len(optional))
            ]
        elif kind in expected:
            allowed_keys = [expected[kind]]
        else:
            allowed_keys = []
        matched_keys = next(
            (keys for keys in allowed_keys if isinstance(data, dict) and set(data) == keys),
            None,
        )
        if (
            kind not in expected
            or matched_keys is None
            or (
                kind == "start"
                and (
                    not isinstance(data.get("resource_type"), str)
                    or data["resource_type"] not in {"issue", "merge_request"}
                )
            )
            or any(
                type(data.get(name)) is not int or not 1 <= data[name] < 2**63
                for name in matched_keys
                - {
                    "resource_type",
                    "runtime_id",
                    "enabled",
                    "epoch",
                    "model",
                    "revision",
                    "target_branch",
                    "auto_recovery_enabled",
                    "job_reviewer_enabled",
                    "job_reviewer_model",
                }
            )
        ):
            raise APIError(422, "invalid_fields", "Supply only configured resource identifiers.")
        if "target_branch" in data:
            if data.get("resource_type") != "issue":
                raise APIError(
                    422,
                    "invalid_fields",
                    "Target branch selection is only supported for issues, not merge requests.",
                )
            if (
                not isinstance(data["target_branch"], str)
                or data["target_branch"] not in ALLOWED_TARGET_BRANCHES
            ):
                raise APIError(
                    422,
                    "invalid_fields",
                    "Choose a supported target branch: main or staging.",
                )
        if "model" in data:
            model_reference(data["model"])
        if kind == "set_default_model":
            if type(data["revision"]) is not int or not 0 <= data["revision"] < 2**53:
                raise APIError(422, "invalid_fields", "Supply the observed settings revision.")
        if kind == "set_execution_limits":
            from autofix.execution_limits import DEFAULT_JOB_REVIEWER_MODEL, validate_limits

            validate_limits(
                data["default_step_limit"],
                data["retry_step_limit"],
                data["repair_attempt_limit"],
                data.get("auto_recovery_enabled", True),
                data.get("job_reviewer_enabled", True),
                data.get("job_reviewer_model", DEFAULT_JOB_REVIEWER_MODEL),
            )
            if type(data["revision"]) is not int or not 0 <= data["revision"] < 2**53:
                raise APIError(
                    422, "invalid_fields", "Supply the observed execution limits revision."
                )
        if kind == "pipeline_switch" and (
            type(data.get("enabled")) is not bool
            or type(data.get("epoch")) is not int
            or not 0 <= data["epoch"] < 2**63
        ):
            raise APIError(
                422, "invalid_fields", "Supply the observed pipeline epoch and an enabled boolean."
            )
        if kind in {"hold", "pipeline_switch"}:
            try:
                if (
                    not isinstance(data["runtime_id"], str)
                    or str(uuid.UUID(data["runtime_id"])) != data["runtime_id"]
                ):
                    raise ValueError
            except (ValueError, AttributeError):
                raise APIError(
                    422, "invalid_fields", "Select the observed Runtime identity."
                ) from None
        if (
            set(actor) != {"kind", "id", "label"}
            or actor["kind"] not in {"dashboard_operator", "local_cli"}
            or not isinstance(actor["id"], str)
            or not 1 <= len(actor["id"]) <= 128
            or not isinstance(actor["label"], str)
            or not 1 <= len(actor["label"]) <= 256
        ):
            raise APIError(403, "actor_invalid", "Controls require a verified local actor.")

    def _insert(self, connection, action_id, kind, data, actor, *, audience="local"):
        resource, job_id = None, None
        if kind == "start":
            resource = {
                "project_id": data["project_id"],
                "resource_type": data["resource_type"],
                "resource_iid": data["resource_iid"],
            }
        elif kind == "reset_budget":
            if "issue_iid" in data:
                resource = {
                    "project_id": data["project_id"],
                    "resource_type": "issue",
                    "resource_iid": data["issue_iid"],
                }
            else:
                resource = {
                    "project_id": data["project_id"],
                    "resource_type": "merge_request",
                    "resource_iid": data["mr_iid"],
                }
        elif kind not in {
            "hold",
            "pipeline_switch",
            "set_default_model",
            "set_execution_limits",
        }:
            job = connection.execute(
                "SELECT event FROM jobs WHERE id=?", (data["job_id"],)
            ).fetchone()
            if job:
                job_id = data["job_id"]
                event = object_json(job["event"])
                if (
                    type(event.get("project_id")) is int
                    and event["project_id"] > 0
                    and type(event.get("iid")) is int
                    and event["iid"] > 0
                    and event.get("kind") in {"issue_fix", "mr_fix", "mr_success"}
                ):
                    resource = {
                        "project_id": event["project_id"],
                        "resource_type": "issue"
                        if event["kind"] == "issue_fix"
                        else "merge_request",
                        "resource_iid": event["iid"],
                    }
        result = action_result("pending", "Control request is being processed.", job_id=job_id)
        connection.execute(
            "INSERT INTO operator_actions(id,kind,state,actor,requested_resource,"
            "project_id,job_id,requested,result,response_status) "
            "VALUES (?,?,'pending',?,?,?,?,?,?,202)",
            (
                action_id,
                kind,
                json.dumps(actor),
                json.dumps(resource) if resource else None,
                resource["project_id"] if resource else None,
                job_id,
                time.time(),
                json.dumps(result),
            ),
        )
        self.store.automation.record_intent(connection, "action", action_id)
        self._audit_action(connection, action_id, "control_request", "pending", audience=audience)
        return {
            "action_id": action_id,
            "state": "pending",
            "job_id": job_id,
            "replayed": False,
            "result": result,
            "observed_at": timestamp(now=True),
        }

    def _save(self, connection, action_id, key_hash, result, state, status, error=None):
        body = {
            "action_id": action_id,
            "state": state,
            "job_id": result["job_id"],
            "replayed": False,
            "result": result,
            "observed_at": timestamp(now=True),
        }
        failure = (
            {
                "code": error.code,
                "message": error.message,
                "related_job_ids": error.related_job_ids,
                "fields": error.fields,
            }
            if error
            else None
        )
        payload = {"body": body, "error": failure, "status": status}
        connection.execute(
            "UPDATE operator_actions SET state=?,job_id=?,finished=?,result=?,"
            "error=?,response_status=? WHERE id=?",
            (
                state,
                result["job_id"],
                time.time(),
                json.dumps(result),
                json.dumps(failure) if failure else None,
                status,
                action_id,
            ),
        )
        if key_hash:
            connection.execute(
                "UPDATE control_requests SET state=?,response=?,response_status=? "
                "WHERE key_hash=? AND action_id=?",
                (state, json.dumps(payload), status, key_hash, action_id),
            )
        self._audit_action(
            connection,
            action_id,
            "control_result",
            "refused" if error else "interrupted" if state == "interrupted" else "allowed",
            reason=error.code if error else result.get("reason_code"),
        )
        return payload

    def _reject(self, connection, action_id, key_hash, error):
        result = action_result("rejected", error.message, reason_code=error.code)
        return self._save(connection, action_id, key_hash, result, "rejected", error.status, error)

    @staticmethod
    def _reply(payload, replayed=False):
        body = payload["body"]
        if payload["error"]:
            error = payload["error"]
            failure = APIError(
                payload["status"],
                error["code"],
                error["message"],
                fields=error["fields"],
                related_job_ids=error["related_job_ids"],
                action_id=body["action_id"],
            )
            failure.audit_recorded = True
            raise failure
        body["replayed"] = replayed
        body["observed_at"] = timestamp(now=True)
        return ControlReply(payload["status"], body)

    def _busy(self, connection, data):
        category = "issue" if data["resource_type"] == "issue" else "mr"
        resource = f"{category}:{data['project_id']}:{data['resource_iid']}"
        known = {resource}
        if category == "issue":
            known |= {
                row[0]
                for row in connection.execute(
                    "SELECT DISTINCT target_resource FROM jobs "
                    "WHERE resource=? AND target_resource IS NOT NULL",
                    (resource,),
                )
            }
        return sorted(
            {
                job_id
                for target in known
                for job_id in self.store.active_for_resource(connection, target)
            }
        )[:101]

    def _select_event(self, data):
        project_id, iid = data["project_id"], data["resource_iid"]
        configured_owner = project_owner_id(self.settings, project_id)
        owner = (
            Identity(configured_owner, "configured-owner")
            if type(configured_owner) is int and configured_owner > 0
            else None
        )
        issue_label = project_issue_label(self.settings, project_id)
        if data["resource_type"] == "issue":
            # Recheck readiness at admission, not only at execution. Owner/readiness
            # filtering stays server-side; the browser supplies identifiers only.
            if self.api is not None and owner is not None:
                try:
                    issue = self.api.issue(project_id, iid)
                except APIError:
                    raise
                except Exception:
                    raise APIError(
                        503,
                        "dependency_unavailable",
                        "Issue readiness is temporarily unavailable.",
                    ) from None
                if not issue_ready(issue, owner, issue_label):
                    raise APIError(
                        409,
                        "issue_not_ready",
                        "The issue is not open, assigned to the Automation Owner "
                        f"and labelled {issue_label}.",
                    )
                if project_id in self.settings.projects:
                    try:
                        blockers = ReadyIssues(self.settings, lambda: None).inspect_issue(
                            {**issue, "project_id": project_id, "iid": iid},
                            project_id,
                            api=self.api,
                        )
                    except Exception:
                        raise APIError(
                            503,
                            "dependency_unavailable",
                            "Issue blocker status is temporarily unavailable.",
                        ) from None
                    if blockers["blocker_status"] == "blocked":
                        raise APIError(
                            409,
                            "issue_blocked",
                            "The issue is blocked by open prerequisites.",
                        )
            target_branch = data.get("target_branch") or ""
            if (
                target_branch
                and self.api is not None
                and callable(getattr(self.api, "branch", None))
            ):
                try:
                    self.api.branch(project_id, target_branch)
                except GitLabError as exc:
                    if exc.status == 404:
                        raise APIError(
                            409,
                            "target_branch_not_found",
                            f"Target branch '{target_branch}' does not exist in GitLab.",
                        ) from None
                    raise APIError(
                        503,
                        "dependency_unavailable",
                        "Target branch availability is temporarily unavailable.",
                    ) from None
                except Exception:
                    raise APIError(
                        503,
                        "dependency_unavailable",
                        "Target branch availability is temporarily unavailable.",
                    ) from None
            event = Event(
                "issue_fix",
                project_id,
                iid,
                branch=f"fix/issue-{iid}",
                target_branch=target_branch,
            )
            if target_branch:
                from autofix.targets import ExecutionTarget

                preview = ExecutionTarget(
                    project_id,
                    event.branch,
                    target_branch,
                    "issue_new",
                    issue_iid=iid,
                )
                if not self.store.automation.covers_target(event, preview):
                    raise APIError(
                        409,
                        "policy_not_covered",
                        f"Standing policy does not allow target branch '{target_branch}'.",
                    )
            return event
        if self.api is None:
            raise APIError(
                503, "dependency_unavailable", "MR pipeline selection is temporarily unavailable."
            )
        try:
            mr = self.api.mr(project_id, iid)
            if owner is not None and not eligible_mr(mr, project_id, owner.id):
                raise APIError(
                    409,
                    "mr_not_eligible",
                    "The MR is closed, forked or not authored by the Automation Owner.",
                )
            pipelines = self.api.mr_pipelines(project_id, iid)
            selected = max(pipelines, key=lambda item: int(item["id"])) if pipelines else None
            if selected is None:
                raise APIError(
                    409, "pipeline_unavailable", "The MR has no observed pipeline to select."
                )
            if selected.get("status") not in {"success", "failed", "canceled"}:
                raise APIError(
                    409, "pipeline_nonterminal", "The latest selected MR pipeline is not terminal."
                )
            if not isinstance(mr.get("source_branch"), str) or not mr["source_branch"]:
                raise ValueError("Missing observed branch")
            status = selected["status"]
            pipeline_id = int(selected["id"])
            sha = selected.get("sha") or ""
            # Reclassify the exact selected pipeline at admission (unwrapping child
            # pipelines when present). Review-gate failures require review-remediation
            # mode; size-gate, deferred-toolchain, infrastructure and unrecognized
            # failures are never auto-fix targets.
            if status == "failed" and callable(getattr(self.api, "failed_jobs", None)):
                assessment = classify_pipeline(self.api, project_id, pipeline_id)
                if assessment.classification == REVIEW_FAILURE:
                    if not self.settings.review_remediation:
                        raise APIError(
                            409,
                            "review_remediation_required",
                            "The latest pipeline failed the review gate; review remediation "
                            "is not enabled.",
                        )
                    project = self.settings.projects.get(project_id)
                    if project is None or not project.reviewer_user_ids:
                        raise APIError(
                            409,
                            "reviewer_required",
                            "Review remediation requires configured reviewer user IDs.",
                        )
                elif assessment.classification != CODE_FAILURE:
                    raise APIError(
                        409,
                        "pipeline_failure_not_repairable",
                        "The latest pipeline failure is infrastructure or unrecognized; "
                        f"review is required ({assessment.reason}).",
                    )
            return Event(
                "mr_success" if status == "success" else "mr_fix",
                project_id,
                iid,
                pipeline_id,
                sha,
                mr["source_branch"],
                status,
            )
        except APIError:
            raise
        except Exception:
            raise APIError(
                503, "dependency_unavailable", "MR pipeline selection is temporarily unavailable."
            ) from None

    def apply(self, kind, data, *, key, actor):
        try:
            return self._apply(kind, data, key=key, actor=actor)
        except AuditError:
            if kind == "hold":
                self._safety_hold(data, key, actor)
            elif kind == "pipeline_switch" and data.get("enabled") is False:
                self._safety_pipeline_off(data, key, actor)
            raise
        except APIError as error:
            if not getattr(error, "audit_recorded", False):
                self._unbound_refusal(error, actor)
            raise

    def _unbound_refusal(self, error, actor):
        principal_kind, principal_id, audience = "anonymous", None, "local"
        with self.store.transaction() as connection:
            if isinstance(actor, BrowserSession):
                audience = audience_category(actor.audience)
                try:
                    current = BrowserAuthentication(self.store).authorize(connection, actor)
                except APIError:
                    pass
                else:
                    principal_kind, principal_id = "dashboard_operator", current.operator["id"]
            elif isinstance(actor, dict) and actor.get("kind") == "local_cli":
                self.store.automation.owner_epoch(connection)
                principal_kind, principal_id = "local_cli", str(os.getuid())
            self.audit.record(
                AuditEvent(
                    "control_result",
                    principal_kind=principal_kind,
                    principal_id=principal_id,
                    audience=audience,
                    resource_kind="control",
                    outcome="refused",
                    reason_code=safe_reason(error.code),
                ),
                connection=connection,
            )
        error.audit_recorded = True

    def _safety_hold(self, data, key, actor):
        """Fail closed without pretending the requested audited action succeeded."""
        with self.store.transaction() as connection:
            if isinstance(actor, BrowserSession):
                current = BrowserAuthentication(self.store).authorize(connection, actor)
                verified = {
                    "kind": "dashboard_operator",
                    "id": current.operator["id"],
                    "label": current.operator["username"],
                }
            else:
                self.store.automation.owner_epoch(connection)
                verified = local_actor()
            self._validate("hold", data, key, verified)
            if connection.execute(
                "SELECT 1 FROM control_requests WHERE key_hash=?",
                (hashlib.sha256(key.encode()).hexdigest(),),
            ).fetchone():
                return  # A historical/conflicting intent must never become a fresh hold.
            self.store.automation.hold(
                data["runtime_id"], reason="audit_unavailable", connection=connection
            )
            self.audit.mark_gap(connection)

    def _safety_pipeline_off(self, data, key, actor):
        """Audit loss must not silently keep MR agents armed; never fabricate success."""
        with self.store.transaction() as connection:
            if isinstance(actor, BrowserSession):
                current = BrowserAuthentication(self.store).authorize(connection, actor)
                verified = {
                    "kind": "dashboard_operator",
                    "id": current.operator["id"],
                    "label": current.operator["username"],
                }
            else:
                self.store.automation.owner_epoch(connection)
                verified = local_actor()
            self._validate("pipeline_switch", data, key, verified)
            if connection.execute(
                "SELECT 1 FROM control_requests WHERE key_hash=?",
                (hashlib.sha256(key.encode()).hexdigest(),),
            ).fetchone():
                return
            effects = self.store.automation.switch_pipeline(
                data["runtime_id"], data["epoch"], False, connection=connection
            )
            self.audit.mark_gap(connection)
        self._pipeline_cleanup(effects)

    def _pipeline_cleanup(self, effects):
        for job_id, report in effects["exports"]:
            try:
                self.store._write_report(job_id, report)
            except OSError:
                log.warning("Pipeline cancellation report retained in SQLite")
        for job, run_marker, effect_id in effects["markers"]:
            try:
                stop_scope(run_marker)
                kill_tagged(run_marker)
                if tagged_pids(run_marker):
                    raise RuntimeError("Owned MR processes remain after cancellation")
            except (OSError, RuntimeError):
                self.store.automation.finish_effect(
                    effect_id, state="unknown", reason="pipeline_stop_failed"
                )
                self.store.automation.record_cleanup_failure(job)
                raise APIError(
                    503, "pipeline_stop_failed", "Owned MR cleanup needs reconciliation."
                ) from None
            self.store.automation.finish_effect(effect_id, reason="pipeline_agent_closed")

    def apply_maintenance(self, kind, data, *, key, approval_ref):
        """Local OS-owner capability for one exact existing control/subject only."""
        try:
            return self._apply_maintenance(kind, data, key=key, approval_ref=approval_ref)
        except APIError as error:
            if not getattr(error, "audit_recorded", False):
                self._unbound_refusal(error, local_actor())
            raise

    def _apply_maintenance(self, kind, data, *, key, approval_ref):
        if kind not in {"cancel", "acknowledge", "reset_budget"}:
            raise APIError(
                403,
                "maintenance_scope_invalid",
                "Maintenance does not authorize start/launch/publication.",
            )
        self.store.automation._approval_reference(approval_ref)
        actor = local_actor()
        self._validate(kind, data, key, actor)
        fingerprint = hashlib.sha256(
            json.dumps(
                {"kind": kind, "input": data}, sort_keys=True, separators=(",", ":")
            ).encode()
        ).hexdigest()
        authority = _MaintenanceAuthority(
            kind, fingerprint, os.getuid(), self.store.automation.owner_epoch(), approval_ref
        )
        return self._apply(kind, data, key=key, actor=actor, maintenance=authority)

    def _maintenance_allowed(self, connection, authority, kind, fingerprint):
        return bool(
            isinstance(authority, _MaintenanceAuthority)
            and authority.kind == kind
            and authority.fingerprint == fingerprint
            and authority.owner_uid == os.getuid()
            and authority.runtime_id == self.store.automation.owner_epoch(connection)
        )

    def _apply(self, kind, data, *, key, actor, selected_event=None, maintenance=None):
        # selected_event is the retained low-level Runtime.run_once seam for an
        # already backend-selected Event. Neither HTTP nor ordinary CLI input
        # exposes it. New supervised CLI requests use the normal selector too.
        proof = actor if isinstance(actor, BrowserSession) else None
        audit_audience = audience_category(proof.audience) if proof else "local"
        if maintenance is not None and proof is not None:
            raise APIError(403, "owner_required", "Maintenance authority is local OS-owner only.")
        if proof:
            if proof.operator is None:
                raise APIError(
                    401, "authentication_required", "Sign in before requesting controls."
                )
            actor = {
                "kind": "dashboard_operator",
                "id": proof.operator["id"],
                "label": proof.operator["username"],
            }
        elif isinstance(actor, dict) and actor.get("kind") == "dashboard_operator":
            raise APIError(
                401, "authentication_required", "Controls require a verified browser session."
            )
        self._validate(kind, data, key, actor)
        data = dict(data)
        actor = {**actor, "label": display_text(actor["label"], self.settings, 256)}
        key_hash = hashlib.sha256(key.encode()).hexdigest()
        fingerprint = hashlib.sha256(
            json.dumps(
                {"kind": kind, "input": data}, sort_keys=True, separators=(",", ":")
            ).encode()
        ).hexdigest()
        replayed, payload = False, None
        pipeline_effects = None
        pipeline_epoch = None
        with self.store.transaction() as connection:
            if proof:
                BrowserAuthentication(self.store).authorize(connection, proof)
            bound = connection.execute(
                "SELECT * FROM control_requests WHERE key_hash=?", (key_hash,)
            ).fetchone()
            if bound:
                if (bound["principal_kind"], bound["principal_id"]) != (actor["kind"], actor["id"]):
                    action_id = str(uuid.uuid4())
                    self._insert(connection, action_id, kind, data, actor, audience=audit_audience)
                    payload = self._reject(
                        connection,
                        action_id,
                        None,
                        APIError(
                            409,
                            "idempotency_actor_conflict"
                            if bound["principal_kind"] is not None
                            else "idempotency_owner_unavailable",
                            "This request key cannot be used by the current principal.",
                        ),
                    )
                elif bound["fingerprint"] != fingerprint:
                    action_id = str(uuid.uuid4())
                    self._insert(connection, action_id, kind, data, actor, audience=audit_audience)
                    payload = self._reject(
                        connection,
                        action_id,
                        None,
                        APIError(
                            409,
                            "idempotency_conflict",
                            "This request key is already bound to a different "
                            "operation, subject or input.",
                        ),
                    )
                else:
                    connection.execute(
                        "UPDATE operator_actions SET replay_count=replay_count+1 WHERE id=?",
                        (bound["action_id"],),
                    )
                    payload = json.loads(bound["response"])
                    replayed = True
                    self._audit_action(
                        connection,
                        bound["action_id"],
                        "control_replay",
                        "refused" if payload["error"] else "replayed",
                        reason=payload["error"]["code"] if payload["error"] else None,
                        actor=actor,
                        audience=audit_audience,
                    )
            else:
                action_id = str(uuid.uuid4())
                body = self._insert(
                    connection, action_id, kind, data, actor, audience=audit_audience
                )
                pending = {"body": body, "error": None, "status": 202}
                connection.execute(
                    "INSERT INTO control_requests(key_hash,fingerprint,action_id,state,response,"
                    "response_status,principal_kind,principal_id) VALUES (?,?,?,?,?,202,?,?)",
                    (
                        key_hash,
                        fingerprint,
                        action_id,
                        "pending",
                        json.dumps(pending),
                        actor["kind"],
                        actor["id"],
                    ),
                )
                if kind == "set_default_model":
                    before = self.store.model_selection.get_settings(connection=connection)
                    try:
                        after = self.store.model_selection.set_default(
                            data["model"], data["revision"], actor, connection=connection
                        )
                    except APIError as error:
                        payload = self._reject(connection, action_id, key_hash, error)
                    else:
                        changed = before["revision"] != after["revision"]
                        result = action_result(
                            "default_model_saved" if changed else "default_model_unchanged",
                            "Shared default saved for new work only; no job was started.",
                            default_model_before=before["default_model"],
                            default_model_after=after["default_model"],
                            settings_revision=after["revision"],
                            applied_at=timestamp(now=True),
                        )
                        payload = self._save(
                            connection,
                            action_id,
                            key_hash,
                            result,
                            "applied" if changed else "no_op",
                            200,
                        )
                elif kind == "set_execution_limits":
                    before = self.store.execution_limits.get_limits(
                        self.settings, connection=connection
                    )
                    try:
                        after = self.store.execution_limits.set_limits(
                            data["default_step_limit"],
                            data["retry_step_limit"],
                            data["repair_attempt_limit"],
                            data["revision"],
                            actor,
                            auto_recovery_enabled=data.get("auto_recovery_enabled"),
                            job_reviewer_enabled=data.get("job_reviewer_enabled"),
                            job_reviewer_model=data.get("job_reviewer_model"),
                            settings=self.settings,
                            connection=connection,
                        )
                    except APIError as error:
                        payload = self._reject(connection, action_id, key_hash, error)
                    else:
                        changed = before["revision"] != after["revision"]
                        result = action_result(
                            "execution_limits_saved" if changed else "execution_limits_unchanged",
                            "Shared execution limits saved for new work only; no job was started.",
                            settings_revision=after["revision"],
                            applied_at=timestamp(now=True),
                        )
                        payload = self._save(
                            connection,
                            action_id,
                            key_hash,
                            result,
                            "applied" if changed else "no_op",
                            200,
                        )
                elif kind == "pipeline_switch":
                    try:
                        pipeline_effects = self.store.automation.switch_pipeline(
                            data["runtime_id"],
                            data["epoch"],
                            data["enabled"],
                            connection=connection,
                        )
                    except AutomationError as error:
                        payload = self._reject(
                            connection, action_id, key_hash, APIError(409, error.code, str(error))
                        )
                    else:
                        result = action_result(
                            "pipeline_armed" if data["enabled"] else "pipeline_disabled",
                            "Future failed-pipeline webhooks armed; no prior work was resumed."
                            if data["enabled"]
                            else "Pipeline Off: stop requested; monitoring remains read-only.",
                            applied_at=timestamp(now=True),
                        )
                        payload = self._save(
                            connection,
                            action_id,
                            key_hash,
                            result,
                            "applied" if pipeline_effects["changed"] else "no_op",
                            202 if pipeline_effects["snapshot"]["state"] == "stopping" else 200,
                        )
                elif kind == "hold":
                    try:
                        snapshot = self.store.automation.hold(
                            data["runtime_id"], connection=connection
                        )
                    except AutomationError as error:
                        payload = self._reject(
                            connection, action_id, key_hash, APIError(409, error.code, str(error))
                        )
                    else:
                        result = action_result(
                            "hold_requested",
                            "Hold requested; admitted work is draining."
                            if snapshot["state"] == "draining"
                            else "Automation Hold established; no new execution is admitted.",
                            applied_at=timestamp(now=True),
                        )
                        payload = self._save(
                            connection, action_id, key_hash, result, "applied", 200
                        )
                elif "project_id" in data and data["project_id"] not in self.settings.projects:
                    payload = self._reject(
                        connection,
                        action_id,
                        key_hash,
                        APIError(422, "project_not_allowed", "Choose a configured project."),
                    )
                elif maintenance is not None and not self._maintenance_allowed(
                    connection, maintenance, kind, fingerprint
                ):
                    payload = self._reject(
                        connection,
                        action_id,
                        key_hash,
                        APIError(
                            409,
                            "maintenance_scope_changed",
                            "Owner maintenance scope changed; no effect was admitted.",
                        ),
                    )
                elif not self.store.automation.enabled(
                    connection
                ) and not self._maintenance_allowed(connection, maintenance, kind, fingerprint):
                    payload = self._reject(
                        connection,
                        action_id,
                        key_hash,
                        APIError(409, "automation_held", "Automation Hold refuses this control."),
                    )
                elif (
                    kind not in {"cancel", "hold", "pipeline_switch"}
                    and not self.store.automation.work_enabled(connection)
                    and not self._maintenance_allowed(connection, maintenance, kind, fingerprint)
                ):
                    payload = self._reject(
                        connection,
                        action_id,
                        key_hash,
                        APIError(
                            409,
                            "pipeline_automation_off",
                            "Pipeline automation is Off; no selection or work was started.",
                        ),
                    )
                elif kind == "start":
                    pipeline = self.store.automation.pipeline_snapshot(connection)
                    if pipeline["supported"]:
                        pipeline_epoch = pipeline["epoch"]
                    busy = self._busy(connection, data)
                    if "resume_from_job_id" in data and "model" in data:
                        payload = self._reject(
                            connection,
                            action_id,
                            key_hash,
                            APIError(
                                409,
                                "job_model_locked",
                                "Continuations inherit their source model; remove the override.",
                            ),
                        )
                    elif busy:
                        payload = self._reject(
                            connection,
                            action_id,
                            key_hash,
                            APIError(
                                409,
                                "target_busy",
                                "Known work for this resource is already queued or running.",
                                related_job_ids=busy,
                            ),
                        )
        if payload:
            if pipeline_effects is not None and not replayed:
                self._pipeline_cleanup(pipeline_effects)
            return self._reply(payload, replayed)
        error, event, export, marker = None, None, None, None
        try:
            event = selected_event or self._select_event(data) if kind == "start" else None
        except APIError as exc:
            error = exc
        with self.store.transaction() as connection:
            bound = connection.execute(
                "SELECT * FROM control_requests WHERE key_hash=?", (key_hash,)
            ).fetchone()
            authorization_error = None
            if proof:
                try:
                    BrowserAuthentication(self.store).authorize(connection, proof)
                except APIError as denied:
                    authorization_error = denied
            if bound["state"] != "pending":
                if authorization_error:
                    raise authorization_error
                payload = json.loads(bound["response"])
            elif authorization_error:
                payload = self._reject(connection, action_id, key_hash, authorization_error)
            elif (
                kind == "start"
                and pipeline_epoch is not None
                and (self.store.automation.pipeline_snapshot(connection)["epoch"] != pipeline_epoch)
            ):
                payload = self._reject(
                    connection,
                    action_id,
                    key_hash,
                    APIError(
                        409,
                        "pipeline_state_changed",
                        "Pipeline switch changed during selection; use a new deliberate intent.",
                    ),
                )
            elif maintenance is not None and not self._maintenance_allowed(
                connection, maintenance, kind, fingerprint
            ):
                payload = self._reject(
                    connection,
                    action_id,
                    key_hash,
                    APIError(
                        409,
                        "maintenance_scope_changed",
                        "Owner maintenance scope changed; no effect was admitted.",
                    ),
                )
            elif not self.store.automation.enabled(connection) and not self._maintenance_allowed(
                connection, maintenance, kind, fingerprint
            ):
                payload = self._reject(
                    connection,
                    action_id,
                    key_hash,
                    APIError(409, "automation_held", "Automation Hold refuses this control."),
                )
            elif (
                kind != "cancel"
                and not self.store.automation.work_enabled(connection)
                and not self._maintenance_allowed(connection, maintenance, kind, fingerprint)
            ):
                payload = self._reject(
                    connection,
                    action_id,
                    key_hash,
                    APIError(
                        409,
                        "pipeline_automation_off",
                        "Pipeline automation is Off; only monitoring remains available.",
                    ),
                )
            elif kind == "acknowledge":
                row = connection.execute(
                    "SELECT status,result,finished FROM jobs WHERE id=?", (data["job_id"],)
                ).fetchone()
                if row is None:
                    payload = self._reject(
                        connection,
                        action_id,
                        key_hash,
                        APIError(404, "job_not_found", "Unknown automation job."),
                    )
                elif (
                    row["status"] in {"queued", "running"}
                    or (row["status"] not in OUTCOMES and row["finished"] is None)
                    or object_json(row["result"]).get("requires_human_review") is not True
                ):
                    payload = self._reject(
                        connection,
                        action_id,
                        key_hash,
                        APIError(
                            409,
                            "attention_not_acknowledgeable",
                            "Only finished work explicitly requiring human attention "
                            "may be acknowledged.",
                        ),
                    )
                else:
                    connection.execute(
                        "INSERT OR IGNORE INTO job_observations(job_id) VALUES (?)",
                        (data["job_id"],),
                    )
                    old = connection.execute(
                        "SELECT acknowledged FROM job_observations WHERE job_id=?",
                        (data["job_id"],),
                    ).fetchone()[0]
                    seen = old if old is not None else time.time()
                    connection.execute(
                        "UPDATE job_observations SET acknowledged=COALESCE(acknowledged,?) "
                        "WHERE job_id=?",
                        (seen, data["job_id"]),
                    )
                    result = action_result(
                        "already_acknowledged" if old is not None else "acknowledged",
                        "Attention was marked seen; the outcome and blocker are unchanged.",
                        job_id=data["job_id"],
                        acknowledged_at=timestamp(seen),
                        applied_at=timestamp(now=True),
                    )
                    payload = self._save(
                        connection,
                        action_id,
                        key_hash,
                        result,
                        "no_op" if old is not None else "applied",
                        200,
                    )
            elif kind == "replay_candidate":
                row = connection.execute(
                    "SELECT * FROM jobs WHERE id=?", (data["job_id"],)
                ).fetchone()
                if row is None:
                    payload = self._reject(
                        connection,
                        action_id,
                        key_hash,
                        APIError(404, "job_not_found", "Unknown automation job."),
                    )
                else:
                    try:
                        candidate = inspect_preserved_candidate(
                            self.settings, dict(row), require_clean=True
                        )
                    except CandidateReplayError as exc:
                        payload = self._reject(
                            connection,
                            action_id,
                            key_hash,
                            APIError(409, "replay_unavailable", str(exc)),
                        )
                    else:
                        replay_event = Event(
                            kind=candidate.event.kind,
                            project_id=candidate.event.project_id,
                            iid=candidate.event.iid,
                            pipeline_id=candidate.event.pipeline_id,
                            sha=candidate.event.sha,
                            branch=candidate.event.branch,
                            pipeline_status=candidate.event.pipeline_status,
                            target_branch=candidate.event.target_branch,
                            replay_from_job_id=candidate.job_id,
                        )
                        busy = self.store.active_for_resource(connection, replay_event.resource)
                        if busy:
                            payload = self._reject(
                                connection,
                                action_id,
                                key_hash,
                                APIError(
                                    409,
                                    "target_busy",
                                    "Known work for this resource is already queued or running.",
                                    related_job_ids=busy,
                                ),
                            )
                        elif not self.store.automation.admits(connection, replay_event):
                            payload = self._reject(
                                connection,
                                action_id,
                                key_hash,
                                APIError(
                                    409,
                                    "policy_not_covered",
                                    "Standing policy does not cover this work.",
                                ),
                            )
                        else:
                            job_key = f"manual:replay:{candidate.job_id}:{action_id}"
                            self.store._enqueue(connection, replay_event, job_key)
                            new_job_id = connection.execute(
                                "SELECT id FROM jobs WHERE dedupe_key=?", (job_key,)
                            ).fetchone()[0]
                            connection.execute(
                                "UPDATE job_observations SET origin='manual',action_id=? "
                                "WHERE job_id=?",
                                (action_id, new_job_id),
                            )
                            result = action_result(
                                "queued",
                                f"Preserved candidate replay from job #{candidate.job_id} queued "
                                "(worker checks & delivery only; $0 LLM cost).",
                                job_id=new_job_id,
                                applied_at=timestamp(now=True),
                            )
                            payload = self._save(
                                connection, action_id, key_hash, result, "applied", 202
                            )
            elif kind == "cancel":
                row = connection.execute(
                    "SELECT * FROM jobs WHERE id=?", (data["job_id"],)
                ).fetchone()
                if row is None:
                    payload = self._reject(
                        connection,
                        action_id,
                        key_hash,
                        APIError(404, "job_not_found", "Unknown automation job."),
                    )
                elif row["status"] not in {"queued", "running"}:
                    payload = self._reject(
                        connection,
                        action_id,
                        key_hash,
                        APIError(
                            409,
                            "job_terminal",
                            "A new cancellation is only valid for queued or running work.",
                        ),
                    )
                else:
                    job = Job(row["id"], row["dedupe_key"], Event(**json.loads(row["event"])))
                    connection.execute("UPDATE jobs SET cancel_requested=1 WHERE id=?", (job.id,))
                    if row["status"] == "queued":
                        export = self.store.finish_in_transaction(
                            connection, job, "canceled", "Canceled before an agent was started"
                        )
                    elif not row["cancel_requested"]:
                        marker = row["run_marker"]
                    result = action_result(
                        "cancellation_requested",
                        "Cancellation requested; partial or published work is not rolled back.",
                        job_id=job.id,
                        applied_at=timestamp(now=True),
                    )
                    payload = self._save(
                        connection,
                        action_id,
                        key_hash,
                        result,
                        "no_op" if row["cancel_requested"] else "applied",
                        202,
                    )
            elif kind == "reset_budget":
                is_issue = "issue_iid" in data
                resource = (
                    f"issue:{data['project_id']}:{data['issue_iid']}"
                    if is_issue
                    else f"mr:{data['project_id']}:{data['mr_iid']}"
                )
                label = "Issue" if is_issue else "MR"
                busy = self.store.active_for_resource(connection, resource)
                if busy:
                    payload = self._reject(
                        connection,
                        action_id,
                        key_hash,
                        APIError(
                            409,
                            "target_busy",
                            f"Known {label} work is queued or running; the budget was not reset.",
                            related_job_ids=busy,
                        ),
                    )
                else:
                    count = connection.execute(
                        "SELECT count FROM attempts WHERE resource=?", (resource,)
                    ).fetchone()
                    before = count[0] if count else 0
                    connection.execute("DELETE FROM attempts WHERE resource=?", (resource,))
                    result = action_result(
                        "budget_reset" if before else "already_zero",
                        f"{label} budget reset; no job was launched.",
                        attempts_before=before,
                        attempts_after=0,
                        applied_at=timestamp(now=True),
                    )
                    payload = self._save(
                        connection,
                        action_id,
                        key_hash,
                        result,
                        "applied" if before else "no_op",
                        200,
                    )
            elif error:
                payload = self._reject(connection, action_id, key_hash, error)
            elif not self.store.automation.admits(connection, event):
                payload = self._reject(
                    connection,
                    action_id,
                    key_hash,
                    APIError(
                        409, "policy_not_covered", "Standing policy does not cover this work."
                    ),
                )
            else:
                resume_error = None
                if "resume_from_job_id" in data:
                    src = connection.execute(
                        "SELECT * FROM jobs WHERE id=?", (data["resume_from_job_id"],)
                    ).fetchone()
                    try:
                        candidate = inspect_preserved_candidate(
                            self.settings, dict(src) if src else None, require_clean=False
                        )
                    except CandidateReplayError as exc:
                        resume_error = APIError(409, "resume_unavailable", str(exc))
                    else:
                        if candidate.event.resource != event.resource:
                            resume_error = APIError(
                                409,
                                "resume_unavailable",
                                "Preserved source job belongs to a different resource.",
                            )
                        else:
                            event = Event(
                                kind=event.kind,
                                project_id=event.project_id,
                                iid=event.iid,
                                pipeline_id=event.pipeline_id,
                                sha=event.sha,
                                branch=event.branch,
                                pipeline_status=event.pipeline_status,
                                target_branch=candidate.event.target_branch,
                                resume_from_job_id=candidate.job_id,
                            )
                busy = self._busy(connection, data)
                if resume_error is not None:
                    payload = self._reject(connection, action_id, key_hash, resume_error)
                elif busy:
                    payload = self._reject(
                        connection,
                        action_id,
                        key_hash,
                        APIError(
                            409,
                            "target_busy",
                            "Known work for this resource is already queued or running.",
                            related_job_ids=busy,
                        ),
                    )
                else:
                    job_key = f"manual:{event.resource}:{action_id}"
                    try:
                        queued = self.store._enqueue(
                            connection, event, job_key, model=data.get("model")
                        )
                        if not queued:
                            raise APIError(
                                409,
                                "automation_held",
                                "Queue admission changed; no job was started.",
                            )
                    except APIError as failure:
                        payload = self._reject(connection, action_id, key_hash, failure)
                    else:
                        job_id = connection.execute(
                            "SELECT id FROM jobs WHERE dedupe_key=?", (job_key,)
                        ).fetchone()[0]
                        connection.execute(
                            "UPDATE job_observations SET origin='manual',action_id=? "
                            "WHERE job_id=?",
                            (action_id, job_id),
                        )
                        result = action_result(
                            "queued",
                            "Work queued; execution admission remains pending.",
                            job_id=job_id,
                            applied_at=timestamp(now=True),
                        )
                        payload = self._save(
                            connection, action_id, key_hash, result, "applied", 202
                        )
        if export:
            try:
                self.store._write_report(data["job_id"], export)
            except OSError:
                log.warning(
                    "Cancellation report remains durable in SQLite; file export unavailable"
                )
        if marker and re.fullmatch(r"autofix-[a-f0-9]{32}", marker):
            stop_scope(marker)
            kill_tagged(marker)
        return self._reply(payload)

    def interrupt_pending(self):
        """Called only after acquiring Runtime ownership, before any workers start."""
        with self.store.transaction() as connection:
            pending = connection.execute(
                "SELECT key_hash,action_id FROM control_requests WHERE state='pending'"
            ).fetchall()
            for row in pending:
                error = APIError(
                    409,
                    "action_interrupted",
                    "Control processing was interrupted; use a new deliberate request and key.",
                )
                result = action_result("interrupted", error.message, reason_code=error.code)
                self._save(
                    connection, row["action_id"], row["key_hash"], result, "interrupted", 409, error
                )
            connection.execute(
                "UPDATE webhook_receipts SET decision='interrupted',"
                "reason_code='intake_interrupted',"
                "reason='Intake stopped before its decision committed' WHERE decision='pending'"
            )
