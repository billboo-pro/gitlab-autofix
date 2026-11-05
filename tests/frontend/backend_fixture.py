"""Owned browser-test HTTP backend: temporary SQLite, no Runtime/agents/GitLab access.

JSON-line stdin commands manage only this process's generated fixture state. Neither
Settings.load nor operational credentials, deployment files or fixed ports are used.
"""

import hashlib
import json
import os
import secrets
import sys
import tempfile
import threading
import time
from pathlib import Path

from autofix.browser_auth import BrowserAuthentication
from autofix.config import Settings
from autofix.controls import OperatorControls
from autofix.intake import Intake
from autofix.models import Event, Identity, Project
from autofix.observation import ExecutionObservation
from autofix.serving import HTTPServing
from autofix.store import Store
from autofix.targets import ExecutionTarget

ORIGIN = "http://localhost:5173"


class RequestAudit:
    """Record timing and header presence/digests, never bodies or credential values."""

    def __init__(self):
        self.lock = threading.Lock()
        self.records = []
        self.session_gate = threading.Event()
        self.session_gate.set()
        self.hold_session = False

    def wrap(self, application):
        def serve(environ, start_response):
            csrf = environ.get("HTTP_X_CSRF_TOKEN", "")
            key = environ.get("HTTP_IDEMPOTENCY_KEY", "")
            record = {
                "method": environ["REQUEST_METHOD"],
                "path": environ["PATH_INFO"],
                "query": environ.get("QUERY_STRING", ""),
                "host": environ.get("HTTP_HOST"),
                "origin": environ.get("HTTP_ORIGIN"),
                "cookie_present": bool(environ.get("HTTP_COOKIE")),
                "cookie_digest": hashlib.sha256(
                    environ.get("HTTP_COOKIE", "").encode()
                ).hexdigest(),
                "csrf_digest": hashlib.sha256(csrf.encode()).hexdigest() if csrf else None,
                "key_digest": hashlib.sha256(key.encode()).hexdigest() if key else None,
                "started": time.monotonic(),
                "status": None,
            }
            with self.lock:
                self.records.append(record)
                held = self.hold_session and record["path"] == "/api/v1/auth/session"
                if held:
                    self.hold_session = False
                    record["held"] = True
            if held and not self.session_gate.wait(30):
                raise RuntimeError("Fixture session gate was not released")

            def response(status, headers, exc_info=None):
                with self.lock:
                    record["status"] = int(status.split()[0])
                return start_response(status, headers, exc_info)

            result = application(environ, response)
            try:
                yield from result
            finally:
                if hasattr(result, "close"):
                    result.close()
                with self.lock:
                    record["finished"] = time.monotonic()

        return serve

    def snapshot(self):
        with self.lock:
            return [dict(record) for record in self.records]

    def arm_session(self):
        with self.lock:
            self.session_gate.clear()
            self.hold_session = True

    def release_session(self):
        with self.lock:
            self.hold_session = False
            self.session_gate.set()


class NoWorkerRuntime:
    """Use production HTTP serving without creating an automation Runtime."""

    def __init__(self, settings, store):
        self.settings = settings
        self.store = store
        self.controls = OperatorControls(settings, store)
        self.intake = Intake(store, settings.projects, Identity(7, "fixture-owner"))
        self.running = False
        self.status = "healthy"

    def start(self):
        self.running = True

    def stop(self):
        self.running = False

    def healthy(self):
        return self.running

    def health_snapshot(self):
        return {
            "status": self.status,
            "receiver_alive": self.receiver_observer(),
            "worker_threads_alive": 0,
            "worker_threads_expected": 0,
            "housekeeping_heartbeat": time.time(),
            "available_slots": 0,
            "available_memory_mb": 0,
            "capacity_observed": time.time(),
        }


