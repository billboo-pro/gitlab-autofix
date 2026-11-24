import json
import sqlite3
import sys
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest
from automation_helpers import active_store

from autofix.agent_runs import AgentRunError, AgentRuns
from autofix.models import Event
from autofix.processes import Supervisor, tagged_pids
from autofix.runner import Runner
from autofix.targets import ExecutionTarget


@pytest.fixture
def store(store):
    with active_store(store) as active:
        yield active


pytestmark = pytest.mark.skip(
    reason="Legacy AgentRuns suite predating the policy-bound worker; superseded by "
    "tests/test_general_automation_* and the manual V1 suites. Retired."
)


def executable(tmp_path, *, hung=False, exit_code=0, summary=True, shared_db=None):
    path = tmp_path / "fake-opencode"
    block = (
        "<autofix_result>"
        + json.dumps(
            {
                "outcome": "reported",
                "root_cause": "observed",
                "discussions": "none",
                "fix_applied": "none",
                "verification": "read-only",
                "attempted_solutions": [],
            }
        )
        + "</autofix_result>"
    )
    body = f"#!{sys.executable}\nimport json,os,sqlite3,subprocess,sys,time\n"
    if shared_db is not None:
        # Model OpenCode's durable session admission, including an abrupt exit before idle.
        body += f"database=os.environ.get('OPENCODE_DB', {str(shared_db)!r}) if '--standalone' in sys.argv else {str(shared_db)!r}\n"
        body += "db=sqlite3.connect(database)\n"
        body += (
            "db.execute('CREATE TABLE IF NOT EXISTS sessions (title TEXT, resumable INTEGER)')\n"
        )
        body += (
            "db.execute('INSERT INTO sessions VALUES (?, 1)', (os.environ['AUTOFIX_JOB_ID'],))\n"
        )
        body += "db.commit()\n"
        body += f"open({str(tmp_path / 'agent-started')!r},'w').close()\n"
    body += "subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'], start_new_session=True)\n"
    if hung:
        body += "time.sleep(60)\n"
    elif exit_code:
        body += f"sys.exit({exit_code})\n"
    else:
        text = block if summary else "Finished without a structured result"
        body += f"print(json.dumps({{'type':'text','part':{{'text':{text!r}}}}}),flush=True)\n"
    path.write_text(body)
    path.chmod(0o700)
    return str(path)


def claimed(store):
    store.enqueue_pipeline(Event("mr_success", 123, 45, 900, branch="fix/example"))
    job = store.claim()
    target = ExecutionTarget(123, "fix/example", "main", "pipeline_report", mr_iid=45)
    store.bind_target(job, target)
    store.claim_pipeline(job)
    return job, target


def manager(settings, store, binary, mode="off"):
    settings = replace(settings, opencode_bin=binary, systemd_scope=mode)
    workspaces = SimpleNamespace(
        prepare=lambda *_args, **_kwargs: pytest.fail("Report-only run must not prepare code")
    )
    return AgentRuns(settings, store, Runner(settings), workspaces, threading.Event())


@pytest.mark.parametrize("mode", ["off", "on"])
def test_owned_lifetime_cleans_detached_children_config_and_workspace(
    settings, store, tmp_path, mode
):
    if mode == "on" and not Supervisor("auto").scoped:
        pytest.skip("No systemd user manager")
    runs = manager(settings, store, executable(tmp_path), mode)
    job, target = claimed(store)
    result = runs.execute(job, target, 1)
    marker = store.running_jobs()[0]["run_marker"]
    assert result.output.summary.outcome == "reported"
    assert not tagged_pids(marker)
    assert not list((settings.state_dir / "runtime").iterdir())
    assert store.pipeline_claimed(123, 900)


def test_public_cancellation_stops_owned_run_and_keeps_claim(settings, store, tmp_path):
    runs = manager(settings, store, executable(tmp_path, hung=True))
    job, target = claimed(store)
    errors = []

    def execute():
        try:
            runs.execute(job, target, 1)
        except AgentRunError as exc:
            errors.append(exc)

    thread = threading.Thread(target=execute)
    thread.start()
    deadline = time.monotonic() + 5
    marker = None
    while time.monotonic() < deadline:
        marker = store.running_jobs()[0]["run_marker"]
        if marker and tagged_pids(marker):
            break
        time.sleep(0.02)
    assert AgentRuns.cancel_job(store, job.id)
    thread.join(timeout=8)
    assert not thread.is_alive()
    assert errors
    assert not tagged_pids(marker)
    assert not list((settings.state_dir / "runtime").iterdir())
    assert store.pipeline_claimed(123, 900)
    store.finish(job, "needs_human", errors[0].details)
    assert store.report(job.id)["outcome"] == "canceled"


