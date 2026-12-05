"""Step 2 no-model fixtures: Radar child-pipeline failure attribution and selection."""

import json
from dataclasses import replace

import pytest
from test_general_automation_worker import FixtureGitLab
from test_manual_banter_admission import (
    _enable,
    _runtime,
    manual_qualification_fixture,
)
from test_standing_automation_policies import write_policy

from autofix.automation import AutomationError, classify_pipeline_failures
from autofix.automation_policies import StandingAutomationPolicies
from autofix.controls import local_actor
from autofix.gitlab import GitLab
from autofix.models import Event, Identity, Job, Project
from autofix.repair_checks import RepairError
from autofix.targets import ExecutionTarget

SHA = "d" * 40


def _job_row(name, *, pipeline_id=853179, project_id=7971, sha=SHA, reason="script_failure"):
    row = {
        "name": name,
        "status": "failed",
        "allow_failure": False,
        "pipeline": {"id": pipeline_id, "project_id": project_id, "sha": sha},
    }
    if reason is not None:
        row["failure_reason"] = reason
    return row


def _child_failure(
    bridge_name,
    child_jobs,
    *,
    parent_id=853179,
    child_id=853182,
    project_id=7971,
    sha=SHA,
    reason="script_failure",
):
    return {
        "jobs": [],
        "bridges": [
            {
                "name": bridge_name,
                "status": "failed",
                "allow_failure": False,
                "pipeline": {"id": parent_id, "project_id": project_id, "sha": sha},
                "downstream_pipeline": {
                    "id": child_id,
                    "project_id": project_id,
                    "sha": sha,
                    "status": "failed",
                    "source": "parent_pipeline",
                },
            }
        ],
        "children": {
            str(child_id): {
                "jobs": [
                    _job_row(
                        name,
                        pipeline_id=child_id,
                        project_id=project_id,
                        sha=sha,
                        reason=reason,
                    )
                    for name in child_jobs
                ],
                "bridges": [],
            }
        },
    }


def test_gitlab_failed_jobs_traverses_child_pipelines_and_leaves_flat_pipelines_unchanged(
    monkeypatch,
):
    api = GitLab("https://gitlab.example.com", "fixture-token")
    calls = []

    def fake_get(endpoint, **params):
        calls.append((endpoint, params))
        if endpoint == "projects/7971/pipelines/853179/jobs":
            return []
        if endpoint == "projects/7971/pipelines/853179/bridges":
            return [
                {
                    "name": "radar:pipeline",
                    "status": "failed",
                    "allow_failure": False,
                    "pipeline": {"id": 853179, "project_id": 7971, "sha": SHA},
                    "downstream_pipeline": {
                        "id": 853182,
                        "project_id": 7971,
                        "sha": SHA,
                        "status": "failed",
                    },
                }
            ]
        if endpoint == "projects/7971/pipelines/853182/jobs":
            return [_job_row("radar:test:unit", pipeline_id=853182)]
        if endpoint == "projects/7971/pipelines/853182/bridges":
            return []
        if endpoint == "projects/7718/pipelines/850740/jobs":
            return [_job_row("banter:verify", pipeline_id=850740, project_id=7718)]
        if endpoint == "projects/7718/pipelines/850740/bridges":
            return []
        raise AssertionError(f"Unexpected endpoint: {endpoint}")

    monkeypatch.setattr(api, "get", fake_get)

    radar = api.failed_jobs(7971, 853179)
    assert "853182" in radar["children"]
    assert radar["children"]["853182"]["jobs"][0]["name"] == "radar:test:unit"

    calls.clear()
    banter = api.failed_jobs(7718, 850740)
    assert "children" not in banter
    assert len(calls) == 2


