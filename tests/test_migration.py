import json
import sqlite3

import pytest
from automation_helpers import active_store

from autofix.models import Event
from autofix.store import Store


@pytest.fixture
def store(store):
    with active_store(store) as active:
        yield active


def test_legacy_upgrade_preserves_job_evidence_and_removes_delivery_table(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    connection = sqlite3.connect(path)
    connection.executescript("""
        CREATE TABLE jobs (id INTEGER PRIMARY KEY, dedupe_key TEXT UNIQUE, resource TEXT,
          branch_key TEXT, kind TEXT, event TEXT, status TEXT, created REAL, started REAL,
          finished REAL, result TEXT, run_marker TEXT);
        CREATE TABLE notifications (dedupe_key TEXT, message TEXT);
    """)
    event = Event("mr_fix", 123, 45, 900)
    connection.execute(
        "INSERT INTO jobs VALUES (1,'old','mr:123:45',NULL,'mr_fix',?,'fixed',0,0,1,'Push verified',NULL)",
        (json.dumps(event.to_dict()),),
    )
    connection.execute(
        "INSERT INTO notifications VALUES ('job:1', ?)",
        (
            json.dumps(
                {
                    "body": "Cause: bad check\nFix: corrected validation\nChecks: unit tests",
                    "url": "https://gitlab.example.com/mr/45",
                }
            ),
        ),
    )
    connection.commit()
    connection.close()
    store = Store.upgrade(path)
    assert store.report(1)["root_cause"] == "bad check"
    assert store.report(1)["fix_applied"] == "corrected validation"
    assert store.status()["jobs"][0]["status"] == "published"
    assert store.pipeline_claimed(123, 900)
    with store.connect() as connection:
        assert not connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name='notifications'"
        ).fetchone()
        assert "cancel_requested" in {
            row["name"] for row in connection.execute("PRAGMA table_info(jobs)")
        }


def test_report_history_does_not_nest_previous_histories(store):
    event = Event("mr_fix", 123, 45, 900)
    store.enqueue(event, "first")
    first = store.claim()
    store.finish(
        first,
        "needs_human",
        {"attempted_solutions": ["try one"], "previous_executions": [{"deep": "history"}]},
    )
    history = store.history(event.resource, first.id + 1)
    assert history[0]["result"]["attempted_solutions"] == ["try one"]
    assert "previous_executions" not in history[0]["result"]


def test_existing_issue_repair_history_is_backfilled_to_mr(tmp_path):
    path = tmp_path / "history.sqlite3"
    with active_store(Store.upgrade(path)) as store:
        store.enqueue(Event("issue_fix", 123, 10, branch="fix/existing"), "one")
        job = store.claim()
        store.finish(
            job, "published", {"mr_iid": 45, "attempted_solutions": ["corrected validation"]}
        )
    with store.connect() as connection:
        connection.execute("DELETE FROM meta WHERE key='schema:3'")
        connection.execute("UPDATE jobs SET target_resource=NULL")
    upgraded = Store.upgrade(path)
    history = upgraded.history("mr:123:45", job.id + 1)
    assert history[0]["id"] == job.id
    assert history[0]["result"]["attempted_solutions"] == ["corrected validation"]
