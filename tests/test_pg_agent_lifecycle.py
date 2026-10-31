import sys
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest
from test_test_databases import Control, configured

from autofix.agent_runs import AgentRunError, AgentRuns
from autofix.models import Event
from autofix.runner import Runner
from autofix.targets import ExecutionTarget
from autofix.test_databases import TestDatabases as Fixtures


@pytest.mark.parametrize("mode", ["success", "failed", "canceled"])
def test_pg_roles_and_helpers_follow_owned_agent_lifetime(settings, store, tmp_path, mode):
    settings = configured(settings)
    workspace = tmp_path / "workspace"
    (workspace / ".git").mkdir(parents=True)
    executable = tmp_path / "fixture-opencode"
    ready = tmp_path / "ready"
    executable.write_text(f"""#!{sys.executable}
import os,json,time,sys
from pathlib import Path
assert 'TEST_PG_ADMIN_PASSWORD' not in os.environ
assert os.environ['PGUSER'].startswith('af_')
assert os.environ['PGDATABASE'].startswith('af_db_')
password=os.environ['PGPASSWORD']
print(password,flush=True)
evidence=Path(os.environ['AUTOFIX_TEST_PG_EVIDENCE_DIR'])/'simulated-helper'
evidence.mkdir(parents=True,mode=0o700)
(evidence/'vitest-1.json').write_text(json.dumps({{'credential_diagnostic':password}}))
Path({str(ready)!r}).write_text('ready')
if {mode!r}=='canceled':time.sleep(60)
if {mode!r}=='failed':sys.exit(130)
block='<autofix_result>'+json.dumps({{'outcome':'reported','root_cause':password}})+'</autofix_result>'
print(json.dumps({{'type':'text','part':{{'text':block}}}}),flush=True)
""")
    executable.chmod(0o700)
    settings = replace(settings, opencode_bin=str(executable))
    control = Control()
    fixtures = Fixtures(settings, control=control)
    workspaces = SimpleNamespace(prepare=lambda *_args, **_kwargs: (workspace, "source"))
    runs = AgentRuns(
        settings, store, Runner(settings), workspaces, threading.Event(), test_databases=fixtures
    )
    store.enqueue_pipeline(Event("mr_fix", 123, 45, 900, branch="fix/example"))
    job = store.claim()
    target = ExecutionTarget(123, "fix/example", "main", "pipeline_repair", "source", 45)
    store.bind_target(job, target)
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
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert ready.exists()
        if mode == "canceled":
            assert AgentRuns.cancel_job(store, job.id)
        thread.join(timeout=8)
        assert not thread.is_alive()
        if mode == "success":
            assert completed[0].output.summary.root_cause == "[redacted]"
            assert completed[0].details["test_capability"]["kind"] == "isolated_postgresql"
        else:
            assert errors
        assert not control.leases
        assert len(control.removed) == 1
        assert not list((settings.state_dir / "test-databases").glob("*.json"))
        assert not list((workspace / ".git").glob("*-pg.py"))
        for artifact in (settings.state_dir / "check-evidence").rglob("vitest-*.json"):
            text = artifact.read_text()
            assert "redacted" in text.lower() or "interruption" in text.lower()
            assert settings.test_postgres.password not in text
        for logfile in (settings.state_dir / "logs").glob("*.log"):
            assert settings.test_postgres.password not in logfile.read_text()
            assert "[redacted]" in logfile.read_text()
    finally:
        runs.close()
        thread.join(timeout=8)


def test_optional_pg_outage_does_not_kill_receiver_recovery(settings, store):
    control = Control()
    control.unavailable = True
    runs = AgentRuns(
        configured(settings),
        store,
        Runner(settings),
        SimpleNamespace(),
        threading.Event(),
        test_databases=Fixtures(configured(settings), control=control),
    )
    runs.recover()  # Recovery remains runnable; eligible PG jobs will fail closed.
    assert runs.test_databases.errors
