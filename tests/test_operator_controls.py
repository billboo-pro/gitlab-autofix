import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from automation_helpers import active_store
from monitoring_helpers import assert_contract

from autofix.controls import OperatorControls
from autofix.models import Event
from autofix.monitoring import MonitoringQueries
from autofix.monitoring_types import APIError
from autofix.runtime import Runtime
from autofix.targets import ExecutionTarget


@pytest.fixture
def store(store):
    with active_store(store) as active:
        yield active


ACTOR = {"kind": "local_cli", "id": "1000", "label": "fixture-operator"}
ISSUE = {"project_id": 123, "resource_type": "issue", "resource_iid": 10}


@pytest.mark.parametrize("resource_type", [[], {}, ["issue"]])
def test_shared_controls_reject_malformed_resource_types_before_binding_a_request(
    settings, store, resource_type
):
    controls = OperatorControls(settings, store)
    with pytest.raises(APIError) as invalid:
        controls.apply(
            "start", {**ISSUE, "resource_type": resource_type}, key="invalid", actor=ACTOR
        )
    assert invalid.value.status == 422 and invalid.value.code == "invalid_fields"
    assert MonitoringQueries(settings, store).actions()["items"] == []
    assert store.status()["jobs"] == []
    with store.snapshot() as connection:
        assert connection.execute("SELECT count(*) FROM control_requests").fetchone()[0] == 0


def test_another_verified_principal_cannot_replay_a_bound_request(settings, store):
    controls = OperatorControls(settings, store)
    original = controls.apply("start", ISSUE, key="principal-owned", actor=ACTOR)
    with pytest.raises(APIError) as other:
        controls.apply("start", ISSUE, key="principal-owned", actor={**ACTOR, "id": "1001"})
    assert other.value.status == 409 and other.value.code == "idempotency_actor_conflict"
    replay = controls.apply("start", ISSUE, key="principal-owned", actor=ACTOR)
    assert replay.body["result"] == original.body["result"]
    assert len(store.status()["jobs"]) == 1


def test_dashboard_actor_dictionary_is_not_a_verified_browser_session(settings, store):
    controls = OperatorControls(settings, store)
    with pytest.raises(APIError) as unverified:
        controls.apply(
            "start",
            ISSUE,
            key="unverified-actor",
            actor={"kind": "dashboard_operator", "id": "fixture-id", "label": "fixture"},
        )
    assert unverified.value.status == 401 and unverified.value.code == "authentication_required"
    assert MonitoringQueries(settings, store).actions()["items"] == []
    assert store.status()["jobs"] == []


@pytest.mark.skip(
    reason="Legacy pre-multi-operator upgrade path; superseded by current upgrade coverage."
)
def test_legacy_actor_attribution_preserves_committed_retries_and_reserves_unknown_keys(
    settings, store
):
    from autofix.store import Store

    controls = OperatorControls(settings, store)
    original = controls.apply("start", ISSUE, key="known-legacy", actor=ACTOR)
    second = controls.apply(
        "start", {**ISSUE, "resource_iid": 11}, key="expired-legacy", actor=ACTOR
    )
    # Freeze the pre-multi-operator request layout. Its action view could be pruned.
    with store.connect() as connection:
        connection.execute("ALTER TABLE control_requests DROP COLUMN principal_kind")
        connection.execute("ALTER TABLE control_requests DROP COLUMN principal_id")
        connection.execute("DELETE FROM operator_actions WHERE id=?", (second.body["action_id"],))
        connection.execute("DELETE FROM meta WHERE key='schema:monitoring:2'")
        connection.execute("INSERT OR REPLACE INTO meta VALUES ('schema:monitoring:1','complete')")

    upgraded = Store(store.path)
    controls = OperatorControls(settings, upgraded)
    replay = controls.apply("start", ISSUE, key="known-legacy", actor=ACTOR)
    assert replay.body["result"] == original.body["result"] and replay.body["replayed"] is True
    with pytest.raises(APIError) as unknown:
        controls.apply("start", {**ISSUE, "resource_iid": 11}, key="expired-legacy", actor=ACTOR)
    assert unknown.value.code == "idempotency_owner_unavailable"
    assert len(upgraded.status()["jobs"]) == 2


