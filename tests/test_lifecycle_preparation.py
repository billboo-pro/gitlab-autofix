import configparser
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest
from automation_helpers import (
    FixtureAPI,
    FixtureExecutionFactory,
    fixture_qualification,
    request_fixture_enable,
)
from flask import Flask
from monitoring_helpers import sign_in
from werkzeug.test import Client
from werkzeug.wrappers import Response

from autofix.browser_auth import BrowserAuthentication
from autofix.cli import service_template
from autofix.models import Event
from autofix.runtime import Runtime
from autofix.serving import HTTPServing

ORIGIN = "http://localhost:5173"
PASSWORD = "owned-lifecycle-fixture-password"


class FixtureTransport:
    """Owned WSGI/dispatcher observations, never a socket or real Waitress proof."""

    def __init__(self, *, fail_bind=None, blocked_dispatcher=False):
        self.applications = {}
        self.fail_bind = fail_bind
        self.accepting = True
        self.channels_closed = False
        self.quiescing = threading.Event()
        self.dispatcher_release = threading.Event()
        if not blocked_dispatcher:
            self.dispatcher_release.set()

    def bind(self, name, application, address):
        if name == self.fail_bind:
            raise OSError("Owned fixture bind refusal")
        self.applications[name] = application
        return address

    def start_dispatchers(self):
        pass

    def healthy(self):
        return self.accepting and not self.channels_closed

    def pump(self):
        threading.Event().wait(0.002)

    def close_accepting(self):
        self.accepting = False

    def close_channels(self):
        self.channels_closed = True

    def quiesce(self):
        self.quiescing.set()
        assert self.dispatcher_release.wait(5), "Owned dispatcher fixture must be released"


def test_shutdown_hold_fences_late_http_admission_and_retains_lock_until_dispatcher_exit(
    settings, store
):
    entered, release = threading.Event(), threading.Event()

    class BlockingAPI(FixtureAPI):
        def mr(self, *args):
            entered.set()
            assert release.wait(5)
            return super().mr(*args)

    configuration = replace(settings, monitoring_enabled=True, monitoring_origins=(ORIGIN,))
    BrowserAuthentication(store).provision("operator", PASSWORD)
    runtime = Runtime(
        configuration,
        release_id="a" * 64,
        policy_digest="b" * 64,
        qualifier=fixture_qualification,
        execution_factory=FixtureExecutionFactory(api=BlockingAPI()),
        memory_available=lambda: 8192,
    )
    transport = FixtureTransport(blocked_dispatcher=True)
    serving = HTTPServing.for_runtime(runtime, transport=transport)
    serving.start()
    request_fixture_enable(runtime)
    runtime.process_owner_requests()
    client = Client(transport.applications["monitoring"], Response)
    csrf = sign_in(client, password=PASSWORD)
    second = Runtime(configuration, memory_available=lambda: 8192)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            request = pool.submit(
                client.post,
                "/api/v1/jobs",
                base_url=ORIGIN,
                json={"project_id": 123, "resource_type": "merge_request", "resource_iid": 45},
                headers={
                    "Origin": ORIGIN,
                    "X-CSRF-Token": csrf,
                    "Idempotency-Key": "owned-inflight-intent",
                },
            )
            assert entered.wait(3)
            shutdown = pool.submit(serving.stop)
            for _ in range(100):
                if runtime.automation.snapshot()["state"] == "held":
                    break
                threading.Event().wait(0.01)
            assert runtime.automation.snapshot()["state"] == "held"
            assert not shutdown.done()
            with pytest.raises(RuntimeError, match="owns this state"):
                second.start()
            release.set()
            response = request.result(timeout=3)
            assert (
                response.status_code == 409 and response.json["error"]["code"] == "automation_held"
            )
            assert transport.quiescing.wait(3) and not shutdown.done()
            with pytest.raises(RuntimeError, match="owns this state"):
                second.start()
            transport.dispatcher_release.set()
            shutdown.result(timeout=3)
        assert store.status()["jobs"] == [] and transport.channels_closed
        serving.stop()
        second.start()
        assert second.automation.snapshot()["state"] == "held"
    finally:
        release.set()
        transport.dispatcher_release.set()
        serving.stop()
        second.stop()


def test_repository_template_uses_direct_interpreter_manual_restart_and_quiescent_stop(
    settings, monkeypatch
):
    def owned_tool(name):
        assert name in {"opencode", "node"}, "No uv launcher or installed-manager probe"
        return f"/tmp/opencode/owned-tool-fixture/{name}"

    monkeypatch.setattr("autofix.cli.shutil.which", owned_tool)
    # systemd permits repeated Environment= lines; critical policy is still unique.
    rendered = service_template(settings)
    unit = configparser.ConfigParser(interpolation=None, strict=False)
    unit.read_string(rendered)
    assert all(
        rendered.count(f"\n{name}=") == 1
        for name in ("Restart", "TimeoutStopSec", "KillMode", "KillSignal")
    )
    service = unit["Service"]
    assert service["Restart"] == "no"
    assert service["TimeoutStopSec"] == "infinity"
    assert service["KillMode"] == "mixed" and service["KillSignal"] == "SIGTERM"
    assert sys.executable in service["ExecStart"] and "-m autofix.cli" in service["ExecStart"]
    assert "uv run" not in service["ExecStart"] and "RestartSec" not in service


