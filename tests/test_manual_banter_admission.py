"""Manual Banter V1: manual-only admission, Banter-only scope, failed-MR gate."""

import hashlib
import json
import os
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest
from automation_helpers import FixtureExecutionFactory
from model_selection_helpers import seed_model_catalog
from test_release_artifacts import backend_artifacts, frontend_artifacts, owned_directory

from autofix.automation import ActivationGrant, AutomationError, configuration_digest
from autofix.automation_policies import StandingAutomationPolicies
from autofix.controls import local_actor
from autofix.model_selection import selection_policy
from autofix.models import Identity, Project
from autofix.release_manifest import ReleaseManifest, artifact_inventory, release_configuration
from autofix.release_qualification import ManualBanterQualification
from autofix.runtime import Runtime
from autofix.store import Store

MODEL = "litellm/tencent-kimi-k3.1-pro"


def write_owned(path, value):
    path.write_text(json.dumps(value))
    path.chmod(0o600)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _rule(rule_id, events, targets):
    return {
        "id": rule_id,
        "intake_sources": ["manual"],
        "event_classes": events,
        "target_classes": targets,
        "target_branches": ["main"],
        "source_branches": ["fix/*"],
        "scope": "Owned unit-tested Banter changes only",
        "allowed_changes": ["source.ts"],
        "checks": [{"kind": "unit", "path": "source.test.ts", "minimum_cases": 8, "create": False}],
        "human_gates": [],
        "delivery": "worker_non_force_mr",
    }


MANUAL_RULES = [
    _rule("issue-repair", ["issue_fix"], ["issue_new", "issue_existing"]),
    _rule("mr-repair", ["mr_fix"], ["pipeline_repair"]),
]


def manual_qualification_fixture(settings, tmp_path, *, rules=None, projects=None, policies=None):
    root = Path(__file__).resolve().parents[1]
    release = owned_directory(tmp_path / "release")
    contract = (root / "docs/v2-monitoring-openapi.json").read_bytes()
    policy_schema = (root / "docs/standing-automation-policy-v1.schema.json").read_bytes()
    prompts = {
        name: (root / "prompts" / name).read_bytes()
        for name in ("issue_fix.md", "mr_fix.md", "pipeline_report.md", "verification.md")
    }
    version = "1.0.0-rc.3"
    for kind in ("primary", "fallback"):
        directory = owned_directory(release / kind)
        backend_artifacts(
            directory / "backend", contract, policy_schema, prompts, kind=kind, release_id=version
        )
        frontend_artifacts(
            directory / "frontend",
            hashlib.sha256(contract).hexdigest(),
            kind=kind,
            release_id=version,
        )
    manifest = ReleaseManifest(
        {
            "format_version": 1,
            "release_id": version,
            "repositories": {
                name: {
                    "commit": "c" * 40,
                    "tag": "v" + version,
                    "version": version,
                    "dirty": False,
                    "remote": "absent",
                }
                for name in ("backend", "frontend")
            },
            "toolchain": {"python": "3.12"},
            "configuration": release_configuration(),
            "policy": {"files": [], "absent": True},
            "primary": artifact_inventory(release / "primary"),
            "fallback": {**artifact_inventory(release / "fallback"), "compatible_schema": "v3"},
            "activation": False,
            "remote_publication": False,
        }
    )
    manifest.write(release / "manifest.json")
    package = owned_directory(tmp_path / "installed")
    wheel = next((release / "primary/backend").glob("*.whl"))
    with zipfile.ZipFile(wheel) as archive:
        for name in archive.namelist():
            if name.startswith("autofix/"):
                target = package / name.removeprefix("autofix/")
                target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                target.write_bytes(archive.read(name))
                target.chmod(0o600)
    configuration = replace(
        settings,
        user_id=7,
        dry_run=False,
        model=MODEL,
        max_agents=1,
        systemd_scope="on",
        vitest_workers=1,
        manual_banter=True,
        monitoring_enabled=True,
        monitoring_origins=("http://localhost:5173", "http://127.0.0.1:5173"),
        monitoring_frontend_dir=release / "primary/frontend",
        release_manifest_file=release / "manifest.json",
        **({"projects": projects} if projects is not None else {}),
    )
    seed_model_catalog(Store.upgrade(configuration.db_path))
    policies_dir = owned_directory(settings.state_dir / "automation-policies")
    selected_policies = policies or [
        (
            "banter.json",
            {
                "version": 1,
                "id": "banter-manual",
                "project_id": 123,
                "project_path": "team/service",
                "automation_owner_id": 7,
                "rules": rules if rules is not None else MANUAL_RULES,
            },
        )
    ]
    for name, data in selected_policies:
        write_owned(policies_dir / name, data)
    catalog = StandingAutomationPolicies.load(configuration, Identity(7, "owner"))
    binding = {
        "release_id": hashlib.sha256((release / "manifest.json").read_bytes()).hexdigest(),
        "config_digest": configuration_digest(configuration),
        "policy_digest": catalog.digest,
        "automation_owner_id": 7,
        "model": MODEL,
        "model_selection_policy": selection_policy(configuration),
    }
    evidence = owned_directory(settings.state_dir / "readiness")
    common = {"format_version": 1, **binding}
    write_owned(
        evidence / "ready.json",
        {
            **common,
            "kind": "manual-banter-readiness",
            "approved": True,
            "approved_by_uid": os.getuid(),
        },
    )
    write_owned(
        evidence / "reconciled.json",
        {
            **common,
            "kind": "manual-banter-reconciliation",
            "approved": True,
            "approved_by_uid": os.getuid(),
            "unresolved_effects": False,
            "historical_work_kept_held": True,
        },
    )
    request = {
        "runtime_id": "abb1ac0f-3dcb-457e-a9a2-8b1a977096e8",
        **binding,
        "readiness_ref": "ready",
        "reconciliation_ref": "reconciled",
    }
    return configuration, package, request