def test_gitlab_running_jobs_check_includes_downstream_child_pipelines(monkeypatch):
    api = GitLab("https://gitlab.example.com", "fixture-token")

    def fake_pages(endpoint, **_params):
        if endpoint == "projects/7971/pipelines/853179/jobs":
            return [{"status": "success"}]
        if endpoint == "projects/7971/pipelines/853179/bridges":
            return [
                {
                    "status": "failed",
                    "downstream_pipeline": {
                        "id": 853182,
                        "project_id": 7971,
                        "status": "failed",
                    },
                }
            ]
        if endpoint == "projects/7971/pipelines/853182/jobs":
            return [{"status": "failed"}, {"status": "running"}]
        if endpoint == "projects/7971/pipelines/853182/bridges":
            return []
        raise AssertionError(f"Unexpected endpoint: {endpoint}")

    monkeypatch.setattr(api, "pages", fake_pages)
    assert api.pipeline_has_running_jobs(7971, 853179) is True


@pytest.mark.parametrize(
    "bridge,job_name",
    [
        ("radar:pipeline", "radar:lint"),
        ("radar:pipeline", "radar:build-smoke"),
        ("radar:pipeline", "radar:test:unit"),
        ("radar-frontend:pipeline", "radar-frontend:test:unit"),
        ("radar-otelcol-rum:pipeline", "radar-otelcol-rum:test"),
    ],
)
def test_code_attributable_radar_child_failures_are_repairable(bridge, job_name):
    observations = _child_failure(bridge, [job_name])
    attribution = classify_pipeline_failures(
        observations, project_id=7971, pipeline_id=853179, expected_sha=SHA
    )

    assert attribution.repairable is True
    assert attribution.code_jobs == (job_name,)
    assert attribution.child_pipelines == (853182,)
    attribution.require_code_only()


@pytest.mark.parametrize(
    "job_name",
    [
        "ai-review:size-gate",
        "ai-code-review",
        "ai-review:wiring-selftest",
        "sast_check",
        "semgrep-sast",
        "trivy-fs-vuln",
        "trivy-fs-secrets",
        "secret_detection",
        "sonarqube-scan",
        "probe:ai-gateway-tencent",
    ],
)
def test_size_gate_and_shared_scanners_are_classified_as_non_code(job_name):
    observations = {"jobs": [_job_row(job_name)], "bridges": []}
    attribution = classify_pipeline_failures(
        observations, project_id=7971, pipeline_id=853179, expected_sha=SHA
    )

    assert attribution.repairable is False
    assert attribution.non_code_jobs == (job_name,)
    with pytest.raises(AutomationError) as refused:
        attribution.require_code_only()
    assert refused.value.code == "unsupported_pipeline_failure"
    assert job_name in str(refused.value)


@pytest.mark.parametrize(
    "reason",
    ["runner_system_failure", "image_pull_failure", "scheduler_failure", "api_failure"],
)
def test_infrastructure_failures_on_test_or_gate_jobs_are_refused(reason):
    observations = _child_failure("radar:pipeline", ["radar:test:unit"], reason=reason)
    attribution = classify_pipeline_failures(
        observations, project_id=7971, pipeline_id=853179, expected_sha=SHA
    )

    assert attribution.repairable is False
    assert attribution.infra_jobs == ("radar:test:unit",)
    with pytest.raises(AutomationError, match="infrastructure"):
        attribution.require_code_only()


@pytest.mark.parametrize(
    "bridge,job_name",
    [
        ("radar-lidar:pipeline", "radar-lidar:test:unit"),
        ("radar-mobile:pipeline", "radar-mobile:checks"),
        ("radar-otelcol:pipeline", "radar-otelcol:build-smoke"),
        ("radar-otelcol-rum:pipeline", "radar-otelcol-rum:build-smoke"),
        ("radar:pipeline", "radar:test:integration"),
    ],
)
def test_deferred_radar_services_stay_visible_and_fail_closed(bridge, job_name):
    observations = _child_failure(bridge, [job_name])
    attribution = classify_pipeline_failures(
        observations, project_id=7971, pipeline_id=853179, expected_sha=SHA
    )

    assert attribution.repairable is False
    assert attribution.deferred_jobs == (job_name,)
    with pytest.raises(AutomationError, match="deferred toolchain"):
        attribution.require_code_only()


