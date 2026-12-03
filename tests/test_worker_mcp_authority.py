"""Listener-free worker-MCP target authority through an owned protocol adapter."""

import json
import threading
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import replace

import pytest

from autofix.mcp_probe import GitLabMCPProbe, MCPError
from autofix.models import Event, Job
from autofix.processes import ProcessResult
from autofix.runner import Runner
from autofix.targets import ExecutionTarget


class ReadAdapter(GitLabMCPProbe):
    def __init__(self, responses, tools):
        self.responses = deepcopy(responses)
        self.tools = tools
        self.reads = []

    def request(self, method, params=None):
        if method == "initialize":
            return {"serverInfo": {"version": "2.3.7"}}
        if method == "tools/list":
            return {"tools": [{"name": name, "inputSchema": {"properties": {}}} for name in self.tools]}
        raise AssertionError("No external stdio/network request is permitted")

    def send(self, message):
        assert message["method"] == "notifications/initialized"

    def tool(self, schema, arguments, projection):
        self.reads.append((schema["name"], arguments))
        return deepcopy(self.responses[schema["name"]])


def new_issue_adapter():
    return ReadAdapter(
        {
            "whoami": {"id": "7"},
            "get_issue": {"iid": "10", "project_id": "123", "state": "opened",
                "assignees": [{"id": "7"}], "labels": ["ready-for-agent"], "issue_type": "issue"},
            "get_branch": {"name": "main", "commit": {"id": "a" * 40}},
        },
        ["whoami", "get_issue", "get_branch"],
    )


def test_issue_new_mcp_verifies_originating_issue_and_pinned_target_base_without_an_mr():
    target = ExecutionTarget(123, "fix/issue-10", "main", "issue_new",
        base_branch_sha="a" * 40, source_branch_exists=False)
    probe = new_issue_adapter()
    evidence = probe.verify(target, 7, issue_iid=10)
    assert evidence["verified"] is True
    assert evidence["issue_iid"] == 10
    assert evidence["base_branch_sha"] == "a" * 40
    assert probe.reads == [
        ("whoami", {}),
        ("get_issue", {"project_id": "123", "issue_iid": "10"}),
        ("get_branch", {"project_id": "123", "branch_name": "main"}),
    ]


def test_public_runner_preflight_uses_supported_server_read_only_mode(settings, monkeypatch):
    seen = {}

    class Capture:
        def __init__(self, server, *_args):
            seen["server"] = deepcopy(server)

        def verify(self, _target, _owner, **_kwargs):
            return {"verified": True}

        def close(self):
            seen["closed"] = True

    monkeypatch.setattr("autofix.runner.GitLabMCPProbe", Capture)
    target = ExecutionTarget(123, "fix/example", "main", "pipeline_repair", "a" * 40, 45)
    result = Runner(settings).preflight(settings.projects[123], target, settings.workspace_dir,
        "autofix-" + "a" * 32, object())
    assert result["verified"] is True
    env = seen["server"]["environment"]
    assert env["GITLAB_READ_ONLY_MODE"] == "true"
    assert "GITLAB_DENIED_TOOLS_REGEX" not in env
    assert seen["closed"] is True


def test_runner_preflight_preserves_explicit_originating_issue_identity(settings, monkeypatch):
    seen = {}

    class Capture:
        def __init__(self, *_args):
            pass

        def verify(self, target, owner, **kwargs):
            seen.update(target=target, owner=owner, **kwargs)
            return {"verified": True}

        def close(self):
            pass

    monkeypatch.setattr("autofix.runner.GitLabMCPProbe", Capture)
    target = ExecutionTarget(123, "fix/issue-10", "main", "issue_new",
        base_branch_sha="a" * 40, source_branch_exists=False)
    result = Runner(settings).preflight(settings.projects[123], target, settings.workspace_dir,
        "autofix-" + "a" * 32, object(), issue_iid=10)
    assert result["verified"] is True
    assert seen["target"] == target
    assert seen["issue_iid"] == 10