def test_manual_grant_requires_manual_only_issue_and_failed_mr_coverage(settings, tmp_path):
    configuration, package, request = manual_qualification_fixture(settings, tmp_path)

    grant = ManualBanterQualification(configuration, package_dir=package).qualify(request)

    assert grant.intake_sources == ("manual",)
    assert set(grant.events) == {"mr_fix", "issue_fix"}
    assert grant.pipeline_statuses == ("failed",)
    assert grant.pipeline_switch is False
    assert grant.failure_jobs == ()
    grant.validate(request)


def test_webhook_intake_source_is_refused(settings, tmp_path):
    rules = [_rule("issue-repair", ["issue_fix"], ["issue_new"])]
    rules[0]["intake_sources"] = ["webhook", "manual"]
    configuration, package, request = manual_qualification_fixture(settings, tmp_path, rules=rules)

    with pytest.raises(AutomationError) as refused:
        ManualBanterQualification(configuration, package_dir=package).qualify(request)

    assert refused.value.code == "manual_banter_policy_required"


def test_reporting_only_rule_is_not_admitted_as_manual_work(settings, tmp_path):
    rules = MANUAL_RULES + [_rule("mr-report", ["mr_success"], ["pipeline_report"])]
    rules[-1]["delivery"] = "none"
    rules[-1]["checks"] = []
    rules[-1]["allowed_changes"] = []
    configuration, package, request = manual_qualification_fixture(settings, tmp_path, rules=rules)

    with pytest.raises(AutomationError) as refused:
        ManualBanterQualification(configuration, package_dir=package).qualify(request)

    assert refused.value.code == "manual_banter_policy_required"


def test_grant_validator_accepts_mixed_manual_scope_but_rejects_reporting(settings):
    request = {
        "runtime_id": "abb1ac0f-3dcb-457e-a9a2-8b1a977096e8",
        "release_id": "a" * 64,
        "config_digest": "b" * 64,
        "policy_digest": "c" * 64,
    }
    mixed = ActivationGrant(
        runtime_id=request["runtime_id"],
        release_id=request["release_id"],
        config_digest=request["config_digest"],
        policy_digest=request["policy_digest"],
        automation_owner_id=7,
        projects=(123,),
        events=("issue_fix", "mr_fix"),
        intake_sources=("manual",),
        target_classes=("issue_existing", "issue_new", "pipeline_repair"),
        worker_controlled=True,
        pipeline_statuses=("failed",),
    )
    mixed.validate(request)

    reporting = replace(mixed, events=("mr_fix", "mr_success"))
    with pytest.raises(AutomationError) as refused:
        reporting.validate(request)
    assert refused.value.code == "invalid_authorization"


def _runtime(configuration, package, factory):
    qualification = ManualBanterQualification(configuration, package_dir=package)
    identities = qualification.identities()
    return Runtime(
        configuration,
        qualifier=qualification.qualify,
        release_id=identities["release_id"],
        policy_digest=identities["policy_digest"],
        execution_factory=factory,
        memory_available=lambda: 8192,
    )


