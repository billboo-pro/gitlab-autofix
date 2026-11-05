import hashlib
import json
from dataclasses import replace

import pytest

from autofix.models import Event, Identity, Job, Project
from autofix.targets import ExecutionTarget


def policy_data(project=123):
    return {
        "version": 1,
        "id": f"fixture-{project}",
        "project_id": project,
        "project_path": "team/service" if project == 123 else "team/other",
        "automation_owner_id": 7,
        "rules": [
            {
                "id": "repair",
                "intake_sources": ["webhook"],
                "event_classes": ["mr_fix"],
                "target_classes": ["pipeline_repair"],
                "target_branches": ["main"],
                "source_branches": ["fix/*"],
                "scope": "Owned fixture repair",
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
            }
        ],
    }


def write_policy(settings, data):
    directory = settings.state_dir / "automation-policies"
    directory.mkdir(mode=0o700, exist_ok=True)
    path = directory / f"{data['project_id']}.json"
    path.write_text(json.dumps(data))
    path.chmod(0o600)
    return path


def write_supplemental(settings, **changes):
    directory = settings.state_dir / "repair-profiles"
    directory.mkdir(mode=0o700, exist_ok=True)
    path = directory / "123-45.json"
    data = {
        "version": 1,
        "project_id": 123,
        "mr_iid": 45,
        "branch": "fix/example",
        "target_branch": "main",
        "base_sha": "a" * 40,
        "scope": "Owned narrower supplemental scope",
        "allowed_changes": ["src/example.ts"],
        "checks": [{"kind": "unit", "path": "tests/repair.test.ts", "minimum_cases": 3}],
        **changes,
    }
    path.write_text(json.dumps(data))
    path.chmod(0o600)
    return path


def test_standing_policy_binds_fresh_targets_without_fixed_head_approval(settings):
    from autofix.automation_policies import StandingAutomationPolicies

    write_policy(settings, policy_data())
    policies = StandingAutomationPolicies.load(settings, Identity(7, "fixture-owner"))
    job = Job(1, "fixture", Event("mr_fix", 123, 45, 900, "a" * 40, "fix/example"))
    first = ExecutionTarget(123, "fix/example", "main", "pipeline_repair", "a" * 40, 45)
    bound = policies.authorize(job, first, intake_source="webhook")
    assert bound.policy_id == "fixture-123" and bound.rule_id == "repair"
    assert bound.target == first
    assert bound.verification.checks[0].minimum_cases == 2
    bound.assert_current()
    next_job = replace(job, id=2, event=replace(job.event, sha="b" * 40, pipeline_id=901))
    second = replace(first, source_sha="b" * 40)
    assert policies.authorize(next_job, second, intake_source="webhook").target == second
    assert bound.target.source_sha == "a" * 40


def test_project_and_rule_coverage_never_forms_a_cross_project_product(settings):
    from autofix.automation_policies import StandingAutomationPolicies
    from autofix.repair_checks import RepairError

    settings = replace(
        settings, projects={123: Project(123, "team/service"), 456: Project(456, "team/other")}
    )
    write_policy(settings, policy_data())
    other = policy_data(456)
    other["rules"][0].update(
        {
            "intake_sources": ["manual"],
            "event_classes": ["issue_fix"],
            "target_classes": ["issue_existing"],
        }
    )
    write_policy(settings, other)
    policies = StandingAutomationPolicies.load(settings, Identity(7, "fixture-owner"))
    target = ExecutionTarget(456, "fix/example", "main", "pipeline_repair", "a" * 40, 45)
    job = Job(1, "fixture", Event("mr_fix", 456, 45, 900, "a" * 40, "fix/example"))
    with pytest.raises(RepairError, match="coverage"):
        policies.authorize(job, target, intake_source="webhook")
    job = replace(job, event=Event("issue_fix", 456, 10, branch="fix/example"))
    assert (
        policies.authorize(
            job, replace(target, kind="issue_existing"), intake_source="manual"
        ).policy_id
        == "fixture-456"
    )


def test_editing_or_adding_policy_after_authorization_invalidates_old_binding(settings):
    from autofix.automation_policies import StandingAutomationPolicies
    from autofix.repair_checks import RepairError

    data = policy_data()
    write_policy(settings, data)
    policies = StandingAutomationPolicies.load(settings, Identity(7, "fixture-owner"))
    job = Job(1, "fixture", Event("mr_fix", 123, 45, 900, "a" * 40, "fix/example"))
    bound = policies.authorize(
        job,
        ExecutionTarget(123, "fix/example", "main", "pipeline_repair", "a" * 40, 45),
        intake_source="webhook",
    )
    data["rules"][0]["human_gates"] = ["Fixture mandatory acceptance remains pending"]
    write_policy(settings, data)
    with pytest.raises(RepairError, match="changed"):
        bound.assert_current()


@pytest.mark.parametrize(
    "damage",
    [
        "version",
        "unknown",
        "empty_checks",
        "duplicate_rule",
        "public_file",
        "symlink",
        "ambiguous_rules",
    ],
)
def test_invalid_unsupported_or_ambiguous_policy_refuses(settings, damage):
    from autofix.automation_policies import StandingAutomationPolicies
    from autofix.repair_checks import RepairError

    data = policy_data()
    if damage == "version":
        data["version"] = 2
    if damage == "unknown":
        data["force"] = True
    if damage == "empty_checks":
        data["rules"][0]["checks"] = []
    if damage == "duplicate_rule":
        data["rules"].append(dict(data["rules"][0]))
    if damage == "ambiguous_rules":
        data["rules"].append({**data["rules"][0], "id": "another-rule"})
    path = write_policy(settings, data)
    if damage == "public_file":
        path.chmod(0o644)
    if damage == "symlink":
        actual = path.with_suffix(".fixture")
        path.rename(actual)
        path.symlink_to(actual)
    with pytest.raises(RepairError):
        policies = StandingAutomationPolicies.load(settings, Identity(7, "fixture-owner"))
        job = Job(1, "fixture", Event("mr_fix", 123, 45, 900, "a" * 40, "fix/example"))
        policies.authorize(
            job,
            ExecutionTarget(123, "fix/example", "main", "pipeline_repair", "a" * 40, 45),
            intake_source="webhook",
        )


