from dataclasses import replace

import pytest
from monitoring_helpers import assert_contract, sign_in

from autofix.browser_auth import BrowserAuthentication
from autofix.models import Event
from autofix.monitoring import MonitoringQueries
from autofix.monitoring_app import create_monitoring_app
from autofix.store import Store

ORIGIN = "http://localhost:5173"
PASSWORD = "a-new-local-fixture-password"


def authenticated_app(settings, store):
    settings = replace(settings, monitoring_enabled=True, monitoring_origins=(ORIGIN,))
    authentication = BrowserAuthentication(store)
    authentication.provision("operator", PASSWORD)
    app = create_monitoring_app(settings, authentication, MonitoringQueries(settings, store))
    return app, authentication


def test_bootstrap_login_rotates_revocable_browser_session_and_csrf(settings, store):
    app, _ = authenticated_app(settings, store)
    client = app.test_client()
    response = client.get("/api/v1/auth/session", base_url=ORIGIN)
    assert_contract("SessionState", response.json)
    assert response.json["authenticated"] is False
    cookie = response.headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie and "Path=/api/v1" in cookie
    assert "Max-Age" not in cookie and "Expires" not in cookie and "Domain" not in cookie
    old_token = response.json["csrf_token"]
    wrong = client.post(
        "/api/v1/auth/login",
        base_url=ORIGIN,
        json={"username": "operator", "password": PASSWORD},
        headers={"Origin": ORIGIN, "X-CSRF-Token": "wrong"},
    )
    assert wrong.status_code == 403
    logged_in = client.post(
        "/api/v1/auth/login",
        base_url=ORIGIN,
        json={"username": "operator", "password": PASSWORD},
        headers={"Origin": ORIGIN, "X-CSRF-Token": old_token},
    )
    assert logged_in.status_code == 200
    assert_contract("AuthenticatedSession", logged_in.json)
    assert logged_in.json["csrf_token"] != old_token
    assert logged_in.headers["Set-Cookie"] != cookie
    assert client.get("/api/v1/auth/session", base_url=ORIGIN).json["authenticated"] is True


def test_session_survives_restart_and_time_but_logout_and_password_reset_revoke(
    settings, store, monkeypatch
):
    app, authentication = authenticated_app(settings, store)
    first = app.test_client()
    csrf = sign_in(first)
    cookie = first.get_cookie("autofix_session", domain="localhost", path="/api/v1").value
    configuration = replace(settings, monitoring_enabled=True, monitoring_origins=(ORIGIN,))
    reopened = Store(store.path)
    restarted = create_monitoring_app(
        configuration, BrowserAuthentication(reopened), MonitoringQueries(configuration, reopened)
    ).test_client()
    restarted.set_cookie("autofix_session", cookie, domain="localhost", path="/api/v1")
    monkeypatch.setattr("autofix.browser_auth.time.time", lambda: 4102444800.0)
    assert restarted.get("/api/v1/jobs", base_url=ORIGIN).status_code == 200
    assert (
        restarted.post(
            "/api/v1/auth/logout", base_url=ORIGIN, headers={"Origin": ORIGIN, "X-CSRF-Token": csrf}
        ).status_code
        == 204
    )
    assert first.get("/api/v1/jobs", base_url=ORIGIN).status_code == 401
    first_csrf = sign_in(first)
    second = app.test_client()
    sign_in(second)
    store.enqueue(Event("issue_fix", 123, 10), "still-queued")
    authentication.reset_password("replacement-fixture-password")
    assert first.get("/api/v1/jobs", base_url=ORIGIN).status_code == 401
    assert second.get("/api/v1/jobs", base_url=ORIGIN).status_code == 401
    assert store.status()["jobs"][0]["status"] == "queued"
    assert first_csrf != csrf


@pytest.mark.parametrize(
    "headers,base",
    [
        ({"Host": "evil.invalid:5173", "X-Forwarded-Host": "localhost:5173"}, ORIGIN),
        ({"Origin": "http://evil.invalid:5173"}, ORIGIN),
        ({"Origin": "null"}, ORIGIN),
        ({"Sec-Fetch-Site": "cross-site"}, ORIGIN),
        ({"Origin": ORIGIN}, "http://localhost:5174"),
    ],
)
def test_host_origin_and_fetch_guards_ignore_forwarded_headers(settings, store, headers, base):
    app, _ = authenticated_app(settings, store)
    response = app.test_client().get("/api/v1/auth/session", base_url=base, headers=headers)
    assert response.status_code == 403
    assert_contract("ErrorResponse", response.json)


def test_login_throttle_is_global_durable_and_errors_never_echo_credentials(settings, store):
    app, _ = authenticated_app(settings, store)
    client = app.test_client()
    csrf = client.get("/api/v1/auth/session", base_url=ORIGIN).json["csrf_token"]
    headers = {"Origin": ORIGIN, "X-CSRF-Token": csrf}
    for _ in range(5):
        response = client.post(
            "/api/v1/auth/login",
            base_url=ORIGIN,
            headers=headers,
            json={"username": "unknown", "password": "private-invalid-password"},
        )
        assert response.status_code == 401
        assert "private-invalid-password" not in response.get_data(as_text=True)
    other = app.test_client()
    csrf = other.get("/api/v1/auth/session", base_url=ORIGIN).json["csrf_token"]
    response = other.post(
        "/api/v1/auth/login",
        base_url=ORIGIN,
        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        json={"username": "operator", "password": PASSWORD},
    )
    assert response.status_code == 429
    assert int(response.headers["Retry-After"]) >= 1
    assert_contract("ErrorResponse", response.json)