def test_failure_before_process_launch_cleans_marker_and_preserves_claim(settings, store):
    class BrokenPreparation:
        def prepare(self, *_args, **_kwargs):
            raise RuntimeError("Preparation failed")

    runs = AgentRuns(settings, store, Runner(settings), BrokenPreparation(), threading.Event())
    store.enqueue_pipeline(Event("mr_fix", 123, 45, 900, branch="fix/example"))
    job = store.claim()
    target = ExecutionTarget(123, "fix/example", "main", "pipeline_repair", mr_iid=45)
    store.bind_target(job, target)
    store.claim_pipeline(job)
    with pytest.raises(AgentRunError, match="Preparation failed"):
        runs.execute(job, target, 1)
    marker = store.running_jobs()[0]["run_marker"]
    assert not tagged_pids(marker)
    assert store.pipeline_claimed(123, 900)
    assert store.status()["attempts"] == {}


def test_shutdown_prevents_future_launches_without_watchdog(settings, store, tmp_path):
    runs = manager(settings, store, executable(tmp_path))
    job, target = claimed(store)
    runs.close()
    with pytest.raises(AgentRunError, match="Stopped before"):
        runs.execute(job, target, 1)
    assert store.running_jobs()[0]["run_marker"] is None


def test_recovery_cleans_before_recording_interruption(settings, store, tmp_path):
    runs = manager(settings, store, executable(tmp_path))
    job, _ = claimed(store)
    marker = "autofix-" + "a" * 32
    store.set_run_marker(job.id, marker)
    (settings.state_dir / "runtime" / f"{marker}.json").write_text("private config")
    runs.recover()
    assert store.report(job.id)["outcome"] == "needs_human"
    assert not list((settings.state_dir / "runtime").iterdir())
    assert store.claim() is None
    assert store.pipeline_claimed(123, 900)


@pytest.mark.parametrize("outcome", ["reported", "failed", "invalid", "canceled", "shutdown"])
def test_owned_run_cannot_be_recovered_by_shared_opencode(
    settings, store, tmp_path, monkeypatch, outcome
):
    shared_db = tmp_path / "interactive-opencode.db"
    with sqlite3.connect(shared_db) as db:
        db.execute("CREATE TABLE sessions (title TEXT, resumable INTEGER)")
        db.execute("INSERT INTO sessions VALUES ('personal session', 0)")
    # An operator's interactive database override must never be inherited by agent runs.
    monkeypatch.setenv("OPENCODE_DB", str(shared_db))
    binary = executable(
        tmp_path,
        hung=outcome in {"canceled", "shutdown"},
        exit_code=130 if outcome == "failed" else 0,
        summary=outcome != "invalid",
        shared_db=shared_db,
    )
    runs = manager(settings, store, binary)
    job, target = claimed(store)
    completed, errors = [], []

    def execute():
        try:
            completed.append(runs.execute(job, target, 1))
        except AgentRunError as exc:
            errors.append(exc)

    thread = threading.Thread(target=execute)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while not (tmp_path / "agent-started").exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert (tmp_path / "agent-started").exists()
        if outcome == "canceled":
            assert AgentRuns.cancel_job(store, job.id)
        elif outcome == "shutdown":
            runs.close()
        thread.join(timeout=8)
        assert not thread.is_alive()
        if outcome == "reported":
            assert completed[0].output.summary.outcome == "reported"
        else:
            assert errors
        marker = store.running_jobs()[0]["run_marker"]
        assert not tagged_pids(marker)
        assert not list((settings.state_dir / "runtime").iterdir())
        assert store.pipeline_claimed(123, 900)
        # A later shared server has nothing from the owned run to auto-resume, even
        # after cancellation/crash. Personal history is preserved, not deleted to fix it.
        with sqlite3.connect(shared_db) as db:
            assert db.execute("SELECT title, resumable FROM sessions").fetchall() == [
                ("personal session", 0)
            ]
    finally:
        runs.close()
        thread.join(timeout=8)