@pytest.mark.parametrize(
    "path",
    [
        "./tests/repair.test.ts",
        "tests/./repair.test.ts",
        "tests//repair.test.ts",
        "tests/repair\x7f.test.ts",
        "tests/" + "x" * 512 + ".test.ts",
    ],
)
def test_exact_required_check_paths_are_canonical_bounded_and_control_free(settings, path):
    from autofix.automation_policies import StandingAutomationPolicies
    from autofix.repair_checks import RepairError

    data = policy_data()
    data["rules"][0]["checks"][0]["path"] = path
    write_policy(settings, data)
    with pytest.raises(RepairError):
        StandingAutomationPolicies.load(settings, Identity(7, "fixture-owner"))


@pytest.mark.parametrize("owner_id", [0, -1, 9007199254740992])
def test_standing_policy_owner_identity_obeys_the_reviewed_positive_id_bounds(settings, owner_id):
    from autofix.automation_policies import StandingAutomationPolicies
    from autofix.repair_checks import RepairError

    data = policy_data()
    data["automation_owner_id"] = owner_id
    write_policy(settings, data)
    with pytest.raises(RepairError):
        StandingAutomationPolicies.load(settings, Identity(owner_id, "fixture-owner"))


@pytest.mark.parametrize("constraint", ["src/" + "x" * 512, "src/control\x7f.ts"])
def test_changed_file_scope_is_bounded_and_control_free(settings, constraint):
    from autofix.automation_policies import StandingAutomationPolicies
    from autofix.repair_checks import RepairError

    data = policy_data()
    data["rules"][0]["allowed_changes"] = [constraint]
    write_policy(settings, data)
    with pytest.raises(RepairError):
        StandingAutomationPolicies.load(settings, Identity(7, "fixture-owner"))


@pytest.mark.parametrize("change", ["added", "removed", "public_file", "parent_symlink"])
def test_supplemental_presence_and_private_authority_are_revalidated_before_use(settings, change):
    from autofix.automation_policies import StandingAutomationPolicies
    from autofix.repair_checks import RepairError

    write_policy(settings, policy_data())
    path = write_supplemental(settings) if change != "added" else None
    job = Job(1, "fixture", Event("mr_fix", 123, 45, 900, "a" * 40, "fix/example"))
    target = ExecutionTarget(123, "fix/example", "main", "pipeline_repair", "a" * 40, 45)
    bound = StandingAutomationPolicies.load(settings, Identity(7, "fixture-owner")).authorize(
        job, target, intake_source="webhook"
    )
    if change == "added":
        write_supplemental(settings, human_gates=["Owned mandatory acceptance remains pending"])
    elif change == "removed":
        path.unlink()
    elif change == "public_file":
        path.chmod(0o644)
    else:
        actual = settings.state_dir / "owned-profile-fixture"
        path.parent.rename(actual)
        path.parent.symlink_to(actual, target_is_directory=True)
    with pytest.raises(RepairError):
        bound.assert_current()


def test_supplemental_handoff_cannot_expand_the_standing_changed_file_scope(settings):
    from autofix.automation_policies import StandingAutomationPolicies
    from autofix.repair_checks import RepairError

    write_policy(settings, policy_data())
    patch = settings.state_dir / "owned-handoff.patch"
    patch.write_text("owned fixture metadata, not applied\n")
    patch.chmod(0o600)
    write_supplemental(
        settings,
        allowed_changes=["src/example.ts", "unrelated.txt"],
        handoff={
            "patch": str(patch),
            "sha256": hashlib.sha256(patch.read_bytes()).hexdigest(),
            "base_sha": "a" * 40,
            "files": ["unrelated.txt"],
            "summary": "Owned reviewed fixture handoff",
        },
    )
    job = Job(1, "fixture", Event("mr_fix", 123, 45, 900, "a" * 40, "fix/example"))
    target = ExecutionTarget(123, "fix/example", "main", "pipeline_repair", "a" * 40, 45)
    policies = StandingAutomationPolicies.load(settings, Identity(7, "fixture-owner"))
    with pytest.raises(RepairError, match="standing.*scope"):
        policies.authorize(job, target, intake_source="webhook")


@pytest.mark.parametrize(
    "check",
    [
        {"kind": "web-unit", "path": "tests/repair.test.ts", "minimum_cases": 2, "create": False},
        {"kind": "unit", "path": "tests/new.test.ts", "minimum_cases": 2, "create": True},
    ],
)
def test_unsupported_runner_layout_or_unauthorized_check_creation_refuses_policy(settings, check):
    from autofix.automation_policies import StandingAutomationPolicies
    from autofix.repair_checks import RepairError

    data = policy_data()
    data["rules"][0]["checks"] = [check]
    write_policy(settings, data)
    with pytest.raises(RepairError):
        StandingAutomationPolicies.load(settings, Identity(7, "fixture-owner"))
