import subprocess
import sys
from dataclasses import replace

import pytest
from general_automation_helpers import claim_manual, policy_worker
from test_standing_automation_policies import policy_data, write_policy

from autofix.automation import ActivationGrant, AutomationError
from autofix.automation_policies import StandingAutomationPolicies
from autofix.models import Event, Identity, Job
from autofix.targets import TargetResolver


class NewIssueAPI:
    def issue(self, *_):
        return {"state": "opened", "assignee_ids": [7], "labels": ["ready-for-agent"]}

    def existing_issue_mrs(self, *_):
        return []

    def issue_open_mrs(self, *_):
        return []

    def branch_exists(self, *_):
        return False

    def branch(self, project, name):
        assert name == "main"
        return {"commit": {"id": "a" * 40}, "protected": True}


def test_new_issue_binds_absence_and_observed_target_base_without_fabricating_source_head(settings):
    job = Job(1, "fixture", Event("issue_fix", 123, 10, branch="fix/issue-10"))
    decision = TargetResolver(NewIssueAPI(), Identity(7, "fixture-owner")).resolve(
        job, settings.projects[123]
    )
    assert decision.target.kind == "issue_new"
    assert decision.target.source_sha == ""
    assert decision.target.base_branch_sha == "a" * 40
    assert decision.target.source_branch_exists is False


@pytest.mark.parametrize(
    "field,value",
    [
        ("intake_sources", ["manual"]),
        ("event_classes", ["issue_fix"]),
        ("target_classes", ["issue_existing"]),
    ],
)
def test_rule_coverage_cannot_expand_the_declared_activation_scope(settings, field, value):
    write_policy(settings, policy_data())
    policies = StandingAutomationPolicies.load(settings, Identity(7, "fixture-owner"))
    request = {
        "runtime_id": "fixture-runtime",
        "release_id": "a" * 64,
        "config_digest": "b" * 64,
        "policy_digest": policies.digest,
    }
    grant = ActivationGrant(
        **request,
        automation_owner_id=7,
        projects=(123,),
        events=("mr_fix",),
        intake_sources=("webhook",),
        target_classes=("pipeline_repair",),
        worker_controlled=True,
        coverage=policies.coverage(),
    )
    changed = {**grant.coverage[0], field: value}
    with pytest.raises(AutomationError, match="coverage"):
        replace(grant, coverage=(changed,)).validate(request)


@pytest.mark.parametrize(
    "field,value",
    [("policy_id", "another-policy"), ("id", "another-rule"), ("policy_sha256", "f" * 64)],
)
def test_worker_rule_authorization_must_match_the_exact_qualified_coverage(
    settings, store, tmp_path, field, value
):
    def changed_grant(grant):
        return replace(grant, coverage=({**grant.coverage[0], field: value},))

    with policy_worker(settings, store, tmp_path, grant_transform=changed_grant) as fixture:
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["outcome"] == "needs_human"
        assert report["publication"]["verified"] is False
        assert fixture.api.branch(123, "fix/example")["commit"]["id"] == fixture.api.initial
        assert store.status()["attempts"] == {}
        assert not store.pipeline_claimed(123, 900)


def test_execution_identity_cannot_change_the_original_request_key(settings, store, tmp_path):
    with policy_worker(settings, store, tmp_path) as fixture:
        job = claim_manual(fixture)
        substituted = replace(job, key="manual:mr:123:45:unrelated-request")
        with pytest.raises(AutomationError) as refused:
            store.automation.require_execution(substituted)
        assert refused.value.code == "execution_not_admitted"
        assert store.status()["attempts"] == {}
        assert not store.pipeline_claimed(123, 900)


@pytest.mark.parametrize(
    "option",
    [
        "upload_pack",
        "receive_pack",
        "fsmonitor",
        "hooks_config",
        "relative_remote",
        "hook_override",
        "executable",
        "output_escape",
    ],
)
def test_fixture_git_refuses_unapproved_helpers_and_escaping_remotes_before_launch(
    tmp_path, option
):
    class WouldLaunch(RuntimeError):
        pass

    armed = False

    def never_launch(event, _args):
        if armed and event == "subprocess.Popen":
            del _args  # The safety-fence exception must not capture an ambient environment.
            raise WouldLaunch("Non-launching fixture fence caught an unsafe Git request")

    sys.addaudithook(never_launch)
    remote = str(tmp_path / "remote.git")
    commands = {
        "upload_pack": ["git", "fetch", "--upload-pack=unapproved-fixture-helper", remote, "main"],
        "receive_pack": [
            "git",
            "push",
            "--receive-pack=unapproved-fixture-helper",
            remote,
            "HEAD:refs/heads/fix/test",
        ],
        "fsmonitor": ["git", "config", "core.fsmonitor", "unapproved-fixture-helper"],
        "hooks_config": ["git", "config", "core.hooksPath", str(tmp_path / "unreviewed-hooks")],
        "relative_remote": ["git", "fetch", "../../../../../unowned-repository", "main"],
        "hook_override": [
            "git",
            "-c",
            f"core.hooksPath={tmp_path / 'unreviewed-hooks'}",
            "push",
            "--",
            remote,
            "a" * 40 + ":refs/heads/fix/test",
        ],
        "executable": ["git", "status"],
        "output_escape": ["git", "diff", "--output=/tmp/opencode/unapproved-fixture-output"],
    }
    armed = True
    try:
        with pytest.raises(AssertionError):
            subprocess.run(
                commands[option],
                cwd=tmp_path,
                check=True,
                capture_output=True,
                **({"executable": sys.executable} if option == "executable" else {}),
            )
    finally:
        armed = False


def test_fixture_origin_cannot_resolve_to_an_unowned_repository(git_repo):
    path, _base = git_repo
    config = path / ".git/config"
    with config.open("a") as out:
        out.write('\n[remote "origin"]\n\turl = ../../../../../../unowned-repository\n')
    armed = False

    def never_launch(event, _args):
        if armed and event == "subprocess.Popen":
            del _args
            raise RuntimeError("Non-launching safety fence caught an unowned origin")

    sys.addaudithook(never_launch)
    armed = True
    try:
        with pytest.raises(AssertionError):
            subprocess.run(["git", "fetch", "origin"], cwd=path, capture_output=True, check=True)
    finally:
        armed = False


def test_fixture_worker_hook_bytes_cannot_change_before_launch(git_repo, tmp_path):
    from autofix.publication_guard import publication_hook

    path, base = git_repo
    hook = publication_hook(
        tmp_path / "owned-hook",
        remote=str(path),
        branch="fix/example",
        candidate=base,
        expected=None,
    )
    with (hook / "pre-push").open("a") as out:
        out.write("\n# owned fixture mutation, never executed\n")
    armed = False

    def never_launch(event, _args):
        if armed and event == "subprocess.Popen":
            del _args
            raise RuntimeError("Non-launching safety fence caught changed hook code")

    sys.addaudithook(never_launch)
    armed = True
    try:
        with pytest.raises(AssertionError):
            subprocess.run(
                [
                    "git",
                    "-c",
                    f"core.hooksPath={hook}",
                    "push",
                    "--",
                    str(path),
                    f"{base}:refs/heads/fix/example",
                ],
                cwd=path,
                capture_output=True,
                check=True,
            )
    finally:
        armed = False
