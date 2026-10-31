import fcntl
import json
import sqlite3

import pytest
from monitoring_helpers import assert_contract

from autofix.models import Event
from autofix.monitoring import MonitoringQueries
from autofix.store import SCHEMA, Store


def legacy_database(path):
    with sqlite3.connect(path) as connection:
        connection.executescript(SCHEMA)
        connection.executemany(
            "INSERT INTO meta VALUES (?, 'complete')", [("schema:2",), ("schema:3",)]
        )
        event = Event("mr_fix", 123, 45, 900).to_dict()
        connection.execute(
            "INSERT INTO jobs (id,dedupe_key,resource,kind,event,status,created,finished,result) VALUES (1,'old','mr:123:45','mr_fix',?,'needs_human',1,2,?)",
            (
                json.dumps(event),
                json.dumps({"root_cause": "original evidence", "requires_human_review": True}),
            ),
        )
        connection.execute("INSERT INTO attempts VALUES ('mr:123:45', 2)")
        connection.execute("INSERT INTO pipeline_claims VALUES (123,900,1,1)")


def test_additive_monitoring_migration_takes_private_backup_and_preserves_v1(tmp_path):
    path = tmp_path / "autofix.sqlite3"
    legacy_database(path)
    upgraded = Store(path)
    assert upgraded.migration_backup is not None
    assert upgraded.migration_backup.stat().st_mode & 0o777 == 0o600
    assert upgraded.report(1)["root_cause"] == "original evidence"
    assert upgraded.status()["attempts"] == {"mr:123:45": 2}
    assert upgraded.pipeline_claimed(123, 900)
    assert Store(path).migration_backup is None
    # The backup remains the pre-monitoring database, usable without the new schema.
    with sqlite3.connect(upgraded.migration_backup) as backup:
        assert backup.execute("SELECT count FROM attempts").fetchone()[0] == 2


def test_monitoring_migration_refuses_an_active_runtime_owner(tmp_path):
    path = tmp_path / "autofix.sqlite3"
    legacy_database(path)
    with (tmp_path / "service.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(RuntimeError, match="stopped"):
            Store(path)


def test_legacy_unknowns_never_invent_progress_context_success_or_worker_proof(settings):
    legacy_database(settings.db_path)
    with sqlite3.connect(settings.db_path) as connection:
        connection.execute(
            "UPDATE jobs SET status='failed',target=?,result=? WHERE id=1",
            (
                json.dumps({"project_id": "unsupported", "mr_iid": 45}),
                json.dumps(
                    {
                        "verification": "Agent says checks passed",
                        "publication": {"verified": True},
                        "requires_human_review": True,
                    }
                ),
            ),
        )
    upgraded = Store(settings.db_path)
    detail = MonitoringQueries(settings, upgraded).job(1)
    assert_contract("JobDetail", detail)
    assert detail["job"]["lifecycle"] == "finished" and detail["job"]["outcome"] == "unknown"
    assert detail["job"]["context"] is None
    assert detail["job"]["progress"]["phase"] is None
    assert detail["execution_target"] is None
    assert detail["verification"]["status"] == "unknown"
    assert detail["publication"]["status"] == "unknown"
    assert detail["publication"]["method"] == "unknown"
