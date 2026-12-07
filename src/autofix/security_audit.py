"""Validated security/access metadata, independent of durable work and sessions."""

import fcntl
import hashlib
import json
import math
import os
import re
import sqlite3
import time
import uuid
from dataclasses import asdict, dataclass

SCHEMA = """
CREATE TABLE IF NOT EXISTS security_audit_events (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL,
    principal_kind TEXT NOT NULL, principal_id TEXT, audience TEXT NOT NULL,
    resource_kind TEXT NOT NULL, resource_id TEXT,
    outcome TEXT NOT NULL, reason_code TEXT, action_id TEXT, request_id TEXT,
    window_started INTEGER, poll_key TEXT UNIQUE,
    first_observed REAL NOT NULL, last_observed REAL NOT NULL,
    count INTEGER NOT NULL CHECK(count BETWEEN 1 AND 9223372036854775807)
);
CREATE INDEX IF NOT EXISTS security_audit_expiry ON security_audit_events(last_observed,id);
CREATE INDEX IF NOT EXISTS security_audit_action
    ON security_audit_events(action_id,kind,last_observed);
CREATE TABLE IF NOT EXISTS security_audit_state (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    gap_count INTEGER NOT NULL DEFAULT 0 CHECK(gap_count BETWEEN 0 AND 9223372036854775807),
    last_gap REAL, retention_days INTEGER NOT NULL DEFAULT 30 CHECK(retention_days>=30)
);
INSERT OR IGNORE INTO security_audit_state(singleton) VALUES (1);
"""
KINDS = {
    "login",
    "logout",
    "account_create",
    "password_reset",
    "account_disable",
    "session_revoke",
    "account_recover",
    "control_request",
    "control_result",
    "control_replay",
    "access_poll",
    "artifact_download",
    "request_refusal",
}
RESOURCES = {
    "authentication",
    "account",
    "control",
    "automation",
    "health",
    "overview",
    "projects",
    "models",
    "settings",
    "jobs",
    "job",
    "logs",
    "artifacts",
    "artifact",
    "actions",
    "action",
    "receipts",
    "budget",
    "issue",
    "merge_request",
    "unknown",
}
REASONS = {
    "request_refused",
    "authentication_required",
    "csrf_invalid",
    "login_invalid",
    "login_throttled",
    "invalid_fields",
    "invalid_json",
    "json_required",
    "invalid_request",
    "route_not_found",
    "method_not_allowed",
    "request_too_large",
    "host_not_allowed",
    "origin_not_allowed",
    "origin_required",
    "ingress_not_allowed",
    "automation_held",
    "runtime_changed",
    "idempotency_key_required",
    "idempotency_conflict",
    "idempotency_actor_conflict",
    "idempotency_owner_unavailable",
    "actor_invalid",
    "owner_required",
    "account_exists",
    "account_missing",
    "account_required",
    "account_changed",
    "account_not_disabled",
    "password_invalid",
    "password_reused",
    "username_invalid",
    "project_not_allowed",
    "job_not_found",
    "job_terminal",
    "target_busy",
    "policy_not_covered",
    "unsupported_pipeline_failure",
    "pipeline_failure_not_repairable",
    "review_remediation_required",
    "reviewer_required",
    "issue_blocked",
    "pipeline_unavailable",
    "pipeline_nonterminal",
    "dependency_unavailable",
    "controls_unavailable",
    "attention_not_acknowledgeable",
    "maintenance_scope_invalid",
    "maintenance_scope_changed",
    "action_interrupted",
    "store_unavailable",
    "temporarily_unavailable",
    "audit_unavailable",
    "artifact_not_found",
    "artifact_expired",
    "artifact_unavailable",
    "log_generation_changed",
}
FIELDS = (
    "id,kind,principal_kind,principal_id,audience,resource_kind,resource_id,"
    "outcome,reason_code,action_id,request_id,window_started,"
    "first_observed,last_observed,count"
)


class AuditError(RuntimeError):
    code = "audit_unavailable"

    def __init__(self):
        super().__init__("Security audit is unavailable; no ordinary effect or content release.")


