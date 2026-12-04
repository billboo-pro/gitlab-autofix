from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from general_automation_helpers import claim_manual, policy_worker
from test_general_automation_checks import Reporter
from test_general_automation_worker import Candidate, FixtureGitLab
from test_test_databases import Control, configured

from autofix.controls import OperatorControls, local_actor
from autofix.intake import Intake
from autofix.monitoring_types import APIError
from autofix.runtime import Runtime
from autofix.store import Store
from autofix.targets import TargetResolver
from autofix.test_databases import DatabaseError
from autofix.test_databases import TestDatabases as Fixtures
from autofix.workspaces import git, safe_environment


def test_unverified_agent_teardown_preserves_candidate_without_delivery(settings, store, tmp_path):
    class FailedTeardown:
        scoped = False

        def cleanup(self, *_):
            raise RuntimeError("Owned fixture agent teardown could not be verified")

    with policy_worker(settings, store, tmp_path, supervisor=FailedTeardown()) as fixture:
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["outcome"] == "needs_human"
        assert report["publication"]["verified"] is False
        assert fixture.api.branch(123, "fix/example")["commit"]["id"] == fixture.api.initial
        assert report["teardown"]["verified"] is False
        workspace = Path(report["workspace"])
        assert (workspace / "src/example.ts").read_text() == "owned prepared fixture\n"
        assert git(workspace, "rev-parse", "HEAD", env=safe_environment()) != fixture.api.initial
        assert store.automation.enabled() is False
        assert store.automation.snapshot()["reconciliation_required"] is True
        assert store.status()["attempts"] == {"mr:123:45": 1}
        assert store.pipeline_claimed(123, 900)


@pytest.mark.parametrize("kind", ["pipeline_repair", "issue_new", "issue_existing"])
def test_cancellation_after_preparation_keeps_candidate_claim_and_charged_budget(
    settings, store, tmp_path, kind
):
    class CancelPrepared(Candidate):
        def run(self, job, *args, **kwargs):
            result = super().run(job, *args, **kwargs)
            store.request_cancel(job.id)
            return result

    with policy_worker(
        settings, store, tmp_path, kind=kind, runner=CancelPrepared(settings)
    ) as fixture:
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["outcome"] == "canceled"
        assert report["agent_claim"]["outcome"] == "prepared"
        assert report["publication"]["verified"] is False
        workspace = Path(report["workspace"])
        assert (workspace / "src/example.ts").read_text() == "owned prepared fixture\n"
        assert git(workspace, "rev-parse", "HEAD", env=safe_environment()) != fixture.api.initial
        assert not fixture.api.created
        if kind == "issue_new":
            assert not fixture.api.branch_exists(123, "fix/issue-10")
            assert store.status()["attempts"] == {"issue:123:10": 1}
        else:
            assert fixture.api.branch(123, "fix/example")["commit"]["id"] == fixture.api.initial
            assert store.status()["attempts"] == {"mr:123:45": 1}
        if kind == "pipeline_repair":
            assert store.pipeline_claimed(123, 900)
            assert not store.enqueue_pipeline(job.event)
        assert store.claim() is None


def test_canceled_worker_check_retains_redacted_diagnostics_without_delivery(
    settings, store, tmp_path
):
    job_id = None

    class CancelCheck(Reporter):
        def run(self, command, **kwargs):
            result = super().run(command, **kwargs)
            if "--version" in command:
                return result
            report = Path(
                next(
                    value.split("=", 1)[1] for value in command if value.startswith("--outputFile=")
                )
            )
            report.write_text(
                report.read_text().replace(
                    '"success": true', '"diagnostic": "fixture-token", "success": true'
                )
            )
            store.request_cancel(job_id)
            return result

    with policy_worker(settings, store, tmp_path, check_supervisor=CancelCheck()) as fixture:
        job = claim_manual(fixture)
        job_id = job.id
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["outcome"] == "canceled"
        assert report["publication"]["verified"] is False
        assert fixture.api.branch(123, "fix/example")["commit"]["id"] == fixture.api.initial
        result = Path(report["worker_verification"]["artifact_directory"]) / "vitest-1.json"
        assert result.is_file()
        assert "fixture-token" not in result.read_text()
        assert "redacted" in result.read_text().lower()
        assert store.status()["attempts"] == {"mr:123:45": 1}
        assert store.pipeline_claimed(123, 900)


