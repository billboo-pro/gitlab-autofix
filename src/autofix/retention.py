"""Bounded retention of registered content and compact history, never workspaces.

File windows begin at job completion, not mtime. Unknown, active, symlinked or
multiply-linked files are left alone. Committed request bindings, budgets and
pipeline claims are never removed by retention.
"""

import json
import os
import re
import stat
import time
from pathlib import Path

from autofix.evidence import OWNED_NAME, allowed_source, directory_fd
from autofix.monitoring_types import object_json

RAW_LOG = re.compile(r"job-([1-9][0-9]{0,18})-(?:[a-f0-9]{8}|dry-run)\.log")
REPORT_FILE = re.compile(r"job-([1-9][0-9]{0,18})\.json")


class MonitoringRetention:
    def __init__(self, settings, store):
        self.settings = settings
        self.store = store

    def _unlink(self, relative):
        """Confirm an owned path is gone; failures must remain eligible for retry."""
        path = Path(relative)
        if path.is_absolute() or ".." in path.parts:
            return False
        try:
            with directory_fd(self.settings.state_dir) as root:
                fd = os.dup(root)
                try:
                    for part in path.parts[:-1]:
                        child = os.open(
                            part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd
                        )
                        os.close(fd)
                        fd = child
                        if os.fstat(fd).st_uid != os.getuid():
                            return False
                    info = os.stat(path.name, dir_fd=fd, follow_symlinks=False)
                    if (
                        not stat.S_ISREG(info.st_mode)
                        or info.st_nlink != 1
                        or info.st_uid != os.getuid()
                    ):
                        return False
                    os.unlink(path.name, dir_fd=fd)
                    return True
                finally:
                    os.close(fd)
        except FileNotFoundError:
            return True
        except OSError:
            return False

    def prune(self):
        now = time.time()
        cutoff = now - self.settings.log_retention_days * 86400
        removed = {"artifacts": 0, "private_files": 0, "receipts": 0, "actions": 0, "reports": 0}
        with self.store.transaction() as connection:
            expired = connection.execute(
                "SELECT a.id,a.job_id,a.relative_path FROM artifacts a "
                "JOIN jobs j ON j.id=a.job_id WHERE j.status NOT IN ('queued','running') "
                "AND ((j.finished<? AND a.availability='available') "
                "OR (a.availability='expired' AND a.relative_path IS NOT NULL)) "
                "ORDER BY j.finished,a.id LIMIT 500",
                (cutoff,),
            ).fetchall()
            for row in expired:
                relative = row["relative_path"]
                if (
                    relative
                    and OWNED_NAME.fullmatch(relative)
                    and relative.startswith(f"job-{row['job_id']}/")
                    and self._unlink("monitoring-files/" + relative)
                ):
                    removed["artifacts"] += 1
                    relative = None
                connection.execute(
                    "UPDATE artifacts SET availability='expired',relative_path=? WHERE id=?",
                    (relative, row["id"]),
                )
            # Preserve the existing private logs too, but never prune by mtime alone.
            private = connection.execute(
                "SELECT p.relative_path,p.job_id FROM private_job_files p "
                "JOIN jobs j ON j.id=p.job_id WHERE j.status NOT IN ('queued','running') "
                "AND j.finished<? ORDER BY j.finished LIMIT 500",
                (cutoff,),
            ).fetchall()
            for row in private:
                if allowed_source(row["job_id"], row["relative_path"]) and self._unlink(
                    row["relative_path"]
                ):
                    removed["private_files"] += 1
                    connection.execute(
                        "DELETE FROM private_job_files WHERE relative_path=?",
                        (row["relative_path"],),
                    )
            log_root = self.settings.state_dir / "logs"
            if not log_root.is_symlink():
                for inspected, path in enumerate(log_root.glob("job-*.log")):
                    if inspected >= 5000 or removed["private_files"] >= 500:
                        break
                    match = RAW_LOG.fullmatch(path.name)
                    old = (
                        connection.execute(
                            "SELECT 1 FROM jobs WHERE id=? AND status NOT IN ('queued','running') "
                            "AND finished<?",
                            (int(match[1]), cutoff),
                        ).fetchone()
                        if match and int(match[1]) < 2**63
                        else None
                    )
                    if old:
                        removed["private_files"] += self._unlink("logs/" + path.name)
            removed["receipts"] = connection.execute(
                "DELETE FROM webhook_receipts WHERE id IN "
                "(SELECT id FROM webhook_receipts WHERE decision<>'pending' AND received<? "
                "ORDER BY received LIMIT 500)",
                (now - self.settings.receipt_retention_days * 86400,),
            ).rowcount
            if self.settings.action_retention_days:
                removed["actions"] = connection.execute(
                    "DELETE FROM operator_actions WHERE id IN "
                    "(SELECT id FROM operator_actions WHERE state<>'pending' "
                    "AND finished IS NOT NULL AND requested<? ORDER BY requested LIMIT 500)",
                    (now - self.settings.action_retention_days * 86400,),
                ).rowcount
            if self.settings.report_retention_days:
                reports = connection.execute(
                    "SELECT j.id,j.result FROM jobs j LEFT JOIN job_observations o "
                    "ON o.job_id=j.id WHERE j.status NOT IN ('queued','running') "
                    "AND j.finished<? AND j.result IS NOT NULL AND COALESCE(o.report_expired,0)=0 "
                    "ORDER BY j.finished LIMIT 500",
                    (now - self.settings.report_retention_days * 86400,),
                ).fetchall()
                # Retain independent correctness/delivery claims and human-attention
                # state, even when an operator explicitly expires rich narratives.
                compact = {
                    "schema_version",
                    "job_id",
                    "event",
                    "outcome",
                    "started",
                    "finished",
                    "requires_human_review",
                    "publication",
                    "worker_verification",
                    "execution_target",
                    "agent_claim",
                    "repair_attempt",
                    "repair_limit",
                    "managed_publication",
                    "mr_iid",
                    "issue_iid",
                    "branch",
                    "report_only",
                    "usage",
                }
                for row in reports:
                    report = {
                        key: value
                        for key, value in object_json(row["result"]).items()
                        if key in compact
                    }
                    connection.execute(
                        "UPDATE jobs SET result=? WHERE id=?", (json.dumps(report), row["id"])
                    )
                    connection.execute(
                        "INSERT OR IGNORE INTO job_observations(job_id) VALUES (?)", (row["id"],)
                    )
                    connection.execute(
                        "UPDATE job_observations SET report_expired=1 WHERE job_id=?", (row["id"],)
                    )
            # Logical expiry is durable even if removing its exported file fails.
            # Scan only bounded, job-bound exports so failed/legacy deletions retry
            # without repeatedly compacting reports or changing their expiry state.
            report_root = self.settings.state_dir / "reports"
            if not report_root.is_symlink():
                for inspected, path in enumerate(report_root.glob("job-*.json")):
                    if inspected >= 5000 or removed["reports"] >= 500:
                        break
                    match = REPORT_FILE.fullmatch(path.name)
                    expired = (
                        connection.execute(
                            "SELECT 1 FROM jobs j JOIN job_observations o ON o.job_id=j.id "
                            "WHERE j.id=? AND j.status NOT IN ('queued','running') "
                            "AND j.finished IS NOT NULL AND o.report_expired=1",
                            (int(match[1]),),
                        ).fetchone()
                        if match and int(match[1]) < 2**63
                        else None
                    )
                    if expired:
                        removed["reports"] += self._unlink("reports/" + path.name)
        return removed
