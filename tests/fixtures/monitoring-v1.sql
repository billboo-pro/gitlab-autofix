-- Frozen monitoring schema v1. Do not derive migration fixtures from the new schema.
CREATE TABLE job_observations (
    job_id INTEGER PRIMARY KEY,
    origin TEXT, context TEXT, execution_mode TEXT,
    phase TEXT, phase_observed REAL, target_observed REAL, target_snapshot TEXT,
    process_started REAL, last_output REAL, publication_observed REAL, publication_method TEXT,
    receipt_id TEXT, action_id TEXT, acknowledged REAL,
    report_expired INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE control_requests (
    key_hash TEXT PRIMARY KEY, fingerprint TEXT NOT NULL,
    action_id TEXT NOT NULL UNIQUE, state TEXT NOT NULL,
    response TEXT NOT NULL, response_status INTEGER NOT NULL
);
CREATE TABLE operator_actions (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, state TEXT NOT NULL,
    actor TEXT NOT NULL, requested_resource TEXT, project_id INTEGER,
    job_id INTEGER, requested REAL NOT NULL, finished REAL,
    result TEXT NOT NULL, error TEXT, response_status INTEGER NOT NULL,
    replay_count INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX actions_newest ON operator_actions(requested DESC, id DESC);
CREATE TABLE webhook_receipts (
    id TEXT PRIMARY KEY, received REAL NOT NULL, event_type TEXT,
    project_id INTEGER, resource TEXT, pipeline_id INTEGER,
    decision TEXT NOT NULL DEFAULT 'pending', reason_code TEXT, reason TEXT, job_id INTEGER
);
CREATE INDEX receipts_newest ON webhook_receipts(received DESC, id DESC);
CREATE TABLE issue_delivery_bindings (
    delivery_key TEXT PRIMARY KEY, job_id INTEGER
);
CREATE TABLE dashboard_account (
    singleton INTEGER PRIMARY KEY CHECK (singleton=1),
    id TEXT NOT NULL UNIQUE, username TEXT NOT NULL, password_hash TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE browser_sessions (
    token_hash TEXT PRIMARY KEY, csrf_token TEXT NOT NULL, account_id TEXT,
    account_version INTEGER, created REAL NOT NULL
);
CREATE TABLE login_throttle (
    singleton INTEGER PRIMARY KEY CHECK (singleton=1),
    window_started REAL NOT NULL, attempts INTEGER NOT NULL, blocked_until REAL NOT NULL
);
CREATE TABLE artifacts (
    id TEXT PRIMARY KEY, job_id INTEGER NOT NULL, role TEXT NOT NULL,
    display_name TEXT NOT NULL, media_type TEXT NOT NULL,
    relative_path TEXT, size_bytes INTEGER, content_sha TEXT, availability TEXT NOT NULL,
    created REAL NOT NULL, check_index INTEGER
);
CREATE INDEX artifacts_newest ON artifacts(job_id, created DESC, id DESC);
CREATE TABLE job_logs (
    job_id INTEGER PRIMARY KEY, artifact_id TEXT NOT NULL,
    generation TEXT NOT NULL, capture_state TEXT NOT NULL, last_output REAL,
    known_size INTEGER NOT NULL DEFAULT 0, content_sha TEXT NOT NULL
);
CREATE TABLE private_job_files (
    relative_path TEXT PRIMARY KEY, job_id INTEGER NOT NULL
);
CREATE INDEX jobs_newest ON jobs(created DESC, id DESC);
