import hashlib
import json
import os
import zipfile
from dataclasses import replace
from pathlib import Path
from threading import Event as StopSignal
from types import SimpleNamespace

import pytest
from automation_helpers import FixtureExecutionFactory
from model_selection_helpers import seed_model_catalog
from test_release_artifacts import backend_artifacts, frontend_artifacts, owned_directory

from autofix.automation import AutomationError, configuration_digest
from autofix.automation_policies import StandingAutomationPolicies
from autofix.controls import OperatorControls, local_actor
from autofix.model_selection import selection_policy
from autofix.models import AgentResult, Event, Identity
from autofix.publication import PublicationVerifier
from autofix.release_manifest import ReleaseManifest, artifact_inventory, release_configuration
from autofix.release_qualification import MRReleaseQualification
from autofix.runtime import Runtime
from autofix.store import Store
from autofix.targets import ExecutionTarget

MODEL = "litellm/tencent-kimi-k3.1-pro"


def write_owned(path, value):
    path.write_text(json.dumps(value))
    path.chmod(0o600)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def arm_runtime_pipeline(runtime, key="explicit-test-arm"):
    state = runtime.automation.pipeline_snapshot()
    return OperatorControls(runtime.settings, runtime.store).apply(
        "pipeline_switch",
        {"runtime_id": state["runtime_id"], "epoch": state["epoch"], "enabled": True},
        key=key,
        actor=local_actor(),
    )


def qualification_fixture(settings, tmp_path):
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
        monitoring_enabled=True,
        monitoring_origins=("http://localhost:5173", "http://127.0.0.1:5173"),
        monitoring_frontend_dir=release / "primary/frontend",
        release_manifest_file=release / "manifest.json",
    )
    seed_model_catalog(Store.upgrade(configuration.db_path))
    policies = owned_directory(settings.state_dir / "automation-policies")
    write_owned(
        policies / "project.json",
        {
            "version": 1,
            "id": "mr-only",
            "project_id": 123,
            "project_path": "team/service",
            "automation_owner_id": 7,
            "rules": [
                {
                    "id": "unit-repair",
                    "intake_sources": ["webhook", "manual"],
                    "event_classes": ["mr_fix"],
                    "target_classes": ["pipeline_repair"],
                    "target_branches": ["main"],
                    "source_branches": ["fix/*"],
                    "scope": "Owned unit-tested code repairs only",
                    "allowed_changes": ["source.ts"],
                    "checks": [
                        {
                            "kind": "unit",
                            "path": "source.test.ts",
                            "minimum_cases": 8,
                            "create": False,
                        }
                    ],
                    "human_gates": [],
                    "delivery": "worker_non_force_mr",
                }
            ],
        },
    )
    catalog = StandingAutomationPolicies.load(configuration, Identity(7, "owner"))
    release_hash = hashlib.sha256((release / "manifest.json").read_bytes()).hexdigest()
    binding = {
        "release_id": release_hash,
        "config_digest": configuration_digest(configuration),
        "policy_digest": catalog.digest,
        "automation_owner_id": 7,
        "model": MODEL,
        "model_selection_policy": selection_policy(configuration),
    }
    evidence = owned_directory(settings.state_dir / "readiness")
    common = {"format_version": 1, **binding}
    case = {
        **common,
        "kind": "mr-pipeline-qualification",
        "project_id": 123,
        "policy_id": "mr-only",
        "rule_id": "unit-repair",
        "mr_iid": 45,
        "source_branch": "fix/example",
        "target_branch": "main",
        "source_sha": "d" * 40,
        "candidate_sha": "e" * 40,
        "pipeline_id_before": 900,
        "pipeline_id_after": 901,
        "pipeline_status_before": "failed",
        "pipeline_status_after": "success",
        "pipeline_source_sha_after": "e" * 40,
        "pipeline_current_after": True,
        "trigger_transport": "gitlab-webhook",
        "worker_controlled": True,
        "publication_verified": True,
        "cleanup_verified": True,
        "failure_jobs": ["unit-tests"],
        "checks": [
            {
                "kind": "unit",
                "path": "source.test.ts",
                "cases": 8,
                "skipped": 0,
                "exit_code": 0,
                "revision": "e" * 40,
                "passed": True,
            }
        ],
    }
    case_hash = write_owned(evidence / "case.json", case)
    model_hash = write_owned(
        evidence / "model.json",
        {
            **common,
            "kind": "mr-model-qualification",
            "metadata_verified": True,
            "native_verified": True,
            "tool_calling_verified": True,
            "input_price": 1.0,
            "output_price": 2.0,
            "usage_recorded": True,
        },
    )
    safety_hash = write_owned(
        evidence / "safety.json",
        {
            **common,
            "kind": "mr-safety-qualification",
            "excluded_events_refused": True,
            "duplicate_refused": True,
            "hold_restart_verified": True,
            "manual_retry_budget_preserved": True,
            "cancel_verified": True,
            "pipeline_switch_verified": True,
            "off_stops_work": True,
            "on_does_not_resume": True,
        },
    )
    write_owned(
        evidence / "approved.json",
        {
            **common,
            "kind": "mr-only-readiness",
            "approved": True,
            "approved_by_uid": os.getuid(),
            "cases": [{"path": "case.json", "sha256": case_hash}],
            "model_evidence": {"path": "model.json", "sha256": model_hash},
            "safety_evidence": {"path": "safety.json", "sha256": safety_hash},
        },
    )
    write_owned(
        evidence / "reconciled.json",
        {
            **common,
            "kind": "mr-reconciliation",
            "approved": True,
            "approved_by_uid": os.getuid(),
            "unresolved_effects": False,
            "historical_work_kept_held": True,
        },
    )
    request = {
        "runtime_id": "abb1ac0f-3dcb-457e-a9a2-8b1a977096e8",
        **binding,
        "readiness_ref": "approved",
        "reconciliation_ref": "reconciled",
    }
    return configuration, package, request, evidence