def test_manual_mode_selects_manual_qualifier_by_default(settings, store, tmp_path):
    configuration, _package, _request = manual_qualification_fixture(settings, tmp_path)
    runtime = Runtime(
        configuration,
        execution_factory=FixtureExecutionFactory(),
        memory_available=lambda: 8192,
    )
    assert isinstance(runtime._release_qualification, ManualBanterQualification)


def _enable(runtime):
    snapshot = runtime.automation.snapshot()
    request_id = runtime.automation.request_enable(
        runtime_id=snapshot["runtime_id"],
        release_id=snapshot["release_id"],
        config_digest=snapshot["config_digest"],
        policy_digest=snapshot["policy_digest"],
        readiness_ref="ready",
        reconciliation_ref="reconciled",
    )
    runtime.process_owner_requests()
    assert runtime.automation.request_status(request_id)["state"] == "applied"
    return runtime.automation.snapshot()


def test_enabled_manual_runtime_admits_issue_and_refuses_webhook_and_foreign_project(
    settings, store, tmp_path, pipeline_payload, issue_payload
):
    configuration, package, _request = manual_qualification_fixture(settings, tmp_path)
    factory = FixtureExecutionFactory(blocked=True)
    runtime = _runtime(configuration, package, factory)
    try:
        runtime.start()
        assert _enable(runtime)["state"] == "enabled"

        # A webhook pipeline delivery is acknowledged and ignored: no job, no claim.
        queued, reason = runtime.intake.accept(pipeline_payload, "delivery-webhook")
        assert queued is False
        assert "manual-only" in reason
        assert store.status()["jobs"] == []

        # A webhook issue delivery is likewise ignored in manual-only mode.
        queued, _reason = runtime.intake.accept(issue_payload, "delivery-webhook-issue")
        assert queued is False
        assert store.status()["jobs"] == []

        # An operator Queue-fix for a ready issue admits exactly one job.
        reply = runtime.controls.apply(
            "start",
            {"project_id": 123, "resource_type": "issue", "resource_iid": 45},
            key="manual-issue-1",
            actor=local_actor(),
        )
        assert reply.status == 202
        jobs = store.status()["jobs"]
        assert [job["id"] for job in jobs] == [reply.body["job_id"]]

        # The project allowlist is server-side: an unlisted project is refused.
        with pytest.raises(Exception) as refused:
            runtime.controls.apply(
                "start",
                {"project_id": 9999, "resource_type": "issue", "resource_iid": 45},
                key="manual-foreign-1",
                actor=local_actor(),
            )
        assert getattr(refused.value, "code", "") == "project_not_allowed"

        # A webhook for the unlisted project is ignored too.
        foreign = json.loads(json.dumps(pipeline_payload))
        foreign["project"]["id"] = 9999
        assert runtime.intake.accept(foreign, "delivery-foreign")[0] is False
    finally:
        if factory.worker:
            factory.worker.release.set()
        runtime.stop()


def test_radar_7971_is_admitted_alongside_banter_and_unlisted_projects_are_refused(
    settings, store, tmp_path, pipeline_payload
):
    projects = {
        123: Project(123, "team/service"),
        7971: Project(7971, "devops/scripts/radar"),
    }
    policies = [
        (
            "banter.json",
            {
                "version": 1,
                "id": "banter-manual",
                "project_id": 123,
                "project_path": "team/service",
                "automation_owner_id": 7,
                "rules": MANUAL_RULES,
            },
        ),
        (
            "radar.json",
            {
                "version": 1,
                "id": "radar-manual",
                "project_id": 7971,
                "project_path": "devops/scripts/radar",
                "automation_owner_id": 7,
                "rules": MANUAL_RULES,
            },
        ),
    ]
    configuration, package, _request = manual_qualification_fixture(
        settings, tmp_path, projects=projects, policies=policies
    )
    factory = FixtureExecutionFactory(blocked=True)
    runtime = _runtime(configuration, package, factory)
    try:
        runtime.start()
        assert _enable(runtime)["state"] == "enabled"

        banter = runtime.controls.apply(
            "start",
            {"project_id": 123, "resource_type": "issue", "resource_iid": 45},
            key="banter-issue-1",
            actor=local_actor(),
        )
        assert banter.status == 202

        radar = runtime.controls.apply(
            "start",
            {"project_id": 7971, "resource_type": "issue", "resource_iid": 313},
            key="radar-issue-1",
            actor=local_actor(),
        )
        assert radar.status == 202
        assert {job["resource"] for job in store.status()["jobs"]} == {
            "issue:123:45",
            "issue:7971:313",
        }

        with pytest.raises(Exception) as refused:
            runtime.controls.apply(
                "start",
                {"project_id": 9999, "resource_type": "issue", "resource_iid": 1},
                key="unlisted-1",
                actor=local_actor(),
            )
        assert getattr(refused.value, "code", "") == "project_not_allowed"

        foreign = json.loads(json.dumps(pipeline_payload))
        foreign["project"]["id"] = 9999
        assert runtime.intake.accept(foreign, "delivery-unlisted")[0] is False
    finally:
        if factory.worker:
            factory.worker.release.set()
        runtime.stop()


