from dataclasses import replace

import pytest
from automation_helpers import active_store
from monitoring_helpers import assert_contract, sign_in
from test_monitoring_auth import ORIGIN, PASSWORD

from autofix.browser_auth import BrowserAuthentication
from autofix.controls import OperatorControls
from autofix.monitoring import MonitoringQueries
from autofix.monitoring_app import create_monitoring_app


@pytest.fixture
def store(store):
    with active_store(store) as active:
        yield active


@pytest.mark.parametrize("resource_type", [None, True, 0, "", "unknown", [], {}, ["issue"]])
def test_malformed_resource_type_is_a_validation_error_without_an_action_or_job(
    settings, store, resource_type
):
    configuration = replace(settings, monitoring_enabled=True, monitoring_origins=(ORIGIN,))
    authentication = BrowserAuthentication(store)
    authentication.provision("operator", PASSWORD)
    queries = MonitoringQueries(configuration, store)
    app = create_monitoring_app(
        configuration, authentication, queries, OperatorControls(configuration, store)
    )
    client = app.test_client()
    csrf = sign_in(client)
    response = client.post(
        "/api/v1/jobs",
        base_url=ORIGIN,
        json={"project_id": 123, "resource_type": resource_type, "resource_iid": 10},
        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf, "Idempotency-Key": "malformed"},
    )
    assert response.status_code == 422
    assert_contract("ErrorResponse", response.json)
    assert response.json["error"]["code"] == "invalid_fields"
    assert queries.actions()["items"] == []
    assert store.status()["jobs"] == []
    accepted = client.post(
        "/api/v1/jobs",
        base_url=ORIGIN,
        json={"project_id": 123, "resource_type": "issue", "resource_iid": 10},
        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf, "Idempotency-Key": "malformed"},
    )
    assert accepted.status_code == 202
    assert len(queries.actions()["items"]) == len(store.status()["jobs"]) == 1


@pytest.mark.parametrize("username", ["owner", "invitee"])
def test_http_controls_require_csrf_and_request_identity_and_link_audited_results(
    settings, store, username
):
    configuration = replace(settings, monitoring_enabled=True, monitoring_origins=(ORIGIN,))
    authentication = BrowserAuthentication(store)
    accounts = {name: authentication.provision(name, PASSWORD) for name in ("owner", "invitee")}
    app = create_monitoring_app(
        configuration,
        authentication,
        MonitoringQueries(configuration, store),
        OperatorControls(configuration, store),
    )
    client = app.test_client()
    csrf = sign_in(client, username=username)
    body = {"project_id": 123, "resource_type": "issue", "resource_iid": 10}
    denied = client.post(
        "/api/v1/jobs",
        base_url=ORIGIN,
        json=body,
        headers={"Origin": ORIGIN, "Idempotency-Key": "no-csrf"},
    )
    assert denied.status_code == 403
    headers = {"Origin": ORIGIN, "X-CSRF-Token": csrf}
    assert (
        client.post("/api/v1/jobs", base_url=ORIGIN, json=body, headers=headers).status_code == 422
    )
    headers["Idempotency-Key"] = "start"
    queued = client.post("/api/v1/jobs", base_url=ORIGIN, json=body, headers=headers)
    assert queued.status_code == 202
    assert_contract("ControlReceipt", queued.json)
    job_id = queued.json["job_id"]
    action = client.get("/api/v1/actions/" + queued.json["action_id"], base_url=ORIGIN)
    assert_contract("ActionDetail", action.json)
    assert action.json["action"]["actor"]["kind"] == "dashboard_operator"
    assert action.json["action"]["actor"]["id"] == accounts[username]["id"]
    headers["Idempotency-Key"] = "cancel"
    assert (
        client.post(
            f"/api/v1/jobs/{job_id}/cancel", base_url=ORIGIN, json={}, headers=headers
        ).status_code
        == 202
    )
    headers["Idempotency-Key"] = "ack"
    assert (
        client.put(
            f"/api/v1/jobs/{job_id}/acknowledgment", base_url=ORIGIN, json={}, headers=headers
        ).status_code
        == 200
    )
    headers["Idempotency-Key"] = "reset"
    assert (
        client.post(
            "/api/v1/projects/123/merge-requests/45/attempt-budget/reset",
            base_url=ORIGIN,
            json={},
            headers=headers,
        ).status_code
        == 200
    )
    actions = client.get("/api/v1/actions", base_url=ORIGIN)
    assert_contract("ActionPage", actions.json)
    assert len(actions.json["items"]) == 4


def test_same_person_relogin_uses_fresh_csrf_to_replay_original_effect(settings, store):
    configuration = replace(settings, monitoring_enabled=True, monitoring_origins=(ORIGIN,))
    authentication = BrowserAuthentication(store)
    operator = authentication.provision("operator", PASSWORD)
    client = create_monitoring_app(
        configuration,
        authentication,
        MonitoringQueries(configuration, store),
        OperatorControls(configuration, store),
    ).test_client()
    csrf = sign_in(client)
    body = {"project_id": 123, "resource_type": "issue", "resource_iid": 10}
    original = client.post(
        "/api/v1/jobs",
        base_url=ORIGIN,
        json=body,
        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf, "Idempotency-Key": "same-person"},
    )
    assert original.status_code == 202
    authentication.revoke_sessions("operator")
    renewed_csrf = sign_in(client)
    session = client.get("/api/v1/auth/session", base_url=ORIGIN).json
    assert renewed_csrf != csrf and session["operator"] == operator
    replay = client.post(
        "/api/v1/jobs",
        base_url=ORIGIN,
        json=body,
        headers={"Origin": ORIGIN, "X-CSRF-Token": renewed_csrf, "Idempotency-Key": "same-person"},
    )
    assert replay.status_code == 202 and replay.json["replayed"] is True
    assert replay.json["action_id"] == original.json["action_id"]
    assert replay.json["result"] == original.json["result"]
    assert len(store.status()["jobs"]) == 1
