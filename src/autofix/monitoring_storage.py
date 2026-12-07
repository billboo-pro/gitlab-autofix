"""Versioned monitoring schema in the existing operational database.

No historical observations are synthesized. Request bindings are separate from the
retained action view so history retention can never reapply an old operator intent.
"""

import json

from autofix.model_selection import install as install_models
from autofix.security_audit import install as install_audit

SCHEMA_KEY = "schema:monitoring:4"
SCHEMA = """
CREATE TABLE IF NOT EXISTS job_observations (
    job_id INTEGER PRIMARY KEY,
    origin TEXT, context TEXT, execution_mode TEXT,
    phase TEXT, phase_observed REAL, target_observed REAL, target_snapshot TEXT,
    process_started REAL, last_output REAL, publication_observed REAL, publication_method TEXT,
    receipt_id TEXT, action_id TEXT, acknowledged REAL,
    report_expired INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS control_requests (
    key_hash TEXT PRIMARY KEY, fingerprint TEXT NOT NULL,
    action_id TEXT NOT NULL UNIQUE, state TEXT NOT NULL,
    response TEXT NOT NULL, response_status INTEGER NOT NULL,
    principal_kind TEXT, principal_id TEXT
);
CREATE TABLE IF NOT EXISTS operator_actions (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, state TEXT NOT NULL,
    actor TEXT NOT NULL, requested_resource TEXT, project_id INTEGER,
    job_id INTEGER, requested REAL NOT NULL, finished REAL,
    result TEXT NOT NULL, error TEXT, response_status INTEGER NOT NULL,
    replay_count INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS actions_newest ON operator_actions(requested DESC, id DESC);
CREATE TABLE IF NOT EXISTS webhook_receipts (
    id TEXT PRIMARY KEY, received REAL NOT NULL, event_type TEXT,
    project_id INTEGER, resource TEXT, pipeline_id INTEGER,
    decision TEXT NOT NULL DEFAULT 'pending', reason_code TEXT, reason TEXT, job_id INTEGER
);
CREATE INDEX IF NOT EXISTS receipts_newest ON webhook_receipts(received DESC, id DESC);
CREATE TABLE IF NOT EXISTS issue_delivery_bindings (
    delivery_key TEXT PRIMARY KEY, job_id INTEGER
);
CREATE TABLE IF NOT EXISTS dashboard_accounts (
    id TEXT PRIMARY KEY, username TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0,1))
);
CREATE TABLE IF NOT EXISTS browser_sessions (
    token_hash TEXT PRIMARY KEY, csrf_token TEXT NOT NULL, account_id TEXT,
    account_version INTEGER, created REAL NOT NULL,
    audience TEXT NOT NULL DEFAULT 'local'
);
CREATE TABLE IF NOT EXISTS login_throttle (
    singleton INTEGER PRIMARY KEY CHECK (singleton=1),
    window_started REAL NOT NULL, attempts INTEGER NOT NULL, blocked_until REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS account_login_throttle (
    username_hash TEXT PRIMARY KEY, window_started REAL NOT NULL,
    attempts INTEGER NOT NULL, blocked_until REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS artifacts (
    id TEXT PRIMARY KEY, job_id INTEGER NOT NULL, role TEXT NOT NULL,
    display_name TEXT NOT NULL, media_type TEXT NOT NULL,
    relative_path TEXT, size_bytes INTEGER, content_sha TEXT, availability TEXT NOT NULL,
    created REAL NOT NULL, check_index INTEGER
);
CREATE INDEX IF NOT EXISTS artifacts_newest ON artifacts(job_id, created DESC, id DESC);
CREATE TABLE IF NOT EXISTS job_logs (
    job_id INTEGER PRIMARY KEY, artifact_id TEXT NOT NULL,
    generation TEXT NOT NULL, capture_state TEXT NOT NULL, last_output REAL,
    known_size INTEGER NOT NULL DEFAULT 0, content_sha TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS private_job_files (
    relative_path TEXT PRIMARY KEY, job_id INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS jobs_newest ON jobs(created DESC, id DESC);
"""


def install(connection):
    # executescript implicitly commits; individual DDL keeps the migration atomic.
    for statement in SCHEMA.split(";"):
        if statement.strip():
            connection.execute(statement)
    install_audit(connection)
    install_models(connection)
    columns = {row[1] for row in connection.execute("PRAGMA table_info(control_requests)")}
    for column in ("principal_kind", "principal_id"):
        if column not in columns:
            connection.execute(f"ALTER TABLE control_requests ADD COLUMN {column} TEXT")
    session_columns = {row[1] for row in connection.execute("PRAGMA table_info(browser_sessions)")}
    if "audience" not in session_columns:
        connection.execute(
            "ALTER TABLE browser_sessions ADD COLUMN audience TEXT NOT NULL DEFAULT 'local'"
        )
    for row in connection.execute(
        "SELECT r.key_hash,a.actor FROM control_requests r "
        "JOIN operator_actions a ON a.id=r.action_id "
        "WHERE r.principal_kind IS NULL AND r.principal_id IS NULL"
    ).fetchall():
        try:
            actor = json.loads(row[1])
        except (ValueError, TypeError):
            continue
        if (
            isinstance(actor, dict)
            and actor.get("kind") in ("local_cli", "dashboard_operator")
            and isinstance(actor.get("id"), str)
            and 1 <= len(actor["id"]) <= 128
        ):
            connection.execute(
                "UPDATE control_requests SET principal_kind=?,principal_id=? WHERE key_hash=?",
                (actor["kind"], actor["id"], row[0]),
            )
    if connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='dashboard_account'"
    ).fetchone():
        connection.execute(
            "INSERT INTO dashboard_accounts(id,username,password_hash,version) "
            "SELECT id,username,password_hash,version FROM dashboard_account"
        )
        connection.execute("DROP TABLE dashboard_account")
    connection.execute("INSERT OR REPLACE INTO meta VALUES (?, 'complete')", (SCHEMA_KEY,))