@pytest.mark.parametrize("kind", ["pipeline_repair", "issue_existing"])
def test_exhausted_mr_budget_refuses_policy_bound_coding_without_refund(
    settings, store, tmp_path, kind
):
    class NoCoding(Candidate):
        def run(self, *_args, **_kwargs):
            pytest.fail("Exhausted work must not reach an agent")

    with policy_worker(settings, store, tmp_path, kind=kind, runner=NoCoding(settings)) as fixture:
        for expected in (1, 2, 3):
            assert store.reserve_attempt("mr:123:45", 3) == expected
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["outcome"] == "needs_human"
        assert "budget exhausted" in report["reason"]
        assert report["publication"]["verified"] is False
        assert store.status()["attempts"] == {"mr:123:45": 3}
        assert fixture.api.branch(123, "fix/example")["commit"]["id"] == fixture.api.initial
        assert not fixture.api.created
        if kind == "pipeline_repair":
            assert store.pipeline_claimed(123, 900)
        else:
            assert report["event"]["iid"] == 10 and report["mr_iid"] == 45


def test_webhook_duplicates_keep_one_policy_bound_job_claim_and_attempt(
    settings, store, tmp_path, pipeline_payload
):
    with policy_worker(settings, store, tmp_path) as fixture:
        pipeline_payload["object_attributes"]["sha"] = fixture.api.initial
        intake = Intake(store, settings.projects, fixture.api.identity())
        assert intake.accept(pipeline_payload)[0] is True
        assert intake.accept(pipeline_payload)[0] is False
        assert len(store.status()["jobs"]) == 1
        job = store.claim()
        assert job is not None
        assert store.execution_intake(job.id) == "webhook"
        assert intake.accept(pipeline_payload)[0] is False
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["outcome"] == "published"
        assert intake.accept(pipeline_payload)[0] is False
        assert store.claim() is None
        assert store.report(job.id) == report
        assert store.status()["claimed_pipelines"] == 1
        assert store.status()["attempts"] == {"mr:123:45": 1}
        assert len(store.status()["jobs"]) == 1


def test_passing_checks_with_unverified_process_teardown_cannot_authorize_delivery(
    settings, store, tmp_path
):
    class FailedCheckTeardown(Reporter):
        def cleanup(self, *_):
            raise RuntimeError("Owned fixture check teardown could not be verified")

    with policy_worker(
        settings, store, tmp_path, check_supervisor=FailedCheckTeardown()
    ) as fixture:
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["outcome"] == "needs_human"
        assert report["publication"]["verified"] is False
        assert fixture.api.branch(123, "fix/example")["commit"]["id"] == fixture.api.initial
        assert store.automation.enabled() is False
        assert store.automation.snapshot()["reconciliation_required"] is True