class BackendFixture:
    def __init__(self, root, credentials):
        self.credentials = credentials
        self.settings = Settings(
            root=Path(__file__).resolve().parents[2],
            state_dir=root / "state",
            workspace_dir=root / "unused-workspaces",
            projects={123: Project(123, "integration/fixture-only")},
            gitlab_url="https://example.invalid",
            gitlab_token="",
            webhook_secret=secrets.token_urlsafe(32),
            dry_run=True,
            systemd_scope="off",
            monitoring_enabled=True,
            monitoring_origins=(ORIGIN,),
        )
        self.settings.prepare_state()
        self.store = Store(self.settings.db_path)
        BrowserAuthentication(self.store).provision(**credentials)
        self.audit = RequestAudit()
        self.serving = None
        self.port = 0
        self.seed()
        self.start_http()

    def seed(self):
        actor = {"kind": "local_cli", "id": "fixture", "label": "OWNED TEST FIXTURE ONLY"}
        OperatorControls(self.settings, self.store).apply(
            "start",
            {"project_id": 123, "resource_type": "issue", "resource_iid": 10},
            key="seed-finished-job",
            actor=actor,
        )
        finished = self.store.claim()
        observation = ExecutionObservation(self.settings, self.store)
        observation.mode(finished)
        observation.context(
            finished, self.settings.projects[123], {"title": "OWNED FIXTURE — finished job"}
        )
        self.store.bind_target(
            finished,
            ExecutionTarget(123, "fixture/finished", "main", "issue_existing", mr_iid=45),
        )
        self.artifact_id = observation.register_artifact(
            finished.id,
            "check_result",
            b'{"fixture":true,"message":"<script>not executable</script>"}',
            media_type="application/json",
            display_name="Owned fixture JSON",
        )
        self.store.finish(
            finished,
            "needs_human",
            {"requires_human_review": True, "root_cause": "OWNED FIXTURE — not a real repair"},
        )
        receipt = self.store.begin_receipt("issue")
        self.store.finish_receipt(
            receipt, "ignored", "fixture_only", "Synthetic authenticated-feed fixture"
        )
        self.store.enqueue(Event("issue_fix", 123, 20), "fixture-running")
        self.running_job = self.store.claim()
        observation.mode(self.running_job)
        observation.context(
            self.running_job, self.settings.projects[123], {"title": "OWNED FIXTURE — running job"}
        )
        observation.phase(self.running_job, "preparing")
        self.capture = observation.start_log(self.running_job.id, output_format="text")
        self.capture.feed(b"Owned fixture initial output.\n")
        self.store.enqueue(Event("issue_fix", 123, 30), "fixture-queued")

    def start_http(self):
        self.store = Store(self.settings.db_path)
        self.runtime = NoWorkerRuntime(self.settings, self.store)
        self.serving = HTTPServing.for_runtime(
            self.runtime,
            webhook_address=("127.0.0.1", 0),
            monitoring_address=("127.0.0.1", self.port),
        )
        application = self.serving.applications["monitoring"]
        self.serving.applications["monitoring"] = self.audit.wrap(application)
        self.serving.start()
        self.port = self.serving.addresses["monitoring"][1]
        assert self.port not in {5000, 5001}

    def stop_http(self):
        self.audit.release_session()
        if self.serving:
            self.serving.stop()
            self.serving = None

    def command(self, operation, data):
        if operation == "stats":
            with self.store.snapshot() as connection:
                jobs = [
                    dict(row)
                    for row in connection.execute("SELECT id,resource,status FROM jobs ORDER BY id")
                ]
                actions = [
                    dict(row)
                    for row in connection.execute(
                        "SELECT id,kind,state,job_id FROM operator_actions"
                    )
                ]
            return {
                "jobs": jobs,
                "actions": actions,
                "requests": self.audit.snapshot(),
                "workers": 0,
            }
        if operation == "stop":
            self.stop_http()
        elif operation == "start":
            self.start_http()
        elif operation == "restart":
            self.stop_http()
            self.start_http()
        elif operation == "revoke":
            BrowserAuthentication(self.store).reset_password(self.credentials["password"])
        elif operation == "hold_session":
            self.audit.arm_session()
        elif operation == "release_session":
            self.audit.release_session()
        elif operation == "enqueue":
            iid = data["iid"]
            assert type(iid) is int and 1 <= iid < 2**53
            self.store.enqueue(Event("issue_fix", 123, iid), f"fixture-queued-{iid}")
            with self.store.snapshot() as connection:
                job_id = connection.execute(
                    "SELECT id FROM jobs WHERE dedupe_key=?", (f"fixture-queued-{iid}",)
                ).fetchone()[0]
            return {"job_id": job_id}
        elif operation == "append_log":
            self.capture.feed(data["text"].encode())
        elif operation == "health":
            assert data["status"] in {"healthy", "degraded"}
            self.runtime.status = data["status"]
        elif operation == "exit":
            self.stop_http()
        else:
            raise ValueError("Unknown fixture operation")
        return {"ok": True}


def reply(value):
    print(json.dumps(value), flush=True)


def main():
    credentials = json.loads(sys.stdin.readline())
    assert set(credentials) == {"username", "password"}
    temporary_parent = Path("/tmp/opencode")
    temporary_parent.mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="frontend-owned-backend-", dir=temporary_parent
    ) as name:
        fixture = BackendFixture(Path(name), credentials)
        try:
            reply(
                {
                    "ready": True,
                    "fixture_only": True,
                    "pid": os.getpid(),
                    "port": fixture.port,
                    "state_root": name,
                    "running_job_id": fixture.running_job.id,
                    "artifact_id": fixture.artifact_id,
                    "workers": 0,
                }
            )
            for line in sys.stdin:
                command = json.loads(line)
                try:
                    result = fixture.command(command["operation"], command.get("data", {}))
                    reply({"id": command["id"], "result": result})
                except Exception as error:
                    reply({"id": command["id"], "error": type(error).__name__})
                if command["operation"] == "exit":
                    break
        finally:
            fixture.stop_http()


if __name__ == "__main__":
    main()
