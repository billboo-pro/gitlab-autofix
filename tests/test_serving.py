import json
import socket
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest
import requests
from flask import Flask, jsonify
from monitoring_helpers import assert_contract
from test_monitoring_auth import ORIGIN, PASSWORD

from autofix.app import create_app
from autofix.browser_auth import BrowserAuthentication
from autofix.controls import OperatorControls
from autofix.intake import Intake
from autofix.runtime import Runtime
from autofix.serving import HTTPServing


class FakeRuntime:
    def __init__(self, settings):
        self.settings = settings
        self.started = 0
        self.owns_state = False

    def start(self):
        self.started += 1
        self.owns_state = True

    def begin_shutdown(self):
        pass  # Native cases are deferred; Runtime's admission phase is tested offline.

    def stop(self):
        self.owns_state = False


def local_request(address, path, method="GET", **kwargs):
    with requests.Session() as client:
        client.trust_env = False
        return client.request(
            method, f"http://{address[0]}:{address[1]}{path}", timeout=3, **kwargs
        )


def test_separate_real_ports_expose_only_their_application_and_share_one_owner(
    settings, store, identity
):
    runtime = FakeRuntime(settings)
    public = create_app(settings, Intake(store, settings.projects, identity))
    local = Flask("monitoring-test", static_folder=None)
    local.add_url_rule("/api/v1/auth/session", view_func=lambda: jsonify(authenticated=False))
    serving = HTTPServing(
        runtime,
        public,
        local,
        webhook_address=("127.0.0.1", 0),
        monitoring_address=("127.0.0.1", 0),
    )
    try:
        serving.start()
        assert runtime.started == 1 and runtime.owns_state
        assert local_request(serving.addresses["webhook"], "/healthz").status_code == 200
        assert (
            local_request(serving.addresses["webhook"], "/api/v1/auth/session").status_code == 404
        )
        assert (
            local_request(serving.addresses["monitoring"], "/api/v1/auth/session").status_code
            == 200
        )
        assert (
            local_request(serving.addresses["monitoring"], "/gitlab-webhook", "POST").status_code
            == 404
        )
    finally:
        serving.stop()
    assert not runtime.owns_state


def test_real_runtime_lock_outlives_inflight_http_control_dependency_work(settings, store):
    entered, release = threading.Event(), threading.Event()

    class BlockingPipelineAPI:
        def mr(self, *_):
            entered.set()
            assert release.wait(5)
            return {"source_branch": "actual"}

        def mr_pipelines(self, *_):
            return [{"id": 900, "status": "failed", "sha": "a" * 40}]

    configuration = replace(settings, monitoring_enabled=True, monitoring_origins=(ORIGIN,))
    BrowserAuthentication(store).provision("operator", PASSWORD)
    runtime = Runtime(configuration, offline=True)
    runtime.controls.api = BlockingPipelineAPI()
    serving = HTTPServing.for_runtime(
        runtime, webhook_address=("127.0.0.1", 0), monitoring_address=("127.0.0.1", 0)
    )
    serving.start()
    address = serving.addresses["monitoring"]
    base = f"http://{address[0]}:{address[1]}/api/v1"
    client = requests.Session()
    client.trust_env = False
    client.headers["Host"] = "localhost:5173"
    bootstrap = client.get(base + "/auth/session", timeout=3).json()
    logged_in = client.post(
        base + "/auth/login",
        json={"username": "operator", "password": PASSWORD},
        headers={"Origin": ORIGIN, "X-CSRF-Token": bootstrap["csrf_token"]},
        timeout=3,
    ).json()
    with ThreadPoolExecutor(max_workers=2) as pool:
        request = pool.submit(
            client.post,
            base + "/jobs",
            json={"project_id": 123, "resource_type": "merge_request", "resource_iid": 45},
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": logged_in["csrf_token"],
                "Idempotency-Key": "inflight",
            },
            timeout=6,
        )
        assert entered.wait(3)
        shutdown = pool.submit(serving.stop)
        second = Runtime(configuration, offline=True)
        try:
            with pytest.raises(RuntimeError, match="owns this state"):
                second.start()
            assert not shutdown.done()
        finally:
            second.stop()
            release.set()
            shutdown.result(timeout=8)
            client.close()
        try:
            assert request.result().status_code == 202
        except requests.RequestException:
            pass  # A disconnect after commit is safely replayable, not another effect.
    assert runtime.store.status()["jobs"]