def test_bound_paired_release_and_owner_evidence_qualify_only_mr_failed_scope(settings, tmp_path):
    configuration, package, request, _evidence = qualification_fixture(settings, tmp_path)
    qualification = MRReleaseQualification(configuration, package_dir=package)

    grant = qualification.qualify(request)

    assert qualification.identities()["release_id"] == request["release_id"]
    assert grant.events == ("mr_fix",)
    assert grant.target_classes == ("pipeline_repair",)
    assert grant.pipeline_statuses == ("failed",)
    assert grant.automation_owner_id == 7
    assert grant.failure_jobs[0]["jobs"] == ["unit-tests"]
    grant.validate(request)


def test_default_runtime_binds_installed_identities_but_cannot_enable_unpackaged_source(
    settings, store, tmp_path
):
    configuration, _package, request, _evidence = qualification_fixture(settings, tmp_path)
    factory = FixtureExecutionFactory()
    runtime = Runtime(configuration, execution_factory=factory, memory_available=lambda: 8192)
    try:
        runtime.start()
        snapshot = runtime.automation.snapshot()
        assert snapshot["release_id"] == request["release_id"]
        assert snapshot["policy_digest"] == request["policy_digest"]
        request_id = runtime.automation.request_enable(
            runtime_id=snapshot["runtime_id"],
            release_id=snapshot["release_id"],
            config_digest=snapshot["config_digest"],
            policy_digest=snapshot["policy_digest"],
            readiness_ref="approved",
            reconciliation_ref="reconciled",
        )
        runtime.process_owner_requests()
        result = runtime.automation.request_status(request_id)

        assert result["state"] == "rejected"
        assert result["reason_code"] == "release_artifact_mismatch"
        assert runtime.automation.snapshot()["state"] == "held"
        assert factory.calls == 0
    finally:
        runtime.stop()