def _radar_policy_data():
    return {
        "version": 1,
        "id": "radar-manual",
        "project_id": 7971,
        "project_path": "devops/scripts/radar",
        "automation_owner_id": 7,
        "rules": [
            {
                "id": "radar-issue",
                "intake_sources": ["manual"],
                "event_classes": ["issue_fix"],
                "target_classes": ["issue_new", "issue_existing"],
                "target_branches": ["main"],
                "source_branches": ["fix/*"],
                "scope": "Radar issue delivery",
                "allowed_changes": ["backend/**", "frontend/**"],
                "checks": [
                    {
                        "kind": "go-vet",
                        "path": "backend",
                        "minimum_cases": 1,
                        "create": False,
                    }
                ],
                "human_gates": [],
                "delivery": "worker_non_force_mr",
            },
            {
                "id": "radar-backend-mr",
                "intake_sources": ["manual"],
                "event_classes": ["mr_fix"],
                "target_classes": ["pipeline_repair"],
                "target_branches": ["main"],
                "source_branches": ["fix/*"],
                "scope": "Radar Go backend child-pipeline repair",
                "allowed_changes": ["backend/**"],
                "checks": [
                    {
                        "kind": "go-test",
                        "path": "backend/services/radar/evaluator",
                        "minimum_cases": 10,
                        "create": False,
                    }
                ],
                "human_gates": [],
                "delivery": "worker_non_force_mr",
                "failure_jobs": ["radar:lint", "radar:build-smoke", "radar:test:unit"],
            },
            {
                "id": "radar-frontend-mr",
                "intake_sources": ["manual"],
                "event_classes": ["mr_fix"],
                "target_classes": ["pipeline_repair"],
                "target_branches": ["main"],
                "source_branches": ["fix/*"],
                "scope": "Radar Next.js/Jest child-pipeline repair",
                "allowed_changes": ["frontend/**"],
                "checks": [
                    {
                        "kind": "jest",
                        "path": "frontend/test/hooks/useListFilters.test.tsx",
                        "minimum_cases": 4,
                        "create": False,
                    }
                ],
                "human_gates": [],
                "delivery": "worker_non_force_mr",
                "failure_jobs": [
                    "radar-frontend:lint",
                    "radar-frontend:build-smoke",
                    "radar-frontend:test:unit",
                ],
            },
        ],
    }


def test_standing_policy_selects_service_checks_from_child_pipeline_failure(settings):
    configured = replace(
        settings,
        projects={
            123: Project(123, "team/service"),
            7971: Project(7971, "devops/scripts/radar"),
        },
    )
    write_policy(configured, _radar_policy_data())
    catalog = StandingAutomationPolicies.load(configured, Identity(7, "owner"))
    job = Job(1, "fixture", Event("mr_fix", 7971, 627, 853179, SHA, "fix/radar-query", "failed"))
    target = ExecutionTarget(
        7971, "fix/radar-query", "main", "pipeline_repair", SHA, 627, "failed", True
    )

    backend_auth = catalog.authorize(
        job, target, intake_source="manual", failed_jobs=("radar:test:unit",)
    )
    assert backend_auth.rule_id == "radar-backend-mr"
    assert [c.kind for c in backend_auth.verification.checks] == ["go-test"]
    assert backend_auth.verification.allowed_changes == ("backend/**",)

    frontend_auth = catalog.authorize(
        job, target, intake_source="manual", failed_jobs=("radar-frontend:test:unit",)
    )
    assert frontend_auth.rule_id == "radar-frontend-mr"
    assert [c.kind for c in frontend_auth.verification.checks] == ["jest"]
    assert frontend_auth.verification.allowed_changes == ("frontend/**",)

    # Cross-service simultaneous failure or missing failure metadata is refused, never guessed.
    with pytest.raises(RepairError):
        catalog.authorize(
            job,
            target,
            intake_source="manual",
            failed_jobs=("radar:test:unit", "radar-frontend:test:unit"),
        )
    with pytest.raises(RepairError):
        catalog.authorize(job, target, intake_source="manual")


@pytest.mark.parametrize("bad_job", ["ai-review:size-gate", "radar-lidar:test:unit"])
def test_standing_policy_refuses_non_code_or_deferred_failure_jobs(settings, bad_job):
    configured = replace(
        settings, projects={7971: Project(7971, "devops/scripts/radar")}
    )
    data = _radar_policy_data()
    data["rules"][1]["failure_jobs"] = [bad_job]
    write_policy(configured, data)

    with pytest.raises(RepairError):
        StandingAutomationPolicies.load(configured, Identity(7, "owner"))


