import os
from dataclasses import replace

import pytest
from automation_helpers import active_store
from monitoring_helpers import assert_contract
from test_operator_controls import ACTOR, ISSUE

from autofix.controls import OperatorControls
from autofix.models import Event
from autofix.monitoring import MonitoringQueries
from autofix.monitoring_types import APIError
from autofix.observation import ExecutionObservation
from autofix.retention import MonitoringRetention
from autofix.store import Store


@pytest.fixture
def store(store):
    with active_store(store) as active:
        yield active


def finished_content(configuration, store, content_kind):
    store.enqueue(Event("issue_fix", 123, 10), "fixture-job")
    job = store.claim()
    observation = ExecutionObservation(configuration, store)
    artifact_id = None
    if content_kind == "artifact":
        artifact_id = observation.register_artifact(
            job.id, "check_log", b"private evidence", media_type="text/plain", display_name="Check"
        )
        relative = f"monitoring-files/job-{job.id}/{artifact_id}.txt"
    elif content_kind == "private_file":
        relative = f"check-evidence/job-{job.id}-{'a' * 32}/command-1.log"
        path = configuration.state_dir / relative
        path.parent.mkdir(mode=0o700, parents=True)
        path.touch(mode=0o600)
        path.write_text("private raw log")
        assert observation.register_private_file(job.id, path) == relative
    else:
        relative = f"reports/job-{job.id}.json"
    store.finish(
        job, "needs_human", {"requires_human_review": True, "root_cause": "Private report"}
    )
    return job, relative, artifact_id


@pytest.mark.parametrize("content_kind", ["artifact", "private_file", "report"])
def test_retention_retries_failed_deletion_after_restart_without_restoring_expired_content(
    settings, store, monkeypatch, content_kind
):
    clock = [1793448000.0]
    monkeypatch.setattr("autofix.store.time.time", lambda: clock[0])
    configuration = replace(settings, log_retention_days=1, report_retention_days=1)
    job, relative, artifact_id = finished_content(configuration, store, content_kind)
    path = settings.state_dir / relative
    assert path.is_file()
    clock[0] += 2 * 86400
    retention = MonitoringRetention(configuration, store)
    unlink = os.unlink
    attempts = []

    def fail_first_deletion(candidate, **kwargs):
        if candidate == path.name:
            attempts.append(relative)
            if len(attempts) == 1:
                raise PermissionError("Injected transient deletion failure")
        return unlink(candidate, **kwargs)

    monkeypatch.setattr("autofix.retention.os.unlink", fail_first_deletion)
    retention.prune()
    assert path.exists()
    assert attempts == [relative]
    queries = MonitoringQueries(configuration, store)
    if content_kind == "artifact":
        assert queries.artifacts(job.id)["items"][0]["availability"] == "expired"
        with pytest.raises(APIError) as expired:
            queries.artifact(job.id, artifact_id)
        assert expired.value.status == 410
    if content_kind == "report":
        assert queries.job(job.id)["report"]["availability"] == "expired"

    retention = MonitoringRetention(configuration, Store(store.path))
    retention.prune()
    assert attempts == [relative, relative], "Failed deletion must retain a cleanup candidate"
    assert not path.exists()
    assert queries.job(job.id)["job"]["attention"]["requires_human_review"] is True
    retention.prune()
    assert attempts == [relative, relative]


@pytest.mark.parametrize("content_kind", ["artifact", "private_file"])
def test_missing_expired_files_complete_cleanup_without_permanent_retries(
    settings, store, monkeypatch, content_kind
):
    clock = [1793448000.0]
    monkeypatch.setattr("autofix.store.time.time", lambda: clock[0])
    configuration = replace(settings, log_retention_days=1)
    _, relative, artifact_id = finished_content(configuration, store, content_kind)
    (settings.state_dir / relative).unlink()
    clock[0] += 2 * 86400
    retention = MonitoringRetention(configuration, store)
    first = retention.prune()
    second = retention.prune()
    assert first["artifacts" if content_kind == "artifact" else "private_files"] == 1
    assert second["artifacts"] == second["private_files"] == 0
    with store.snapshot() as connection:
        assert connection.execute("SELECT count(*) FROM private_job_files").fetchone()[0] == 0
        if artifact_id:
            row = connection.execute(
                "SELECT * FROM artifacts WHERE id=?", (artifact_id,)
            ).fetchone()
            assert row["availability"] == "expired" and row["relative_path"] is None