def test_manifest_without_tagged_paired_sources_is_not_an_activatable_release(settings, tmp_path):
    configuration, package, request, evidence = qualification_fixture(settings, tmp_path)
    path = configuration.release_manifest_file
    manifest = json.loads(path.read_text())
    del manifest["repositories"]
    release_hash = write_owned(path, manifest)
    request["release_id"] = release_hash
    for name in ("case.json", "model.json", "safety.json", "reconciled.json"):
        data = json.loads((evidence / name).read_text())
        data["release_id"] = release_hash
        write_owned(evidence / name, data)
    ready = json.loads((evidence / "approved.json").read_text())
    ready["release_id"] = release_hash
    for descriptor in [*ready["cases"], ready["model_evidence"], ready["safety_evidence"]]:
        descriptor["sha256"] = hashlib.sha256(
            (evidence / descriptor["path"]).read_bytes()
        ).hexdigest()
    write_owned(evidence / "approved.json", ready)

    with pytest.raises(AutomationError) as refused:
        MRReleaseQualification(configuration, package_dir=package).qualify(request)

    assert refused.value.code == "invalid_release_manifest"


def test_policy_change_during_adapter_preparation_fences_final_enable(settings, store, tmp_path):
    configuration, package, _request, _evidence = qualification_fixture(settings, tmp_path)
    qualification = MRReleaseQualification(configuration, package_dir=package)
    identities = qualification.identities()

    class ChangedFactory(FixtureExecutionFactory):
        def __call__(self, settings, store, stop, automation):
            adapters = super().__call__(settings, store, stop, automation)
            path = settings.state_dir / "automation-policies/project.json"
            policy = json.loads(path.read_text())
            policy["rules"][0]["scope"] = "Changed after qualification"
            write_owned(path, policy)
            return adapters

    factory = ChangedFactory()
    runtime = Runtime(
        configuration,
        release_id=identities["release_id"],
        policy_digest=identities["policy_digest"],
        qualifier=qualification.qualify,
        execution_factory=factory,
        memory_available=lambda: 8192,
    )
    try:
        runtime.start()
        snapshot = runtime.automation.snapshot()
        request_id = runtime.automation.request_enable(
            runtime_id=snapshot["runtime_id"],
            release_id=snapshot["release_id"],
            config_digest=snapshot["config_digest"],
            policy_digest=snapshot["policy_digest"],
            readiness_ref="approved",
            reconciliation_ref="reconciled",
        )
        runtime.process_owner_requests()

        assert runtime.automation.request_status(request_id)["state"] == "rejected"
        assert runtime.automation.snapshot()["state"] == "held"
        assert factory.worker.jobs == []
    finally:
        runtime.stop()


def test_unqualified_failed_ci_job_cannot_launch_under_a_unit_repair_grant(
    settings, store, tmp_path
):
    configuration, package, _request, _evidence = qualification_fixture(settings, tmp_path)
    qualification = MRReleaseQualification(configuration, package_dir=package)
    identities = qualification.identities()
    factory = FixtureExecutionFactory(blocked=True)
    runtime = Runtime(
        configuration,
        release_id=identities["release_id"],
        policy_digest=identities["policy_digest"],
        qualifier=qualification.qualify,
        execution_factory=factory,
        memory_available=lambda: 8192,
    )
    try:
        runtime.start()
        snapshot = runtime.automation.snapshot()
        request_id = runtime.automation.request_enable(
            runtime_id=snapshot["runtime_id"],
            release_id=snapshot["release_id"],
            config_digest=snapshot["config_digest"],
            policy_digest=snapshot["policy_digest"],
            readiness_ref="approved",
            reconciliation_ref="reconciled",
        )
        runtime.process_owner_requests()
        assert runtime.automation.request_status(request_id)["state"] == "applied"
        arm_runtime_pipeline(runtime)
        assert store.enqueue(
            Event("mr_fix", 123, 45, 900, "d" * 40, "fix/example", "failed"), "scoped-failure"
        )
        assert factory.worker.entered.wait(5)
        job = factory.worker.jobs[0]
        target = ExecutionTarget(
            123, "fix/example", "main", "pipeline_repair", "d" * 40, 45, "failed", True
        )
        catalog = StandingAutomationPolicies.load(configuration, Identity(7, "owner"))
        authorization = catalog.authorize(job, target, intake_source="manual")
        assert store.bind_target(job, target)
        failed_jobs = {
            "jobs": [
                {
                    "name": "deployment",
                    "status": "failed",
                    "allow_failure": False,
                    "pipeline": {"id": 900, "sha": "d" * 40, "project_id": 123},
                }
            ],
            "bridges": [],
        }

        with pytest.raises(AutomationError) as refused:
            runtime.automation.require_failed_jobs(job, target, authorization, failed_jobs)

        assert refused.value.code == "unsupported_pipeline_failure"
        assert store.status()["attempts"] == {}
    finally:
        if factory.worker:
            factory.worker.release.set()
        runtime.stop()