def test_radar_policy_uses_its_own_owner_and_issue_label(settings, tmp_path):
    from autofix.config import project_issue_label, project_owner_id

    projects = {
        123: Project(123, "team/service"),
        7971: Project(
            7971,
            "devops/scripts/radar",
            automation_owner_id=2611,
            issue_label="radar-ready",
        ),
    }
    configured = replace(settings, user_id=7, projects=projects)
    radar_policy = {
        "version": 1,
        "id": "radar-manual",
        "project_id": 7971,
        "project_path": "devops/scripts/radar",
        "automation_owner_id": 2611,
        "rules": MANUAL_RULES,
    }
    policies = owned_directory(settings.state_dir / "automation-policies")
    write_owned(policies / "radar.json", radar_policy)

    catalog = StandingAutomationPolicies.load(configured, Identity(7, "fixture-owner"))

    assert project_owner_id(configured, 7971) == 2611
    assert project_owner_id(configured, 123) == 7
    assert project_issue_label(configured, 7971) == "radar-ready"
    assert project_issue_label(configured, 123) == "ready-for-agent"
    assert catalog.policies[0].owner_id == 2611


def test_manual_start_is_idempotent_and_duplicate_admits_one_job(settings, store, tmp_path):
    configuration, package, _request = manual_qualification_fixture(settings, tmp_path)
    factory = FixtureExecutionFactory(blocked=True)
    runtime = _runtime(configuration, package, factory)
    resource = {"project_id": 123, "resource_type": "issue", "resource_iid": 46}
    try:
        runtime.start()
        _enable(runtime)
        first = runtime.controls.apply("start", resource, key="dup-key", actor=local_actor())
        replay = runtime.controls.apply("start", resource, key="dup-key", actor=local_actor())
        assert replay.body["replayed"] is True
        assert replay.body["job_id"] == first.body["job_id"]
        assert len(store.status()["jobs"]) == 1
    finally:
        if factory.worker:
            factory.worker.release.set()
        runtime.stop()


def test_admission_rechecks_issue_readiness_and_mr_ownership(settings, store, tmp_path):
    configuration, package, _request = manual_qualification_fixture(settings, tmp_path)

    class RejectAPI:
        def issue(self, project, iid):
            return {
                "iid": iid,
                "project_id": project,
                "state": "opened",
                "assignees": [{"id": 999}],
                "labels": ["ready-for-agent"],
                "issue_type": "issue",
            }

        def mr(self, project, iid):
            return {
                "iid": iid,
                "project_id": project,
                "state": "opened",
                "author": {"id": 999},
                "source_project_id": project,
                "source_branch": "fix/example",
            }

        def mr_pipelines(self, project, iid):
            return [{"id": 900, "status": "failed", "sha": "d" * 40}]

    factory = FixtureExecutionFactory(blocked=True)
    runtime = _runtime(configuration, package, factory)
    try:
        runtime.start()
        _enable(runtime)
        runtime.controls.api = RejectAPI()

        with pytest.raises(Exception) as issue_refused:
            runtime.controls.apply(
                "start",
                {"project_id": 123, "resource_type": "issue", "resource_iid": 47},
                key="not-ready",
                actor=local_actor(),
            )
        assert getattr(issue_refused.value, "code", "") == "issue_not_ready"

        with pytest.raises(Exception) as mr_refused:
            runtime.controls.apply(
                "start",
                {"project_id": 123, "resource_type": "merge_request", "resource_iid": 68},
                key="not-owned",
                actor=local_actor(),
            )
        assert getattr(mr_refused.value, "code", "") == "mr_not_eligible"

        assert store.status()["jobs"] == []
    finally:
        if factory.worker:
            factory.worker.release.set()
        runtime.stop()