@pytest.mark.parametrize("failed_listener", ["webhook", "monitoring", "dashboard"])
def test_fixture_bind_failure_never_starts_runtime_and_closes_only_owned_adapter(
    settings, store, failed_listener
):
    runtime = Runtime(settings, memory_available=lambda: 8192)
    app = Flask("owned-bind-fixture", static_folder=None)
    transport = FixtureTransport(fail_bind=failed_listener)
    serving = HTTPServing(runtime, app, app, app, transport=transport)
    before = store.status()
    with pytest.raises(OSError, match="fixture bind refusal"):
        serving.start()
    assert store.automation.snapshot()["runtime_id"] is None
    assert store.status() == before and transport.channels_closed
    with pytest.raises(RuntimeError, match="already"):
        serving.start()
    serving.stop()


def test_io_failure_enters_hold_without_automatic_restart_or_another_transport(settings, store):
    class FailedTransport(FixtureTransport):
        def pump(self):
            raise OSError("Owned I/O fixture failure")

    runtime = Runtime(settings, memory_available=lambda: 8192)
    transport = FailedTransport()
    serving = HTTPServing(
        runtime, Flask("owned-io-fixture", static_folder=None), transport=transport
    )
    try:
        serving.start()
        with pytest.raises(RuntimeError, match="all configured listeners"):
            serving.wait()
        assert runtime.automation.snapshot()["state"] == "held"
    finally:
        serving.stop()
    assert transport.channels_closed and len(transport.applications) == 1
    with pytest.raises(RuntimeError, match="already"):
        serving.start()


def test_shutdown_waits_for_admitted_worker_without_cancel_attempt_refund_or_claim_reset(
    settings, store
):
    factory = FixtureExecutionFactory(blocked=True)
    runtime = Runtime(
        settings,
        release_id="a" * 64,
        policy_digest="b" * 64,
        memory_available=lambda: 8192,
        qualifier=fixture_qualification,
        execution_factory=factory,
    )
    serving = HTTPServing.for_runtime(runtime, transport=FixtureTransport())
    second = Runtime(settings, memory_available=lambda: 8192)
    stopped = threading.Event()
    shutdown = None
    try:
        serving.start()
        request_fixture_enable(runtime)
        runtime.process_owner_requests()
        assert store.enqueue(Event("mr_fix", 123, 45, 900), "owned-admitted-worker")
        assert factory.worker.entered.wait(3)
        store.reserve_attempt("mr:123:45", 3)
        store.claim_pipeline(factory.worker.jobs[0])

        def stop():
            serving.stop()
            stopped.set()

        shutdown = threading.Thread(target=stop)
        shutdown.start()
        for _ in range(100):
            if runtime.automation.snapshot()["state"] == "draining":
                break
            threading.Event().wait(0.01)
        assert runtime.automation.snapshot()["state"] == "draining" and not stopped.is_set()
        assert runtime.health_snapshot()["status"] == "stopping"
        with pytest.raises(RuntimeError, match="owns this state"):
            second.start()
        assert not store.cancel_requested(factory.worker.jobs[0].id)
        factory.worker.release.set()
        shutdown.join(3)
        assert stopped.is_set()
        assert store.status()["attempts"] == {"mr:123:45": 1}
        assert (
            store.pipeline_claimed(123, 900) and store.status()["jobs"][0]["status"] == "reported"
        )
    finally:
        if factory.worker:
            factory.worker.release.set()
        if shutdown:
            shutdown.join(5)
        serving.stop()
        second.stop()


def test_runtime_ownership_outlives_unconsumed_wsgi_iterable_and_its_close(settings, store):
    runtime = Runtime(settings, memory_available=lambda: 8192)
    closed, stopped = threading.Event(), threading.Event()
    app = Flask("owned-stream-fixture", static_folder=None)

    @app.get("/owned-stream")
    def stream():
        def body():
            try:
                yield b"owned first response chunk"
                yield b"owned last response chunk"
            finally:
                assert runtime.healthy() is False  # Stopping is not released ownership.
                closed.set()

        return Response(body(), content_type="text/plain")

    transport = FixtureTransport()
    serving = HTTPServing(runtime, app, transport=transport)
    second = Runtime(settings, memory_available=lambda: 8192)
    serving.start()
    response = Client(transport.applications["webhook"], Response).get(
        "/owned-stream", buffered=False
    )

    def stop():
        serving.stop()
        stopped.set()

    shutdown = threading.Thread(target=stop)
    shutdown.start()
    try:
        for _ in range(100):
            if runtime.health_snapshot()["status"] == "stopping":
                break
            threading.Event().wait(0.01)
        assert not stopped.is_set() and not closed.is_set()
        with pytest.raises(RuntimeError, match="owns this state"):
            second.start()
        response.close()
        shutdown.join(3)
        assert closed.is_set() and stopped.is_set()
    finally:
        response.close()
        shutdown.join(5)
        serving.stop()
        second.stop()