def test_concurrent_identical_starts_create_one_action_and_effect_and_busy_refusals_are_audited(
    settings, store
):
    controls = OperatorControls(settings, store)
    with ThreadPoolExecutor(max_workers=8) as pool:
        replies = list(
            pool.map(
                lambda _: controls.apply("start", ISSUE, key="same-intent", actor=ACTOR), range(8)
            )
        )
    for reply in replies:
        assert reply.status == 202
        assert_contract("ControlReceipt", reply.body)
    assert len({reply.body["action_id"] for reply in replies}) == 1
    assert len(store.status()["jobs"]) == 1
    final = controls.apply("start", ISSUE, key="same-intent", actor=ACTOR)
    assert final.body["state"] == "applied" and final.body["replayed"] is True
    with pytest.raises(APIError) as busy:
        controls.apply("start", ISSUE, key="new-intent", actor=ACTOR)
    assert busy.value.status == 409 and busy.value.code == "target_busy"
    with pytest.raises(APIError) as mismatch:
        controls.apply("start", {**ISSUE, "resource_iid": 11}, key="same-intent", actor=ACTOR)
    assert mismatch.value.code == "idempotency_conflict"
    actions = MonitoringQueries(settings, store).actions()
    assert_contract("ActionPage", actions)
    assert len(actions["items"]) == 3
    assert sorted(action["state"] for action in actions["items"]) == [
        "applied",
        "rejected",
        "rejected",
    ]


def test_reset_guards_only_known_mr_work_and_later_binding_uses_post_reset_budget(settings, store):
    controls = OperatorControls(settings, store)
    target = {"project_id": 123, "mr_iid": 45}
    store.reserve_attempt("mr:123:45", 3)
    store.enqueue(Event("issue_fix", 123, 10, branch="fix/issue-10"), "unresolved")
    reset = controls.apply("reset_budget", target, key="reset-before-binding", actor=ACTOR)
    assert reset.status == 200
    assert (
        reset.body["result"]["attempts_before"] == 1 and reset.body["result"]["attempts_after"] == 0
    )
    job = store.claim()
    store.bind_target(job, ExecutionTarget(123, "actual", "main", "issue_existing", mr_iid=45))
    assert store.reserve_attempt("mr:123:45", 3) == 1
    with pytest.raises(APIError) as guarded:
        controls.apply("reset_budget", target, key="reset-after-binding", actor=ACTOR)
    assert guarded.value.code == "target_busy"
    replay = controls.apply("reset_budget", target, key="reset-before-binding", actor=ACTOR)
    assert replay.body["result"] == reset.body["result"]
    assert store.status()["attempts"] == {"mr:123:45": 1}


def test_queued_cancel_is_atomic_terminal_retries_replay_and_new_terminal_requests_are_refused(
    settings, store
):
    controls = OperatorControls(settings, store)
    queued = controls.apply("start", ISSUE, key="start", actor=ACTOR)
    job_id = queued.body["job_id"]
    accepted = controls.apply("cancel", {"job_id": job_id}, key="cancel", actor=ACTOR)
    assert accepted.status == 202
    assert_contract("ControlReceipt", accepted.body)
    assert store.claim() is None
    assert store.report(job_id)["outcome"] == "canceled"
    replay = controls.apply("cancel", {"job_id": job_id}, key="cancel", actor=ACTOR)
    assert replay.body["result"] == accepted.body["result"] and replay.body["replayed"] is True
    with pytest.raises(APIError) as terminal:
        controls.apply("cancel", {"job_id": job_id}, key="new-cancel", actor=ACTOR)
    assert terminal.value.status == 409 and terminal.value.code == "job_terminal"


def test_acknowledgment_preserves_seen_time_without_resolving_human_required_outcome(
    settings, store
):
    controls = OperatorControls(settings, store)
    started = controls.apply("start", ISSUE, key="start", actor=ACTOR)
    job = store.claim()
    with pytest.raises(APIError) as active:
        controls.apply("acknowledge", {"job_id": job.id}, key="early", actor=ACTOR)
    assert active.value.status == 409
    store.finish(
        job,
        "needs_human",
        {"requires_human_review": True, "reason": "Required acceptance evidence is unavailable"},
    )
    first = controls.apply("acknowledge", {"job_id": job.id}, key="seen", actor=ACTOR)
    repeated = controls.apply("acknowledge", {"job_id": job.id}, key="seen-again", actor=ACTOR)
    assert first.status == repeated.status == 200
    assert first.body["result"]["acknowledged_at"] == repeated.body["result"]["acknowledged_at"]
    detail = MonitoringQueries(settings, store).job(started.body["job_id"])
    assert detail["job"]["attention"]["requires_human_review"] is True
    assert detail["job"]["attention"]["acknowledged"] is True
    assert detail["job"]["outcome"] == "needs_human"
    assert detail["report"]["diagnosis"] == "Required acceptance evidence is unavailable"