def test_real_local_port_size_errors_are_structured_without_echoing_body(settings, store, identity):
    configuration = replace(settings, monitoring_enabled=True, monitoring_origins=(ORIGIN,))
    runtime = FakeRuntime(configuration)
    runtime.store = store
    runtime.intake = Intake(store, configuration.projects, identity)
    runtime.controls = OperatorControls(configuration, store)
    runtime.healthy = lambda: runtime.owns_state
    BrowserAuthentication(store).provision("operator", PASSWORD)
    serving = HTTPServing.for_runtime(
        runtime, webhook_address=("127.0.0.1", 0), monitoring_address=("127.0.0.1", 0)
    )
    try:
        serving.start()
        response = local_request(
            serving.addresses["monitoring"],
            "/api/v1/auth/login",
            "POST",
            data='{"password":"' + "private" * 3000 + '"}',
            headers={
                "Host": "localhost:5173",
                "Origin": ORIGIN,
                "Content-Type": "application/json",
            },
        )
        assert response.status_code == 413
        assert_contract("ErrorResponse", response.json())
        assert "privateprivate" not in response.text
        assert response.headers["Cache-Control"] == "no-store"
    finally:
        serving.stop()


def test_disabled_monitoring_needs_no_account_and_opens_only_the_v1_listener(
    settings, store, identity
):
    runtime = FakeRuntime(settings)
    runtime.store = store
    runtime.intake = Intake(store, settings.projects, identity)
    runtime.healthy = lambda: runtime.owns_state
    serving = HTTPServing.for_runtime(runtime, webhook_address=("127.0.0.1", 0))
    try:
        serving.start()
        assert set(serving.addresses) == {"webhook"}
        assert local_request(serving.addresses["webhook"], "/healthz").status_code == 200
        assert local_request(serving.addresses["webhook"], "/api/v1/jobs").status_code == 404
    finally:
        serving.stop()


def test_io_failure_is_supervised_and_all_listeners_and_ownership_are_released(
    settings, monkeypatch
):
    def failed_io(**_kwargs):
        raise OSError("simulated I/O failure")

    monkeypatch.setattr("waitress.wasyncore.loop", failed_io)
    runtime = FakeRuntime(settings)
    app = Flask("failure-test", static_folder=None)
    serving = HTTPServing(
        runtime, app, app, webhook_address=("127.0.0.1", 0), monitoring_address=("127.0.0.1", 0)
    )
    try:
        serving.start()
        with pytest.raises(RuntimeError, match="all configured listeners"):
            serving.wait()
    finally:
        serving.stop()
    assert not runtime.owns_state
    for address in serving.addresses.values():
        with socket.socket() as replacement:
            replacement.bind(address)


@pytest.mark.skipif(not socket.has_ipv6, reason="IPv6 is unavailable on this host")
def test_disabled_monitoring_preserves_existing_explicit_ipv6_webhook_binding(
    settings, store, identity
):
    configuration = replace(settings, host="::1")
    runtime = FakeRuntime(configuration)
    runtime.store = store
    runtime.intake = Intake(store, configuration.projects, identity)
    runtime.healthy = lambda: runtime.owns_state
    serving = HTTPServing.for_runtime(runtime, webhook_address=("::1", 0))
    try:
        serving.start()
        address = serving.addresses["webhook"]
        with requests.Session() as client:
            client.trust_env = False
            assert (
                client.get(f"http://[{address[0]}]:{address[1]}/healthz", timeout=3).status_code
                == 200
            )
    finally:
        serving.stop()