def test_manual_replay_busy_and_terminal_races_preserve_original_work(settings, store, tmp_path):
    with policy_worker(settings, store, tmp_path) as fixture:
        controls = OperatorControls(fixture.settings, store, fixture.api)
        resource = {"project_id": 123, "resource_type": "merge_request", "resource_iid": 45}
        first = controls.apply("start", resource, key="fixture-request", actor=local_actor())
        replay = controls.apply("start", resource, key="fixture-request", actor=local_actor())
        assert replay.body["replayed"] is True
        assert replay.body["job_id"] == first.body["job_id"]
        with pytest.raises(APIError) as foreign:
            controls.apply(
                "start",
                resource,
                key="fixture-request",
                actor={
                    "kind": "local_cli",
                    "id": "fixture-other-principal",
                    "label": "Fixture other principal",
                },
            )
        assert foreign.value.code == "idempotency_actor_conflict"
        with pytest.raises(APIError) as busy:
            controls.apply("start", resource, key="fixture-new-request", actor=local_actor())
        assert busy.value.code == "target_busy"
        assert busy.value.related_job_ids == [first.body["job_id"]]
        job = store.claim()
        assert job.id == first.body["job_id"]
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        delivered = fixture.api.branch(123, "fix/example")["commit"]["id"]
        assert report["outcome"] == "published"
        with pytest.raises(APIError) as terminal:
            controls.apply(
                "cancel", {"job_id": job.id}, key="fixture-too-late", actor=local_actor()
            )
        assert terminal.value.code == "job_terminal"
        fixture.worker.process(job, 1)  # A late worker cannot rewrite a terminal report or act.
        store.automation.hold(store.automation.runtime_id)
        historical = controls.apply("start", resource, key="fixture-request", actor=local_actor())
        assert historical.body["replayed"] is True and historical.body["job_id"] == job.id
        assert store.report(job.id) == report
        assert fixture.api.branch(123, "fix/example")["commit"]["id"] == delivered
        assert store.status()["attempts"] == {"mr:123:45": 1}
        assert store.status()["claimed_pipelines"] == 1
        assert len(store.status()["jobs"]) == 1


@pytest.mark.parametrize("stage", ["queued", "claimed"])
def test_pre_launch_cancellation_never_charges_or_replays_work(settings, store, tmp_path, stage):
    with policy_worker(settings, store, tmp_path) as fixture:
        controls = OperatorControls(fixture.settings, store, fixture.api)
        started = controls.apply(
            "start",
            {
                "project_id": 123,
                "resource_type": "merge_request",
                "resource_iid": 45,
            },
            key="fixture-cancel-start",
            actor=local_actor(),
        )
        job_id = started.body["job_id"]
        job = store.claim() if stage == "claimed" else None
        canceled = controls.apply(
            "cancel", {"job_id": job_id}, key="fixture-cancel", actor=local_actor()
        )
        assert canceled.body["result"]["effect"] == "cancellation_requested"
        if job is not None:
            fixture.worker.process(job, 1)
        replay = controls.apply(
            "cancel", {"job_id": job_id}, key="fixture-cancel", actor=local_actor()
        )
        assert replay.body["replayed"] is True and replay.body["job_id"] == job_id
        assert store.report(job_id)["outcome"] == "canceled"
        assert store.claim() is None
        assert store.status()["attempts"] == {}
        assert not store.pipeline_claimed(123, 900)
        assert fixture.api.branch(123, "fix/example")["commit"]["id"] == fixture.api.initial


def test_interruption_and_held_restart_preserve_work_until_selected_recovery(
    settings, store, tmp_path
):
    workspaces = []

    class InterruptedCandidate(Candidate):
        def run(self, job, project, path, *args, **kwargs):
            super().run(job, project, path, *args, **kwargs)
            workspaces.append(path)
            raise KeyboardInterrupt("Owned fixture interruption after local preparation")

    with policy_worker(settings, store, tmp_path, runner=InterruptedCandidate(settings)) as fixture:
        job = claim_manual(fixture)
        assert store.enqueue(
            replace(fixture.event, iid=46, pipeline_id=901, branch="fix/queued"),
            "fixture-preserved-queue",
        )
        with pytest.raises(KeyboardInterrupt):
            fixture.worker.process(job, 1)
        marker = store.running_jobs()[0]["run_marker"]
        before = store.status()
        source = fixture.settings
        policy_digest = fixture.policies.digest
        assert store.report(job.id) == {}
        assert fixture.api.branch(123, "fix/example")["commit"]["id"] == fixture.api.initial
    runtime = Runtime(
        source, release_id="a" * 64, policy_digest=policy_digest, memory_available=lambda: 8192
    )
    try:
        runtime.start()
        assert runtime.automation.snapshot()["state"] == "held"
        assert runtime.automation.snapshot()["historical_backlog"] == 2
        assert runtime.automation.snapshot()["reconciliation_required"] is True
        assert runtime.store.claim() is None
        assert runtime.runs is None and runtime.worker is None
        assert store.status() == before
        assert (workspaces[0] / "src/example.ts").read_text() == "owned prepared fixture\n"
    finally:
        runtime.stop()
    recovered_markers = []
    recovery = Store(source.db_path).automation.recover(
        "job",
        job.id,
        approval_ref="fixture-selected-recovery",
        recover_processes=recovered_markers.append,
    )
    assert recovered_markers == [marker]
    assert recovery["requires_reconciliation"] is True
    assert store.report(job.id)["outcome"] == "needs_human"
    assert store.report(job.id)["unknown_effects"] is True
    assert store.status()["attempts"] == {"mr:123:45": 1}
    assert store.pipeline_claimed(123, 900)
    assert store.status()["queue"]["queued"] == 1
    assert (workspaces[0] / "src/example.ts").read_text() == "owned prepared fixture\n"
    assert store.claim() is None