@pytest.mark.parametrize("report_only", [False, True])
def test_public_runner_launch_profile_is_read_only_and_removed_after_completion(settings, report_only):
    seen = {}
    profile = json.loads((settings.root / "config/opencode.json").read_text())
    profile["mcp"]["servers"]["gitlab"]["environment"].update({
        "GITLAB_READ_ONLY_MODE": "false",
        "GITLAB_PERMISSION_MODE": "full",
    })
    config = settings.state_dir / "fixture-profile.json"
    config.write_text(json.dumps(profile))
    settings = replace(settings, opencode_config=config)
    job = Job(1, "fixture", Event("mr_success" if report_only else "mr_fix", 123, 45, 900))

    class Authority:
        def require_execution(self, selected):
            assert selected == job
            seen["authorized"] = True

        def effect(self, selected, effect):
            assert selected == job and effect == "agent_launch"
            seen["launch_admitted"] = True
            return nullcontext()

    class Capture:
        def run(self, _command, **kwargs):
            with kwargs["launch_admission"]():
                seen["profile_path"] = settings.state_dir / "runtime" / "autofix-fixture.json"
                assert kwargs["env"]["OPENCODE_CONFIG"] == str(seen["profile_path"])
                seen["profile"] = json.loads(seen["profile_path"].read_text())
            outcome = "reported" if report_only else "prepared"
            return ProcessResult(0, f'<autofix_result>{{"outcome":"{outcome}"}}</autofix_result>', 0)

    result = Runner(settings, automation=Authority()).run(
        job, settings.projects[123], settings.workspace_dir, "Owned fixture prompt",
        "autofix-fixture", threading.Event(), report_only=report_only,
        managed_publication=not report_only, supervisor=Capture(),
    )
    assert result.summary.outcome == ("reported" if report_only else "prepared")
    env = seen["profile"]["mcp"]["servers"]["gitlab"]["environment"]
    assert env["GITLAB_READ_ONLY_MODE"] == "true"
    assert "GITLAB_DENIED_TOOLS_REGEX" not in env
    denials = {item["resource"] for item in seen["profile"]["policies"] if item["effect"] == "deny"}
    assert "gitlab_*:*" in denials
    if report_only:
        assert {"shell:*", "edit:*"} <= denials
    else:
        assert {"shell:git push *", "shell:git -* push *", "shell:git send-pack *"} <= denials
        assert "shell:*git *push*" not in denials
    assert seen["authorized"] and seen["launch_admitted"]
    assert not seen["profile_path"].exists()


def test_managed_publication_shell_denials_block_git_push_without_blocking_push_filenames(settings):
    from fnmatch import fnmatchcase

    runner = Runner(settings)
    profile_path = runner._config("autofix-push-glob-test", settings.projects[123], managed_publication=True)
    try:
        profile = json.loads(profile_path.read_text())
    finally:
        profile_path.unlink(missing_ok=True)

    shell_denials = [
        item["resource"].removeprefix("shell:")
        for item in profile["policies"]
        if item["action"] == "tool.use"
        and item["effect"] == "deny"
        and item["resource"].startswith("shell:")
    ]

    def denied(command: str) -> bool:
        for pattern in shell_denials:
            if fnmatchcase(command, pattern):
                return True
            if pattern.endswith(" *") and fnmatchcase(command, pattern[:-2]):
                return True
        return False

    for allowed_cmd in (
        "git add apps/api/src/routes/webhooks.test.ts packages/application/src/notifications/push-enqueue.test.ts",
        'git commit -m "feat(webhooks): resolve exact email mentions" -m "Refs #2694"',
        'git commit -m "feat(webhooks): allow mention-only bot Web Push + tests"',
        "git diff -- packages/application/src/notifications/push-enqueue.test.ts",
        "pnpm exec vitest run packages/application/src/notifications/push-enqueue.test.ts",
    ):
        assert not denied(allowed_cmd), f"Falsely denied safe command: {allowed_cmd}"

    for blocked_cmd in (
        "git push",
        "git push origin fix/issue-2694",
        "git push --force origin fix/issue-2694",
        "/usr/bin/git push origin fix/issue-2694",
        "GIT_SSH_COMMAND=ssh git push origin fix/issue-2694",
        "git -C . push origin fix/issue-2694",
        "git -c http.extraheader=x push origin fix/issue-2694",
        "git send-pack origin HEAD:refs/heads/fix/issue-2694",
        "git http-push origin fix/issue-2694",
    ):
        assert denied(blocked_cmd), f"Failed to deny remote push command: {blocked_cmd}"


@pytest.mark.parametrize("change", [
    {"iid": "11"}, {"project_id": "124"}, {"state": "closed"},
    {"assignees": []}, {"assignees": [{"id": "8"}]}, {"labels": []},
    {"issue_type": "task"},
])
def test_issue_new_mcp_refuses_changed_issue_identity_or_eligibility(change):
    probe = new_issue_adapter()
    probe.responses["get_issue"].update(change)
    target = ExecutionTarget(123, "fix/issue-10", "main", "issue_new",
        base_branch_sha="a" * 40, source_branch_exists=False)
    with pytest.raises(MCPError, match="issue eligibility/project"):
        probe.verify(target, 7, issue_iid=10)


@pytest.mark.parametrize("branch", [
    {"name": "other", "commit": {"id": "a" * 40}},
    {"name": "main", "commit": {"id": "b" * 40}},
    {"name": "main", "commit": {}},
])
def test_issue_new_mcp_refuses_wrong_or_advanced_target_base(branch):
    probe = new_issue_adapter()
    probe.responses["get_branch"] = branch
    target = ExecutionTarget(123, "fix/issue-10", "main", "issue_new",
        base_branch_sha="a" * 40, source_branch_exists=False)
    with pytest.raises(MCPError, match="pinned target base"):
        probe.verify(target, 7, issue_iid=10)


