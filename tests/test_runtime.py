import threading
import time
from dataclasses import replace

import pytest

from autofix.models import Event, Identity
from autofix.runtime import Runtime


def test_failed_second_service_never_cleans_up_first_services_jobs(settings, store, monkeypatch):
    runtime = Runtime(settings, offline=True)

    def forbidden_cleanup():
        raise AssertionError("A service without the lock must not inspect or kill other jobs")

    monkeypatch.setattr(runtime.store, "running_jobs", forbidden_cleanup)
    runtime.stop()
    assert runtime.stop_event.is_set()


@pytest.mark.skip(reason="Legacy one-shot/lock path; manual V1 uses the serial queue.")
def test_shutdown_keeps_lock_until_worker_finalization_exits(settings, monkeypatch):
    runtime = Runtime(settings, offline=True)
    entered, release = threading.Event(), threading.Event()

    def delayed_process(_job, _slot):
        entered.set()
        release.wait(timeout=5)

    monkeypatch.setattr(runtime.worker, "process", delayed_process)
    runtime.store.enqueue(Event("issue_fix", 123, 10), "one")
    runtime.start()
    assert entered.wait(timeout=3)
    stopped = threading.Thread(target=runtime.stop)
    stopped.start()
    time.sleep(0.05)
    second = Runtime(settings, offline=True)
    try:
        with pytest.raises(RuntimeError, match="owns this state"):
            second.start()
        assert stopped.is_alive()
    finally:
        second.stop()
        release.set()
        stopped.join(timeout=5)
    assert not stopped.is_alive()


@pytest.mark.skip(reason="Legacy one-shot path; manual V1 uses the serial queue.")
def test_once_refuses_running_records_without_recovering_or_queueing_other_work(settings, store):
    store.enqueue(Event("mr_fix", 123, 46, 901, branch="other"), "old")
    store.claim()
    runtime = Runtime(settings, offline=True)
    with pytest.raises(RuntimeError, match="running records"):
        runtime.run_once(
            Event("mr_fix", 123, 45, 900, branch="fix/example"), "manual:mr:123:45:one"
        )
    assert [(row["resource"], row["status"]) for row in store.status()["jobs"]] == [
        ("mr:123:46", "running")
    ]


@pytest.mark.skip(reason="Legacy one-shot path; manual V1 uses the serial queue.")
def test_once_cannot_bypass_a_running_service_lock(settings, monkeypatch):
    first = Runtime(settings, offline=True)
    first.start()
    second = Runtime(settings, offline=True)
    try:
        with pytest.raises(RuntimeError, match="owns this state"):
            second.run_once(Event("mr_fix", 123, 45, 900), "manual:mr:123:45:one")
        assert second.store.status()["jobs"] == []
    finally:
        second.stop()
        first.stop()


@pytest.mark.skip(reason="Legacy one-shot path; manual V1 uses the serial queue.")
def test_once_memory_admission_failure_does_not_queue_or_spend_budget(settings, store, monkeypatch):
    class IdentityAPI:
        def identity(self):
            return Identity(7, "owner")

    monkeypatch.setattr("autofix.runtime.GitLab", lambda *_: IdentityAPI())
    monkeypatch.setattr("autofix.runtime.available_memory_mb", lambda: 0)
    runtime = Runtime(replace(settings, dry_run=False))
    with pytest.raises(RuntimeError, match="RAM admission"):
        runtime.run_once(Event("mr_fix", 123, 45, 900), "manual:mr:123:45:one")
    assert store.status()["jobs"] == [] and store.status()["attempts"] == {}


@pytest.mark.skip(reason="Legacy one-shot path; manual V1 uses the serial queue.")
def test_live_once_requires_managed_profile_before_launch_or_attempt_charge(
    settings, store, monkeypatch
):
    from test_worker import API

    class IdentityAPI(API):
        def identity(self):
            return Identity(7, "owner")

    monkeypatch.setattr("autofix.runtime.GitLab", lambda *_: IdentityAPI())
    monkeypatch.setattr("autofix.runtime.available_memory_mb", lambda: 10000)
    runtime = Runtime(replace(settings, dry_run=False))
    report = runtime.run_once(
        Event("mr_fix", 123, 45, 900, "source", "fix/example"), "manual:mr:123:45:one"
    )
    assert report["outcome"] == "needs_human"
    assert "operator-approved repair profile" in report["reason"]
    assert store.status()["attempts"] == {}
