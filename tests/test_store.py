import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from automation_helpers import active_store

from autofix.models import Event
from autofix.store import Store
from autofix.targets import ExecutionTarget


@pytest.fixture
def store(store):
    with active_store(store) as active:
        yield active


def test_pending_pipeline_coalesces_and_claim_survives_restart(store):
    event = Event("mr_fix", 123, 45, 900, branch="fix/example")
    assert store.enqueue_pipeline(event)
    assert not store.enqueue_pipeline(event)
    job = store.claim()
    assert store.claim_pipeline(job)
    assert not Store(store.path).enqueue_pipeline(event)


def test_pipeline_claim_is_atomic_even_for_different_statuses(store):
    event = Event("mr_fix", 123, 45, 900)
    assert store.enqueue_pipeline(event)
    job = store.claim()
    with ThreadPoolExecutor(max_workers=8) as pool:
        claims = list(pool.map(store.claim_pipeline, [job] * 8))
    assert sum(claims) == 1
    assert not store.enqueue_pipeline(Event("mr_success", 123, 45, 900))


def test_skipped_running_jobs_leave_pipeline_unclaimed(store):
    event = Event("mr_fix", 123, 45, 900)
    store.enqueue_pipeline(event)
    store.finish(store.claim(), "skipped", "Individual jobs still running")
    assert not store.pipeline_claimed(123, 900)
    assert store.enqueue_pipeline(event)


def test_same_resource_or_branch_never_runs_concurrently(store):
    events = [
        Event("issue_fix", 123, 10, branch="fix/issue-10"),
        Event("mr_fix", 123, 45, 900, branch="fix/issue-10"),
        Event("mr_fix", 123, 46, 901, branch="another"),
    ]
    for i, event in enumerate(events):
        store.enqueue(event, str(i))
    with ThreadPoolExecutor(max_workers=3) as pool:
        claims = list(pool.map(lambda _: store.claim(), range(3)))
    assert sum(job is not None for job in claims) == 2
    assert 46 in {job.event.iid for job in claims if job}


def test_exact_manual_claim_never_drains_an_older_or_fallback_job(store):
    store.enqueue(Event("mr_fix", 123, 46, 901, branch="other"), "webhook:other")
    store.enqueue(Event("mr_fix", 123, 45, 900, branch="fix/example"), "manual:mr:123:45:one")
    selected = store.claim(key="manual:mr:123:45:one")
    assert selected.event.iid == 45
    assert store.claim(key="manual:missing") is None
    jobs = store.status()["jobs"]
    assert [(item["resource"], item["status"]) for item in jobs] == [
        ("mr:123:45", "running"),
        ("mr:123:46", "queued"),
    ]


def test_resolved_branch_conflict_requeues_without_parallel_run(store):
    store.enqueue(Event("mr_fix", 123, 45, 900, branch="actual"), "one")
    store.enqueue(Event("issue_fix", 123, 10, branch="guessed"), "two")
    store.claim()
    second = store.claim()
    resolved = ExecutionTarget(123, "actual", "main", "issue_existing", mr_iid=45)
    assert not store.bind_target(second, resolved)
    assert store.claim() is None


def test_three_attempt_budget_survives_restart(store):
    assert [store.reserve_attempt("mr:123:45", 3) for _ in range(3)] == [1, 2, 3]
    assert Store(store.path).reserve_attempt("mr:123:45", 3) is None


def test_issue_transition_not_ordinary_update(store):
    event = Event("issue_fix", 123, 10)
    assert not store.observe_issue(event, ready=True)
    assert not store.observe_issue(event, ready=False)
    assert store.observe_issue(event, ready=True, transition=True, delivery_key="readd")
    assert not store.observe_issue(event, ready=True, transition=True, delivery_key="readd")


def test_stale_or_duplicate_timestamp_does_not_create_cycle(store):
    event = Event("issue_fix", 123, 10)
    date = "2026-10-25T11:00:00+00:00"
    assert store.observe_issue(event, ready=True, transition=True, updated_at=date)
    assert not store.observe_issue(event, ready=True, transition=True, updated_at=date)
    assert not store.observe_issue(
        event, ready=True, transition=True, updated_at="2026-10-25T10:00:00+00:00"
    )


def test_report_is_durable_and_written_to_private_artifact(store):
    store.enqueue(Event("mr_fix", 123, 45, 900), "one")
    job = store.claim()
    store.finish(job, "published", {"root_cause": "bug", "attempted_solutions": ["fixed check"]})
    reopened = Store(store.path)
    report = reopened.report(job.id)
    assert report["root_cause"] == "bug"
    assert report["outcome"] == "published"
    path = store.path.parent / "reports" / f"job-{job.id}.json"
    assert json.loads(path.read_text()) == report
    assert path.stat().st_mode & 0o777 == 0o600


def test_recovery_does_not_restart_interrupted_agent(store):
    store.enqueue(Event("mr_fix", 123, 45, 900), "one")
    job = store.claim()
    store.claim_pipeline(job)
    store.recover()
    assert store.claim() is None
    assert store.report(job.id)["outcome"] == "needs_human"
    assert store.pipeline_claimed(123, 900)


def test_cancel_queued_work_never_launches(store):
    store.enqueue(Event("issue_fix", 123, 10), "one")
    job_id = store.status()["jobs"][0]["id"]
    assert store.request_cancel(job_id)
    assert store.claim() is None
    assert store.report(job_id)["outcome"] == "canceled"


def test_running_cancellation_wins_over_report_completion(store):
    store.enqueue(Event("issue_fix", 123, 10), "one")
    job = store.claim()
    store.request_cancel(job.id)
    store.finish(job, "published", {"publication": {"verified": True}})
    assert store.report(job.id)["outcome"] == "canceled"
    assert store.report(job.id)["publication"]["verified"]