@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_worker_uses_fresh_owned_check_lease_and_requires_teardown(
    settings, store, tmp_path, cleanup_fails
):
    class OwnedControl(Control):
        fail_teardown = cleanup_fails

        def drop(self, marker, owner):
            if self.fail_teardown and self.removed:
                raise DatabaseError("Owned fixture verification lease teardown failed")
            super().drop(marker, owner)

    control = OwnedControl()
    source = configured(settings)
    fixtures = Fixtures(source, control=control)

    class PgReporter(Reporter):
        def run(self, command, **kwargs):
            marker = kwargs["env"]["AUTOFIX_TEST_PG_LEASE"]
            assert len(control.removed) == 1  # Agent resources no longer exist.
            assert marker not in control.removed
            assert set(control.leases) == {marker}  # Only fresh worker-owned resources remain.
            assert source.test_postgres.password not in kwargs["env"].values()
            if command == ["pnpm", "migrate"]:
                return SimpleNamespace(returncode=0, peak_mb=0, cancelled=False)
            return super().run(command, **kwargs)

    checks = [
        {"kind": "pg", "path": "tests/repair.pg.test.ts", "minimum_cases": 2, "create": False}
    ]
    with policy_worker(
        source,
        store,
        tmp_path,
        checks=checks,
        test_databases=fixtures,
        check_supervisor=PgReporter(),
    ) as fixture:
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        if cleanup_fails:
            assert report["outcome"] == "needs_human"
            assert report["publication"]["verified"] is False
            assert report["worker_verification"]["fixture_teardown"] == "not verified"
            assert fixture.api.branch(123, "fix/example")["commit"]["id"] == fixture.api.initial
            assert store.automation.enabled() is False
            assert store.automation.snapshot()["reconciliation_required"] is True
            assert len(control.leases) == 1
            records = list((source.state_dir / "test-databases").glob("*.json"))
            assert len(records) == 1
            assert records[0].stat().st_mode & 0o077 == 0
            control.fail_teardown = False
            assert fixtures.recover() == []  # Explicit cleanup of the owned fixture only.
            assert store.automation.snapshot()["reconciliation_required"] is True
        else:
            assert report["outcome"] == "published"
            assert report["worker_verification"]["fixture_teardown"] == "verified"
            assert len(control.removed) == 2 and control.removed[0] != control.removed[1]
        assert not control.leases
        assert not list((source.state_dir / "test-databases").glob("*.json"))
        assert store.status()["attempts"] == {"mr:123:45": 1}
        assert store.pipeline_claimed(123, 900)


