"""Listener-free worker-MCP target authority through an owned protocol adapter."""

import json
import threading
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import replace

import pytest
from model_selection_helpers import fixture_model_job

from autofix.mcp_probe import GitLabMCPProbe, MCPError
from autofix.models import Event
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
            return {
                "tools": [{"name": name, "inputSchema": {"properties": {}}} for name in self.tools]
            }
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
            "get_issue": {
                "iid": "10",
                "project_id": "123",
                "state": "opened",
                "assignees": [{"id": "7"}],
                "labels": ["ready-for-agent"],
                "issue_type": "issue",
            },
            "get_branch": {"name": "main", "commit": {"id": "a" * 40}},
        },
        ["whoami", "get_issue", "get_branch"],
    )


def test_issue_new_mcp_verifies_originating_issue_and_pinned_target_base_without_an_mr():
    target = ExecutionTarget(
        123,
        "fix/issue-10",
        "main",
        "issue_new",
        base_branch_sha="a" * 40,
        source_branch_exists=False,
    )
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
    result = Runner(settings).preflight(
        settings.projects[123], target, settings.workspace_dir, "autofix-" + "a" * 32, object()
    )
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
    target = ExecutionTarget(
        123,
        "fix/issue-10",
        "main",
        "issue_new",
        base_branch_sha="a" * 40,
        source_branch_exists=False,
    )
    result = Runner(settings).preflight(
        settings.projects[123],
        target,
        settings.workspace_dir,
        "autofix-" + "a" * 32,
        object(),
        issue_iid=10,
    )
    assert result["verified"] is True
    assert seen["target"] == target
    assert seen["issue_iid"] == 10


