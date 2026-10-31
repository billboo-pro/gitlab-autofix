import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from test_pg_runner import environment


@pytest.mark.parametrize("status", ["pass", "skip", "zero", "fail", "wrong-file", "live-log"])
def test_owned_browser_command_uses_native_fixture_one_worker_and_cleans_up(tmp_path, status):
    workspace = tmp_path / "workspace"
    (workspace / ".git").mkdir(parents=True)
    (workspace / "apps/api").mkdir(parents=True)
    web = workspace / "apps/web"
    web.mkdir(parents=True)
    (web / "package.json").write_text(
        json.dumps({"devDependencies": {"@playwright/test": "1.52.0"}})
    )
    (workspace / "sample.spec.cjs").write_text("fixture only\n")
    binary = tmp_path / "bin"
    binary.mkdir()
    calls = tmp_path / "calls.jsonl"
    pnpm = binary / "pnpm"
    pnpm.write_text(f"""#!{sys.executable}
import json,os,sys,signal,time,hashlib
from pathlib import Path
from http.server import HTTPServer,BaseHTTPRequestHandler
with Path({str(calls)!r}).open('a') as out: out.write(json.dumps(sys.argv[1:])+'\\n')
if 'tsx' in sys.argv:
    if {status!r}=='live-log':
        value=os.environ['PGPASSWORD']
        print(value[:20],end='',flush=True); time.sleep(0.05); print(value[20:],flush=True)
        print('padding '+'x'*20000,flush=True)
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self): self.send_response(200); self.end_headers(); self.wfile.write(b'{{}}')
        def log_message(self,*_): pass
    server=HTTPServer(('127.0.0.1',int(os.environ['API_PORT'])),Handler)
    value={{'base_url':os.environ['WEB_BASE_URL'],'bootstrap_url':os.environ['WEB_BASE_URL'],
           'pid':os.getpid(),'nonce':os.environ['AUTOFIX_BROWSER_NONCE'],
           'fixture_token_hash':hashlib.sha256(os.environ['AUTOFIX_BROWSER_FIXTURE_TOKEN'].encode()).hexdigest()}}
    Path(os.environ['AUTOFIX_BROWSER_METADATA']).write_text(json.dumps(value))
    signal.signal(signal.SIGTERM,lambda *_:sys.exit(0))
    try: server.serve_forever()
    finally: server.server_close()
elif 'playwright' in sys.argv:
    value={{'config':{{'rootDir':str(Path.cwd())}},'stats':{{'expected':1,'unexpected':0,'skipped':0,'flaky':0}},
      'suites':[{{'specs':[{{'file':'sample.spec.cjs','title':'native fixture case','ok':True,
        'tests':[{{'expectedStatus':'passed','results':[{{'status':'passed','retry':0}}]}}]}}]}}]}}
    status={status!r}
    if status=='skip': value['stats']['skipped']=1
    if status=='zero': value['stats']['expected']=0; value['suites']=[]
    if status=='fail': value['stats']['unexpected']=1
    if status=='wrong-file': value['suites'][0]['specs'][0]['file']='unrelated.spec.cjs'
    if status=='live-log':
        Path({str(tmp_path / "live-log-ready")!r}).write_text('active')
        time.sleep(1)
    Path(os.environ['PLAYWRIGHT_JSON_OUTPUT_NAME']).write_text(json.dumps(value))
else:
    (Path.cwd()/'apps/web/dist').mkdir(parents=True,exist_ok=True)
    (Path.cwd()/'apps/web/dist/index.html').write_text('fixture web build')
""")
    pnpm.chmod(0o700)
    out = tmp_path / "private"
    out.mkdir(mode=0o700)
    report = out / "playwright.json"
    helper = Path(__file__).resolve().parents[1] / "src/autofix/test_browser_runner.py"
    argv = [sys.executable, str(helper), "--report", str(report), "sample.spec.cjs"]
    env = {**os.environ, **environment(), "PATH": str(binary) + ":" + os.environ["PATH"]}
    if status == "live-log":
        process = subprocess.Popen(
            argv, cwd=workspace, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
        )
        try:
            deadline = time.monotonic() + 10
            while not (tmp_path / "live-log-ready").exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            assert (tmp_path / "live-log-ready").exists()
            assert environment()["PGPASSWORD"] not in (out / "browser-api.log").read_text()
            assert "redacted" in (out / "browser-api.log").read_text().lower()
            metadata = json.loads((out / "browser-metadata.json").read_text())
            values = [
                json.loads(line)
                for line in (out / "browser-secrets.jsonl").read_text().splitlines()
            ]
            assert metadata["fixture_token_hash"] in {
                hashlib.sha256(value.encode()).hexdigest() for value in values
            }
            stdout, stderr = process.communicate(timeout=20)
            result = subprocess.CompletedProcess(argv, process.returncode, stdout, stderr)
        finally:
            if process.poll() is None:
                process.terminate()
                process.communicate(timeout=20)
    else:
        result = subprocess.run(
            argv,
            cwd=workspace,
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )
    passed = status in {"pass", "live-log"}
    assert result.returncode == (0 if passed else 1), result.stdout + result.stderr
    data = json.loads((out / "browser-summary.json").read_text())
    assert data["verified"] == passed
    if passed:
        assert data["executed_cases"] == 1
    assert data["api_teardown"] == "verified"
    assert data["fixture_auth"] == "PG session bootstrap + real refresh; not login/MFA evidence"
    records = [json.loads(line) for line in calls.read_text().splitlines()]
    assert records[:4] == [
        ["migrate"],
        ["exec", "tsc", "--build", "apps/api"],
        ["exec", "tsc", "--build", "packages/client-core"],
        ["--filter", "@banter/web", "build"],
    ]
    assert any("--workers=1" in record and "--retries=0" in record for record in records)
    assert not list((workspace / ".git").glob("*-browser-*"))
