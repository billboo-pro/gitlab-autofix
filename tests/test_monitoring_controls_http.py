from dataclasses import replace

from monitoring_helpers import assert_contract, sign_in
from test_monitoring_auth import ORIGIN, PASSWORD

from autofix.browser_auth import BrowserAuthentication
from autofix.controls import OperatorControls
from autofix.monitoring import MonitoringQueries
from autofix.monitoring_app import create_monitoring_app


def test_http_controls_require_csrf_and_request_identity_and_link_audited_results(settings, store):
    configuration = replace(settings, monitoring_enabled=True, monitoring_origins=(ORIGIN,))
    authentication = BrowserAuthentication(store)
    authentication.provision("operator", PASSWORD)
    app = create_monitoring_app(
        configuration,
        authentication,
        MonitoringQueries(configuration, store),
        OperatorControls(configuration, store),
    )
    client = app.test_client()
    csrf = sign_in(client)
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
