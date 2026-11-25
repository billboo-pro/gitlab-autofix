from test_standing_automation_policies import policy_data

from autofix.automation_policies import PolicyRule
from autofix.models import Event, Job
from autofix.targets import ExecutionTarget


def rule(**changes):
    data = policy_data()["rules"][0]
    data.update({"intake_sources": ["manual"], **changes})
    return PolicyRule.parse(data)


def target(branch):
    return ExecutionTarget(123, branch, "main", "pipeline_repair", "a" * 40, 45)


def test_feature_branch_matches_an_explicitly_configured_pattern():
    parsed = rule(source_branches=["feat/*", "fix/*"])
    job = Job(
        1,
        "fixture",
        Event("mr_fix", 123, 45, 900, branch="feat/2576-webhook-enable-delete"),
    )

    assert parsed.matches(job, target("feat/2576-webhook-enable-delete"), "manual")
    assert parsed.matches(job, target("fix/example"), "manual")
    assert not parsed.matches(job, target("chore/unrelated"), "manual")
