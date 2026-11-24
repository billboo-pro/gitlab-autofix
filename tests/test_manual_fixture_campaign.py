"""Step 8 no-model campaign: remaining negative/authority fixtures for manual V1."""

import threading
import time

import pytest
from general_automation_helpers import claim_manual
from test_general_automation_worker import FixtureGitLab
from test_manual_worker_wiring import manual_worker

from autofix.controls import OperatorControls, local_actor
from autofix.processes import Supervisor, tagged_pids


def test_stale_mr_head_is_review_required_without_a_push(settings, store, tmp_path):
    class AdvancedHead(FixtureGitLab):
        def pipeline_covers_head(self, project, pipeline, head):
            return False

    with manual_worker(
        settings, store, tmp_path, kind="pipeline_repair", api_factory=AdvancedHead
    ) as fixture:
        job = claim_manual(fixture, key="stale-head")
        fixture.worker.process(job, 1)
        report = store.report(job.id)

        assert report["outcome"] == "needs_human"
        assert report["publication"]["verified"] is False
        assert fixture.api.branch(123, "fix/example")["commit"]["id"] == fixture.api.initial


def test_second_operator_cannot_replay_the_first_operators_intent(settings, store, tmp_path):
    with manual_worker(settings, store, tmp_path, kind="pipeline_repair") as fixture:
        controls = OperatorControls(fixture.settings, store, fixture.api)
        resource = {"project_id": 123, "resource_type": "merge_request", "resource_iid": 45}
        first = controls.apply("start", resource, key="shared-key", actor=local_actor())

        with pytest.raises(Exception) as refused:
            controls.apply(
                "start",
                resource,
                key="shared-key",
                actor={
                    "kind": "local_cli",
                    "id": "different-operator",
                    "label": "Different operator",
                },
            )

        assert getattr(refused.value, "code", "") == "idempotency_actor_conflict"
        assert [job["id"] for job in store.status()["jobs"]] == [first.body["job_id"]]


def test_operator_cancellation_terminates_owned_native_children(tmp_path):
    marker = "autofix-" + "c" * 32
    stop = threading.Event()
    threading.Thread(target=lambda: (time.sleep(0.2), stop.set()), daemon=True).start()

    result = Supervisor("off", 0).run(
        ["sleep", "30"],
        cwd=tmp_path,
        env={"PATH": "/usr/bin:/bin"},
        marker=marker,
        stop=stop,
        log_path=tmp_path / "cancel.log",
        log_limit=1024,
    )

    assert result.cancelled is True
    assert result.timed_out is False
    assert tagged_pids(marker) == []
