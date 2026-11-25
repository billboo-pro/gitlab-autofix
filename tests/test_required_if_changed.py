import pytest
from test_standing_automation_policies import policy_data

from autofix.automation_policies import PolicyRule
from autofix.repair_checks import RepairError, RequiredCheck, check_required


def rule(**check_changes):
    data = policy_data()["rules"][0]
    data["checks"] = [{**data["checks"][0], **check_changes}]
    return data


def test_unconditional_check_is_always_required():
    check = RequiredCheck("unit", "tests/repair.test.ts")

    assert check_required(check, set()) is True
    assert check_required(check, {"anything.ts"}) is True


def test_conditional_check_runs_only_for_matching_changes():
    check = RequiredCheck(
        "browser",
        "apps/web/e2e/layout.spec.cjs",
        required_if_changed=("apps/web/**",),
    )

    assert check_required(check, {"apps/web/src/shell.tsx"}) is True
    assert check_required(check, {"packages/application/src/x.ts"}) is False


def test_policy_rule_accepts_a_bounded_change_selector():
    rule_data = rule(required_if_changed=["apps/web/**", "packages/contracts/**"])

    parsed = PolicyRule.parse(rule_data)

    assert parsed.checks[0].required_if_changed == (
        "apps/web/**",
        "packages/contracts/**",
    )


@pytest.mark.parametrize("selector", [["../escape"], ["/absolute"], ["bad\\path"], [""]])
def test_policy_rule_rejects_unsafe_change_selectors(selector):
    with pytest.raises(RepairError):
        PolicyRule.parse(rule(required_if_changed=selector))