@pytest.mark.skip(
    reason="Legacy held-restart interruption via one-shot Runtime; superseded by "
    "test_manual_queue_serial restart coverage."
)
def test_restart_interrupts_unfinished_actions_without_pipeline_reselection_or_effect(
    settings, store
):
    class Crash(BaseException):
        pass

    class CrashingAPI:
        def mr(self, *_):
            return {"source_branch": "actual"}

        def mr_pipelines(self, *_):
            raise Crash()

    resource = {"project_id": 123, "resource_type": "merge_request", "resource_iid": 45}
    with pytest.raises(Crash):
        OperatorControls(settings, store, CrashingAPI()).apply(
            "start", resource, key="crashed", actor=ACTOR
        )
    assert MonitoringQueries(settings, store).actions()["items"][0]["state"] == "pending"
    runtime = Runtime(settings, offline=True)
    try:
        runtime.start()
    finally:
        runtime.stop()
    action = MonitoringQueries(settings, store).actions()["items"][0]
    assert action["state"] == "interrupted" and action["result"]["effect"] == "interrupted"
    with pytest.raises(APIError) as replay:
        OperatorControls(settings, store, CrashingAPI()).apply(
            "start", resource, key="crashed", actor=ACTOR
        )
    assert replay.value.code == "action_interrupted"
    assert store.status()["jobs"] == []


def test_committed_mr_start_replays_pinned_pipeline_without_another_dependency_read(
    settings, store
):
    class PipelineAPI:
        selected = 900
        reads = 0

        def mr(self, *_):
            self.reads += 1
            return {"source_branch": "actual"}

        def mr_pipelines(self, *_):
            return [{"id": self.selected, "status": "success", "sha": "a" * 40}]

    api = PipelineAPI()
    controls = OperatorControls(settings, store, api)
    resource = {"project_id": 123, "resource_type": "merge_request", "resource_iid": 45}
    original = controls.apply("start", resource, key="pinned", actor=ACTOR)
    store.finish(store.claim(), "reported", {"requires_human_review": False})
    api.selected = 901
    replay = controls.apply("start", resource, key="pinned", actor=ACTOR)
    assert replay.body["result"] == original.body["result"] and api.reads == 1
    job = MonitoringQueries(settings, store).job(original.body["job_id"])
    assert job["job"]["trigger"]["pipeline_id"] == 900
    assert store.status()["attempts"] == {}


def test_binding_and_reset_are_serialized_and_never_refund_a_charged_attempt(settings, store):
    controls = OperatorControls(settings, store)
    for round_number in range(8):
        mr_iid = 100 + round_number
        resource = f"mr:123:{mr_iid}"
        store.reserve_attempt(resource, 3)
        store.enqueue(Event("issue_fix", 123, 1000 + round_number), f"unresolved-{round_number}")
        job = store.claim()
        barrier = threading.Barrier(2)

        def bind_and_charge(
            barrier=barrier, job=job, round_number=round_number, mr_iid=mr_iid, resource=resource
        ):
            barrier.wait()
            assert store.bind_target(
                job,
                ExecutionTarget(
                    123, f"actual-{round_number}", "main", "issue_existing", mr_iid=mr_iid
                ),
            )
            return store.reserve_attempt(resource, 3)

        def reset(barrier=barrier, mr_iid=mr_iid, round_number=round_number):
            barrier.wait()
            try:
                return controls.apply(
                    "reset_budget",
                    {"project_id": 123, "mr_iid": mr_iid},
                    key=f"racing-{round_number}",
                    actor=ACTOR,
                )
            except APIError as error:
                return error

        with ThreadPoolExecutor(max_workers=2) as pool:
            charged = pool.submit(bind_and_charge)
            resetting = pool.submit(reset)
            attempt, result = charged.result(), resetting.result()
        if isinstance(result, APIError):
            assert result.code == "target_busy" and attempt == 2
        else:
            assert result.body["result"]["attempts_before"] == 1 and attempt == 1
        assert store.status()["attempts"][resource] == attempt
        store.finish(job, "reported", {})


def test_effect_and_action_result_rollback_together_on_real_sqlite_write_failure(settings, store):
    controls = OperatorControls(settings, store)
    with store.connect() as connection:
        connection.executescript("""
        CREATE TRIGGER reject_applied_action BEFORE UPDATE OF state ON operator_actions
        WHEN NEW.state='applied' BEGIN SELECT RAISE(ABORT,'injected storage failure'); END;
        """)
    with pytest.raises(sqlite3.IntegrityError):
        controls.apply("start", ISSUE, key="write-failed", actor=ACTOR)
    assert MonitoringQueries(settings, store).jobs()["items"] == []
    assert MonitoringQueries(settings, store).actions()["items"][0]["state"] == "pending"
    with store.connect() as connection:
        connection.execute("DROP TRIGGER reject_applied_action")
    controls.interrupt_pending()
    with pytest.raises(APIError) as interrupted:
        controls.apply("start", ISSUE, key="write-failed", actor=ACTOR)
    assert interrupted.value.code == "action_interrupted"