def test_manual_queue_fix_admits_radar_child_code_failure_and_refuses_size_gate_or_infra(
    settings, store, tmp_path
):
    from automation_helpers import FixtureExecutionFactory

    projects = {
        7718: Project(7718, "devops/scripts/banter"),
        7971: Project(7971, "devops/scripts/radar"),
    }
    banter_policy = {
        "version": 1,
        "id": "banter-manual",
        "project_id": 7718,
        "project_path": "devops/scripts/banter",
        "automation_owner_id": 7,
        "rules": [
            {
                "id": "banter-issue",
                "intake_sources": ["manual"],
                "event_classes": ["issue_fix"],
                "target_classes": ["issue_new", "issue_existing"],
                "target_branches": ["main"],
                "source_branches": ["fix/*"],
                "scope": "Banter issue repair",
                "allowed_changes": ["source.ts"],
                "checks": [
                    {
                        "kind": "unit",
                        "path": "source.test.ts",
                        "minimum_cases": 2,
                        "create": False,
                    }
                ],
                "human_gates": [],
                "delivery": "worker_non_force_mr",
            },
            {
                "id": "banter-mr",
                "intake_sources": ["manual"],
                "event_classes": ["mr_fix"],
                "target_classes": ["pipeline_repair"],
                "target_branches": ["main"],
                "source_branches": ["fix/*"],
                "scope": "Banter MR repair",
                "allowed_changes": ["source.ts"],
                "checks": [
                    {
                        "kind": "unit",
                        "path": "source.test.ts",
                        "minimum_cases": 2,
                        "create": False,
                    }
                ],
                "human_gates": [],
                "delivery": "worker_non_force_mr",
            },
        ],
    }
    configuration, package, _request = manual_qualification_fixture(
        settings,
        tmp_path,
        projects=projects,
        policies=[
            ("banter.json", banter_policy),
            ("radar.json", _radar_policy_data()),
        ],
    )

    class RadarAdmissionAPI:
        def __init__(self, observations):
            self.observations = observations

        def mr(self, project_id, iid):
            return {
                "iid": iid,
                "project_id": project_id,
                "state": "opened",
                "author": {"id": 7},
                "source_project_id": project_id,
                "source_branch": "fix/services-sort-343",
                "target_branch": "main",
            }

        def mr_pipelines(self, _project_id, _iid):
            return [{"id": 853179, "status": "failed", "sha": SHA}]

        def failed_jobs(self, _project_id, _pipeline_id):
            return json.loads(json.dumps(self.observations))

    factory = FixtureExecutionFactory(blocked=True)
    runtime = _runtime(configuration, package, factory)
    try:
        runtime.start()
        assert _enable(runtime)["state"] == "enabled"

        # 1. Size-gate failure (MR !662 shape) is refused at Queue-fix admission.
        runtime.controls.api = RadarAdmissionAPI(
            {"jobs": [_job_row("ai-review:size-gate")], "bridges": []}
        )
        with pytest.raises(Exception) as size_refused:
            runtime.controls.apply(
                "start",
                {"project_id": 7971, "resource_type": "merge_request", "resource_iid": 662},
                key="radar-size-gate",
                actor=local_actor(),
            )
        assert getattr(size_refused.value, "code", "") == "pipeline_failure_not_repairable"
        assert store.status()["jobs"] == []

        # 2. Image-pull / k8s infra failure on a test job is refused at admission.
        runtime.controls.api = RadarAdmissionAPI(
            _child_failure(
                "radar:pipeline", ["radar:test:unit"], reason="image_pull_failure"
            )
        )
        with pytest.raises(Exception) as infra_refused:
            runtime.controls.apply(
                "start",
                {"project_id": 7971, "resource_type": "merge_request", "resource_iid": 663},
                key="radar-infra",
                actor=local_actor(),
            )
        assert getattr(infra_refused.value, "code", "") == "pipeline_failure_not_repairable"
        assert store.status()["jobs"] == []

        # 3. Code-attributable child failure (`radar-frontend:test:unit`) is admitted,
        # and Banter 7718 remains admitted alongside Radar without regression.
        runtime.controls.api = RadarAdmissionAPI(
            _child_failure("radar-frontend:pipeline", ["radar-frontend:test:unit"])
        )
        admitted = runtime.controls.apply(
            "start",
            {"project_id": 7971, "resource_type": "merge_request", "resource_iid": 627},
            key="radar-frontend-code-fix",
            actor=local_actor(),
        )
        assert admitted.status == 202

        runtime.controls.api = RadarAdmissionAPI(
            {
                "jobs": [_job_row("banter:verify", project_id=7718)],
                "bridges": [],
            }
        )
        banter_admitted = runtime.controls.apply(
            "start",
            {"project_id": 7718, "resource_type": "merge_request", "resource_iid": 1372},
            key="banter-code-fix",
            actor=local_actor(),
        )
        assert banter_admitted.status == 202
        assert {job["resource"] for job in store.status()["jobs"]} == {
            "mr:7971:627",
            "mr:7718:1372",
        }
    finally:
        if factory.worker:
            factory.worker.release.set()
        runtime.stop()


