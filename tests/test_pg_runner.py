import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from autofix.test_pg_runner import checked_environment, require_pass

MARKER = "autofix-" + "a" * 32
PASSWORD = "fixture-role-secret-" + "b" * 32


def environment():
    role = "af_" + "a" * 32
    database = "af_db_" + "a" * 32
    return {
        "AUTOFIX_TEST_PG_LEASE": MARKER,
        "PGHOST": "127.0.0.1",
        "PGPORT": "55432",
        "PGUSER": role,
        "PGDATABASE": database,
        "PGPASSWORD": PASSWORD,
        "DATABASE_URL": f"postgresql://{role}:{PASSWORD}@127.0.0.1:55432/{database}",
    }


def test_helper_rejects_ambient_or_wrong_database_credentials():
    env = environment()
    assert checked_environment(env)["NODE_ENV"] == "test"
    for key, value in (
        ("PGHOST", "production.example.com"),
        ("PGUSER", "postgres"),
        ("PGDATABASE", "postgres"),
        ("AUTOFIX_TEST_PG_LEASE", "unknown"),
    ):
        with pytest.raises(RuntimeError):
            checked_environment({**env, key: value})
    cleaned = checked_environment(
        {**env, "TEST_PG_ADMIN_PASSWORD": "never-forward", "GITLAB_TOKEN": "never-forward"}
    )
    assert "never-forward" not in cleaned.values()


@pytest.mark.parametrize(
    "changes",
    [
        {"numTotalTests": 0},
        {"numPendingTests": 1},
        {"numTodoTests": 1},
        {"numFailedTests": 1},
        {"success": False},
        {"numPassedTests": 1},
        {"testResults": [{"assertionResults": [{"status": "skipped"}]}]},
    ],
)
def test_skips_todos_failures_and_zero_cases_are_not_verification(changes):
    summary = {"numTotalTests": 2, "numPassedTests": 2, "success": True, **changes}
    with pytest.raises(RuntimeError):
        require_pass(summary)
    assert require_pass({"numTotalTests": 2, "numPassedTests": 2, "success": True}) == 2


@pytest.mark.parametrize("status", ["pass", "skip", "zero", "fail", "wrong-file", "nonzero-fail"])
def test_owned_helper_migrates_and_runs_serial_bounded_checks_without_services(tmp_path, status):
    workspace = tmp_path / "workspace"
    git = workspace / ".git"
    git.mkdir(parents=True)
    helper = git / (MARKER + "-pg.py")
    source = Path(__file__).resolve().parents[1] / "src/autofix/test_pg_runner.py"
    helper.write_text(source.read_text())
    (workspace / "sample.pg.test.ts").write_text("fixture only\n")
    binary = tmp_path / "bin"
    binary.mkdir()
    calls = tmp_path / "calls.jsonl"
    pnpm = binary / "pnpm"
    pnpm.write_text(f"""#!{sys.executable}
import os,sys,json
from pathlib import Path
with open({str(calls)!r},'a') as file:
    file.write(json.dumps({{'args':sys.argv[1:],'forks':os.environ['VITEST_MAX_FORKS'],'database':os.environ['PGDATABASE']}})+'\\n')
print(os.environ['PGPASSWORD'],flush=True)
if sys.argv[1:]!=['migrate']:
    report=next(x.split('=',1)[1] for x in sys.argv if x.startswith('--outputFile='))
    status=os.environ['FIXTURE_STATUS']
    passed=status in ('pass','wrong-file')
    value={{'numTotalTests':0 if status=='zero' else 2,'numPassedTests':2 if passed else 1,'numPendingTests':1 if status=='skip' else 0,'success':status not in ('fail','nonzero-fail'),
        'testResults':[{{'name':str(Path.cwd()/('unrelated.pg.test.ts' if status=='wrong-file' else 'sample.pg.test.ts')),
            'assertionResults':[{{'fullName':'first fixture case','status':'passed'}},{{'fullName':'second fixture case','status':'passed' if passed else 'pending' if status=='skip' else 'failed'}}]}}]}}
    if status=='nonzero-fail':
        value['testResults'][0]['assertionResults'][1]['failureMessages']=['revocation gate unreachable '+os.environ['PGPASSWORD']]
    Path(report).write_text(json.dumps(value))
    if status=='nonzero-fail':
        sys.exit(1)
""")
    pnpm.chmod(0o700)
    env = {
        **os.environ,
        **environment(),
        "PATH": str(binary) + ":" + os.environ["PATH"],
        "FIXTURE_STATUS": status,
        "AUTOFIX_TEST_PG_EVIDENCE_DIR": str(tmp_path / "private-evidence"),
    }
    result = subprocess.run(
        [sys.executable, str(helper), "--workers", "2", "sample.pg.test.ts"],
        cwd=workspace,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == (0 if status == "pass" else 1)
    assert PASSWORD not in result.stdout + result.stderr
    records = [json.loads(line) for line in calls.read_text().splitlines()]
    assert records[0]["args"] == ["migrate"]
    assert "--no-file-parallelism" in records[1]["args"]
    assert "--maxWorkers=2" in records[1]["args"]
    assert "--minWorkers=1" in records[1]["args"]
    assert all(item["forks"] == "2" for item in records)
    if status == "nonzero-fail":
        assert "revocation gate unreachable" in result.stdout + result.stderr
        reports = list((tmp_path / "private-evidence").rglob("vitest-*.json"))
        assert len(reports) == 1
        assert "revocation gate unreachable" in reports[0].read_text()
        assert PASSWORD not in reports[0].read_text()
        assert reports[0].stat().st_mode & 0o777 == 0o600
