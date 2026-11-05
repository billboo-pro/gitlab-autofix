from dataclasses import replace
from urllib.parse import urlsplit

import pytest
from monitoring_helpers import assert_contract

from autofix.browser_auth import BrowserAuthentication
from autofix.config import ConfigError
from autofix.controls import OperatorControls
from autofix.monitoring import MonitoringQueries
from autofix.monitoring_app import create_monitoring_app

LOCAL = "http://localhost:5173"
REMOTE = "https://dashboard.example-tailnet.ts.net"
PASSWORD = "private-policy-fixture-password"


def test_explicit_private_https_origin_sets_secure_host_only_cookie_and_accepts_auth(
    settings, store
):
    configuration = replace(
        settings,
        monitoring_enabled=True,
        monitoring_origins=(LOCAL,),
        monitoring_private_origin=REMOTE,
    )
    authentication = BrowserAuthentication(store)
    authentication.provision("operator", PASSWORD)
    client = create_monitoring_app(
        configuration,
        authentication,
        MonitoringQueries(configuration, store),
        OperatorControls(configuration, store),
    ).test_client()
    bootstrap = client.get("/api/v1/auth/session", base_url=REMOTE)
    assert bootstrap.status_code == 200
    cookie = bootstrap.headers["Set-Cookie"]
    assert "Secure" in cookie and "HttpOnly" in cookie and "SameSite=Strict" in cookie
    assert "Path=/api/v1" in cookie and "Domain=" not in cookie
    assert "Max-Age" not in cookie and "Expires=" not in cookie
    signed = client.post(
        "/api/v1/auth/login",
        base_url=REMOTE,
        json={"username": "operator", "password": PASSWORD},
        headers={"Origin": REMOTE, "X-CSRF-Token": bootstrap.json["csrf_token"]},
    )
    assert signed.status_code == 200
    assert_contract("AuthenticatedSession", signed.json)
    assert "Secure" in signed.headers["Set-Cookie"]
    assert client.get("/api/v1/jobs", base_url=REMOTE).status_code == 200
    logout = client.post(
        "/api/v1/auth/logout",
        base_url=REMOTE,
        headers={"Origin": REMOTE, "X-CSRF-Token": signed.json["csrf_token"]},
    )
    assert logout.status_code == 204
    deletion = logout.headers["Set-Cookie"]
    assert "Secure" in deletion and "HttpOnly" in deletion and "SameSite=Strict" in deletion
    assert "Path=/api/v1" in deletion and "Domain=" not in deletion
    assert client.get("/api/v1/jobs", base_url=REMOTE).status_code == 401


@pytest.mark.parametrize("source,target", [(LOCAL, REMOTE), (REMOTE, LOCAL)])
def test_local_and_private_sessions_cannot_be_borrowed_by_the_other_audience(
    settings, store, source, target
):
    configuration = replace(
        settings,
        monitoring_enabled=True,
        monitoring_origins=(LOCAL,),
        monitoring_private_origin=REMOTE,
    )
    authentication = BrowserAuthentication(store)
    authentication.provision("operator", PASSWORD)
    app = create_monitoring_app(
        configuration, authentication, MonitoringQueries(configuration, store)
    )
    original = app.test_client()
    bootstrap = original.get("/api/v1/auth/session", base_url=source).json
    signed = original.post(
        "/api/v1/auth/login",
        base_url=source,
        json={"username": "operator", "password": PASSWORD},
        headers={"Origin": source, "X-CSRF-Token": bootstrap["csrf_token"]},
    )
    assert signed.status_code == 200
    cookie = original.get_cookie(
        "autofix_session", domain=urlsplit(source).hostname, path="/api/v1"
    )
    other = app.test_client()
    other.set_cookie(
        "autofix_session", cookie.value, domain=urlsplit(target).hostname, path="/api/v1"
    )
    assert other.get("/api/v1/jobs", base_url=target).status_code == 401
    assert original.get("/api/v1/jobs", base_url=source).status_code == 200


def test_private_ingress_preserves_https_origin_over_loopback_http_upstream(settings, store):
    configuration = replace(settings, monitoring_enabled=True, monitoring_private_origin=REMOTE)
    authentication = BrowserAuthentication(store)
    authentication.provision("operator", PASSWORD)
    client = create_monitoring_app(
        configuration, authentication, MonitoringQueries(configuration, store)
    ).test_client()
    upstream = REMOTE.replace("https://", "http://")
    bootstrap = client.get("/api/v1/auth/session", base_url=upstream)
    assert bootstrap.status_code == 200 and "Secure" in bootstrap.headers["Set-Cookie"]
    signed = client.post(
        "/api/v1/auth/login",
        base_url=upstream,
        json={"username": "operator", "password": PASSWORD},
        headers={"Origin": REMOTE, "X-CSRF-Token": bootstrap.json["csrf_token"]},
    )
    assert signed.status_code == 200


@pytest.mark.parametrize(
    "headers,base,peer",
    [
        (
            {"X-Forwarded-Host": "dashboard.example-tailnet.ts.net", "X-Forwarded-Proto": "https"},
            "http://evil.invalid",
            "127.0.0.1",
        ),
        ({"Origin": LOCAL}, REMOTE, "127.0.0.1"),
        ({"Origin": REMOTE}, REMOTE, "192.0.2.10"),
        ({"Origin": "null"}, REMOTE, "127.0.0.1"),
    ],
)
def test_private_request_policy_rejects_spoofed_hosts_origins_and_untrusted_peer(
    settings, store, headers, base, peer
):
    configuration = replace(settings, monitoring_enabled=True, monitoring_private_origin=REMOTE)
    authentication = BrowserAuthentication(store)
    authentication.provision("operator", PASSWORD)
    response = (
        create_monitoring_app(
            configuration, authentication, MonitoringQueries(configuration, store)
        )
        .test_client()
        .get(
            "/api/v1/auth/session",
            base_url=base,
            headers=headers,
            environ_overrides={"REMOTE_ADDR": peer},
        )
    )
    assert response.status_code == 403
    assert_contract("ErrorResponse", response.json)


@pytest.mark.parametrize(
    "origin",
    [
        "https://*.example-tailnet.ts.net",
        "https://127.0.0.2",
        "https://dashboard..ts.net",
        "https://dashboard.example-tailnet.ts.net/path",
        "http://dashboard.example-tailnet.ts.net",
        "https://user:password@dashboard.example-tailnet.ts.net",
        "https://DASHBOARD.example-tailnet.ts.net",
        "https://dashboard.example-tailnet.ts.net:443",
        "https://dashboard.example-tailnet.ts.net:0443",
        "https://dashboard.example-tailnet.ts.net:05173",
    ],
)
def test_private_origin_configuration_requires_an_exact_dns_https_origin(settings, origin):
    with pytest.raises(ConfigError):
        replace(
            settings, monitoring_enabled=True, monitoring_private_origin=origin
        ).validate_monitoring()


def test_tailnet_identity_headers_do_not_authenticate_a_dashboard_operator(settings, store):
    configuration = replace(settings, monitoring_enabled=True, monitoring_private_origin=REMOTE)
    authentication = BrowserAuthentication(store)
    authentication.provision("operator", PASSWORD)
    client = create_monitoring_app(
        configuration, authentication, MonitoringQueries(configuration, store)
    ).test_client()
    response = client.get(
        "/api/v1/jobs",
        base_url=REMOTE,
        headers={"Tailscale-User-Login": "operator", "X-Forwarded-User": "operator"},
    )
    assert response.status_code == 401
    assert_contract("ErrorResponse", response.json)
