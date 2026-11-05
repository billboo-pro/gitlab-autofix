import json
from contextlib import contextmanager
from dataclasses import replace

import pytest
from automation_helpers import historical_job
from monitoring_helpers import assert_contract, sign_in

from autofix.browser_auth import BrowserAuthentication
from autofix.config import ConfigError
from autofix.controls import OperatorControls
from autofix.monitoring import MonitoringQueries
from autofix.monitoring_app import create_monitoring_app
from autofix.observation import ExecutionObservation
from autofix.security_audit import SecurityAudit

ORIGIN = "http://localhost:5173"
PASSWORD = "owned-disposable-http-account-password"


def authenticated_fixture(settings, store, *, queries=None):
    configuration = replace(settings, monitoring_enabled=True, monitoring_origins=(ORIGIN,))
    audit = SecurityAudit(store, clock=lambda: 1793836801.0)
    authentication = BrowserAuthentication(store, audit=audit)
    for username in ("owner", "invitee"):
        authentication.provision(username, PASSWORD)
    app = create_monitoring_app(
        configuration,
        authentication,
        queries or MonitoringQueries(configuration, store),
        OperatorControls(configuration, store, audit=audit),
    )
    clients = [app.test_client(), app.test_client()]
    for client, username in zip(clients, ("owner", "invitee"), strict=True):
        sign_in(client, username=username, password=PASSWORD)
    return configuration, authentication, audit, app, clients


def test_two_principals_log_polls_aggregate_but_deliberate_downloads_do_not(settings, store):
    configuration, authentication, audit, _app, clients = authenticated_fixture(settings, store)
    job_id = historical_job(store, status="running")
    observation = ExecutionObservation(configuration, store)
    artifact_id = observation.register_artifact(
        job_id,
        "check_log",
        b"confidential fixture artifact content",
        media_type="text/plain",
        display_name="confidential fixture filename",
    )
    capture = observation.start_log(job_id, output_format="text")
    capture.feed(b"confidential fixture log content\n")
    capture.finish()
    for client in [clients[0], clients[0], clients[1]]:
        response = client.get(f"/api/v1/jobs/{job_id}/logs", base_url=ORIGIN)
        assert response.status_code == 200
        assert "confidential fixture log content" in response.json["text"]
        response = client.get(f"/api/v1/jobs/{job_id}/artifacts/{artifact_id}", base_url=ORIGIN)
        assert (
            response.status_code == 200
            and response.data == b"confidential fixture artifact content"
        )

    events = audit.events()
    polls = [event for event in events if event["resource_kind"] == "logs"]
    assert sorted(event["count"] for event in polls) == [1, 2]
    assert {event["principal_id"] for event in polls} == {
        account["id"] for account in authentication.accounts()
    }
    downloads = [event for event in events if event["kind"] == "artifact_download"]
    assert len(downloads) == 3 and all(event["count"] == 1 for event in downloads)
    encoded = json.dumps(events)
    assert all(
        value not in encoded
        for value in (
            "confidential fixture artifact content",
            "confidential fixture log content",
            "confidential fixture filename",
            str(configuration.state_dir),
            PASSWORD,
        )
    )


@pytest.mark.parametrize("resource", ["artifact", "logs"])
def test_revocation_during_content_read_releases_no_bytes_and_preserves_other_principal(
    settings, store, monkeypatch, resource
):
    configuration, authentication, audit, _app, clients = authenticated_fixture(settings, store)
    job_id = historical_job(store, status="running")
    observation = ExecutionObservation(configuration, store)
    artifact_id = observation.register_artifact(
        job_id,
        "check_log",
        b"confidential read-race bytes",
        media_type="text/plain",
        display_name="Check",
    )
    capture = observation.start_log(job_id, output_format="text")
    capture.feed(b"confidential read-race bytes\n")
    capture.finish()
    from autofix import monitoring

    original = monitoring.open_owned
    armed = [True]

    @contextmanager
    def revoking_file(*args, **kwargs):
        with original(*args, **kwargs) as file:
            yield file
        if armed[0]:
            armed[0] = False
            authentication.disable("owner")

    monkeypatch.setattr(monitoring, "open_owned", revoking_file)
    path = (
        f"/api/v1/jobs/{job_id}/artifacts/{artifact_id}"
        if resource == "artifact"
        else f"/api/v1/jobs/{job_id}/logs"
    )
    response = clients[0].get(path, base_url=ORIGIN)
    assert response.status_code == 401
    assert_contract("ErrorResponse", response.json)
    assert "confidential read-race bytes" not in response.get_data(as_text=True)
    refused = [
        event
        for event in audit.events()
        if event["resource_kind"] == resource and event["outcome"] == "refused"
    ]
    assert len(refused) == 1 and refused[0]["principal_kind"] == "anonymous"
    assert refused[0]["reason_code"] == "authentication_required"
    assert clients[0].get("/api/v1/health", base_url=ORIGIN).status_code == 401
    assert clients[1].get(path, base_url=ORIGIN).status_code == 200