@pytest.mark.parametrize("content_kind", ["artifact", "private_file", "report"])
@pytest.mark.parametrize("unsafe_kind", ["symlink", "hardlink", "directory"])
def test_retention_refuses_unsafe_files_and_retries_only_after_they_are_safe(
    settings, store, monkeypatch, content_kind, unsafe_kind
):
    clock = [1793448000.0]
    monkeypatch.setattr("autofix.store.time.time", lambda: clock[0])
    configuration = replace(settings, log_retention_days=1, report_retention_days=1)
    _, relative, _ = finished_content(configuration, store, content_kind)
    path = settings.state_dir / relative
    protected = settings.state_dir / "runtime" / "retention-keep"
    content = path.read_bytes()
    if unsafe_kind == "hardlink":
        os.link(path, protected)
    else:
        path.unlink()
        protected.touch(mode=0o600)
        protected.write_bytes(content)
        if unsafe_kind == "symlink":
            path.symlink_to(protected)
        else:
            path.mkdir(mode=0o700)
            (path / "keep").write_bytes(content)
    clock[0] += 2 * 86400
    retention = MonitoringRetention(configuration, store)
    retention.prune()
    assert path.exists() and protected.read_bytes() == content
    if unsafe_kind == "directory":
        assert (path / "keep").read_bytes() == content
        (path / "keep").unlink()
        path.rmdir()
    elif unsafe_kind == "symlink":
        assert path.is_symlink()
        path.unlink()
    else:
        protected.unlink()
    if unsafe_kind != "hardlink":
        path.touch(mode=0o600)
        path.write_bytes(content)
    retention.prune()
    assert not path.exists()
    if unsafe_kind != "hardlink":
        assert protected.read_bytes() == content


def test_artifact_cleanup_remains_bounded_and_completed_files_do_not_block_later_batches(
    settings, store, monkeypatch
):
    clock = [1793448000.0]
    monkeypatch.setattr("autofix.store.time.time", lambda: clock[0])
    configuration = replace(settings, log_retention_days=1)
    store.enqueue(Event("issue_fix", 123, 10), "many-artifacts")
    job = store.claim()
    observation = ExecutionObservation(configuration, store)
    for _ in range(501):
        observation.register_artifact(
            job.id, "check_log", b"evidence", media_type="text/plain", display_name="Check"
        )
    store.finish(job, "reported", {})
    clock[0] += 2 * 86400
    retention = MonitoringRetention(configuration, store)
    directory = settings.state_dir / "monitoring-files" / f"job-{job.id}"
    assert retention.prune()["artifacts"] == 500
    assert len(list(directory.glob("*.txt"))) == 1
    assert retention.prune()["artifacts"] == 1
    assert list(directory.glob("*.txt")) == []
    assert retention.prune()["artifacts"] == 0


@pytest.mark.parametrize("operation", ["start", "cancel", "reset_budget", "acknowledge"])
def test_expired_action_retries_replay_the_original_receipt_without_another_effect(
    settings, store, monkeypatch, operation
):
    clock = [1793448000.0]
    monkeypatch.setattr("autofix.store.time.time", lambda: clock[0])
    configuration = replace(settings, action_retention_days=1)
    controls = OperatorControls(configuration, store)
    queries = MonitoringQueries(configuration, store)
    if operation == "start":
        payload = ISSUE
    elif operation == "reset_budget":
        payload = {"project_id": 123, "mr_iid": 45}
        store.reserve_attempt("mr:123:45", 3)
    else:
        store.enqueue(Event("issue_fix", 123, 10), "fixture-job")
        if operation == "acknowledge":
            job = store.claim()
            store.finish(job, "needs_human", {"requires_human_review": True})
            payload = {"job_id": job.id}
        else:
            payload = {"job_id": store.status()["jobs"][0]["id"]}
    original = controls.apply(operation, payload, key="durable-intent", actor=ACTOR)
    assert_contract("ControlReceipt", original.body)

    clock[0] += 2 * 86400
    MonitoringRetention(configuration, store).prune()
    assert queries.actions()["items"] == []
    if operation == "reset_budget":
        store.reserve_attempt("mr:123:45", 3)
    jobs_before = store.status()["jobs"]

    replay = controls.apply(operation, payload, key="durable-intent", actor=ACTOR)
    assert replay.status == original.status
    assert_contract("ControlReceipt", replay.body)
    assert replay.body == {
        **original.body,
        "replayed": True,
        "observed_at": replay.body["observed_at"],
    }
    assert store.status()["jobs"] == jobs_before
    assert queries.actions()["items"] == []
    if operation == "reset_budget":
        assert store.status()["attempts"] == {"mr:123:45": 1}
    reopened_controls = OperatorControls(configuration, Store(store.path))
    with pytest.raises(APIError) as wrong_owner:
        reopened_controls.apply(
            operation, payload, key="durable-intent", actor={**ACTOR, "id": "1001"}
        )
    assert wrong_owner.value.code == "idempotency_actor_conflict"
    assert store.status()["jobs"] == jobs_before
    retained = reopened_controls.apply(operation, payload, key="durable-intent", actor=ACTOR)
    assert retained.body["result"] == original.body["result"] and retained.body["replayed"]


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
