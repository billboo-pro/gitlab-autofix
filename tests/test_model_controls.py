"""Model settings and queue selection through authenticated monitoring/control interfaces."""

import json
from dataclasses import replace

import pytest
from automation_helpers import FixtureAPI, active_store
from monitoring_helpers import assert_contract, sign_in
from test_monitoring_auth import ORIGIN, PASSWORD

from autofix.browser_auth import BrowserAuthentication
from autofix.controls import OperatorControls
from autofix.monitoring import MonitoringQueries
from autofix.monitoring_app import create_monitoring_app

KIMI = "litellm/tencent-kimi-k3.1-pro"
ALTERNATIVE = "litellm/fixture-alternative"


def dashboard(settings, store, *, api=None):
    settings = replace(settings, monitoring_enabled=True, monitoring_origins=(ORIGIN,))
    authentication = BrowserAuthentication(store)
    authentication.provision("operator", PASSWORD)
    app = create_monitoring_app(
        settings,
        authentication,
        MonitoringQueries(settings, store),
        OperatorControls(settings, store, api),
    )
    return app.test_client()


def headers(csrf, key):
    return {"Origin": ORIGIN, "X-CSRF-Token": csrf, "Idempotency-Key": key}


def test_authenticated_catalog_and_settings_reads_expose_only_safe_local_metadata(settings, store):
    client = dashboard(settings, store)
    assert client.get("/api/v1/models", base_url=ORIGIN).status_code == 401
    sign_in(client)

    catalog = client.get("/api/v1/models", base_url=ORIGIN)
    preferences = client.get("/api/v1/settings", base_url=ORIGIN)

    assert catalog.status_code == preferences.status_code == 200
    assert_contract("ModelCatalog", catalog.json)
    assert_contract("ModelSettings", preferences.json)
    assert {row["model"] for row in catalog.json["items"]} == {
        KIMI,
        ALTERNATIVE,
        "litellm/tencent-minimax-m3.1-flash",
    }
    assert preferences.json["default_model"] == KIMI
    for forbidden in ("baseURL", "apiKey", "definition", "provider_digest", "fixture-token"):
        assert forbidden not in json.dumps(catalog.json)
    assert store.status()["jobs"] == []


def test_default_save_is_authenticated_audited_and_idempotent_without_releasing_hold(
    settings, store
):
    client = dashboard(settings, store)
    csrf = sign_in(client)
    revision = client.get("/api/v1/settings", base_url=ORIGIN).json["revision"]
    body = {"model": ALTERNATIVE, "revision": revision}
    assert (
        client.put(
            "/api/v1/settings/default-model",
            base_url=ORIGIN,
            json=body,
            headers={"Origin": ORIGIN, "Idempotency-Key": "missing-csrf"},
        ).status_code
        == 403
    )

    saved = client.put(
        "/api/v1/settings/default-model",
        base_url=ORIGIN,
        json=body,
        headers=headers(csrf, "save-default"),
    )

    assert saved.status_code == 200
    assert_contract("ControlReceipt", saved.json)
    assert saved.json["result"]["default_model_before"] == KIMI
    assert saved.json["result"]["default_model_after"] == ALTERNATIVE
    replay = client.put(
        "/api/v1/settings/default-model",
        base_url=ORIGIN,
        json=body,
        headers=headers(csrf, "save-default"),
    )
    assert replay.status_code == 200 and replay.json["replayed"] is True
    assert replay.json["action_id"] == saved.json["action_id"]
    conflict = client.put(
        "/api/v1/settings/default-model",
        base_url=ORIGIN,
        json={"model": KIMI, "revision": revision},
        headers=headers(csrf, "stale-default"),
    )
    assert conflict.status_code == 409
    assert conflict.json["error"]["code"] == "settings_revision_conflict"
    assert client.get("/api/v1/settings", base_url=ORIGIN).json["default_model"] == ALTERNATIVE
    actions = client.get("/api/v1/actions", base_url=ORIGIN).json["items"]
    assert all(action["kind"] == "set_default_model" for action in actions)
    assert not store.automation.enabled()
    assert store.status()["jobs"] == []