def test_late_cleanup_failure_keeps_already_observed_delivery_evidence(settings, store, tmp_path):
    class LateCleanupFailure:
        scoped = False

        def cleanup(self, *_):
            if fixture.api.branch(123, "fix/example")["commit"]["id"] != fixture.api.initial:
                raise RuntimeError("Owned fixture final cleanup failed after observed delivery")

    with policy_worker(settings, store, tmp_path, supervisor=LateCleanupFailure()) as fixture:
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["outcome"] == "needs_human"
        assert report["publication"]["verified"] is True
        assert (
            report["publication"]["commit"]
            == fixture.api.branch(123, "fix/example")["commit"]["id"]
        )
        assert report["teardown"]["verified"] is False
        assert store.status()["attempts"] == {"mr:123:45": 1}
        assert store.pipeline_claimed(123, 900)
        assert store.automation.snapshot()["reconciliation_required"] is True


@pytest.mark.parametrize("kind", ["issue_new", "issue_existing"])
def test_issue_redelivery_never_creates_another_job_branch_or_mr(
    settings, store, tmp_path, issue_payload, kind
):
    with policy_worker(settings, store, tmp_path, kind=kind) as fixture:
        intake = Intake(store, settings.projects, fixture.api.identity())
        assert intake.accept(issue_payload, "fixture-first-delivery")[0] is True
        assert intake.accept(issue_payload, "fixture-redelivery")[0] is False
        job = store.claim()
        assert job is not None
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["outcome"] == "published"
        assert intake.accept(issue_payload, "fixture-terminal-redelivery")[0] is False
        assert store.claim() is None
        assert store.report(job.id) == report
        assert len(store.status()["jobs"]) == 1
        assert len(fixture.api.created) == (1 if kind == "issue_new" else 0)
        assert store.status()["attempts"] == ({"issue:123:10": 1} if kind == "issue_new" else {"mr:123:45": 1})


def test_resolved_shared_branch_waits_without_charging_or_changing_request_ownership(
    settings, store, tmp_path
):
    with policy_worker(settings, store, tmp_path, kind="issue_existing") as fixture:
        first = claim_manual(fixture)
        target = (
            TargetResolver(fixture.api, fixture.api.identity())
            .resolve(first, fixture.settings.projects[123])
            .target
        )
        assert store.bind_target(first, target)
        second_event = replace(fixture.event, iid=11, branch="fix/issue-11")
        assert store.enqueue(second_event, "fixture-second-issue")
        second = store.claim(key="fixture-second-issue")
        assert second is not None
        fixture.worker.process(second, 2)
        assert store.status()["queue"] == {"queued": 1, "running": 1}
        assert store.status()["attempts"] == {}
        assert store.report(second.id) == {}
        assert store.claim(key="fixture-second-issue") is None
        store.request_cancel(first.id)
        fixture.worker.process(first, 1)
        assert store.report(first.id)["outcome"] == "canceled"
        released = store.claim(key="fixture-second-issue")
        assert released.id == second.id and released.event == second_event
        fixture.worker.process(released, 2)
        report = store.report(second.id)
        assert report["outcome"] == "published"
        assert report["event"]["iid"] == 11 and report["mr_iid"] == 45
        assert store.status()["attempts"] == {"mr:123:45": 1}
        assert not fixture.api.created


def test_cancellation_after_admitted_delivery_does_not_undo_observed_publication(
    settings, store, tmp_path
):
    job_id = None

    class CancelAfterDelivery(FixtureGitLab):
        def branch(self, project, branch):
            observed = super().branch(project, branch)
            if branch == "fix/example" and observed["commit"]["id"] != self.initial:
                store.request_cancel(job_id)
            return observed

    with policy_worker(settings, store, tmp_path, api_factory=CancelAfterDelivery) as fixture:
        job = claim_manual(fixture)
        job_id = job.id
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["outcome"] == "canceled"
        assert report["publication"]["verified"] is True
        assert report["publication"]["commit"] != fixture.api.initial
        assert (
            report["publication"]["commit"]
            == fixture.api.branch(123, "fix/example")["commit"]["id"]
        )
        assert store.status()["attempts"] == {"mr:123:45": 1}
        assert store.pipeline_claimed(123, 900)
        assert store.automation.enabled() is True
        assert store.automation.snapshot()["reconciliation_required"] is False