def test_worker_repairs_radar_child_failure_and_blocks_size_gate_without_agent_launch(
    settings, store, tmp_path
):
    from general_automation_helpers import claim_manual
    from test_manual_worker_wiring import manual_worker

    class ChildPipelineGitLab(FixtureGitLab):
        failure_mode = "frontend_code"

        def failed_jobs(self, project, pipeline_id):
            if self.failure_mode == "size_gate":
                return {
                    "jobs": [
                        _job_row(
                            "ai-review:size-gate",
                            pipeline_id=pipeline_id,
                            project_id=project,
                            sha=self.initial,
                        )
                    ],
                    "bridges": [],
                }
            return _child_failure(
                "radar-frontend:pipeline",
                ["radar-frontend:test:unit"],
                parent_id=pipeline_id,
                project_id=project,
                sha=self.initial,
            )

    policy = {
        "version": 1,
        "id": "fixture-123",
        "project_id": 123,
        "project_path": "team/service",
        "automation_owner_id": 7,
        "rules": [
            {
                "id": "backend-repair",
                "intake_sources": ["manual"],
                "event_classes": ["mr_fix"],
                "target_classes": ["pipeline_repair"],
                "target_branches": ["main"],
                "source_branches": ["fix/*"],
                "scope": "Backend child failure rule",
                "allowed_changes": ["backend/*"],
                "checks": [
                    {
                        "kind": "unit",
                        "path": "tests/repair.test.ts",
                        "minimum_cases": 2,
                        "create": False,
                    }
                ],
                "human_gates": [],
                "delivery": "worker_non_force_mr",
                "failure_jobs": ["radar:test:unit"],
            },
            {
                "id": "frontend-repair",
                "intake_sources": ["manual"],
                "event_classes": ["mr_fix"],
                "target_classes": ["pipeline_repair"],
                "target_branches": ["main"],
                "source_branches": ["fix/*"],
                "scope": "Frontend child failure rule",
                "allowed_changes": ["src/*"],
                "checks": [
                    {
                        "kind": "unit",
                        "path": "tests/repair.test.ts",
                        "minimum_cases": 2,
                        "create": False,
                    }
                ],
                "human_gates": [],
                "delivery": "worker_non_force_mr",
                "failure_jobs": ["radar-frontend:test:unit"],
            },
        ],
    }

    with manual_worker(
        settings,
        store,
        tmp_path,
        kind="pipeline_repair",
        api_factory=ChildPipelineGitLab,
        policy=policy,
    ) as fixture:
        # 1. Size-gate failure stops at needs_human with zero agent launch or push.
        fixture.api.failure_mode = "size_gate"
        blocked_job = claim_manual(fixture, key="worker-size-gate")
        fixture.worker.process(blocked_job, 1)
        blocked_report = store.report(blocked_job.id)
        assert blocked_report["outcome"] == "needs_human"
        assert "ai-review:size-gate" in blocked_report["reason"]
        assert blocked_report["publication"]["verified"] is False
        assert fixture.api.branch(123, "fix/example")["commit"]["id"] == fixture.api.initial
        assert store.status()["claimed_pipelines"] == 0

        # 2. Code-attributable child failure selects frontend-repair rule and publishes non-force.
        fixture.api.failure_mode = "frontend_code"
        repair_job = claim_manual(fixture, key="worker-child-code")
        fixture.worker.process(repair_job, 1)
        report = store.report(repair_job.id)
        assert report["outcome"] == "published"
        assert report["standing_authorization"]["rule_id"] == "frontend-repair"
        assert report["failure_attribution"]["code_jobs"] == ["radar-frontend:test:unit"]
        assert report["failure_attribution"]["child_pipelines"] == [853182]
        assert report["publication"]["verified"] is True
        assert fixture.api.branch(123, "fix/example")["commit"]["id"] == report["publication"]["commit"]


