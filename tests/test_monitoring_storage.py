import fcntl
import json
import sqlite3
from pathlib import Path

import pytest
from monitoring_helpers import assert_contract
from werkzeug.security import generate_password_hash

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


def monitoring_v1_database(path):
    legacy_database(path)
    schema = Path(__file__).parent / "fixtures" / "monitoring-v1.sql"
    with sqlite3.connect(path) as connection:
        connection.executescript(schema.read_text())
        connection.execute("INSERT INTO meta VALUES ('schema:monitoring:1','complete')")


def test_additive_monitoring_migration_takes_private_backup_and_preserves_v1(tmp_path):
    path = tmp_path / "autofix.sqlite3"
    legacy_database(path)
    upgraded = Store.upgrade(path)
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
            Store.upgrade(path)


def test_future_monitoring_schema_is_refused_without_attempting_downgrade(store):
    with store.connect() as connection:
        connection.execute("INSERT INTO meta VALUES ('schema:monitoring:999','complete')")
    with pytest.raises(RuntimeError, match="newer"):
        Store(store.path)


def test_monitoring_v2_upgrade_preserves_all_existing_operational_bindings(settings):
    monitoring_v1_database(settings.db_path)
    owner_id = "00000000-0000-4000-8000-000000000001"
    password_hash = generate_password_hash("preserved-fixture-password", method="scrypt:32768:8:1")
    preserved = (
        "jobs",
        "deliveries",
        "issues",
        "attempts",
        "pipeline_claims",
        "job_observations",
        "operator_actions",
        "webhook_receipts",
        "issue_delivery_bindings",
        "artifacts",
        "job_logs",
        "private_job_files",
        "login_throttle",
    )
    with sqlite3.connect(settings.db_path) as connection:
        connection.execute(
            "INSERT INTO dashboard_account VALUES (1,?,'owner',?,7)", (owner_id, password_hash)
        )
        connection.execute(
            "INSERT INTO browser_sessions VALUES ('legacy-token-hash','legacy-csrf',?,7,1)",
            (owner_id,),
        )
        connection.execute(
            "INSERT INTO operator_actions(id,kind,state,actor,job_id,requested,finished,"
            "result,response_status,replay_count) VALUES ('historic-action','acknowledge',"
            "'applied',?,1,1,2,'{\"effect\":\"acknowledged\"}',200,4)",
            (json.dumps({"kind": "dashboard_operator", "id": owner_id, "label": "owner"}),),
        )
        connection.executescript("""
        INSERT INTO control_requests VALUES (
            'historic-key-hash','historic-fingerprint','historic-action','applied',
            '{"body":{"job_id":1},"error":null,"status":200}',200
        );
        INSERT INTO job_observations(job_id,origin,context,receipt_id,action_id,acknowledged)
            VALUES (1,'manual','{"title":"Historic evidence"}','historic-receipt','historic-action',2);
        INSERT INTO webhook_receipts VALUES (
            'historic-receipt',1,'Pipeline Hook',123,'mr:123:45',900,'accepted','eligible','Accepted',1
        );
        INSERT INTO issue_delivery_bindings VALUES ('historic-delivery',1);
        INSERT INTO artifacts VALUES (
            'historic-artifact',1,'check_log','Historic check','text/plain',
            'monitoring-files/job-1/historic-artifact.txt',8,'historic-content-sha','available',1,0
        );
        INSERT INTO job_logs VALUES (1,'historic-artifact','historic-generation','complete',1,8,'historic-sha');
        INSERT INTO private_job_files VALUES ('check-evidence/job-1-historic/check.log',1);
        INSERT INTO login_throttle VALUES (1,1,2,0);
        INSERT INTO deliveries VALUES ('historic-delivery',1);
        INSERT INTO issues VALUES ('issue:123:10',1,3,'historic-update');
        """)
        before = {
            table: connection.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
            for table in preserved
        }
        owner = connection.execute(
            "SELECT id,username,password_hash,version FROM dashboard_account"
        ).fetchone()
        sessions = connection.execute("SELECT * FROM browser_sessions").fetchall()
        requests = connection.execute("SELECT * FROM control_requests").fetchall()

    upgraded = Store.upgrade(settings.db_path)
    with sqlite3.connect(settings.db_path) as connection:
        after = {
            table: connection.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
            for table in preserved
        }
        assert after == before
        assert connection.execute("SELECT * FROM dashboard_accounts").fetchall() == [(*owner, 1)]
        assert connection.execute("SELECT * FROM browser_sessions").fetchall() == [
            (*row, "local") for row in sessions
        ]
        assert connection.execute("SELECT * FROM control_requests").fetchall() == [
            (*row, "dashboard_operator", owner_id) for row in requests
        ]
    with sqlite3.connect(upgraded.migration_backup) as backup:
        assert (
            backup.execute(
                "SELECT id,username,password_hash,version FROM dashboard_account"
            ).fetchone()
            == owner
        )
        assert backup.execute("SELECT * FROM control_requests").fetchall() == requests
    assert upgraded.control_request_ownership() == {"principal_owned": 1, "owner_unavailable": 0}


def test_monitoring_upgrade_write_failure_rolls_back_schema_and_retains_private_backup(settings):
    monitoring_v1_database(settings.db_path)
    with sqlite3.connect(settings.db_path) as connection:
        connection.executescript("""
        INSERT INTO dashboard_account VALUES (1,'legacy-id','owner','legacy-fixture-hash',7);
        CREATE TRIGGER reject_monitoring_upgrade BEFORE INSERT ON meta
        WHEN NEW.key='schema:monitoring:4'
        BEGIN SELECT RAISE(ABORT,'fixture migration failure'); END;
        """)
        before = list(connection.iterdump())
    with pytest.raises(sqlite3.IntegrityError, match="fixture migration failure"):
        Store.upgrade(settings.db_path)
    with sqlite3.connect(settings.db_path) as connection:
        assert list(connection.iterdump()) == before
    backups = list((settings.state_dir / "backups").glob("*.sqlite3"))
    assert len(backups) == 1 and backups[0].stat().st_mode & 0o777 == 0o600
    with sqlite3.connect(backups[0]) as backup:
        assert list(backup.iterdump()) == before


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
    upgraded = Store.upgrade(settings.db_path)
    detail = MonitoringQueries(settings, upgraded).job(1)
    assert_contract("JobDetail", detail)
    assert detail["job"]["lifecycle"] == "finished" and detail["job"]["outcome"] == "unknown"
    assert detail["job"]["context"] is None
    assert detail["job"]["progress"]["phase"] is None
    assert detail["execution_target"] is None
    assert detail["verification"]["status"] == "unknown"
    assert detail["publication"]["status"] == "unknown"
    assert detail["publication"]["method"] == "unknown"
