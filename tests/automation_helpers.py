"""Owned source-stage data/effect adapters, never operational configuration."""

import fcntl
import json
import threading
from contextlib import contextmanager

from autofix.models import Event, Identity


@contextmanager
def active_store(store, *, project=123):
    """Test-only: hold state ownership and admit a permissive fixture scope.

    Store-mechanics tests exercise enqueue/claim directly, so they need the runtime
    owner present and an enabled, permissive scope. Production admission semantics
    (grant coverage, webhooks, holds) are still proven by the Runtime-based suites.
    """
    from model_selection_helpers import seed_model_catalog

    seed_model_catalog(store)
    lock = (store.path.parent / "service.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        store.automation.begin_runtime(
            release_id="a" * 64, config_digest="b" * 64, policy_digest="c" * 64
        )
        scope = {
            "projects": [project],
            "events": ["mr_fix", "mr_success", "issue_fix"],
            "intake_sources": ["manual", "webhook"],
            "target_classes": [
                "pipeline_repair",
                "pipeline_report",
                "issue_new",
                "issue_existing",
            ],
        }
        with store.transaction() as connection:
            connection.execute(
                "UPDATE automation_state SET enabled=1,authorization_id='fixture-enable',"
                "reason_code='fixture_active',scope=? WHERE singleton=1",
                (json.dumps(scope),),
            )
        yield store
    finally:
        lock.close()


RELEASE = "a" * 64
POLICY = "b" * 64


def fixture_qualification(request):
    from autofix.automation import ActivationGrant

    return ActivationGrant(
        runtime_id=request["runtime_id"],
        release_id=request["release_id"],
        config_digest=request["config_digest"],
        policy_digest=request["policy_digest"],
        automation_owner_id=7,
        projects=(123,),
        events=("issue_fix", "mr_fix", "mr_success"),
        intake_sources=("manual", "webhook"),
        target_classes=("pipeline_repair", "pipeline_report", "issue_new", "issue_existing"),
        worker_controlled=True,
    )


class FixtureAPI:
    def mr(self, project, iid):
        return {
            "iid": iid,
            "project_id": project,
            "state": "opened",
            "author": {"id": 7},
            "source_project_id": project,
            "source_branch": "fix/example",
        }

    def issue(self, project, iid):
        return {
            "iid": iid,
            "project_id": project,
            "state": "opened",
            "assignees": [{"id": 7}],
            "labels": ["ready-for-agent"],
            "issue_type": "issue",
        }

    def mr_pipelines(self, project, iid):
        return [{"id": 900, "status": "failed", "sha": "c" * 40}]

    def failed_jobs(self, project, pipeline_id):
        return {
            "jobs": [
                {
                    "name": "banter:verify",
                    "status": "failed",
                    "allow_failure": False,
                    "failure_reason": None,
                }
            ],
            "bridges": [],
        }


class FixtureRuns:
    def close(self):
        pass


class FixtureWorker:
    def __init__(self, store, *, blocked=False):
        self.store = store
        self.jobs = []
        self.entered = threading.Event()
        self.release = threading.Event()
        if not blocked:
            self.release.set()

    def process(self, job, slot, **_):
        self.jobs.append(job)
        self.entered.set()
        if not self.release.wait(5):
            raise AssertionError("Owned fixture worker did not reach its allowed safe boundary")
        self.store.finish(job, "reported", {"reason": "Synthetic source-stage observation only"})


class FixtureExecutionFactory:
    def __init__(self, *, blocked=False, api=None):
        self.blocked = blocked
        self.api = api or FixtureAPI()
        self.calls = 0
        self.worker = None

    def __call__(self, settings, store, stop, automation):
        from autofix.runtime import ExecutionAdapters

        self.calls += 1
        self.worker = FixtureWorker(store, blocked=self.blocked)
        return ExecutionAdapters(self.api, Identity(7, "fixture-owner"), FixtureRuns(), self.worker)


def request_fixture_enable(runtime, automation=None):
    snapshot = runtime.automation.snapshot()
    return (automation or runtime.automation).request_enable(
        runtime_id=snapshot["runtime_id"],
        release_id=RELEASE,
        config_digest=snapshot["config_digest"],
        policy_digest=POLICY,
        readiness_ref="fixture-readiness-evidence",
        reconciliation_ref="fixture-reconciliation-evidence",
    )


def historical_job(store, *, iid=10, status="queued", kind="issue_fix", pipeline_id=0):
    event = Event(kind, 123, iid, pipeline_id=pipeline_id)
    with store.transaction() as connection:
        cursor = connection.execute(
            "INSERT INTO jobs(dedupe_key,resource,kind,event,status,created,started) "
            "VALUES (?,?,?,?,?,1,?)",
            (
                f"historical:{event.resource}",
                event.resource,
                kind,
                json.dumps(event.to_dict()),
                status,
                2 if status == "running" else None,
            ),
        )
        return cursor.lastrowid
