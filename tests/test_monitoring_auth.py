from dataclasses import replace

import pytest
from automation_helpers import historical_job
from monitoring_helpers import assert_contract, sign_in

from autofix.browser_auth import BrowserAuthentication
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


@pytest.mark.parametrize(
    "body",
    [
        b"{",
        b'{"username":"operator","username":"duplicate","password":"unused"}',
        b'{"username":"operator","password":NaN}',
        b'{"username":"operator","password":Infinity}',
        b'{"username":"operator","password":-Infinity}',
        b'{"username":"operator","password":1e1000}',
        b'{"username":"operator","password":"\\ud800"}',
        b'{"username":"\\udfff","password":"unused"}',
        b'{"username":"operator","password":"\xff"}',
    ],
    ids=[
        "syntax",
        "duplicate",
        "nan",
        "infinity",
        "negative-infinity",
        "overflowing-number",
        "surrogate-password",
        "surrogate-username",
        "invalid-utf8",
    ],
)
def test_malformed_login_json_is_rejected_without_session_or_operational_effects(
    settings, store, body
):
    app, _ = authenticated_app(settings, store)
    client = app.test_client()
    csrf = client.get("/api/v1/auth/session", base_url=ORIGIN).json["csrf_token"]
    response = client.post(
        "/api/v1/auth/login",
        base_url=ORIGIN,
        data=body,
        content_type="application/json",
        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
    )
    assert response.status_code == 400
    assert_contract("ErrorResponse", response.json)
    assert response.json["error"]["code"] == "invalid_json"
    assert client.get("/api/v1/auth/session", base_url=ORIGIN).json["authenticated"] is False
    assert store.status()["jobs"] == []
    with store.snapshot() as connection:
        assert connection.execute("SELECT count(*) FROM login_throttle").fetchone()[0] == 0


def test_deep_valid_json_reaches_field_validation_without_attempting_login(settings, store):
    app, _ = authenticated_app(settings, store)
    client = app.test_client()
    csrf = client.get("/api/v1/auth/session", base_url=ORIGIN).json["csrf_token"]
    response = client.post(
        "/api/v1/auth/login",
        base_url=ORIGIN,
        data=b'{"username":"operator","password":' + b"[" * 8000 + b"0" + b"]" * 8000 + b"}",
        content_type="application/json",
        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
    )
    # Decoder recursion limits vary by interpreter; neither path may attempt login.
    assert response.status_code in {400, 422}
    assert_contract("ErrorResponse", response.json)
    with store.snapshot() as connection:
        assert connection.execute("SELECT count(*) FROM login_throttle").fetchone()[0] == 0


def test_valid_unicode_credentials_are_not_rejected_as_malformed_json(settings, store):
    configuration = replace(settings, monitoring_enabled=True, monitoring_origins=(ORIGIN,))
    authentication = BrowserAuthentication(store)
    username, password = "op\u00e9rator\U0001f642", "unicode-fixture-password-\U0001f512"
    authentication.provision(username, password)
    app = create_monitoring_app(
        configuration, authentication, MonitoringQueries(configuration, store)
    )
    client = app.test_client()
    sign_in(client, username=username, password=password)
    assert client.get("/api/v1/auth/session", base_url=ORIGIN).json["authenticated"] is True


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
    historical_job(store, iid=10)  # Preserved prior work, not a held admission bypass.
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


def test_login_throttle_is_account_scoped_durable_and_errors_never_echo_credentials(
    settings, store
):
    app, _ = authenticated_app(settings, store)
    client = app.test_client()
    csrf = client.get("/api/v1/auth/session", base_url=ORIGIN).json["csrf_token"]
    headers = {"Origin": ORIGIN, "X-CSRF-Token": csrf}
    for _ in range(5):
        response = client.post(
            "/api/v1/auth/login",
            base_url=ORIGIN,
            headers=headers,
            json={"username": "operator", "password": "private-invalid-password"},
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
