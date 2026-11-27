import json
from dataclasses import replace
from pathlib import Path

from jsonschema import Draft202012Validator

from autofix.automation_policies import StandingAutomationPolicies
from autofix.candidate_guard import prohibited_candidate_path
from autofix.models import Event, Identity, Job, Project
from autofix.release_qualification import ManualBanterQualification
from autofix.targets import ExecutionTarget

ROOT = Path(__file__).resolve().parents[1]
STANDING_EXAMPLE = ROOT / "config/banter-7718-policy.example.json"
SUPPLEMENTAL_EXAMPLE = ROOT / "config/banter-7718-mr1482-supplemental.example.json"
SCHEMA_PATH = ROOT / "docs/standing-automation-policy-v1.schema.json"


def _banter_settings(settings):
    banter = Project(
        id=7718,
        path="devops/scripts/banter",
        default_branch="main",
        reviewer_user_ids=(3807,),
    )
    return replace(settings, user_id=2611, projects={7718: banter})


def _install_file(directory: Path, name: str, source: Path) -> Path:
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    directory.chmod(0o700)
    target = directory / name
    target.write_bytes(source.read_bytes())
    target.chmod(0o600)
    return target


def test_banter_standing_policy_template_matches_schema_and_manual_qualification(settings):
    schema = json.loads(SCHEMA_PATH.read_text())
    Draft202012Validator.check_schema(schema)
    policy_json = json.loads(STANDING_EXAMPLE.read_text())
    Draft202012Validator(schema).validate(policy_json)

    cfg = _banter_settings(settings)
    _install_file(cfg.state_dir / "automation-policies", "7718.json", STANDING_EXAMPLE)
    catalog = StandingAutomationPolicies.load(cfg, Identity(2611, "IDSTR.WINDAH"))

    coverage = catalog.coverage()
    assert len(coverage) == 2
    events, targets = set(), set()
    for entry in coverage:
        assert entry["intake_sources"] == ["manual"]
        assert "pipeline_report" not in entry["target_classes"]
        events |= set(entry["event_classes"])
        targets |= set(entry["target_classes"])
    assert events == set(ManualBanterQualification.MANUAL_EVENTS)
    assert targets == set(ManualBanterQualification.MANUAL_TARGETS)


def test_banter_standing_and_supplemental_templates_authorize_feat_and_fix_targets(settings):
    cfg = _banter_settings(settings)
    _install_file(cfg.state_dir / "automation-policies", "7718.json", STANDING_EXAMPLE)
    _install_file(cfg.state_dir / "repair-profiles", "7718-1482.json", SUPPLEMENTAL_EXAMPLE)
    catalog = StandingAutomationPolicies.load(cfg, Identity(2611, "IDSTR.WINDAH"))

    base_sha = "efeb75f57c0b9915de286d05b3eeb1042f179c58"
    mr_job = Job(
        1,
        "manual:mr:7718:1482:test",
        Event("mr_fix", 7718, 1482, 854253, base_sha, "feat/2576-webhook-enable-delete", "failed"),
    )
    mr_target = ExecutionTarget(
        7718,
        "feat/2576-webhook-enable-delete",
        "main",
        "pipeline_repair",
        base_sha,
        1482,
        "failed",
        True,
    )
    mr_auth = catalog.authorize(mr_job, mr_target, intake_source="manual")
    assert mr_auth.rule_id == "mr-repair"
    assert mr_auth.verification.needs_postgres is True
    check_paths = {(c.kind, c.path): c for c in mr_auth.verification.checks}
    assert (
        "pg",
        "packages/persistence/src/repositories/webhook-lifecycle-repository.pg.test.ts",
    ) in check_paths
    assert (
        check_paths[
            ("pg", "packages/persistence/src/repositories/webhook-lifecycle-repository.pg.test.ts")
        ].minimum_cases
        == 14
    )
    assert mr_auth.verification.has_e2e is False
    assert ("web-unit", "apps/web/src/canonical-app-path.test.tsx") in check_paths
    assert check_paths[("web-unit", "apps/web/src/canonical-app-path.test.tsx")].required_if_changed == (
        "apps/web/**",
    )

    issue_job = Job(
        2,
        "manual:issue:7718:99:test",
        Event("issue_fix", 7718, 99, branch="fix/issue-99"),
    )
    issue_target = ExecutionTarget(
        7718,
        "fix/issue-99",
        "main",
        "issue_new",
        base_branch_sha="a" * 40,
        source_branch_exists=False,
    )
    issue_auth = catalog.authorize(issue_job, issue_target, intake_source="manual")
    assert issue_auth.rule_id == "issue-delivery"
    assert issue_auth.verification.needs_postgres is False
    assert issue_auth.verification.has_e2e is False

    # Adding a target-specific e2e check in a supplemental profile enables has_e2e only for that MR.
    supp_with_e2e = json.loads(SUPPLEMENTAL_EXAMPLE.read_text())
    supp_with_e2e["mr_iid"] = 1483
    supp_with_e2e["checks"].append(
        {
            "kind": "e2e",
            "path": "apps/web/e2e/halus-shell.spec.ts",
            "minimum_cases": 2,
            "create": False,
            "required_if_changed": ["apps/web/**"],
        }
    )
    supp_e2e_path = cfg.state_dir / "repair-profiles/7718-1483.json"
    supp_e2e_path.write_text(json.dumps(supp_with_e2e))
    supp_e2e_path.chmod(0o600)
    e2e_mr_job = Job(
        3,
        "manual:mr:7718:1483:test",
        Event("mr_fix", 7718, 1483, 854254, base_sha, "feat/2576-webhook-enable-delete", "failed"),
    )
    e2e_mr_target = replace(mr_target, mr_iid=1483)
    e2e_mr_auth = catalog.authorize(e2e_mr_job, e2e_mr_target, intake_source="manual")
    assert e2e_mr_auth.verification.has_e2e is True

    # Independent guard still blocks Docker/CI/.env even under broad apps/packages/docs allowlist.
    for blocked in ("Dockerfile", "docker-compose.yml", ".gitlab-ci.yml", ".gitlab/ci/x.yml", "apps/web/.env"):
        assert prohibited_candidate_path(blocked) is True
