"""Step 4: persistent serial queue — FIFO, one worker, cancellation, restart fencing."""

import time

import pytest
from automation_helpers import FixtureExecutionFactory, historical_job
from test_manual_banter_admission import _enable, _runtime, manual_qualification_fixture

from autofix.controls import local_actor

TERMINAL = {"published", "reported", "needs_human", "not_a_code_issue", "skipped", "canceled", "dry_run"}
RESOURCES = [
    {"project_id": 123, "resource_type": "issue", "resource_iid": 45},
    {"project_id": 123, "resource_type": "merge_request", "resource_iid": 67},
    {"project_id": 123, "resource_type": "issue", "resource_iid": 91},
]


def wait_until(predicate, *, timeout=8.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def statuses(store):
    return {job["id"]: job["status"] for job in store.status()["jobs"]}


def request_enable(runtime):
    state = runtime.automation.snapshot()
    return runtime.automation.request_enable(
        runtime_id=state["runtime_id"],
        release_id=state["release_id"],
        config_digest=state["config_digest"],
        policy_digest=state["policy_digest"],
        readiness_ref="ready",
        reconciliation_ref="reconciled",
    )


def test_several_manual_jobs_execute_one_at_a_time_in_fifo_order(settings, store, tmp_path):
    configuration, package, _request = manual_qualification_fixture(settings, tmp_path)
    factory = FixtureExecutionFactory(blocked=True)
    runtime = _runtime(configuration, package, factory)
    try:
        runtime.start()
        _enable(runtime)
        queued = [
            runtime.controls.apply("start", resource, key=f"serial-{index}", actor=local_actor()).body[
                "job_id"
            ]
            for index, resource in enumerate(RESOURCES)
        ]
        assert runtime.health_snapshot()["worker_threads_expected"] == 1

        factory.worker.release.set()
        assert wait_until(lambda: all(s in TERMINAL for s in statuses(store).values()))

        assert [job.id for job in factory.worker.jobs] == queued
        assert [statuses(store)[job_id] for job_id in queued] == ["reported"] * 3
    finally:
        if factory.worker:
            factory.worker.release.set()
        runtime.stop()


def test_a_second_start_for_busy_work_is_fenced_without_a_duplicate_job(settings, store, tmp_path):
    configuration, package, _request = manual_qualification_fixture(settings, tmp_path)
    factory = FixtureExecutionFactory(blocked=True)
    runtime = _runtime(configuration, package, factory)
    try:
        runtime.start()
        _enable(runtime)
        first = runtime.controls.apply("start", RESOURCES[0], key="busy-first", actor=local_actor())
        with pytest.raises(Exception) as refused:
            runtime.controls.apply("start", RESOURCES[0], key="busy-second", actor=local_actor())
        assert getattr(refused.value, "code", "") == "target_busy"
        assert [job["id"] for job in store.status()["jobs"]] == [first.body["job_id"]]
    finally:
        if factory.worker:
            factory.worker.release.set()
        runtime.stop()


def test_canceling_queued_work_retains_its_report_and_never_executes(settings, store, tmp_path):
    configuration, package, _request = manual_qualification_fixture(settings, tmp_path)
    factory = FixtureExecutionFactory(blocked=True)
    runtime = _runtime(configuration, package, factory)
    try:
        runtime.start()
        _enable(runtime)
        running = runtime.controls.apply("start", RESOURCES[0], key="cancel-running", actor=local_actor())
        queued = runtime.controls.apply("start", RESOURCES[1], key="cancel-queued", actor=local_actor())

        reply = runtime.controls.apply(
            "cancel", {"job_id": queued.body["job_id"]}, key="cancel-request", actor=local_actor()
        )
        assert reply.body["result"]["effect"] == "cancellation_requested"
        report = store.report(queued.body["job_id"])
        assert report is not None
        assert report["outcome"] == "canceled"
        assert "agent" in report["reason"]

        factory.worker.release.set()
        assert wait_until(lambda: statuses(store)[running.body["job_id"]] in TERMINAL)

        assert statuses(store)[queued.body["job_id"]] == "canceled"
        assert queued.body["job_id"] not in {job.id for job in factory.worker.jobs}
    finally:
        if factory.worker:
            factory.worker.release.set()
        runtime.stop()


def test_restart_keeps_queued_work_paused_and_requires_review_before_enable(
    settings, store, tmp_path
):
    configuration, package, _request = manual_qualification_fixture(settings, tmp_path)
    factory = FixtureExecutionFactory(blocked=True)
    first = _runtime(configuration, package, factory)
    try:
        first.start()
        _enable(first)
        done = first.controls.apply("start", RESOURCES[0], key="restart-done", actor=local_actor())
        assert factory.worker.entered.wait(5)  # the single worker has claimed the first job
        paused = first.controls.apply("start", RESOURCES[2], key="restart-paused", actor=local_actor())

        first.begin_shutdown()  # stop claiming; admitted work reaches its boundary
        factory.worker.release.set()
        assert wait_until(lambda: statuses(store)[done.body["job_id"]] in TERMINAL)
    finally:
        first.stop()

    assert statuses(store)[paused.body["job_id"]] == "queued"

    second = _runtime(configuration, package, FixtureExecutionFactory())
    try:
        second.start()
        snapshot = second.automation.snapshot()
        assert snapshot["state"] == "held"
        assert snapshot["historical_backlog"] >= 1
        assert statuses(store)[paused.body["job_id"]] == "queued"

        request = request_enable(second)
        second.process_owner_requests()

        status = second.automation.request_status(request)
        assert status["state"] == "rejected"
        assert status["reason_code"] == "backlog_review_required"
        assert statuses(store)[paused.body["job_id"]] == "queued"
    finally:
        second.stop()


def test_interrupted_running_work_is_never_auto_resumed_and_needs_explicit_recovery(
    settings, store, tmp_path
):
    configuration, package, _request = manual_qualification_fixture(settings, tmp_path)
    interrupted = historical_job(store, status="running", kind="issue_fix", iid=88)

    runtime = _runtime(configuration, package, FixtureExecutionFactory())
    try:
        runtime.start()
        assert runtime.automation.snapshot()["reconciliation_required"] is True
        assert statuses(store)[interrupted] == "running"  # not silently terminated or replayed

        request = request_enable(runtime)
        runtime.process_owner_requests()
        status = runtime.automation.request_status(request)
        assert status["state"] == "rejected"
        assert status["reason_code"] == "reconciliation_required"
        assert statuses(store)[interrupted] == "running"
    finally:
        runtime.stop()

    result = store.automation.recover("job", interrupted, approval_ref="interrupted-review")

    assert result["state"] == "needs_human"
    assert result["requires_reconciliation"] is True
    assert statuses(store)[interrupted] == "needs_human"
    assert store.report(interrupted)["requires_human_review"] is True