def test_banter_7718_and_radar_7971_policy_templates_coexist_under_rc19(settings):
    from pathlib import Path

    from jsonschema import Draft202012Validator

    root = Path(__file__).resolve().parents[1]
    schema = json.loads((root / "docs/standing-automation-policy-v1.schema.json").read_text())
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)

    banter_json = json.loads((root / "config/banter-7718-policy.example.json").read_text())
    radar_json = json.loads((root / "config/radar-7971-policy.example.json").read_text())
    validator.validate(banter_json)
    validator.validate(radar_json)

    configured = replace(
        settings,
        user_id=2611,
        projects={
            7718: Project(7718, "devops/scripts/banter", reviewer_user_ids=(3807,)),
            7971: Project(7971, "devops/scripts/radar", reviewer_user_ids=(4013,)),
        },
    )
    directory = configured.state_dir / "automation-policies"
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    for name, payload in (("7718.json", banter_json), ("7971.json", radar_json)):
        target = directory / name
        target.write_text(json.dumps(payload))
        target.chmod(0o600)

    catalog = StandingAutomationPolicies.load(configured, Identity(2611, "IDSTR.WINDAH"))
    assert {policy.project_id for policy in catalog.policies} == {7718, 7971}

    radar_issue = catalog.authorize(
        Job(1, "issue", Event("issue_fix", 7971, 305, branch="feat/query-card-305")),
        ExecutionTarget(
            7971,
            "feat/query-card-305",
            "main",
            "issue_new",
            base_branch_sha=SHA,
            source_branch_exists=False,
        ),
        intake_source="manual",
    )
    assert radar_issue.rule_id == "issue-delivery"
    assert [c.required_if_changed for c in radar_issue.verification.checks] == [
        ("backend/**",),
        ("backend/**",),
        ("frontend/**",),
        ("frontend/**",),
    ]

    radar_review = catalog.authorize(
        Job(2, "review", Event("mr_fix", 7971, 864, 870617, SHA, "fix/issue-300", "failed")),
        ExecutionTarget(
            7971,
            "fix/issue-300",
            "main",
            "pipeline_repair",
            SHA,
            864,
            "failed",
            True,
        ),
        intake_source="manual",
        failed_jobs=("ai-code-review",),
    )
    assert radar_review.rule_id == "mr-review-remediation"


def test_review_remediation_opt_in_admits_ai_code_review_while_refusing_other_non_code_gates():
    review_obs = {"jobs": [_job_row("ai-code-review")], "bridges": []}
    attr = classify_pipeline_failures(review_obs, project_id=7971, pipeline_id=853179, expected_sha=SHA)
    assert attr.require_admitted_failures(allow_review=True) == ("ai-code-review",)
    with pytest.raises(AutomationError):
        attr.require_admitted_failures(allow_review=False)

    # Size-gate and scanners remain refused even with allow_review=True.
    for blocked in ("ai-review:size-gate", "sast_check", "secret_detection"):
        obs = {"jobs": [_job_row("ai-code-review"), _job_row(blocked)], "bridges": []}
        blocked_attr = classify_pipeline_failures(obs, project_id=7971, pipeline_id=853179, expected_sha=SHA)
        with pytest.raises(AutomationError) as exc:
            blocked_attr.require_admitted_failures(allow_review=True)
        assert exc.value.code == "unsupported_pipeline_failure"
        assert blocked in str(exc.value)
