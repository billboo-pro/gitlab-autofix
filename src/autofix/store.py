"""Operational SQLite state: queued work, pipeline claims, attempts and execution reports."""

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from autofix.models import Event, Job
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
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript(SCHEMA)
        with self.transaction() as connection:
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(jobs)")}
            if "cancel_requested" not in columns:
                connection.execute(
                    "ALTER TABLE jobs ADD COLUMN cancel_requested INTEGER NOT NULL DEFAULT 0"
                )
            for column in ("target", "target_resource"):
                if column not in columns:
                    connection.execute(f"ALTER TABLE jobs ADD COLUMN {column} TEXT")
            self._migrate(connection)
            self._migrate_targets(connection)
        path.chmod(0o600)

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.path, timeout=10, isolation_level=None)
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

    @staticmethod
    def _enqueue(connection, event: Event, key: str) -> bool:
        return bool(
            connection.execute(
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
            ).rowcount
        )

    def enqueue(self, event: Event, key: str) -> bool:
        with self.transaction() as connection:
            return self._enqueue(connection, event, key)

    def enqueue_pipeline(self, event: Event) -> bool:
        with self.transaction() as connection:
            if connection.execute(
                "SELECT 1 FROM pipeline_claims WHERE project_id=? AND pipeline_id=?",
                (event.project_id, event.pipeline_id),
            ).fetchone():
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
                return False
            # A skipped running-job check does NOT claim the ID. A later webhook can reconsider it.
            return self._enqueue(
                connection, event, f"{event.pipeline_key}:check:{uuid.uuid4().hex}"
            )

    def claim_pipeline(self, job: Job) -> bool:
        with self.transaction() as connection:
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
    ) -> bool:
        with self.transaction() as connection:
            if (
                delivery_key
                and not connection.execute(
                    "INSERT OR IGNORE INTO deliveries VALUES (?, ?)", (delivery_key, time.time())
                ).rowcount
            ):
                return False
            previous = connection.execute(
                "SELECT * FROM issues WHERE resource=?", (event.resource,)
            ).fetchone()
            if previous and updated_at and previous["updated_at"] > updated_at:
                return False
            if (
                previous
                and ready
                and previous["ready"]
                and updated_at
                and previous["updated_at"] == updated_at
            ):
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
            return (
                self._enqueue(connection, event, f"{event.resource}:cycle:{cycle}")
                if became_ready
                else False
            )

    def claim(self, *, key: str | None = None) -> Job | None:
        with self.transaction() as connection:
            row = connection.execute(
                """SELECT j.* FROM jobs j WHERE status='queued' AND cancel_requested=0
                   AND (? IS NULL OR j.dedupe_key=?)
                   AND NOT EXISTS (SELECT 1 FROM jobs active WHERE active.status='running'
                     AND (active.resource=j.resource OR
                          (j.branch_key IS NOT NULL AND active.branch_key=j.branch_key)))
                   ORDER BY id LIMIT 1""",
                (key, key),
            ).fetchone()
            if not row:
                return None
            connection.execute(
                "UPDATE jobs SET status='running', started=? WHERE id=?", (time.time(), row["id"])
            )
            return Job(row["id"], row["dedupe_key"], Event(**json.loads(row["event"])))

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
            return not busy

    def set_run_marker(self, job_id: int, marker: str) -> None:
        with self.connect() as connection:
            connection.execute("UPDATE jobs SET run_marker=? WHERE id=?", (marker, job_id))

    def reserve_attempt(self, resource: str, limit: int) -> int | None:
        with self.transaction() as connection:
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
        data = {"reason": report} if isinstance(report, str) else dict(report)
        with self.transaction() as connection:
            row = connection.execute(
                "SELECT cancel_requested, started, event, target, status FROM jobs WHERE id=?",
                (job.id,),
            ).fetchone()
            if row["status"] not in {"queued", "running"}:
                return  # A terminal record cannot be overwritten by late finalization.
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
                        "UPDATE jobs SET target=?, target_resource=? WHERE id=?",
                        (
                            json.dumps(target),
                            f"mr:{target['project_id']}:{target['mr_iid']}",
                            job.id,
                        ),
                    )
            if row["cancel_requested"]:
                status = "canceled"
                data["requires_human_review"] = True
                data["cancellation"] = (
                    "Canceled by the operator; inspect any partial or published work"
                )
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
                "UPDATE jobs SET status=?, result=?, finished=? WHERE id=?",
                (status, json.dumps(data), data["finished"], job.id),
            )
        self._write_report(job.id, data)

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