@pytest.mark.parametrize("missing", ["whoami", "get_issue", "get_branch"])
def test_issue_new_mcp_refuses_missing_required_read_tool(missing):
    probe = new_issue_adapter()
    probe.tools.remove(missing)
    target = ExecutionTarget(123, "fix/issue-10", "main", "issue_new",
        base_branch_sha="a" * 40, source_branch_exists=False)
    with pytest.raises(MCPError, match="required target authority reads"):
        probe.verify(target, 7, issue_iid=10)
    assert not probe.reads


@pytest.mark.parametrize("failed_read", ["whoami", "get_issue", "get_branch"])
@pytest.mark.parametrize("status", [401, 403, 404])
def test_issue_new_mcp_never_accepts_a_failed_required_authority_read(failed_read, status):
    class WireAdapter(ReadAdapter):
        tool = GitLabMCPProbe.tool

        def request(self, method, params=None):
            if method != "tools/call":
                return super().request(method, params)
            self.reads.append((params["name"], params["arguments"]))
            if params["name"] == failed_read:
                return {"isError": True, "content": [{"type": "text", "text": f"HTTP {status}"}]}
            return {"structuredContent": self.responses[params["name"]], "content": []}

    fixture = new_issue_adapter()
    probe = WireAdapter(fixture.responses, fixture.tools)
    target = ExecutionTarget(123, "fix/issue-10", "main", "issue_new",
        base_branch_sha="a" * 40, source_branch_exists=False)
    with pytest.raises(MCPError, match=rf"Worker GitLab MCP read failed \(HTTP {status}\)"):
        probe.verify(target, 7, issue_iid=10)
    assert probe.reads[-1][0] == failed_read


@pytest.mark.parametrize("issue_iid", [None, 0, True, "invalid"])
def test_issue_new_mcp_never_infers_the_originating_issue_from_a_branch_name(issue_iid):
    probe = new_issue_adapter()
    target = ExecutionTarget(123, "fix/issue-10", "main", "issue_new",
        base_branch_sha="a" * 40, source_branch_exists=False)
    with pytest.raises(MCPError, match="originating issue"):
        probe.verify(target, 7, issue_iid=issue_iid)
    assert probe.reads == [("whoami", {})]


@pytest.mark.parametrize("change", [
    {"mr_iid": 45}, {"source_sha": "a" * 40}, {"source_branch_exists": True},
    {"source_branch_exists": None}, {"base_branch_sha": ""}, {"base_branch_sha": "not-a-sha"},
    {"base_branch_sha": None}, {"base_branch_sha": True},
])
def test_issue_new_mcp_refuses_malformed_new_target_before_target_reads(change):
    probe = new_issue_adapter()
    target = ExecutionTarget(123, "fix/issue-10", "main", "issue_new",
        base_branch_sha="a" * 40, source_branch_exists=False)
    with pytest.raises(MCPError, match="originating issue and pinned base"):
        probe.verify(replace(target, **change), 7, issue_iid=10)
    assert probe.reads == [("whoami", {})]


@pytest.mark.parametrize("identity", [None, True, 0, "8"])
def test_issue_new_mcp_refuses_missing_or_foreign_worker_identity(identity):
    probe = new_issue_adapter()
    probe.responses["whoami"]["id"] = identity
    target = ExecutionTarget(123, "fix/issue-10", "main", "issue_new",
        base_branch_sha="a" * 40, source_branch_exists=False)
    with pytest.raises(MCPError, match="identity"):
        probe.verify(target, 7, issue_iid=10)
    assert probe.reads == [("whoami", {})]


def mr_adapter():
    return ReadAdapter({"whoami": {"id": "7"}, "get_merge_request": {
        "iid": "45", "project_id": "123", "source_project_id": "123", "state": "opened",
        "author_id": "7", "source_branch": "fix/example", "target_branch": "main", "head_sha": "a" * 40,
    }}, ["whoami", "get_merge_request"])


@pytest.mark.parametrize("kind", ["pipeline_repair", "pipeline_report", "issue_existing"])
def test_existing_mr_target_kinds_keep_strict_mcp_authority(kind):
    probe = mr_adapter()
    target = ExecutionTarget(123, "fix/example", "main", kind, "a" * 40, 45)
    evidence = probe.verify(target, 7)
    assert evidence["verified"] and evidence["mr_iid"] == 45
    assert [name for name, _ in probe.reads] == ["whoami", "get_merge_request"]


@pytest.mark.parametrize("change", [
    {"iid": "46"}, {"project_id": "124"}, {"source_project_id": "124"},
    {"state": "closed"}, {"author_id": "8"}, {"source_branch": "other"},
    {"target_branch": "other"}, {"head_sha": "b" * 40},
])
def test_existing_mr_mcp_refuses_foreign_closed_or_advanced_authority(change):
    probe = mr_adapter()
    probe.responses["get_merge_request"].update(change)
    target = ExecutionTarget(123, "fix/example", "main", "pipeline_repair", "a" * 40, 45)
    with pytest.raises(MCPError, match="MR authority"):
        probe.verify(target, 7)
