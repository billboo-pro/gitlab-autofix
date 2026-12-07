"""Private copy-only inventory/preservation; never operational maintenance authority."""

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from autofix.config import Settings
from autofix.models import Project
from autofix.runtime import Runtime
from autofix.security_audit import AuditEvent, SecurityAudit
from autofix.store import Store

TABLES = {
    "meta",
    "deliveries",
    "jobs",
    "issues",
    "attempts",
    "pipeline_claims",
    "job_observations",
    "control_requests",
    "operator_actions",
    "webhook_receipts",
    "issue_delivery_bindings",
    "dashboard_account",
    "dashboard_accounts",
    "browser_sessions",
    "login_throttle",
    "account_login_throttle",
    "artifacts",
    "job_logs",
    "private_job_files",
    "automation_state",
    "automation_jobs",
    "automation_owner_requests",
    "automation_effects",
    "automation_dispositions",
    "automation_pending_owners",
    "security_audit_events",
    "security_audit_state",
    "model_settings",
    "model_catalog",
    "job_model_selections",
    "notifications",
    "sqlite_sequence",
}
SCHEMAS = {
    "schema:2",
    "schema:3",
    "schema:monitoring:1",
    "schema:monitoring:2",
    "schema:monitoring:3",
    "schema:monitoring:4",
    "schema:automation:1",
}


class RehearsalError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(f"G4 rehearsal blocked: {code}; protected evidence requires owner review.")


def quoted(name):
    return '"' + name.replace('"', '""') + '"'


def canonical_value(value):
    if isinstance(value, bytes):
        return ["bytes", value.hex()]
    return [type(value).__name__, value]


def report_object(value):
    if not value:
        return {}
    try:
        parsed = json.loads(value)
        if isinstance(parsed, dict):
            return parsed
    except (ValueError, TypeError):
        pass
    return {"reason": value}