def test_canceled_or_green_mr_pipeline_is_not_admitted_for_repair(
    settings, store, tmp_path, pipeline_payload
):
    configuration, package, _request = manual_qualification_fixture(settings, tmp_path)

    class MrAPI:
        def __init__(self, status):
            self.status = status

        def mr(self, project, iid):
            return {
                "iid": iid,
                "project_id": project,
                "state": "opened",
                "author": {"id": 7},
                "source_project_id": project,
                "source_branch": "fix/example",
            }

        def mr_pipelines(self, project, iid):
            return [{"id": 900, "status": self.status, "sha": "d" * 40}]

    factory = FixtureExecutionFactory(blocked=True, api=MrAPI("canceled"))
    runtime = _runtime(configuration, package, factory)
    try:
        runtime.start()
        _enable(runtime)
        runtime.controls.api = MrAPI("canceled")
        with pytest.raises(Exception) as canceled:
            runtime.controls.apply(
                "start",
                {"project_id": 123, "resource_type": "merge_request", "resource_iid": 67},
                key="canceled-mr",
                actor=local_actor(),
            )
        assert getattr(canceled.value, "code", "") in {
            "policy_not_covered",
            "pipeline_repair_required",
        }
        assert store.status()["jobs"] == []

        runtime.controls.api = MrAPI("success")
        with pytest.raises(Exception) as green:
            runtime.controls.apply(
                "start",
                {"project_id": 123, "resource_type": "merge_request", "resource_iid": 67},
                key="green-mr",
                actor=local_actor(),
            )
        assert getattr(green.value, "code", "") in {
            "policy_not_covered",
            "pipeline_repair_required",
        }
    finally:
        if factory.worker:
            factory.worker.release.set()
        runtime.stop()


def test_manual_banter_qualification_supports_two_worker_slots_and_refuses_three(
    settings, store, tmp_path
):
    from dataclasses import replace

    from autofix.automation import configuration_digest

    two_slot_settings = replace(settings, max_agents=2)
    configuration, package, request = manual_qualification_fixture(two_slot_settings, tmp_path)
    configuration = replace(configuration, max_agents=2)
    digest = configuration_digest(configuration)
    for name in ("ready.json", "reconciled.json"):
        p = configuration.state_dir / "readiness" / name
        rec = json.loads(p.read_text())
        rec["config_digest"] = digest
        p.write_text(json.dumps(rec))
    request["config_digest"] = digest

    grant = ManualBanterQualification(configuration, package_dir=package).qualify(request)
    assert grant.projects == (123,)

    three_slot = replace(configuration, max_agents=3)
    request_three = {**request, "config_digest": configuration_digest(three_slot)}
    with pytest.raises(Exception) as refused_three:
        ManualBanterQualification(three_slot, package_dir=package).qualify(request_three)
    assert getattr(refused_three.value, "code", "") in {
        "unsupported_activation_mode",
        "evidence_identity_mismatch",
    }


def test_issue_new_attempt_budget_blocks_exhausted_relaunch_and_allows_explicit_reset(
    settings, store, tmp_path
):
    from general_automation_helpers import claim_manual, policy_worker

    from autofix.controls import OperatorControls
    from autofix.targets import ExecutionTarget

    limited = replace(settings, max_mr_attempts=2)
    with policy_worker(limited, store, tmp_path, kind="issue_new") as fixture:
        target = ExecutionTarget(
            123,
            "fix/issue-10",
            "main",
            "issue_new",
            base_branch_sha="a" * 40,
            source_branch_exists=False,
            issue_iid=10,
        )
        assert target.repair_resource == "issue:123:10"
        assert store.reserve_attempt("issue:123:10", 2) == 1
        assert store.reserve_attempt("issue:123:10", 2) == 2

        job = claim_manual(fixture, key="manual-exhausted-issue")
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["outcome"] == "needs_human"
        assert "Issue repair attempt budget exhausted" in report["reason"]
        assert store.status()["attempts"] == {"issue:123:10": 2}

        # Explicit operator reset clears the issue budget cleanly so a retry can proceed.
        controls = OperatorControls(limited, store)
        reset = controls.apply(
            "reset_budget",
            {"project_id": 123, "issue_iid": 10},
            key="reset-issue-10",
            actor=local_actor(),
        )
        assert reset.status == 200
        assert reset.body["result"]["effect"] == "budget_reset"
        assert reset.body["result"]["attempts_before"] == 2
        assert reset.body["result"]["attempts_after"] == 0
        assert store.status()["attempts"] == {}

        retry = claim_manual(fixture, key="manual-retried-issue")
        fixture.worker.process(retry, 1)
        retry_report = store.report(retry.id)
        assert retry_report["outcome"] == "published"
        assert store.status()["attempts"] == {"issue:123:10": 1}