def test_live_case_outside_the_qualified_branch_rule_cannot_enable_scope(settings, tmp_path):
    configuration, package, request, evidence = qualification_fixture(settings, tmp_path)
    case = json.loads((evidence / "case.json").read_text())
    case["source_branch"] = "unapproved/branch"
    digest = write_owned(evidence / "case.json", case)
    ready = json.loads((evidence / "approved.json").read_text())
    ready["cases"][0]["sha256"] = digest
    write_owned(evidence / "approved.json", ready)

    with pytest.raises(AutomationError) as refused:
        MRReleaseQualification(configuration, package_dir=package).qualify(request)

    assert refused.value.code == "live_mr_qualification_required"


def test_missing_standing_policy_keeps_default_start_held_without_adapters(
    settings, store, tmp_path
):
    configuration, _package, _request, _evidence = qualification_fixture(settings, tmp_path)
    (configuration.state_dir / "automation-policies/project.json").unlink()
    factory = FixtureExecutionFactory()

    runtime = Runtime(configuration, execution_factory=factory, memory_available=lambda: 8192)
    try:
        runtime.start()
        assert runtime.automation.snapshot()["state"] == "held"
        assert runtime.automation.snapshot()["policy_digest"] is None
        assert factory.calls == 0
    finally:
        runtime.stop()


