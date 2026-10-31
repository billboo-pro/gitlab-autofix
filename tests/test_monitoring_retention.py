from dataclasses import replace

import pytest
from test_operator_controls import ACTOR, ISSUE

from autofix.controls import OperatorControls
from autofix.models import Event
from autofix.monitoring import MonitoringQueries
from autofix.monitoring_types import APIError
from autofix.observation import ExecutionObservation
from autofix.retention import MonitoringRetention


def test_retention_protects_active_files_starts_at_completion_and_preserves_effect_bindings(
    settings, store, monkeypatch
):
    clock = [1793448000.0]
    monkeypatch.setattr("autofix.store.time.time", lambda: clock[0])
    configuration = replace(settings, action_retention_days=1)
    controls = OperatorControls(configuration, store)
    original = controls.apply("start", ISSUE, key="durable-start", actor=ACTOR)
    job = store.claim()
    observation = ExecutionObservation(configuration, store)
    artifact = observation.register_artifact(
        job.id, "check_log", b"private evidence", media_type="text/plain", display_name="Check"
    )
    raw = settings.state_dir / "logs" / f"job-{job.id}-aaaaaaaa.log"
    raw.touch(mode=0o600)
    raw.write_text("private raw log")
    store.enqueue(Event("mr_fix", 123, 45, 900, branch="other"), "prior-mr")
    prior = store.claim()
    store.claim_pipeline(prior)
    store.reserve_attempt("mr:123:45", 3)
    store.finish(prior, "reported", {"root_cause": "Retain this structured evidence"})
    clock[0] += 20 * 86400
    retention = MonitoringRetention(configuration, store)
    retention.prune()
    queries = MonitoringQueries(configuration, store)
    assert queries.artifact(job.id, artifact).content == b"private evidence"
    assert raw.exists()
    assert queries.actions()["items"] == []
    replay = controls.apply("start", ISSUE, key="durable-start", actor=ACTOR)
    assert replay.body["result"] == original.body["result"]
    store.finish(
        job, "needs_human", {"requires_human_review": True, "reason": "Inspect preserved work"}
    )
    clock[0] += 13 * 86400
    retention.prune()
    assert queries.artifact(job.id, artifact).content == b"private evidence"
    clock[0] += 86400 + 1
    retention.prune()
    assert not raw.exists()
    assert queries.artifacts(job.id)["items"][0]["availability"] == "expired"
    with pytest.raises(APIError) as expired:
        queries.artifact(job.id, artifact)
    assert expired.value.status == 410
    assert store.status()["attempts"] == {"mr:123:45": 1}
    assert store.pipeline_claimed(123, 900)
    assert store.report(prior.id)["root_cause"] == "Retain this structured evidence"


def test_optional_report_expiry_retains_verification_publication_and_attention(
    settings, store, monkeypatch
):
    clock = [1793448000.0]
    monkeypatch.setattr("autofix.store.time.time", lambda: clock[0])
    configuration = replace(settings, report_retention_days=1)
    store.enqueue(Event("mr_fix", 123, 45, 900), "old")
    job = store.claim()
    store.finish(
        job,
        "needs_human",
        {
            "requires_human_review": True,
            "root_cause": "Narrative is deliberately expired",
            "worker_verification": {
                "owner": "worker",
                "verified": True,
                "commit": "a" * 40,
                "checks": [{"path": "unit.test.ts", "kind": "unit", "passed": True, "exit": 0}],
            },
            "publication": {
                "verified": True,
                "commit": "a" * 40,
                "branch": "actual",
                "push": {"verified": True},
                "merge_request": {"verified": True, "iid": 45},
            },
        },
    )
    clock[0] += 2 * 86400
    MonitoringRetention(configuration, store).prune()
    detail = MonitoringQueries(configuration, store).job(job.id)
    assert detail["report"]["availability"] == "expired" and detail["report"]["diagnosis"] is None
    assert detail["verification"]["status"] == "passed"
    assert detail["publication"]["status"] == "verified"
    assert detail["job"]["attention"]["requires_human_review"] is True
    assert not (settings.state_dir / "reports" / f"job-{job.id}.json").exists()