@pytest.mark.parametrize("report_only", [False, True])
def test_public_runner_launch_profile_is_read_only_and_removed_after_completion(
    settings, store, report_only
):
    seen = {}
    profile = json.loads(settings.opencode_config.read_text())
    profile["mcp"]["servers"]["gitlab"]["environment"].update(
        {
            "GITLAB_READ_ONLY_MODE": "false",
            "GITLAB_PERMISSION_MODE": "full",
        }
    )
    config = settings.state_dir / "fixture-profile.json"
    config.write_text(json.dumps(profile))
    settings = replace(settings, opencode_config=config)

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
            return ProcessResult(
                0, f'<autofix_result>{{"outcome":"{outcome}"}}</autofix_result>', 0
            )

    with fixture_model_job(
        store, Event("mr_success" if report_only else "mr_fix", 123, 45, 900)
    ) as job:
        result = Runner(settings, automation=Authority(), models=store.model_selection).run(
            job,
            settings.projects[123],
            settings.workspace_dir,
            "Owned fixture prompt",
            "autofix-fixture",
            threading.Event(),
            report_only=report_only,
            managed_publication=not report_only,
            supervisor=Capture(),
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
    profile_path = runner._config(
        "autofix-push-glob-test", settings.projects[123], managed_publication=True
    )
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


@pytest.mark.parametrize(
    "change",
    [
        {"iid": "11"},
        {"project_id": "124"},
        {"state": "closed"},
        {"assignees": []},
        {"assignees": [{"id": "8"}]},
        {"labels": []},
        {"issue_type": "task"},
    ],
)
def test_issue_new_mcp_refuses_changed_issue_identity_or_eligibility(change):
    probe = new_issue_adapter()
    probe.responses["get_issue"].update(change)
    target = ExecutionTarget(
        123,
        "fix/issue-10",
        "main",
        "issue_new",
        base_branch_sha="a" * 40,
        source_branch_exists=False,
    )
    with pytest.raises(MCPError, match="issue eligibility/project"):
        probe.verify(target, 7, issue_iid=10)


@pytest.mark.parametrize(
    "branch",
    [
        {"name": "other", "commit": {"id": "a" * 40}},
        {"name": "main", "commit": {"id": "not-a-sha"}},
        {"name": "main", "commit": {}},
    ],
)
def test_issue_new_mcp_refuses_wrong_or_invalid_target_base(branch):
    probe = new_issue_adapter()
    probe.responses["get_branch"] = branch
    target = ExecutionTarget(
        123,
        "fix/issue-10",
        "main",
        "issue_new",
        base_branch_sha="a" * 40,
        source_branch_exists=False,
    )
    with pytest.raises(MCPError, match="pinned target base"):
        probe.verify(target, 7, issue_iid=10)


@pytest.mark.parametrize("missing", ["whoami", "get_issue", "get_branch"])
def test_issue_new_mcp_refuses_missing_required_read_tool(missing):
    probe = new_issue_adapter()
    probe.tools.remove(missing)
    target = ExecutionTarget(
        123,
        "fix/issue-10",
        "main",
        "issue_new",
        base_branch_sha="a" * 40,
        source_branch_exists=False,
    )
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
    target = ExecutionTarget(
        123,
        "fix/issue-10",
        "main",
        "issue_new",
        base_branch_sha="a" * 40,
        source_branch_exists=False,
    )
    with pytest.raises(MCPError, match=rf"Worker GitLab MCP read failed \(HTTP {status}\)"):
        probe.verify(target, 7, issue_iid=10)
    assert probe.reads[-1][0] == failed_read


@pytest.mark.parametrize("issue_iid", [None, 0, True, "invalid"])
def test_issue_new_mcp_never_infers_the_originating_issue_from_a_branch_name(issue_iid):
    probe = new_issue_adapter()
    target = ExecutionTarget(
        123,
        "fix/issue-10",
        "main",
        "issue_new",
        base_branch_sha="a" * 40,
        source_branch_exists=False,
    )
    with pytest.raises(MCPError, match="originating issue"):
        probe.verify(target, 7, issue_iid=issue_iid)
    assert probe.reads == [("whoami", {})]


@pytest.mark.parametrize(
    "change",
    [
        {"mr_iid": 45},
        {"source_sha": "a" * 40},
        {"source_branch_exists": True},
        {"source_branch_exists": None},
        {"base_branch_sha": ""},
        {"base_branch_sha": "not-a-sha"},
        {"base_branch_sha": None},
        {"base_branch_sha": True},
    ],
)
def test_issue_new_mcp_refuses_malformed_new_target_before_target_reads(change):
    probe = new_issue_adapter()
    target = ExecutionTarget(
        123,
        "fix/issue-10",
        "main",
        "issue_new",
        base_branch_sha="a" * 40,
        source_branch_exists=False,
    )
    with pytest.raises(MCPError, match="originating issue and pinned base"):
        probe.verify(replace(target, **change), 7, issue_iid=10)
    assert probe.reads == [("whoami", {})]


@pytest.mark.parametrize("identity", [None, True, 0, "8"])
def test_issue_new_mcp_refuses_missing_or_foreign_worker_identity(identity):
    probe = new_issue_adapter()
    probe.responses["whoami"]["id"] = identity
    target = ExecutionTarget(
        123,
        "fix/issue-10",
        "main",
        "issue_new",
        base_branch_sha="a" * 40,
        source_branch_exists=False,
    )
    with pytest.raises(MCPError, match="identity"):
        probe.verify(target, 7, issue_iid=10)
    assert probe.reads == [("whoami", {})]


def mr_adapter():
    return ReadAdapter(
        {
            "whoami": {"id": "7"},
            "get_merge_request": {
                "iid": "45",
                "project_id": "123",
                "source_project_id": "123",
                "state": "opened",
                "author_id": "7",
                "source_branch": "fix/example",
                "target_branch": "main",
                "head_sha": "a" * 40,
            },
        },
        ["whoami", "get_merge_request"],
    )


@pytest.mark.parametrize("kind", ["pipeline_repair", "pipeline_report", "issue_existing"])
def test_existing_mr_target_kinds_keep_strict_mcp_authority(kind):
    probe = mr_adapter()
    target = ExecutionTarget(123, "fix/example", "main", kind, "a" * 40, 45)
    evidence = probe.verify(target, 7)
    assert evidence["verified"] and evidence["mr_iid"] == 45
    assert [name for name, _ in probe.reads] == ["whoami", "get_merge_request"]


@pytest.mark.parametrize(
    "change",
    [
        {"iid": "46"},
        {"project_id": "124"},
        {"source_project_id": "124"},
        {"state": "closed"},
        {"author_id": "8"},
        {"source_branch": "other"},
        {"target_branch": "other"},
        {"head_sha": "b" * 40},
    ],
)
def test_existing_mr_mcp_refuses_foreign_closed_or_advanced_authority(change):
    probe = mr_adapter()
    probe.responses["get_merge_request"].update(change)
    target = ExecutionTarget(123, "fix/example", "main", "pipeline_repair", "a" * 40, 45)
    with pytest.raises(MCPError, match="MR authority"):
        probe.verify(target, 7)


def test_repo_opencode_config_bounds_steps_and_assigns_flash_compaction(settings):
    data = json.loads((settings.root / "config/opencode.json").read_text())
    assert data["agents"]["build"]["steps"] == 135
    assert data["agents"]["compaction"]["model"] == "litellm/tencent-minimax-m3.1-flash"
    assert data["compaction"]["auto"] is True

    # Even if a custom config omits agents.build.steps, Runner._config supplies a 135-step bound.
    minimal = json.loads((settings.root / "config/opencode.json").read_text())
    minimal.pop("agents", None)
    custom = settings.state_dir / "minimal-opencode.json"
    custom.write_text(json.dumps(minimal))
    rendered = Runner(replace(settings, opencode_config=custom))._config(
        "autofix-step-bound", settings.projects[123], managed_publication=True
    )
    try:
        loaded = json.loads(rendered.read_text())
        assert loaded["agents"]["build"]["steps"] == 135
    finally:
        rendered.unlink(missing_ok=True)


def test_configuration_digest_tracks_steps_and_compaction_without_hashing_api_keys(
    settings, tmp_path
):
    from autofix.automation import configuration_digest

    base_config = json.loads((settings.root / "config/opencode.json").read_text())
    base_config["providers"] = {"litellm": {"settings": {"apiKey": "secret-alpha"}}}
    p1 = tmp_path / "c1.json"
    p1.write_text(json.dumps(base_config))
    d1 = configuration_digest(replace(settings, opencode_config=p1))

    # Changing a provider secret must NOT alter configuration_digest.
    secret_changed = deepcopy(base_config)
    secret_changed["providers"]["litellm"]["settings"]["apiKey"] = "secret-beta"
    p2 = tmp_path / "c2.json"
    p2.write_text(json.dumps(secret_changed))
    assert configuration_digest(replace(settings, opencode_config=p2)) == d1

    # Changing build steps or compaction model MUST alter configuration_digest.
    steps_changed = deepcopy(base_config)
    steps_changed["agents"]["build"]["steps"] = 100
    p3 = tmp_path / "c3.json"
    p3.write_text(json.dumps(steps_changed))
    assert configuration_digest(replace(settings, opencode_config=p3)) != d1

    compaction_changed = deepcopy(base_config)
    compaction_changed["agents"]["compaction"]["model"] = "litellm/other-flash"
    p4 = tmp_path / "c4.json"
    p4.write_text(json.dumps(compaction_changed))
    assert configuration_digest(replace(settings, opencode_config=p4)) != d1


def test_provider_api_key_is_passed_only_to_opencode_and_redacted(settings, store, monkeypatch):
    from autofix.workspaces import safe_environment

    secret = "sk-fixture-gateway-key-1234567890"
    monkeypatch.setenv("MODEL_PROVIDER_API_KEY", secret)
    assert "MODEL_PROVIDER_API_KEY" not in safe_environment()

    cfg = replace(settings, provider_api_key=secret)
    assert secret in cfg.secrets
    seen = {}

    class Authority:
        def require_execution(self, _job):
            pass

        def effect(self, _job, _kind):
            return nullcontext()

    class Capture:
        def run(self, _command, **kwargs):
            seen["env"] = dict(kwargs["env"])
            seen["secrets"] = kwargs["secrets"]
            return ProcessResult(0, '<autofix_result>{"outcome":"prepared"}</autofix_result>', 0)

    with fixture_model_job(store, Event("mr_fix", 123, 45, 900)) as job:
        Runner(cfg, automation=Authority(), models=store.model_selection).run(
            job,
            cfg.projects[123],
            cfg.workspace_dir,
            "prompt",
            "autofix-key-test",
            threading.Event(),
            managed_publication=True,
            supervisor=Capture(),
        )
    assert seen["env"]["MODEL_PROVIDER_API_KEY"] == secret
    assert secret in seen["secrets"]


def test_mcp_toolsets_are_narrowed_per_job_while_preflight_keeps_core_authority_reads(
    settings, store, monkeypatch
):
    preflight_seen = {}

    class ProbeCapture:
        def __init__(self, server, *_args):
            preflight_seen["env"] = dict(server["environment"])

        def verify(self, _target, _owner, **_kwargs):
            return {"verified": True}

        def close(self):
            pass

    monkeypatch.setattr("autofix.runner.GitLabMCPProbe", ProbeCapture)
    target_new = ExecutionTarget(
        123,
        "fix/issue-10",
        "main",
        "issue_new",
        base_branch_sha="a" * 40,
        source_branch_exists=False,
    )
    Runner(settings).preflight(
        settings.projects[123],
        target_new,
        settings.workspace_dir,
        "autofix-" + "d" * 32,
        object(),
        issue_iid=10,
    )
    # Preflight needs whoami + get_issue + get_branch + get_merge_request from core.
    assert preflight_seen["env"]["GITLAB_TOOLSETS"] == "core"

    class Authority:
        def require_execution(self, _job):
            pass

        def effect(self, _job, _kind):
            return nullcontext()

    def run_and_capture(event, target_kind):
        seen_cfg = {}

        class Capture:
            def run(self, _command, **kwargs):
                seen_cfg["data"] = json.loads(
                    (settings.state_dir / "runtime" / "autofix-ts-test.json").read_text()
                )
                return ProcessResult(
                    0, '<autofix_result>{"outcome":"prepared"}</autofix_result>', 0
                )

        with fixture_model_job(store, event) as job:
            Runner(settings, automation=Authority(), models=store.model_selection).run(
                job,
                settings.projects[123],
                settings.workspace_dir,
                "prompt",
                "autofix-ts-test",
                threading.Event(),
                managed_publication=True,
                supervisor=Capture(),
                target_kind=target_kind,
            )
        return seen_cfg["data"]["mcp"]["servers"]["gitlab"]["environment"]

    issue_new_env = run_and_capture(Event("issue_fix", 123, 10, branch="fix/issue-10"), "issue_new")
    assert issue_new_env["GITLAB_TOOLSETS"] == "issues"
    assert "GITLAB_TOOLS" not in issue_new_env

    issue_existing_env = run_and_capture(
        Event("issue_fix", 123, 10, branch="fix/issue-10"), "issue_existing"
    )
    assert issue_existing_env["GITLAB_TOOLSETS"] == "issues"
    assert "get_merge_request" in issue_existing_env["GITLAB_TOOLS"]

    mr_env = run_and_capture(Event("mr_fix", 123, 45, 900, branch="fix/example"), "pipeline_repair")
    assert mr_env["GITLAB_TOOLSETS"] == "merge_requests,pipelines"
    assert "get_issue" in mr_env["GITLAB_TOOLS"]