def test_canceled_pipeline_before_publication_refuses_without_a_git_write(
    settings, store, tmp_path
):
    configuration, package, _request, _evidence = qualification_fixture(settings, tmp_path)
    qualification = MRReleaseQualification(configuration, package_dir=package)
    identities = qualification.identities()
    factory = FixtureExecutionFactory(blocked=True)
    runtime = Runtime(
        configuration,
        qualifier=qualification.qualify,
        execution_factory=factory,
        release_id=identities["release_id"],
        policy_digest=identities["policy_digest"],
        memory_available=lambda: 8192,
    )

    class ChangedCI:
        def identity(self):
            return Identity(7, "owner")

        def mr(self, project, iid):
            return {
                "project_id": project,
                "iid": iid,
                "state": "opened",
                "author": {"id": 7},
                "source_project_id": project,
                "source_branch": "fix/example",
                "target_branch": "main",
                "sha": "d" * 40,
                "diff_refs": {"head_sha": "d" * 40},
            }

        def pipeline(self, project, iid):
            return {
                "id": iid,
                "project_id": project,
                "sha": "d" * 40,
                "source": "merge_request_event",
                "status": "canceled",
            }

        def pipeline_has_running_jobs(self, *_):
            return False

        def mr_pipelines(self, *_):
            return [{"id": 900}]

        def pipeline_covers_head(self, *_):
            return True

        def branch(self, *_):
            return {"commit": {"id": "d" * 40}, "protected": False}

        def project(self, project):
            return {
                "default_branch": "main",
                "ssh_url_to_repo": "git@gitlab.example.com:team/service.git",
            }

        def validate_clone_url(self, value, *_):
            return value

    writes = []

    def forbidden_git(*args, **kwargs):
        writes.append(args)
        raise AssertionError("Changed pipeline authority must refuse before git")

    try:
        runtime.start()
        state = runtime.automation.snapshot()
        runtime.automation.request_enable(
            runtime_id=state["runtime_id"],
            release_id=state["release_id"],
            config_digest=state["config_digest"],
            policy_digest=state["policy_digest"],
            readiness_ref="approved",
            reconciliation_ref="reconciled",
        )
        runtime.process_owner_requests()
        arm_runtime_pipeline(runtime)
        assert store.enqueue(
            Event("mr_fix", 123, 45, 900, "d" * 40, "fix/example", "failed"), "publish-race"
        )
        assert factory.worker.entered.wait(5)
        job = factory.worker.jobs[0]
        target = ExecutionTarget(
            123, "fix/example", "main", "pipeline_repair", "d" * 40, 45, "failed", True
        )
        catalog = StandingAutomationPolicies.load(configuration, Identity(7, "owner"))
        authorization = catalog.authorize(job, target, intake_source="manual")
        assert store.bind_target(job, target)
        checked = SimpleNamespace(
            authorization=authorization,
            assert_current=lambda *_: None,
            revision=SimpleNamespace(commit="e" * 40),
        )
        result = PublicationVerifier(
            ChangedCI(),
            Identity(7, "owner"),
            automation=runtime.automation,
            git_command=forbidden_git,
        ).deliver(
            job,
            target,
            configuration.projects[123],
            tmp_path,
            "d" * 40,
            AgentResult("prepared", "", "", "", "", "fix/example", "e" * 40),
            checked,
            StopSignal(),
            "autofix-" + "a" * 32,
        )

        assert result.outcome == "needs_human"
        assert "pipeline" in result.reason.lower()
        assert writes == []
    finally:
        if factory.worker:
            factory.worker.release.set()
        runtime.stop()


def test_unenforced_agent_memory_scope_is_not_qualified_for_unattended_release(settings, tmp_path):
    configuration, package, request, evidence = qualification_fixture(settings, tmp_path)
    configuration = replace(configuration, systemd_scope="off")
    digest = configuration_digest(configuration)
    request["config_digest"] = digest
    for name in ("case.json", "model.json", "safety.json", "reconciled.json"):
        value = json.loads((evidence / name).read_text())
        value["config_digest"] = digest
        write_owned(evidence / name, value)
    ready = json.loads((evidence / "approved.json").read_text())
    ready["config_digest"] = digest
    for descriptor in [*ready["cases"], ready["model_evidence"], ready["safety_evidence"]]:
        descriptor["sha256"] = hashlib.sha256(
            (evidence / descriptor["path"]).read_bytes()
        ).hexdigest()
    write_owned(evidence / "approved.json", ready)

    with pytest.raises(AutomationError) as refused:
        MRReleaseQualification(configuration, package_dir=package).qualify(request)

    assert refused.value.code == "unsupported_activation_mode"


def test_green_ci_for_another_revision_is_not_live_repair_evidence(settings, tmp_path):
    configuration, package, request, evidence = qualification_fixture(settings, tmp_path)
    case = json.loads((evidence / "case.json").read_text())
    case["pipeline_source_sha_after"] = "d" * 40
    case_hash = write_owned(evidence / "case.json", case)
    ready = json.loads((evidence / "approved.json").read_text())
    ready["cases"][0]["sha256"] = case_hash
    write_owned(evidence / "approved.json", ready)

    with pytest.raises(AutomationError) as refused:
        MRReleaseQualification(configuration, package_dir=package).qualify(request)

    assert refused.value.code == "live_mr_qualification_required"
