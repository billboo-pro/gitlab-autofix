"""Owned source-stage data/effect adapters, never operational configuration."""

import json
import threading

from autofix.models import Event, Identity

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
        return {"iid": iid, "source_branch": "fix/example"}

    def mr_pipelines(self, project, iid):
        return [{"id": 900, "status": "failed", "sha": "c" * 40}]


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
