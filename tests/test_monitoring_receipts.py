import pytest
from automation_helpers import active_store

from autofix.app import create_app
from autofix.intake import Intake
from autofix.models import Event
from autofix.monitoring import MonitoringQueries


@pytest.fixture
def store(store):
    with active_store(store) as active:
        yield active


def test_authenticated_duplicate_receipts_keep_the_observed_job_link_after_manual_claim(
    settings, store, identity, pipeline_payload
):
    client = create_app(settings, Intake(store, settings.projects, identity)).test_client()
    queries = MonitoringQueries(settings, store)
    client.post("/gitlab-webhook", json=pipeline_payload, headers={"X-Gitlab-Token": "wrong"})
    assert queries.receipts()["items"] == []
    for _ in range(2):
        assert (
            client.post(
                "/gitlab-webhook",
                json=pipeline_payload,
                headers={"X-Gitlab-Token": settings.webhook_secret},
            ).status_code
            == 200
        )
    job = store.claim()
    store.claim_pipeline(job)
    store.finish(job, "reported", {})
    store.enqueue(Event("mr_fix", 123, 45, job.event.pipeline_id), "manual:mr:123:45:another")
    manual = store.claim()
    store.claim_pipeline(manual)
    receipts = queries.receipts()["items"]
    assert [item["decision"] for item in receipts] == ["duplicate", "accepted"]
    assert [item["job_id"] for item in receipts] == [job.id, job.id]
    assert "raw_body" not in receipts[0] and "headers" not in receipts[0]


def test_ignored_authenticated_delivery_retains_only_safe_resource_metadata(
    settings, store, identity, pipeline_payload
):
    pipeline_payload["object_attributes"]["status"] = "running"
    pipeline_payload["private_payload"] = "do not retain this raw body"
    client = create_app(settings, Intake(store, settings.projects, identity)).test_client()
    client.post(
        "/gitlab-webhook",
        json=pipeline_payload,
        headers={"X-Gitlab-Token": settings.webhook_secret},
    )
    receipt = MonitoringQueries(settings, store).receipts()["items"][0]
    assert receipt["decision"] == "ignored" and receipt["reason_code"] == "pipeline_nonterminal"
    assert (
        receipt["event_type"] == "pipeline"
        and receipt["pipeline_id"] == pipeline_payload["object_attributes"]["id"]
    )
    assert receipt["resource"]["resource_type"] == "merge_request"
    assert "do not retain" not in str(receipt)