@pytest.mark.parametrize("resource", ["artifact", "health"])
def test_audit_storage_failure_withholds_confidential_http_response_and_has_safe_error(
    settings, store, resource
):
    configuration, authentication, _audit, _app, clients = authenticated_fixture(settings, store)
    job_id = historical_job(store, status="running")
    artifact_id = ExecutionObservation(configuration, store).register_artifact(
        job_id,
        "check_log",
        b"confidential unaudited content",
        media_type="text/plain",
        display_name="Check",
    )
    with store.transaction() as connection:
        connection.execute("""
            CREATE TRIGGER deny_read_audit BEFORE INSERT ON security_audit_events
            WHEN NEW.kind IN ('access_poll','artifact_download')
            BEGIN SELECT RAISE(ABORT,'confidential-database-diagnostic'); END
        """)
    path = (
        f"/api/v1/jobs/{job_id}/artifacts/{artifact_id}"
        if resource == "artifact"
        else "/api/v1/health"
    )
    response = clients[0].get(path, base_url=ORIGIN)
    assert response.status_code == 503 and response.json["error"]["code"] == "audit_unavailable"
    assert_contract("ErrorResponse", response.json)
    assert "confidential" not in response.get_data(as_text=True)
    assert response.headers["Cache-Control"] == "no-store" and "Set-Cookie" not in response.headers
    cookie = clients[0].get_cookie("autofix_session", domain="localhost", path="/api/v1").value
    assert authentication.require(cookie).operator["username"] == "owner"
    with store.transaction() as connection:
        connection.execute("DROP TRIGGER deny_read_audit")
    assert clients[0].get(path, base_url=ORIGIN).status_code == 200


@pytest.mark.parametrize(
    "path,kwargs,code",
    [
        (
            "/api/v1/auth/login",
            {"method": "POST", "data": b'{"password":NaN}', "content_type": "application/json"},
            "invalid_json",
        ),
        (
            "/api/v1/jobs",
            {"headers": {"Origin": "https://unapproved.fixture.invalid"}},
            "origin_not_allowed",
        ),
        (
            "/api/v1/jobs",
            {
                "headers": {
                    "Host": "unapproved.fixture.invalid",
                    "X-Forwarded-Host": "localhost:5173",
                }
            },
            "host_not_allowed",
        ),
        (
            "/api/v1/auth/recover",
            {"method": "POST", "json": {"username": "owner"}},
            "route_not_found",
        ),
        ("/api/v1/automation/enable", {"method": "POST", "json": {}}, "route_not_found"),
    ],
)
def test_early_http_refusals_are_audited_without_header_body_or_identity_claims(
    settings, store, path, kwargs, code
):
    _configuration, authentication, audit, _app, clients = authenticated_fixture(settings, store)
    before = authentication.accounts()
    headers = {
        "Origin": ORIGIN,
        "X-CSRF-Token": "confidential-wrong-csrf",
        "Idempotency-Key": "confidential-request-key",
        "X-Tailscale-User-Login": "confidential-identity-claim",
    }
    headers.update(kwargs.get("headers", {}))
    values = {key: value for key, value in kwargs.items() if key != "headers"}
    if code == "invalid_json":
        headers["X-CSRF-Token"] = (
            clients[0].get("/api/v1/auth/session", base_url=ORIGIN).json["csrf_token"]
        )
    response = clients[0].open(path, base_url=ORIGIN, headers=headers, **values)
    assert response.status_code in {400, 403, 404} and response.json["error"]["code"] == code
    refusals = [
        event
        for event in audit.events()
        if event["outcome"] == "refused" and event["reason_code"] == code
    ]
    assert len(refusals) == 1
    encoded = json.dumps(audit.events())
    assert all(
        value not in encoded
        for value in (
            "confidential-wrong-csrf",
            "confidential-request-key",
            "confidential-identity-claim",
            "unapproved.fixture.invalid",
        )
    )
    assert authentication.accounts() == before and store.status()["jobs"] == []


def test_private_control_audit_keeps_observed_audience_without_storing_https_authority(
    settings, store
):
    origin = "https://owned.fixture.invalid"
    configuration = replace(
        settings,
        monitoring_enabled=True,
        monitoring_origins=(ORIGIN,),
        monitoring_private_origin=origin,
    )
    authentication = BrowserAuthentication(store)
    authentication.provision("owner", PASSWORD)
    app = create_monitoring_app(
        configuration,
        authentication,
        MonitoringQueries(configuration, store),
        OperatorControls(configuration, store),
    )
    client = app.test_client()
    peer = {"REMOTE_ADDR": "127.0.0.1"}
    bootstrap = client.get("/api/v1/auth/session", base_url=origin, environ_overrides=peer).json
    signed = client.post(
        "/api/v1/auth/login",
        base_url=origin,
        environ_overrides=peer,
        json={"username": "owner", "password": PASSWORD},
        headers={"Origin": origin, "X-CSRF-Token": bootstrap["csrf_token"]},
    ).json
    response = client.post(
        "/api/v1/jobs",
        base_url=origin,
        environ_overrides=peer,
        json={"project_id": 123, "resource_type": "issue", "resource_iid": 10},
        headers={
            "Origin": origin,
            "X-CSRF-Token": signed["csrf_token"],
            "Idempotency-Key": "private-fixture-intent",
        },
    )
    assert response.status_code == 409 and response.json["error"]["code"] == "automation_held"
    events = authentication.audit.events()
    controls = [event for event in events if event["kind"].startswith("control_")]
    assert len(controls) == 2 and all(event["audience"] == "private" for event in controls)
    assert origin not in json.dumps(events)


@pytest.mark.parametrize("days", [29, True, 2**31, 60])
def test_monitoring_refuses_invalid_or_unpaired_audit_policy_before_request_effects(
    settings, store, days
):
    configuration = replace(
        settings, monitoring_enabled=True, monitoring_origins=(ORIGIN,), audit_retention_days=days
    )
    authentication = BrowserAuthentication(store)
    with pytest.raises(ConfigError, match="audit|Audit"):
        create_monitoring_app(
            configuration, authentication, MonitoringQueries(configuration, store)
        )
    assert authentication.audit.events() == [] and authentication.accounts() == []