@pytest.mark.parametrize("resource_type", ["issue", "merge_request"])
def test_explicit_queue_selection_is_visible_before_usage_and_retries_keep_it(
    settings, store, resource_type
):
    client = dashboard(settings, store, api=FixtureAPI())
    csrf = sign_in(client)
    body = {
        "project_id": 123,
        "resource_type": resource_type,
        "resource_iid": 10,
        "model": ALTERNATIVE,
    }
    with active_store(store):
        queued = client.post(
            "/api/v1/jobs", base_url=ORIGIN, json=body, headers=headers(csrf, "queue-selected")
        )

        assert queued.status_code == 202
        job_id = queued.json["job_id"]
        detail = client.get(f"/api/v1/jobs/{job_id}", base_url=ORIGIN).json
        assert_contract("JobDetail", detail)
        assert detail["job"]["model_selection"]["model"] == ALTERNATIVE
        assert detail["job"]["model_selection"]["source"] == "explicit"
        assert detail["job"]["usage"] is None
        revision = client.get("/api/v1/settings", base_url=ORIGIN).json["revision"]
        changed = client.put(
            "/api/v1/settings/default-model",
            base_url=ORIGIN,
            json={"model": "litellm/tencent-minimax-m3.1-flash", "revision": revision},
            headers=headers(csrf, "change-default"),
        )
        assert changed.status_code == 200
        replay = client.post(
            "/api/v1/jobs", base_url=ORIGIN, json=body, headers=headers(csrf, "queue-selected")
        )
        assert replay.status_code == 202 and replay.json["job_id"] == job_id
        assert store.claim().model_selection.model == ALTERNATIVE


def test_omitted_model_retry_keeps_its_original_default_and_conflicting_model_is_refused(
    settings, store
):
    client = dashboard(settings, store)
    csrf = sign_in(client)
    body = {"project_id": 123, "resource_type": "issue", "resource_iid": 10}
    with active_store(store):
        original = client.post(
            "/api/v1/jobs", base_url=ORIGIN, json=body, headers=headers(csrf, "default-job")
        )
        revision = client.get("/api/v1/settings", base_url=ORIGIN).json["revision"]
        client.put(
            "/api/v1/settings/default-model",
            base_url=ORIGIN,
            json={"model": ALTERNATIVE, "revision": revision},
            headers=headers(csrf, "next-default"),
        )
        replay = client.post(
            "/api/v1/jobs", base_url=ORIGIN, json=body, headers=headers(csrf, "default-job")
        )
        assert replay.status_code == 202 and replay.json["job_id"] == original.json["job_id"]
        assert store.model_selection.for_job(original.json["job_id"]).model == KIMI
        conflict = client.post(
            "/api/v1/jobs",
            base_url=ORIGIN,
            json={**body, "model": ALTERNATIVE},
            headers=headers(csrf, "default-job"),
        )
        assert (
            conflict.status_code == 409 and conflict.json["error"]["code"] == "idempotency_conflict"
        )
        assert len(store.status()["jobs"]) == 1


def test_resume_model_override_is_refused_without_creating_a_new_job(settings, store):
    client = dashboard(settings, store)
    csrf = sign_in(client)
    with active_store(store):
        response = client.post(
            "/api/v1/jobs",
            base_url=ORIGIN,
            json={
                "project_id": 123,
                "resource_type": "issue",
                "resource_iid": 10,
                "resume_from_job_id": 99,
                "model": ALTERNATIVE,
            },
            headers=headers(csrf, "locked-resume"),
        )
        assert response.status_code == 409 and response.json["error"]["code"] == "job_model_locked"
        assert store.status()["jobs"] == []
