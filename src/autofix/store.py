"""Operational SQLite state: queued work, pipeline claims, attempts and execution reports."""

import fcntl
import json
import os
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from autofix.automation import SCHEMA_KEY as AUTOMATION_SCHEMA_KEY
from autofix.automation import Automation
from autofix.automation import install as install_automation
from autofix.execution_limits import ExecutionLimitsStore
from autofix.model_selection import ModelSelection
from autofix.models import Event, Job
from autofix.monitoring_storage import SCHEMA_KEY
from autofix.monitoring_storage import install as install_monitoring
from autofix.targets import ExecutionTarget

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS deliveries (key TEXT PRIMARY KEY, received REAL NOT NULL);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    dedupe_key TEXT NOT NULL UNIQUE,
    resource TEXT NOT NULL,
    branch_key TEXT,
    kind TEXT NOT NULL,
    event TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    created REAL NOT NULL,
    started REAL,
    finished REAL,
    result TEXT,
    run_marker TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    target TEXT,
    target_resource TEXT
);
CREATE INDEX IF NOT EXISTS jobs_queue ON jobs(status, id);
CREATE UNIQUE INDEX IF NOT EXISTS one_resource_running ON jobs(resource) WHERE status='running';
CREATE UNIQUE INDEX IF NOT EXISTS one_branch_running ON jobs(branch_key) WHERE status='running';
CREATE TABLE IF NOT EXISTS issues (
    resource TEXT PRIMARY KEY,
    ready INTEGER NOT NULL,
    cycle INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS attempts (resource TEXT PRIMARY KEY, count INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS pipeline_claims (
    project_id INTEGER NOT NULL,
    pipeline_id INTEGER NOT NULL,
    job_id INTEGER NOT NULL,
    claimed REAL NOT NULL,
    PRIMARY KEY(project_id, pipeline_id)
);
"""


def decode_report(value: str | None) -> dict:
    if not value:
        return {}
    try:
        report = json.loads(value)
        if isinstance(report, dict):
            return report
    except ValueError:
        pass
    return {"reason": value}


class Store:
    def __init__(self, path: Path):
        """Open compatible state passively; never prepare or migrate on a read/start."""
        self.path = Path(path)
        self.migration_backup = None
        if self.path.is_symlink():
            raise RuntimeError("Refusing a symlinked operational database")
        try:
            if not self.path.is_file() or self._needs_migration():
                raise RuntimeError("State requires explicit offline preparation with Store.upgrade")
            self._validate_compatible()
        except sqlite3.Error:
            raise RuntimeError("Incompatible state requires explicit owner maintenance") from None
        self.automation = Automation(self)
        self.model_selection = ModelSelection(self)
        self.execution_limits = ExecutionLimitsStore(self)

    @classmethod
    def upgrade(cls, path: Path):
        """Explicit stopped-owner preparation, also used for owned disposable fixtures."""
        store = cls.__new__(cls)
        store.path = Path(path)
        store.migration_backup = None
        if store.path.is_symlink() or store.path.parent.is_symlink():
            raise RuntimeError("Explicit preparation refuses symlinked state")
        for owned in (store.path.parent, store.path):
            if owned.exists() and owned.stat().st_uid != os.getuid():
                raise RuntimeError("Explicit preparation requires the existing local OS owner")
        store._upgrade()
        store._validate_compatible()
        store.automation = Automation(store)
        store.model_selection = ModelSelection(store)
        store.execution_limits = ExecutionLimitsStore(store)
        return store

    def _validate_compatible(self):
        if self.path.stat().st_uid != os.getuid() or self.path.stat().st_mode & 0o077:
            raise RuntimeError(
                "Compatible state must be private and locally owned; maintenance is required"
            )
        required = {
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
            "dashboard_accounts",
            "browser_sessions",
            "login_throttle",
            "account_login_throttle",
            "artifacts",
            "job_logs",
            "private_job_files",
            "security_audit_events",
            "security_audit_state",
            "automation_state",
            "automation_jobs",
            "automation_owner_requests",
            "automation_effects",
            "automation_dispositions",
            "automation_pending_owners",
            "model_settings",
            "model_catalog",
            "job_model_selections",
        }
        columns = {
            "model_settings": {"singleton", "default_model", "revision", "updated", "updated_by"},
            "model_catalog": {
                "singleton",
                "revision",
                "entries",
                "provider_digest",
                "observed",
                "refresh_error",
            },
            "job_model_selections": {
                "job_id",
                "model",
                "name",
                "source",
                "source_job_id",
                "selected",
                "catalog_revision",
                "provider_digest",
                "definition",
            },
            "jobs": {"cancel_requested", "target", "target_resource", "run_marker"},
            "control_requests": {"principal_kind", "principal_id", "fingerprint", "response"},
            "browser_sessions": {"audience", "account_version"},
            "security_audit_events": {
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
            "security_audit_state": {"singleton", "gap_count", "last_gap", "retention_days"},
            "automation_state": {
                "runtime_id",
                "hold_serial",
                "scope",
                "authorization_id",
                "enabled",
                "owner_uid",
                "release_id",
                "config_digest",
                "policy_digest",
                "reason_code",
                "observed",
            },
            "automation_jobs": {
                "job_id",
                "runtime_id",
                "authorization_id",
                "release_id",
                "config_digest",
                "policy_digest",
                "intake_source",
            },
            "automation_owner_requests": {
                "id",
                "runtime_id",
                "owner_uid",
                "kind",
                "input",
                "hold_serial",
                "state",
                "requested",
                "completed",
                "reason_code",
            },
            "automation_effects": {
                "id",
                "runtime_id",
                "job_id",
                "kind",
                "state",
                "reason_code",
                "created",
                "completed",
            },
            "automation_dispositions": {
                "job_id",
                "decision",
                "approval_ref",
                "owner_uid",
                "observed",
            },
            "automation_pending_owners": {"kind", "id", "runtime_id"},
        }
        with self.snapshot() as connection:
            tables = {
                row[0]
                for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            if not required <= tables or any(
                not names <= {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
                for table, names in columns.items()
            ):
                raise RuntimeError("Incompatible schema requires explicit owner maintenance")
            for key in ("schema:2", "schema:3", SCHEMA_KEY, AUTOMATION_SCHEMA_KEY):
                row = connection.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
                if row is None or row[0] != "complete":
                    raise RuntimeError(
                        "Incompatible schema identity requires explicit owner maintenance"
                    )
            if (
                connection.execute(
                    "SELECT COUNT(*) FROM automation_state WHERE singleton=1"
                ).fetchone()[0]
                != 1
            ):
                raise RuntimeError("Incompatible hold state requires explicit owner maintenance")
            if (
                connection.execute(
                    "SELECT COUNT(*) FROM security_audit_state WHERE singleton=1 AND gap_count>=0 "
                    "AND typeof(gap_count)='integer' AND retention_days>=30 "
                    "AND typeof(retention_days)='integer'"
                ).fetchone()[0]
                != 1
            ):
                raise RuntimeError("Incompatible audit state requires explicit owner maintenance")
            audit_indexes = connection.execute(
                "PRAGMA index_list(security_audit_events)"
            ).fetchall()

            def index_columns(name):
                quoted = '"' + name.replace('"', '""') + '"'
                return tuple(row[2] for row in connection.execute(f"PRAGMA index_info({quoted})"))

            if (
                not any(row[1] == "security_audit_expiry" for row in audit_indexes)
                or index_columns("security_audit_expiry") != ("last_observed", "id")
                or not any(row[1] == "security_audit_action" for row in audit_indexes)
                or index_columns("security_audit_action") != ("action_id", "kind", "last_observed")
                or not any(
                    row[2] and index_columns(row[1]) == ("poll_key",) for row in audit_indexes
                )
            ):
                raise RuntimeError("Incompatible audit indexes require explicit owner maintenance")
        self.monitoring_key()

    def _upgrade(self):
        path = self.path
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        existed = path.exists()
        if path.is_symlink():
            raise RuntimeError("Refusing a symlinked operational database")
        if self._needs_migration():
            fd = os.open(
                path.parent / "service.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600
            )
            with os.fdopen(fd, "a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as exc:
                    raise RuntimeError(
                        "Schema migration requires the service to be stopped"
                    ) from exc
                # A concurrent offline initializer may already have completed it.
                if self._needs_migration():
                    if existed:
                        self._backup()
                    else:
                        path.touch(mode=0o600, exist_ok=False)
                    with self.connect() as connection:
                        connection.execute("PRAGMA journal_mode=WAL")
                    with self.transaction() as connection:
                        for statement in SCHEMA.split(";"):
                            if statement.strip():
                                connection.execute(statement)
                        columns = {
                            row["name"] for row in connection.execute("PRAGMA table_info(jobs)")
                        }
                        if "cancel_requested" not in columns:
                            connection.execute(
                                "ALTER TABLE jobs ADD COLUMN cancel_requested "
                                "INTEGER NOT NULL DEFAULT 0"
                            )
                        for column in ("target", "target_resource"):
                            if column not in columns:
                                connection.execute(f"ALTER TABLE jobs ADD COLUMN {column} TEXT")
                        self._migrate(connection)
                        self._migrate_targets(connection)
                        install_monitoring(connection)
                        install_automation(connection)
                        connection.execute(
                            "INSERT OR IGNORE INTO meta VALUES ('monitoring:cursor_key',?)",
                            (secrets.token_hex(32),),
                        )
        path.chmod(0o600)

    def _needs_migration(self):
        if not self.path.exists():
            return True
        with self.connect(readonly=True) as connection:
            if not connection.execute("SELECT 1 FROM sqlite_master WHERE name='meta'").fetchone():
                return True
            keys = {row[0] for row in connection.execute("SELECT key FROM meta")}
            supported = int(SCHEMA_KEY.rsplit(":", 1)[1])
            for key in keys:
                if key.startswith("schema:monitoring:"):
                    version = key.removeprefix("schema:monitoring:")
                    if not version.isdigit() or int(version) > supported:
                        raise RuntimeError("Operational database uses a newer monitoring schema")
                if key.startswith("schema:automation:"):
                    version = key.removeprefix("schema:automation:")
                    if not version.isdigit() or int(version) > 1:
                        raise RuntimeError("Operational database uses a newer automation schema")
            return (
                not {
                    "schema:2",
                    "schema:3",
                    SCHEMA_KEY,
                    AUTOMATION_SCHEMA_KEY,
                    "monitoring:cursor_key",
                }
                <= keys
            )

    def _backup(self):
        directory = self.path.parent / "backups"
        if directory.is_symlink():
            raise RuntimeError("Refusing a symlinked backup directory")
        directory.mkdir(mode=0o700, exist_ok=True)
        directory.chmod(0o700)
        path = directory / f"autofix-{time.time_ns()}-{uuid.uuid4().hex}.sqlite3"
        path.touch(mode=0o600, exist_ok=False)
        with self.connect() as source, sqlite3.connect(path) as destination:
            source.backup(destination)
        self.migration_backup = path

    @contextmanager
    def connect(self, *, readonly=False):
        uri = self.path.absolute().as_uri() + ("?mode=ro" if readonly else "?mode=rw")
        connection = sqlite3.connect(uri, uri=True, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=10000")
        connection.execute("PRAGMA synchronous=FULL")
        try:
            yield connection
        finally:
            connection.close()

    @contextmanager
    def transaction(self):
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
            except BaseException:
                connection.rollback()
                raise
            else:
                connection.commit()

    @contextmanager
    def snapshot(self):
        """One consistent read transaction for composite monitoring projections."""
        with self.connect(readonly=True) as connection:
            connection.execute("BEGIN")
            try:
                yield connection
            finally:
                connection.rollback()

    def monitoring_key(self):
        with self.snapshot() as connection:
            row = connection.execute(
                "SELECT value FROM meta WHERE key='monitoring:cursor_key'"
            ).fetchone()
        try:
            key = bytes.fromhex(row[0]) if row else b""
            if len(key) != 32:
                raise ValueError
            return key
        except (TypeError, ValueError):
            raise RuntimeError("Monitoring key requires explicit offline preparation") from None

    def control_request_ownership(self):
        """Safe migration inventory; never expose request keys or historical responses."""
        with self.snapshot() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS total, SUM(CASE WHEN principal_kind IN "
                "('local_cli','dashboard_operator') AND length(principal_id) BETWEEN 1 AND 128 "
                "THEN 1 ELSE 0 END) AS owned FROM control_requests"
            ).fetchone()
        owned = row["owned"] or 0
        return {"principal_owned": owned, "owner_unavailable": row["total"] - owned}

    @staticmethod
    def active_for_resource(connection, resource):
        return [
            row["id"]
            for row in connection.execute(
                "SELECT id FROM jobs WHERE status IN ('queued','running') "
                "AND (resource=? OR target_resource=?) ORDER BY id LIMIT 101",
                (resource, resource),
            )
        ]

    @staticmethod
    def _migrate(connection) -> None:
        if connection.execute("SELECT 1 FROM meta WHERE key='schema:2'").fetchone():
            return
        # Preserve execution evidence from the retired outbox, not its delivery data.
        old = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name='notifications'"
        ).fetchone()
        if old:
            for item in connection.execute("SELECT dedupe_key, message FROM notifications"):
                if not item["dedupe_key"].startswith("job:"):
                    continue
                try:
                    job_id = int(item["dedupe_key"].split(":", 1)[1])
                    message = json.loads(item["message"])
                except (ValueError, TypeError):
                    continue
                row = connection.execute("SELECT result FROM jobs WHERE id=?", (job_id,)).fetchone()
                if not row or not isinstance(message, dict):
                    continue
                report = decode_report(row["result"])
                prefixes = {
                    "Cause: ": "root_cause",
                    "Discussion: ": "discussions",
                    "Fix: ": "fix_applied",
                    "Checks: ": "verification",
                    "Push: ": "publication",
                }
                for line in str(message.get("body", "")).splitlines():
                    for prefix, field in prefixes.items():
                        if line.startswith(prefix):
                            report[field] = line.removeprefix(prefix)
                if message.get("url"):
                    report["gitlab_url"] = message["url"]
                connection.execute(
                    "UPDATE jobs SET result=? WHERE id=?", (json.dumps(report), job_id)
                )
            connection.execute("DROP TABLE notifications")
        connection.execute("UPDATE jobs SET status='published' WHERE status='fixed'")
        # Past executed pipelines remain consumed; old scan baselines are not executions.
        for row in connection.execute(
            "SELECT id, event FROM jobs "
            "WHERE status NOT IN ('queued','running','baseline','skipped','dry_run')"
        ):
            event = Event(**json.loads(row["event"]))
            if event.pipeline_id:
                connection.execute(
                    "INSERT OR IGNORE INTO pipeline_claims VALUES (?, ?, ?, ?)",
                    (event.project_id, event.pipeline_id, row["id"], time.time()),
                )
        connection.execute("INSERT INTO meta VALUES ('schema:2', 'complete')")

    @staticmethod
    def _migrate_targets(connection) -> None:
        if connection.execute("SELECT 1 FROM meta WHERE key='schema:3'").fetchone():
            return
        for row in connection.execute(
            "SELECT id, event, result FROM jobs WHERE result IS NOT NULL"
        ):
            event = Event(**json.loads(row["event"]))
            report = decode_report(row["result"])
            mr_iid = report.get("mr_iid")
            if not mr_iid and event.kind != "issue_fix":
                mr_iid = event.iid
            if mr_iid:
                connection.execute(
                    "UPDATE jobs SET target_resource=? WHERE id=?",
                    (f"mr:{event.project_id}:{int(mr_iid)}", row["id"]),
                )
        connection.execute("INSERT INTO meta VALUES ('schema:3', 'complete')")

    def _enqueue(
        self, connection, event: Event, key: str, *, intake_source="manual", model=None
    ) -> bool:
        if not self.automation.admits(connection, event, source=intake_source):
            return False
        if connection.execute("SELECT 1 FROM jobs WHERE dedupe_key=?", (key,)).fetchone():
            return False
        selection = self.model_selection.choose(
            connection,
            model=model,
            source_job_id=event.resume_from_job_id or event.replay_from_job_id,
            resource=event.resource,
            replay=event.replay_from_job_id is not None,
        )
        cursor = connection.execute(
            """INSERT OR IGNORE INTO jobs
               (dedupe_key, resource, branch_key, kind, event, created)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                key,
                event.resource,
                event.branch_key,
                event.kind,
                json.dumps(event.to_dict()),
                time.time(),
            ),
        )
        if cursor.rowcount:
            self.model_selection.bind(connection, cursor.lastrowid, selection)
            self.automation.bind_job(connection, cursor.lastrowid, source=intake_source)
            connection.execute(
                "INSERT INTO job_observations(job_id,origin) VALUES (?,?)",
                (cursor.lastrowid, "manual" if key.startswith("manual:") else "unknown"),
            )
        return bool(cursor.rowcount)

    def enqueue(self, event: Event, key: str, *, model=None) -> bool:
        with self.transaction() as connection:
            return self._enqueue(connection, event, key, model=model)

    def enqueue_pipeline(
        self,
        event: Event,
        *,
        receipt_id: str | None = None,
        expected_pipeline_epoch: int | None = None,
    ) -> bool:
        with self.transaction() as connection:
            if (
                expected_pipeline_epoch is not None
                and self.automation.pipeline_snapshot(connection)["epoch"]
                != expected_pipeline_epoch
            ):
                self._finish_receipt(
                    connection,
                    receipt_id,
                    "ignored",
                    "pipeline_state_changed",
                    "Pipeline switch changed before admission; no old delivery was queued",
                    event=event,
                )
                return False
            if not self.automation.admits(connection, event, source="webhook"):
                self._finish_receipt(
                    connection,
                    receipt_id,
                    "ignored",
                    "automation_held",
                    "Automation Hold refuses new work",
                    event=event,
                )
                return False
            claimed = connection.execute(
                "SELECT job_id FROM pipeline_claims WHERE project_id=? AND pipeline_id=?",
                (event.project_id, event.pipeline_id),
            ).fetchone()
            if claimed:
                self._finish_receipt(
                    connection,
                    receipt_id,
                    "duplicate",
                    "pipeline_claimed",
                    "Pipeline already claimed",
                    event=event,
                    job_id=claimed["job_id"],
                )
                return False
            pending = connection.execute(
                """SELECT id, status FROM jobs WHERE status IN ('queued','running')
                   AND json_extract(event,'$.project_id')=?
                   AND json_extract(event,'$.pipeline_id')=?""",
                (event.project_id, event.pipeline_id),
            ).fetchone()
            if pending:
                if pending["status"] == "queued":
                    connection.execute(
                        "UPDATE jobs SET event=?, kind=? WHERE id=?",
                        (json.dumps(event.to_dict()), event.kind, pending["id"]),
                    )
                self._finish_receipt(
                    connection,
                    receipt_id,
                    "duplicate",
                    "pipeline_pending",
                    "Pipeline work already queued or running",
                    event=event,
                    job_id=pending["id"],
                )
                return False
            # A skipped running-job check does NOT claim the ID. A later webhook can reconsider it.
            key = f"{event.pipeline_key}:check:{uuid.uuid4().hex}"
            queued = self._enqueue(connection, event, key, intake_source="webhook")
            job_id = connection.execute(
                "SELECT id FROM jobs WHERE dedupe_key=?", (key,)
            ).fetchone()[0]
            self._finish_receipt(
                connection,
                receipt_id,
                "accepted",
                "pipeline_admitted",
                "MR pipeline queued",
                event=event,
                job_id=job_id,
            )
            if receipt_id:
                connection.execute(
                    "UPDATE job_observations SET origin='webhook',receipt_id=? WHERE job_id=?",
                    (receipt_id, job_id),
                )
            return queued

    def begin_receipt(self, event_type=None):
        receipt_id = str(uuid.uuid4())
        with self.transaction() as connection:
            connection.execute(
                "INSERT INTO webhook_receipts(id,received,event_type) VALUES (?,?,?)",
                (
                    receipt_id,
                    time.time(),
                    event_type if event_type in {"pipeline", "issue"} else None,
                ),
            )
            self.automation.record_intent(connection, "receipt", receipt_id)
        return receipt_id

    def receipt_metadata(self, receipt_id, payload):
        def safe_id(value):
            if type(value) is int and 1 <= value < 2**63:
                return value
            if (
                isinstance(value, str)
                and len(value) <= 19
                and value.isascii()
                and value.isdigit()
                and 1 <= int(value) < 2**63
            ):
                return int(value)
            return None

        kind = payload.get("object_kind")
        kind = kind if isinstance(kind, str) and kind in {"issue", "pipeline"} else None
        project = payload.get("project")
        project_id = safe_id(project.get("id")) if isinstance(project, dict) else None
        attrs = payload.get("object_attributes")
        attrs = attrs if isinstance(attrs, dict) else {}
        mr = payload.get("merge_request")
        mr = mr if isinstance(mr, dict) else {}
        iid = safe_id(attrs.get("iid") if kind == "issue" else mr.get("iid"))
        resource = (
            {
                "project_id": project_id,
                "resource_type": "issue" if kind == "issue" else "merge_request",
                "resource_iid": iid,
            }
            if kind and project_id and iid
            else None
        )
        pipeline_id = safe_id(attrs.get("id")) if kind == "pipeline" else None
        with self.transaction() as connection:
            connection.execute(
                "UPDATE webhook_receipts SET event_type=?,project_id=?,resource=?,pipeline_id=? "
                "WHERE id=? AND decision='pending'",
                (
                    kind,
                    project_id,
                    json.dumps(resource) if resource else None,
                    pipeline_id,
                    receipt_id,
                ),
            )

    @staticmethod
    def _finish_receipt(
        connection, receipt_id, decision, code, reason, *, event=None, project_id=None, job_id=None
    ):
        if not receipt_id:
            return
        resource = None
        if event:
            project_id = event.project_id
            resource = {
                "project_id": event.project_id,
                "resource_type": "issue" if event.kind == "issue_fix" else "merge_request",
                "resource_iid": event.iid,
            }
        connection.execute(
            "UPDATE webhook_receipts SET decision=?,reason_code=?,reason=?,"
            "project_id=COALESCE(?,project_id),resource=COALESCE(?,resource),"
            "pipeline_id=COALESCE(?,pipeline_id),event_type=COALESCE(?,event_type),job_id=? "
            "WHERE id=? AND decision='pending'",
            (
                decision,
                code,
                reason,
                project_id,
                json.dumps(resource) if resource else None,
                event.pipeline_id if event else None,
                ("issue" if event.kind == "issue_fix" else "pipeline") if event else None,
                job_id,
                receipt_id,
            ),
        )

    def finish_receipt(self, receipt_id, decision, code, reason, **metadata):
        with self.transaction() as connection:
            self._finish_receipt(connection, receipt_id, decision, code, reason, **metadata)

    def claim_pipeline(self, job: Job) -> bool:
        with self.transaction() as connection:
            self.automation.require_execution(job, connection=connection)
            if job.key.startswith("manual:"):
                connection.execute(
                    """INSERT INTO pipeline_claims VALUES (?, ?, ?, ?)
                       ON CONFLICT(project_id,pipeline_id) DO UPDATE SET
                       job_id=excluded.job_id, claimed=excluded.claimed""",
                    (job.event.project_id, job.event.pipeline_id, job.id, time.time()),
                )
                return True
            return bool(
                connection.execute(
                    "INSERT OR IGNORE INTO pipeline_claims VALUES (?, ?, ?, ?)",
                    (job.event.project_id, job.event.pipeline_id, job.id, time.time()),
                ).rowcount
            )

    def pipeline_claimed(self, project_id: int, pipeline_id: int) -> bool:
        with self.connect() as connection:
            return (
                connection.execute(
                    "SELECT 1 FROM pipeline_claims WHERE project_id=? AND pipeline_id=?",
                    (project_id, pipeline_id),
                ).fetchone()
                is not None
            )

    def observe_issue(
        self,
        event: Event,
        *,
        ready: bool,
        transition: bool = False,
        delivery_key: str = "",
        updated_at: str = "",
        receipt_id: str | None = None,
    ) -> bool:
        with self.transaction() as connection:
            if not self.automation.admits(connection, event, source="webhook"):
                self._finish_receipt(
                    connection,
                    receipt_id,
                    "ignored",
                    "automation_held",
                    "Automation Hold refuses new work",
                    event=event,
                )
                return False
            if (
                delivery_key
                and not connection.execute(
                    "INSERT OR IGNORE INTO deliveries VALUES (?, ?)", (delivery_key, time.time())
                ).rowcount
            ):
                binding = connection.execute(
                    "SELECT job_id FROM issue_delivery_bindings WHERE delivery_key=?",
                    (delivery_key,),
                ).fetchone()
                self._finish_receipt(
                    connection,
                    receipt_id,
                    "duplicate",
                    "issue_delivery_duplicate",
                    "Identical issue delivery already observed",
                    event=event,
                    job_id=binding["job_id"] if binding else None,
                )
                return False
            previous = connection.execute(
                "SELECT * FROM issues WHERE resource=?", (event.resource,)
            ).fetchone()
            if previous and updated_at and previous["updated_at"] > updated_at:
                self._finish_receipt(
                    connection,
                    receipt_id,
                    "ignored",
                    "stale_issue_event",
                    "Older issue state ignored",
                    event=event,
                )
                return False
            if (
                previous
                and ready
                and previous["ready"]
                and updated_at
                and previous["updated_at"] == updated_at
            ):
                job = connection.execute(
                    "SELECT id FROM jobs WHERE dedupe_key=?",
                    (f"{event.resource}:cycle:{previous['cycle']}",),
                ).fetchone()
                self._finish_receipt(
                    connection,
                    receipt_id,
                    "duplicate",
                    "issue_snapshot_duplicate",
                    "Issue state timestamp already observed",
                    event=event,
                    job_id=job["id"] if job else None,
                )
                return False
            cycle = previous["cycle"] if previous else 0
            became_ready = ready and transition
            if became_ready:
                cycle += 1
            connection.execute(
                """INSERT INTO issues VALUES (?, ?, ?, ?) ON CONFLICT(resource) DO UPDATE SET
                   ready=excluded.ready, cycle=excluded.cycle, updated_at=excluded.updated_at""",
                (event.resource, int(ready), cycle, updated_at),
            )
            queued = (
                self._enqueue(
                    connection, event, f"{event.resource}:cycle:{cycle}", intake_source="webhook"
                )
                if became_ready
                else False
            )
            job = (
                connection.execute(
                    "SELECT id FROM jobs WHERE dedupe_key=?", (f"{event.resource}:cycle:{cycle}",)
                ).fetchone()
                if became_ready
                else None
            )
            job_id = job["id"] if job else None
            if delivery_key:
                connection.execute(
                    "INSERT OR IGNORE INTO issue_delivery_bindings VALUES (?,?)",
                    (delivery_key, job_id),
                )
            self._finish_receipt(
                connection,
                receipt_id,
                "accepted" if queued else "ignored",
                "issue_admitted" if queued else "issue_state_recorded",
                "Issue became ready" if queued else "Issue state recorded without new work",
                event=event,
                job_id=job_id,
            )
            if queued and receipt_id:
                connection.execute(
                    "UPDATE job_observations SET origin='webhook',receipt_id=? WHERE job_id=?",
                    (receipt_id, job_id),
                )
            return queued

    def claim(self, *, key: str | None = None) -> Job | None:
        with self.transaction() as connection:
            authority = self.automation.claim_identity(connection)
            if authority is None:
                return None
            row = connection.execute(
                """SELECT j.* FROM jobs j JOIN automation_jobs admission ON admission.job_id=j.id
                   WHERE status='queued' AND cancel_requested=0
                   AND admission.runtime_id=? AND admission.release_id=?
                   AND admission.config_digest=? AND admission.policy_digest=?
                   AND admission.authorization_id=?
                   AND NOT EXISTS (SELECT 1 FROM automation_dispositions d
                                   WHERE d.job_id=j.id AND d.decision='keep_held')
                   AND (? IS NULL OR j.dedupe_key=?)
                   AND NOT EXISTS (SELECT 1 FROM jobs active WHERE active.status='running'
                     AND (active.resource=j.resource OR
                          (j.branch_key IS NOT NULL AND active.branch_key=j.branch_key)))
                   ORDER BY id LIMIT 1""",
                (
                    authority["runtime_id"],
                    authority["release_id"],
                    authority["config_digest"],
                    authority["policy_digest"],
                    authority["authorization_id"],
                    key,
                    key,
                ),
            ).fetchone()
            if not row:
                return None
            connection.execute(
                "UPDATE jobs SET status='running', started=? WHERE id=?", (time.time(), row["id"])
            )
            return Job(
                row["id"],
                row["dedupe_key"],
                Event(**json.loads(row["event"])),
                self.model_selection.for_job(row["id"], connection=connection),
            )

    def execution_intake(self, job_id):
        with self.snapshot() as connection:
            row = connection.execute(
                "SELECT intake_source FROM automation_jobs WHERE job_id=?", (job_id,)
            ).fetchone()
        if row is None:
            raise RuntimeError("Job has no admitted intake identity")
        return row[0]

    def bind_target(self, job: Job, target: ExecutionTarget) -> bool:
        with self.transaction() as connection:
            active = connection.execute(
                "SELECT status, cancel_requested FROM jobs WHERE id=?", (job.id,)
            ).fetchone()
            if not active or active["status"] != "running" or active["cancel_requested"]:
                return False
            busy = connection.execute(
                "SELECT 1 FROM jobs WHERE status='running' AND branch_key=? AND id<>?",
                (target.branch_key, job.id),
            ).fetchone()
            connection.execute(
                "UPDATE jobs SET branch_key=?, target=?, target_resource=?, status=?, "
                "started=CASE WHEN ? THEN NULL ELSE started END WHERE id=?",
                (
                    target.branch_key,
                    json.dumps(target.to_dict()),
                    f"mr:{target.project_id}:{target.mr_iid}" if target.mr_iid else None,
                    "queued" if busy else "running",
                    bool(busy),
                    job.id,
                ),
            )
            connection.execute(
                "INSERT OR IGNORE INTO job_observations(job_id) VALUES (?)", (job.id,)
            )
            connection.execute(
                "UPDATE job_observations SET target_observed=?,target_snapshot=? WHERE job_id=?",
                (time.time(), json.dumps(target.to_dict()), job.id),
            )
            return not busy

    def record_observation(self, job_id, **values):
        allowed = {
            "phase",
            "phase_observed",
            "process_started",
            "last_output",
            "context",
            "execution_mode",
            "publication_observed",
            "publication_method",
        }
        if not values or not values.keys() <= allowed:
            raise ValueError("Unsupported execution observation")
        with self.transaction() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO job_observations(job_id) SELECT id FROM jobs WHERE id=?",
                (job_id,),
            )
            fields = ", ".join(f"{key}=?" for key in values)
            connection.execute(
                f"UPDATE job_observations SET {fields} WHERE job_id=?", (*values.values(), job_id)
            )

    def set_run_marker(self, job_id: int, marker: str) -> None:
        with self.connect() as connection:
            connection.execute("UPDATE jobs SET run_marker=? WHERE id=?", (marker, job_id))

    def reserve_attempt(self, resource: str, limit: int, *, job=None) -> int | None:
        with self.transaction() as connection:
            if job is not None:
                self.automation.require_execution(job, connection=connection)
            elif not self.automation.enabled(connection):
                return None
            row = connection.execute(
                "SELECT count FROM attempts WHERE resource=?", (resource,)
            ).fetchone()
            count = row["count"] if row else 0
            if count >= limit:
                return None
            count += 1
            connection.execute(
                "INSERT INTO attempts VALUES (?, ?) ON CONFLICT(resource) "
                "DO UPDATE SET count=excluded.count",
                (resource, count),
            )
            return count

    def reset_attempts(self, resource: str) -> None:
        with self.connect() as connection:
            connection.execute("DELETE FROM attempts WHERE resource=?", (resource,))

    def finish(self, job: Job, status: str, report: dict | str) -> None:
        with self.transaction() as connection:
            data = self.finish_in_transaction(connection, job, status, report)
        if data is not None:
            self._write_report(job.id, data)

    @staticmethod
    def finish_in_transaction(connection, job, status, report):
        """Finalize a queued cancellation in the same transaction as its control result."""
        data = {"reason": report} if isinstance(report, str) else dict(report)
        row = connection.execute(
            "SELECT cancel_requested,started,event,target,status FROM jobs WHERE id=?", (job.id,)
        ).fetchone()
        if not row or row["status"] not in {"queued", "running"}:
            return None  # A terminal record cannot be overwritten by late finalization.
        target = json.loads(row["target"]) if row["target"] else None
        if target:
            publication = data.get("publication", {})
            mr = publication.get("merge_request", {}) if isinstance(publication, dict) else {}
            if mr.get("verified") and mr.get("iid"):
                target["mr_iid"] = int(mr["iid"])
            data["execution_target"] = target
            data["branch"] = target["branch"]
            if target.get("mr_iid"):
                data["mr_iid"] = target["mr_iid"]
                connection.execute(
                    "UPDATE jobs SET target=?,target_resource=? WHERE id=?",
                    (json.dumps(target), f"mr:{target['project_id']}:{target['mr_iid']}", job.id),
                )
        if row["cancel_requested"]:
            status = "canceled"
            data["requires_human_review"] = True
            data["cancellation"] = "Canceled by the operator; inspect any partial or published work"
        data.update(
            {
                "schema_version": 1,
                "job_id": job.id,
                "event": json.loads(row["event"]),
                "outcome": status,
                "started": row["started"],
                "finished": time.time(),
            }
        )
        connection.execute(
            "UPDATE jobs SET status=?,result=?,finished=? WHERE id=?",
            (status, json.dumps(data), data["finished"], job.id),
        )
        return data

    def _write_report(self, job_id: int, data: dict) -> None:
        root = self.path.parent / "reports"
        root.mkdir(exist_ok=True, mode=0o700)
        temporary = root / f".job-{job_id}-{uuid.uuid4().hex}.tmp"
        temporary.touch(mode=0o600)
        temporary.write_text(json.dumps(data, indent=2))
        temporary.replace(root / f"job-{job_id}.json")

    def report(self, job_id: int) -> dict | None:
        with self.connect() as connection:
            row = connection.execute("SELECT result FROM jobs WHERE id=?", (job_id,)).fetchone()
            return decode_report(row["result"]) if row else None

    def job_row(self, job_id: int) -> dict | None:
        with self.snapshot() as connection:
            row = connection.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            return dict(row) if row else None

    def history(self, resource: str, before: int) -> list[dict]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT id, status, result FROM jobs "
                "WHERE (resource=? OR target_resource=?) AND id<? "
                "AND result IS NOT NULL ORDER BY id",
                (resource, resource, before),
            ).fetchall()
        fields = {
            "reason",
            "root_cause",
            "discussions",
            "fix_applied",
            "verification",
            "attempted_solutions",
            "publication",
            "gitlab_url",
            "repair_attempt",
        }
        return [
            {
                "id": row["id"],
                "status": row["status"],
                "result": {
                    key: value
                    for key, value in decode_report(row["result"]).items()
                    if key in fields
                },
            }
            for row in rows
        ]

    def cancel_requested(self, job_id: int) -> bool:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT cancel_requested FROM jobs WHERE id=?", (job_id,)
            ).fetchone()
            return bool(row and row["cancel_requested"])

    def request_cancel(self, job_id: int) -> dict | None:
        with self.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM jobs WHERE id=? AND status IN ('queued','running')", (job_id,)
            ).fetchone()
            if not row:
                return None
            connection.execute("UPDATE jobs SET cancel_requested=1 WHERE id=?", (job_id,))
        if row["status"] == "queued":
            job = Job(row["id"], row["dedupe_key"], Event(**json.loads(row["event"])))
            self.finish(job, "canceled", "Canceled before an agent was started")
        return dict(row)

    def running_jobs(self) -> list[dict]:
        with self.connect() as connection:
            return [
                dict(row) for row in connection.execute("SELECT * FROM jobs WHERE status='running'")
            ]

    def recover(self) -> None:
        # Never automatically restart interrupted agents against possibly published/partial work.
        for row in self.running_jobs():
            job = Job(row["id"], row["dedupe_key"], Event(**json.loads(row["event"])))
            report = decode_report(row["result"])
            report.update(
                {
                    "reason": "Service interrupted this execution; manual review/retry required",
                    "requires_human_review": True,
                }
            )
            self.finish(job, "needs_human", report)

    def status(self, limit: int = 20) -> dict:
        with self.connect() as connection:
            return {
                "jobs": [
                    dict(row, result=decode_report(row["result"]))
                    for row in connection.execute(
                        "SELECT id, kind, resource, status, result, started, finished "
                        "FROM jobs ORDER BY id DESC LIMIT ?",
                        (limit,),
                    )
                ],
                "queue": dict(
                    connection.execute(
                        "SELECT status, count(*) FROM jobs GROUP BY status"
                    ).fetchall()
                ),
                "attempts": dict(
                    connection.execute("SELECT resource, count FROM attempts").fetchall()
                ),
                "claimed_pipelines": connection.execute(
                    "SELECT count(*) FROM pipeline_claims"
                ).fetchone()[0],
            }