def test_enabled_monitoring_requires_valid_local_account_before_any_runtime_start(
    settings, store, identity
):
    configuration = replace(settings, monitoring_enabled=True, monitoring_origins=(ORIGIN,))
    runtime = FakeRuntime(configuration)
    runtime.store = store
    runtime.intake = Intake(store, configuration.projects, identity)
    runtime.controls = OperatorControls(configuration, store)
    runtime.healthy = lambda: runtime.owns_state
    with pytest.raises(RuntimeError, match="account"):
        HTTPServing.for_runtime(runtime)
    assert runtime.started == 0
    BrowserAuthentication(store).provision("operator", PASSWORD)
    serving = HTTPServing.for_runtime(
        runtime, webhook_address=("127.0.0.1", 0), monitoring_address=("127.0.0.1", 0)
    )
    try:
        serving.start()
        public = serving.addresses["webhook"]
        local = serving.addresses["monitoring"]
        assert local_request(public, "/api/v1/auth/session").status_code == 404
        assert (
            local_request(
                local, "/gitlab-webhook", "POST", headers={"Host": "localhost:5173"}
            ).status_code
            == 404
        )
        response = local_request(local, "/api/v1/auth/session", headers={"Host": "localhost:5173"})
        assert response.status_code == 200 and response.json()["authenticated"] is False
        assert runtime.started == 1
    finally:
        serving.stop()


def test_public_listener_has_no_implicit_static_or_encoded_monitoring_routes(
    settings, store, identity, tmp_path
):
    public = create_app(settings, Intake(store, settings.projects, identity))
    public.static_folder = tmp_path
    (tmp_path / "private.txt").write_text("must not be public")
    contract = json.loads(
        (Path(__file__).resolve().parents[1] / "docs/v2-monitoring-openapi.json").read_text()
    )
    paths = [
        "/api/v1"
        + path.format(job_id=1, artifact_id="id", action_id="id", project_id=123, mr_iid=45)
        for path in contract["paths"]
    ]
    paths += ["/static/private.txt", "/api%2fv1/jobs", "/api/v1/%61uth/session", "/auth/login"]
    serving = HTTPServing(FakeRuntime(settings), public, webhook_address=("127.0.0.1", 0))
    try:
        serving.start()
        for path in paths:
            for method in ("GET", "POST", "PUT", "HEAD", "OPTIONS"):
                response = local_request(serving.addresses["webhook"], path, method)
                assert response.status_code == 404, (method, path, response.status_code)
    finally:
        serving.stop()


def test_second_port_bind_failure_rolls_back_before_automation_starts(settings):
    runtime = FakeRuntime(settings)
    app = Flask("port-test", static_folder=None)
    with socket.socket() as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen()
        serving = HTTPServing(
            runtime,
            app,
            app,
            webhook_address=("127.0.0.1", 0),
            monitoring_address=occupied.getsockname(),
        )
        with pytest.raises(OSError):
            serving.start()
        assert runtime.started == 0 and not runtime.owns_state
        # The successfully bound first port must also be released.
        with socket.socket() as replacement:
            replacement.bind(serving.addresses["webhook"])


def test_shutdown_retains_ownership_until_admitted_http_mutation_finishes(settings):
    entered, release, stopping = threading.Event(), threading.Event(), threading.Event()
    runtime = FakeRuntime(settings)
    app = Flask("drain-test", static_folder=None)

    @app.post("/mutate")
    def mutate():
        entered.set()
        assert release.wait(5)
        assert runtime.owns_state
        return jsonify(applied=True)

    serving = HTTPServing(runtime, app, webhook_address=("127.0.0.1", 0))
    serving.start()
    with ThreadPoolExecutor(max_workers=2) as pool:
        request = pool.submit(local_request, serving.addresses["webhook"], "/mutate", "POST")
        assert entered.wait(3)

        def stop():
            stopping.set()
            serving.stop()

        shutdown = pool.submit(stop)
        assert stopping.wait(3)
        try:
            assert not shutdown.done() and runtime.owns_state
        finally:
            release.set()
        assert request.result().json() == {"applied": True}
        shutdown.result(timeout=5)
    assert not runtime.owns_state