@dataclass(frozen=True)
class AuditEvent:
    kind: str
    principal_kind: str = "anonymous"
    principal_id: str | None = None
    audience: str = "local"
    resource_kind: str = "authentication"
    resource_id: str | int | None = None
    outcome: str = "allowed"
    reason_code: str | None = None
    action_id: str | None = None
    request_id: str | None = None


def canonical_uuid(value):
    try:
        return isinstance(value, str) and str(uuid.UUID(value)) == value
    except (ValueError, AttributeError):
        return False


def safe_reason(code):
    return code if isinstance(code, str) and code in REASONS else "request_refused"


def audience_category(audience):
    return "local" if audience == "local" else "private"


def install(connection):
    for statement in SCHEMA.split(";"):
        if statement.strip():
            connection.execute(statement)


class SecurityAudit:
    def __init__(self, store, *, retention_days=30, clock=None):
        if type(retention_days) is not int or not 30 <= retention_days < 2**31:
            raise ValueError("Audit retention must be an explicit policy of at least 30 days")
        self.store = store
        self.retention_days = retention_days
        self.clock = clock or time.time

    @staticmethod
    def _metadata(event):
        if type(event) is not AuditEvent:
            raise ValueError("Use a typed metadata-only audit event")
        if any(
            type(value) is not str
            for value in (
                event.kind,
                event.resource_kind,
                event.principal_kind,
                event.audience,
                event.outcome,
            )
        ) or (event.reason_code is not None and type(event.reason_code) is not str):
            raise ValueError("Audit categories must be enumerated strings")
        if (
            event.kind not in KINDS
            or event.resource_kind not in RESOURCES
            or event.audience not in {"local", "private", "unknown"}
            or event.outcome not in {"allowed", "refused", "pending", "replayed", "interrupted"}
            or (event.reason_code is not None and event.reason_code not in REASONS)
            or any(
                value is not None and not canonical_uuid(value)
                for value in (event.action_id, event.request_id)
            )
        ):
            raise ValueError("Invalid audit category or correlation identity")
        if event.principal_kind == "anonymous":
            valid_principal = event.principal_id is None
        elif event.principal_kind == "dashboard_operator":
            valid_principal = canonical_uuid(event.principal_id)
        elif event.principal_kind == "local_cli":
            valid_principal = (
                isinstance(event.principal_id, str)
                and re.fullmatch(r"0|[1-9][0-9]{0,9}", event.principal_id)
                and int(event.principal_id) == os.getuid()
            )
        else:
            valid_principal = False
        if not valid_principal:
            raise ValueError("Audit requires a canonical principal, never supplied labels")
        resource_id = event.resource_id
        if resource_id is not None:
            if event.resource_kind in {"account", "artifact", "action", "automation"}:
                valid_resource = canonical_uuid(resource_id)
            elif event.resource_kind in {"issue", "merge_request", "budget"}:
                valid_resource = isinstance(resource_id, str) and re.fullmatch(
                    r"[1-9][0-9]{0,18}:[1-9][0-9]{0,18}", resource_id
                )
                valid_resource = valid_resource and all(
                    int(value) < 2**63 for value in resource_id.split(":")
                )
            else:
                valid_resource = type(resource_id) is int and 0 < resource_id < 2**63
            if not valid_resource:
                raise ValueError("Audit resources must be canonical bounded identifiers")
        metadata = asdict(event)
        if resource_id is not None:
            metadata["resource_id"] = str(resource_id)
        if len(json.dumps(metadata, sort_keys=True).encode()) > 768:
            raise ValueError("Audit event exceeds its metadata bound")
        return metadata

    def record(self, event, *, connection=None):
        metadata = self._metadata(event)
        now = self._now()
        try:
            if connection is None:
                with self.store.transaction() as current:
                    return self._record(current, metadata, now)
            return self._record(connection, metadata, now)
        except sqlite3.Error:
            raise AuditError() from None

    def _now(self):
        now = self.clock()
        if type(now) not in {int, float} or not math.isfinite(now) or not 0 <= now < 253402300800:
            raise ValueError("Audit observation clock must be finite and bounded")
        return now

    def _record(self, connection, metadata, now):
        connection.execute(
            "UPDATE security_audit_state SET retention_days=MAX(retention_days,?) "
            "WHERE singleton=1",
            (self.retention_days,),
        )
        self._prune(connection, now)
        if metadata["audience"] == "unknown" and metadata["action_id"] is not None:
            observed = connection.execute(
                "SELECT audience FROM security_audit_events WHERE action_id=? "
                "AND kind='control_request' AND last_observed>=? "
                "ORDER BY last_observed DESC LIMIT 1",
                (metadata["action_id"], now - self._retention(connection) * 86400),
            ).fetchone()
            if observed and observed[0] in {"local", "private", "unknown"}:
                metadata["audience"] = observed[0]
        event_id, poll_key, window = str(uuid.uuid4()), None, None
        if metadata["kind"] == "access_poll":
            window = int(now // 60) * 60
            metadata["request_id"] = metadata["action_id"] = None
            poll_key = hashlib.sha256(
                json.dumps([metadata, window], sort_keys=True).encode()
            ).hexdigest()
        cursor = connection.execute(
            "INSERT INTO security_audit_events(" + FIELDS + ",poll_key) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?) "
            "ON CONFLICT(poll_key) DO UPDATE SET count=count+1,"
            "first_observed=MIN(first_observed,excluded.first_observed),"
            "last_observed=MAX(last_observed,excluded.last_observed) "
            "WHERE count<9223372036854775807",
            (event_id, *metadata.values(), window, now, now, poll_key),
        )
        if cursor.rowcount != 1:
            raise AuditError()
        if poll_key is not None:
            event_id = connection.execute(
                "SELECT id FROM security_audit_events WHERE poll_key=?", (poll_key,)
            ).fetchone()[0]
        return event_id

    def _prune(self, connection, now):
        return connection.execute(
            "DELETE FROM security_audit_events WHERE id IN "
            "(SELECT id FROM security_audit_events WHERE last_observed<? "
            "ORDER BY last_observed,id LIMIT 500)",
            (now - self._retention(connection) * 86400,),
        ).rowcount

    def _retention(self, connection):
        return max(
            self.retention_days,
            connection.execute(
                "SELECT retention_days FROM security_audit_state WHERE singleton=1"
            ).fetchone()[0],
        )

    def prune(self):
        """Explicit stopped-owner maintenance of audit metadata only."""
        self.store.automation.owner_epoch()
        descriptor = os.open(
            self.store.path.parent / "service.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600
        )
        with os.fdopen(descriptor, "a") as lock:
            if os.fstat(lock.fileno()).st_uid != os.getuid():
                raise RuntimeError("Audit maintenance requires the local OS owner")
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError("Audit maintenance requires a stopped Runtime") from None
            try:
                with self.store.transaction() as connection:
                    self.store.automation.owner_epoch(connection)
                    return self._prune(connection, self._now())
            except sqlite3.Error:
                raise AuditError() from None

    def mark_gap(self, connection):
        """Durable missing-evidence marker, never replacement audit evidence."""
        cursor = connection.execute(
            "UPDATE security_audit_state SET gap_count=CASE "
            "WHEN gap_count<9223372036854775807 THEN gap_count+1 ELSE gap_count END,last_gap=? "
            "WHERE singleton=1",
            (self._now(),),
        )
        if cursor.rowcount != 1:
            raise AuditError()

    def events(self, *, limit=100):
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("Use a bounded audit observation limit")
        with self.store.snapshot() as connection:
            self.store.automation.owner_epoch(connection)
            return [
                dict(row)
                for row in connection.execute(
                    "SELECT " + FIELDS + " FROM security_audit_events "
                    "WHERE last_observed>=? ORDER BY last_observed DESC,id DESC LIMIT ?",
                    (self._now() - self._retention(connection) * 86400, limit),
                )
            ]
