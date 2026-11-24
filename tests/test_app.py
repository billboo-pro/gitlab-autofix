from dataclasses import replace

import pytest
from automation_helpers import active_store

from autofix.app import create_app
from autofix.intake import Intake
from autofix.monitoring import MonitoringQueries


@pytest.fixture
def store(store):
    with active_store(store) as active:
        yield active


def client(settings, store, identity):
    return create_app(settings, Intake(store, settings.projects, identity)).test_client()


@pytest.mark.parametrize("token", [None, "wrong", ""])
def test_invalid_token_never_queues(settings, store, identity, pipeline_payload, token):
    headers = {"X-Gitlab-Token": token} if token is not None else {}
    response = client(settings, store, identity).post(
        "/gitlab-webhook", json=pipeline_payload, headers=headers
    )
    assert response.status_code == 403
    assert not store.status()["jobs"]


def test_authorized_event_is_persisted_without_running_agent(
    settings, store, identity, pipeline_payload
):
    response = client(settings, store, identity).post(
        "/gitlab-webhook",
        json=pipeline_payload,
        headers={"X-Gitlab-Token": settings.webhook_secret},
    )
    assert response.status_code == 200
    assert store.status()["jobs"][0]["status"] == "queued"


def test_project_allowlist_is_fail_closed(settings, store, identity, pipeline_payload):
    pipeline_payload["project"]["id"] = 999
    response = client(settings, store, identity).post(
        "/gitlab-webhook",
        json=pipeline_payload,
        headers={"X-Gitlab-Token": settings.webhook_secret},
    )
    assert response.status_code == 200
    assert response.json["status"] == "ignored"
    assert not store.status()["jobs"]


def test_bad_json_and_size_limit(settings, store, identity):
    headers = {"X-Gitlab-Token": settings.webhook_secret}
    web = client(replace(settings, max_body_bytes=100), store, identity)
    assert (
        web.post(
            "/gitlab-webhook", data="{", content_type="application/json", headers=headers
        ).status_code
        == 400
    )
    assert (
        web.post("/gitlab-webhook", json={"padding": "x" * 500}, headers=headers).status_code == 413
    )


@pytest.mark.parametrize(
    "section,field", [("project", "id"), ("object_attributes", "id"), ("merge_request", "iid")]
)
@pytest.mark.parametrize("value", [2**63, float("inf"), 1.5])
def test_invalid_webhook_identifiers_are_audited_without_queuing(
    settings, store, identity, pipeline_payload, section, field, value
):
    pipeline_payload[section][field] = value
    response = client(settings, store, identity).post(
        "/gitlab-webhook",
        json=pipeline_payload,
        headers={"X-Gitlab-Token": settings.webhook_secret},
    )
    assert response.status_code == 400
    assert response.json == {"error": "invalid event payload"}
    assert store.status()["jobs"] == []
    receipt = MonitoringQueries(settings, store).receipts()["items"][0]
    assert receipt["decision"] == "invalid"
    assert receipt["reason_code"] == "invalid_payload"


def test_health_never_contains_private_config(settings, store, identity):
    response = client(settings, store, identity).get("/healthz")
    assert response.json == {"status": "ok"}