class StateRehearsal:
    def __init__(self, snapshot):
        self.snapshot = snapshot
        self.working = None
        self._key = secrets.token_bytes(32)
        descriptor = os.open(
            snapshot.root / "comparison-key", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
        )
        with os.fdopen(descriptor, "wb") as output:
            output.write(self._key)
        self._new_effect = False
        self._effect = None
        self._restore_signature = None

    @contextmanager
    def _database(self, path):
        if path.is_symlink() or not path.resolve().is_relative_to(self.snapshot.root):
            raise RehearsalError("database_outside_copy_scope")
        with closing(
            sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)
        ) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA query_only=ON")
            connection.execute("PRAGMA trusted_schema=OFF")
            connection.execute("BEGIN")
            try:
                yield connection
            finally:
                connection.rollback()

    @staticmethod
    def _tables(connection):
        names = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if names - TABLES:
            raise RehearsalError("unsupported_table_mapping")
        return names

    def inventory(self):
        with self._database(self.snapshot.baseline) as connection:
            tables = self._tables(connection)
            self._check_columns(connection, tables)
            schemas = []
            if "meta" in tables:
                for row in connection.execute("SELECT key,value FROM meta"):
                    if row["key"].startswith("schema:"):
                        if row["key"] not in SCHEMAS or row["value"] != "complete":
                            raise RehearsalError("unsupported_schema_mapping")
                        schemas.append(row["key"])

            def count(table, condition=""):
                return (
                    connection.execute(
                        f"SELECT COUNT(*) FROM {quoted(table)} {condition}"
                    ).fetchone()[0]
                    if table in tables
                    else 0
                )

            return {
                "schemas": sorted(schemas),
                "table_count": len(tables),
                "table_rows": {name: count(name) for name in sorted(tables)},
                "accounts": count("dashboard_accounts") + count("dashboard_account"),
                "sessions": count("browser_sessions"),
                "jobs": {
                    state: count("jobs", "WHERE status='" + state + "'")
                    for state in ("queued", "running")
                },
                "budget_records": count("attempts"),
                "pipeline_claims": count("pipeline_claims"),
                "pending_actions": count("operator_actions", "WHERE state='pending'"),
                "pending_receipts": count("webhook_receipts", "WHERE decision='pending'"),
                "request_bindings": count("control_requests"),
                "external_resource_contents_inspected": False,
            }

    def _check_columns(self, connection, tables):
        supported = {
            "jobs": {
                "id",
                "dedupe_key",
                "resource",
                "branch_key",
                "kind",
                "event",
                "status",
                "created",
                "started",
                "finished",
                "result",
                "run_marker",
                "cancel_requested",
                "target",
                "target_resource",
            },
            "dashboard_accounts": {"id", "username", "password_hash", "version", "enabled"},
            "dashboard_account": {"singleton", "id", "username", "password_hash", "version"},
            "browser_sessions": {
                "token_hash",
                "csrf_token",
                "account_id",
                "account_version",
                "created",
            },
            "browser_sessions_v2": {
                "token_hash",
                "csrf_token",
                "account_id",
                "account_version",
                "created",
                "audience",
            },
            "control_requests": {
                "key_hash",
                "fingerprint",
                "action_id",
                "state",
                "response",
                "response_status",
            },
            "control_requests_v2": {
                "key_hash",
                "fingerprint",
                "action_id",
                "state",
                "response",
                "response_status",
                "principal_kind",
                "principal_id",
            },
            "operator_actions": {
                "id",
                "kind",
                "state",
                "actor",
                "requested_resource",
                "project_id",
                "job_id",
                "requested",
                "finished",
                "result",
                "error",
                "response_status",
                "replay_count",
            },
            "pipeline_claims": {"project_id", "pipeline_id", "job_id", "claimed"},
            "attempts": {"resource", "count"},
            "meta": {"key", "value"},
            "notifications": {"dedupe_key", "message"},
            "security_audit_events": {
                "id",
                "kind",
                "principal_kind",
                "principal_id",
                "audience",
                "resource_kind",
                "resource_id",
                "outcome",
                "reason_code",
                "action_id",
                "request_id",
                "window_started",
                "poll_key",
                "first_observed",
                "last_observed",
                "count",
            },
            "security_audit_state": {
                "singleton",
                "gap_count",
                "last_gap",
                "retention_days",
            },
        }
        for table in tables:
            columns = {row[1] for row in connection.execute(f"PRAGMA table_info({quoted(table)})")}
            candidates = [supported[table]] if table in supported else []
            candidates += [value for key, value in supported.items() if key == table + "_v2"]
            if candidates and columns not in candidates:
                raise RehearsalError("unsupported_schema_mapping")

    def _row_digest(self, row):
        encoded = json.dumps(
            [canonical_value(value) for value in row], ensure_ascii=False, allow_nan=False
        ).encode()
        return hmac.digest(self._key, encoded, hashlib.sha256)

    def compare(self, path):
        result, mappings = (
            {},
            {
                "dashboard_account": 0,
                "principal_bindings": 0,
                "execution_reports": 0,
                "historical_claims": 0,
                "legacy_targets": 0,
                "legacy_statuses": 0,
            },
        )
        with self._database(self.snapshot.baseline) as before, self._database(path) as after:
            old_tables, new_tables = self._tables(before), self._tables(after)
            schema_keys = {row[0] for row in before.execute("SELECT key FROM meta")}
            legacy_core, legacy_targets = (
                "schema:2" not in schema_keys,
                "schema:3" not in schema_keys,
            )
            retired = {"dashboard_account"} | ({"notifications"} if legacy_core else set())
            if old_tables - new_tables - retired:
                raise RehearsalError("unexplained_table_loss")
            reports = {}
            if legacy_core and "notifications" in old_tables:
                for notification in before.execute(
                    "SELECT dedupe_key,message FROM notifications ORDER BY rowid"
                ):
                    if not notification[0].startswith("job:"):
                        continue
                    try:
                        job_id = int(notification[0][4:])
                        message = json.loads(notification[1])
                    except (ValueError, TypeError):
                        continue
                    job = before.execute("SELECT result FROM jobs WHERE id=?", (job_id,)).fetchone()
                    if job is None or not isinstance(message, dict):
                        continue
                    report = reports.get(job_id, report_object(job[0]))
                    fields = {
                        "Cause": "root_cause",
                        "Discussion": "discussions",
                        "Fix": "fix_applied",
                        "Checks": "verification",
                        "Push": "publication",
                    }
                    for line in str(message.get("body", "")).splitlines():
                        prefix, delimiter, value = line.partition(": ")
                        if delimiter and prefix in fields:
                            report[fields[prefix]] = value
                    if message.get("url"):
                        report["gitlab_url"] = message["url"]
                    reports[job_id] = report
            for table in sorted(old_tables):
                if table == "notifications" and legacy_core:
                    result[table] = (
                        True  # Retired delivery data; execution evidence is checked below.
                    )
                    continue
                if table == "pipeline_claims" and legacy_core:
                    expected_claims = {}
                    for row in before.execute("SELECT * FROM pipeline_claims"):
                        expected_claims[(row[0], row[1])] = tuple(row)
                    additions = {}
                    for job in before.execute("SELECT id,event,status FROM jobs ORDER BY id"):
                        if job["status"] in {"queued", "running", "baseline", "skipped", "dry_run"}:
                            continue
                        event = json.loads(job["event"])
                        if event.get("pipeline_id"):
                            key = (event["project_id"], event["pipeline_id"])
                            if key not in expected_claims and key not in additions:
                                additions[key] = job["id"]
                    observed = 0
                    for claim in after.execute("SELECT * FROM pipeline_claims"):
                        key = (claim[0], claim[1])
                        if key in expected_claims:
                            if self._row_digest(claim) != self._row_digest(expected_claims[key]):
                                raise RehearsalError("claim_ownership_changed")
                        elif (
                            key in additions
                            and claim[2] == additions[key]
                            and type(claim[3]) in {int, float}
                            and claim[3] > 0
                        ):
                            mappings["historical_claims"] += 1
                        else:
                            raise RehearsalError("unexplained_claim")
                        observed += 1
                    if observed != len(expected_claims) + len(additions):
                        raise RehearsalError("claim_loss")
                    result[table] = True
                    continue
                if table == "dashboard_account":
                    for account in before.execute(
                        "SELECT id,username,password_hash,version FROM dashboard_account "
                        "ORDER BY id"
                    ):
                        copied = after.execute(
                            "SELECT id,username,password_hash,version,enabled "
                            "FROM dashboard_accounts WHERE id=?",
                            (account[0],),
                        ).fetchone()
                        if (
                            copied is None
                            or self._row_digest(account) != self._row_digest(copied[:4])
                            or copied[4] != 1
                        ):
                            raise RehearsalError("account_identity_changed")
                        mappings["dashboard_account"] += 1
                    result[table] = True
                    continue
                columns = [row[1] for row in before.execute(f"PRAGMA table_info({quoted(table)})")]
                projection = ",".join(quoted(name) for name in columns)
                # Stable ordering is independent of physical SQLite page layout.
                order = ",".join(quoted(name) for name in columns)
                if table == "meta":
                    for row in before.execute("SELECT key,value FROM meta"):
                        found = after.execute(
                            "SELECT value FROM meta WHERE key=?", (row[0],)
                        ).fetchone()
                        if found is None or self._row_digest((row[1],)) != self._row_digest(
                            (found[0],)
                        ):
                            raise RehearsalError("metadata_identity_changed")
                else:
                    left = before.execute(
                        f"SELECT {projection} FROM {quoted(table)} ORDER BY {order}"
                    )
                    right = after.execute(f"SELECT * FROM {quoted(table)} ORDER BY {order}")
                    while True:
                        original, upgraded = left.fetchone(), right.fetchone()
                        if original is None and upgraded is None:
                            break
                        if original is None or upgraded is None:
                            raise RehearsalError("unexplained_row_change")
                        expected = dict(zip(columns, original, strict=True))
                        if table == "jobs":
                            if legacy_core and expected["status"] == "fixed":
                                expected["status"] = "published"
                                mappings["legacy_statuses"] += 1
                            if expected["id"] in reports:
                                expected_report = reports[expected["id"]]
                                try:
                                    observed_report = json.loads(upgraded["result"])
                                except (ValueError, TypeError):
                                    raise RehearsalError("execution_report_changed") from None
                                if self._row_digest(
                                    (json.dumps(expected_report, sort_keys=True),)
                                ) != self._row_digest(
                                    (json.dumps(observed_report, sort_keys=True),)
                                ):
                                    raise RehearsalError("execution_report_changed")
                                expected["result"] = upgraded["result"]
                                mappings["execution_reports"] += 1
                            if legacy_targets and upgraded["result"] is not None:
                                event = json.loads(expected["event"])
                                report = report_object(upgraded["result"])
                                mr_iid = report.get("mr_iid") or (
                                    event["iid"] if event["kind"] != "issue_fix" else None
                                )
                                if mr_iid:
                                    target = f"mr:{event['project_id']}:{int(mr_iid)}"
                                    if upgraded["target_resource"] != target:
                                        raise RehearsalError("legacy_target_changed")
                                    if "target_resource" in expected:
                                        expected["target_resource"] = target
                                    mappings["legacy_targets"] += 1
                        if table == "browser_sessions" and "audience" not in columns:
                            if upgraded["audience"] != "local":
                                raise RehearsalError("session_audience_changed")
                        if table == "control_requests":
                            current_kind = expected.get("principal_kind")
                            current_id = expected.get("principal_id")
                            if current_kind is None and current_id is None:
                                action = (
                                    before.execute(
                                        "SELECT actor FROM operator_actions WHERE id=?",
                                        (expected["action_id"],),
                                    ).fetchone()
                                    if "operator_actions" in old_tables
                                    else None
                                )
                                try:
                                    actor = json.loads(action[0]) if action else {}
                                except (ValueError, TypeError):
                                    actor = {}
                                if (
                                    isinstance(actor, dict)
                                    and actor.get("kind") in {"local_cli", "dashboard_operator"}
                                    and isinstance(actor.get("id"), str)
                                    and 1 <= len(actor["id"]) <= 128
                                ):
                                    current_kind, current_id = actor["kind"], actor["id"]
                                    mappings["principal_bindings"] += 1
                            if (upgraded["principal_kind"], upgraded["principal_id"]) != (
                                current_kind,
                                current_id,
                            ):
                                raise RehearsalError("request_ownership_changed")
                            if "principal_kind" in columns:
                                expected["principal_kind"] = current_kind
                                expected["principal_id"] = current_id
                        if self._row_digest(expected[name] for name in columns) != self._row_digest(
                            upgraded[name] for name in columns
                        ):
                            raise RehearsalError("unexplained_row_change")
                result[table] = True
        return {
            "preserved": True,
            "tables": result,
            "schema": "schema:monitoring:4",
            "legacy_mappings": mappings,
        }

    def upgrade(self):
        if self.working is not None:
            raise RehearsalError("automatic_retry_refused")
        self.inventory()  # Unknown mappings refuse before changing even a copy.
        self.working = self.snapshot.clone("upgrade")
        self.snapshot.check_storage(reserve=self.snapshot.baseline.stat().st_size * 2)
        Store.upgrade(self.working)
        result = self.compare(self.working)
        self.snapshot.check_storage()
        self.snapshot.verify_original()
        self._restore_signature = self._fingerprint(self.working)
        return result

    def _fingerprint(self, path, *, exclude=()):
        digest = hmac.new(self._key, digestmod=hashlib.sha256)
        with self._database(path) as connection:
            for row in connection.execute(
                "SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name"
            ):
                if row[2] not in exclude:
                    digest.update(self._row_digest(row))
            for table in sorted(self._tables(connection) - set(exclude)):
                columns = [
                    row[1] for row in connection.execute(f"PRAGMA table_info({quoted(table)})")
                ]
                digest.update(json.dumps([table, columns]).encode())
                order = ",".join(quoted(name) for name in columns)
                for row in connection.execute(f"SELECT * FROM {quoted(table)} ORDER BY {order}"):
                    digest.update(self._row_digest(row))
        return digest.hexdigest()

    def commit_fixture_effect(self):
        if self.working is None or self._new_effect:
            raise RehearsalError("invalid_effect_scenario")
        # Deliberately synthetic epoch prevents audit expiry of copied historical rows.
        self._effect = SecurityAudit(Store(self.working), clock=lambda: 0.0).record(
            AuditEvent("request_refusal", outcome="refused", reason_code="request_refused")
        )
        self._new_effect = True
        self.snapshot.verify_original()
        return self._effect

    def effect_present(self, effect):
        if self.working is None:
            return False
        with self._database(self.working) as connection:
            return (
                connection.execute(
                    "SELECT 1 FROM security_audit_events WHERE id=?", (effect,)
                ).fetchone()
                is not None
            )

    def held_fallback(self):
        if self.working is None:
            raise RehearsalError("upgrade_required")
        before = self._fingerprint(self.working, exclude={"automation_state"})
        settings = Settings(
            root=Path(__file__).resolve().parents[2],
            state_dir=self.working.parent,
            workspace_dir=self.snapshot.root / "unused-workspaces",
            projects={123: Project(123, "owned/fixture")},
            webhook_secret="owned-copy-fixture-" + "x" * 32,
            systemd_scope="off",
        )

        def forbidden_execution(*_):
            raise RehearsalError("execution_adapter_forbidden")

        runtime = Runtime(
            settings,
            offline=True,
            memory_available=lambda: 8192,
            execution_factory=forbidden_execution,
        )
        try:
            runtime.start()
            state = runtime.automation.snapshot()
            if state["state"] != "held" or runtime.api is not None or runtime.worker is not None:
                raise RehearsalError("fallback_not_held")
        finally:
            runtime.stop()
        after = self._fingerprint(self.working, exclude={"automation_state"})
        if before != after:
            raise RehearsalError("fallback_mutated_preserved_state")
        self.snapshot.verify_original()
        return {
            "state": "held",
            "effects_preserved": not self._effect or self.effect_present(self._effect),
            "execution_adapters_created": False,
            "source_schema_only": True,
            "packaged_fallback_qualified": False,
        }

    def restore_before_effects(self):
        if self.working is None:
            raise RehearsalError("upgrade_required")
        if self._new_effect or self._fingerprint(self.working) != self._restore_signature:
            raise RehearsalError("newer_effects_preserved")
        # Only a new isolated clone; this interface cannot overwrite original or a newer copy.
        return self.snapshot.clone("pre-effects-restored")

    def failure_rollback(self):
        path = self.snapshot.clone("failure")
        with closing(sqlite3.connect(path)) as connection:
            connection.execute("DELETE FROM meta WHERE key='schema:monitoring:4'")
            connection.execute("""
                CREATE TRIGGER g4_injected_failure BEFORE INSERT ON meta
                WHEN NEW.key='schema:monitoring:4'
                BEGIN SELECT RAISE(ABORT,'owned rehearsal migration failure'); END
            """)
            connection.commit()
        before = self._fingerprint(path)
        try:
            Store.upgrade(path)
        except sqlite3.Error:
            pass
        else:
            raise RehearsalError("failure_injection_not_observed")
        if self._fingerprint(path) != before:
            raise RehearsalError("failed_migration_changed_state")
        backups = list((path.parent / "backups").glob("*.sqlite3"))
        if len(backups) != 1 or self._fingerprint(backups[0]) != before:
            raise RehearsalError("failure_backup_changed_state")
        self.snapshot.verify_original()
        return {"failure_observed": True, "transaction_preserved": True, "backup_preserved": True}

    def dispositions(self):
        result = []
        with self._database(self.snapshot.baseline) as connection:
            tables = self._tables(connection)
            if "jobs" in tables:
                for row in connection.execute(
                    "SELECT id,status FROM jobs WHERE status IN ('queued','running') ORDER BY id"
                ):
                    result.append(
                        {
                            "subject": "job",
                            "id": row["id"],
                            "decision": "keep_held"
                            if row["status"] == "queued"
                            else "reconcile_individually",
                            "reason": "historical_authority_not_released",
                            "applied": False,
                        }
                    )
            for table, subject, state_column, state in (
                ("operator_actions", "action", "state", "pending"),
                ("webhook_receipts", "receipt", "decision", "pending"),
                ("automation_owner_requests", "owner-request", "state", "pending"),
            ):
                if table in tables:
                    for row in connection.execute(
                        f"SELECT id FROM {quoted(table)} "
                        f"WHERE {quoted(state_column)}=? ORDER BY id",
                        (state,),
                    ):
                        result.append(
                            {
                                "subject": subject,
                                "id": row[0],
                                "decision": "reconcile_individually",
                                "reason": "pending_intent_never_replayed",
                                "applied": False,
                            }
                        )
            if "automation_effects" in tables:
                for row in connection.execute(
                    "SELECT id FROM automation_effects "
                    "WHERE state IN ('admitted','unknown') ORDER BY id"
                ):
                    result.append(
                        {
                            "subject": "effect",
                            "id": row[0],
                            "decision": "reconcile_individually",
                            "reason": "effect_outcome_unknown",
                            "applied": False,
                        }
                    )
        return result
