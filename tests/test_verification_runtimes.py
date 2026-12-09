import hashlib
import json
import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from autofix.automation import configuration_digest
from autofix.config import Settings


def prepared(settings, tmp_path, workspace=None):
    directory = tmp_path / "prepared"
    directory.mkdir(mode=0o700)
    if workspace is None:
        workspace = tmp_path / "clone"
        workspace.mkdir(mode=0o700)
        (workspace / ".git").mkdir(mode=0o700)
    (workspace / "pnpm-lock.yaml").write_text("locked dependencies\n")
    (workspace / "vitest.config.ts").write_text(
        "export default { test: { environment: 'node' } };\n"
    )

    def bundle(name, version, contents):
        root = directory / name
        root.mkdir(mode=0o700)
        files = {}
        for relative, value in contents.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            path.write_text(value)
            path.chmod(0o600)
            files[relative] = hashlib.sha256(value.encode()).hexdigest()
        for path in root.rglob("*"):
            if path.is_dir():
                path.chmod(0o700)
        return {"path": name, "version": version, "files": files, "links": {}}

    unit = bundle(
        "unit",
        "3.2.4",
        {
            "node_modules/vitest/package.json": json.dumps({"name": "vitest", "version": "3.2.4"}),
            "node_modules/vitest/vitest.mjs": "// fixture CLI; never executed\n",
        },
    )
    mcp = bundle(
        "gitlab",
        "2.3.7",
        {
            "node_modules/@zereight/mcp-gitlab/package.json": json.dumps(
                {
                    "name": "@zereight/mcp-gitlab",
                    "version": "2.3.7",
                    "dependencies": {"pino": "^9.7.0"},
                }
            ),
            "node_modules/@zereight/mcp-gitlab/build/index.js": "// fixture server; never executed\n",
            "node_modules/pino/package.json": json.dumps({"name": "pino", "version": "9.14.0"}),
        },
    )
    descriptor = directory / "runtime.json"
    descriptor.write_text(
        json.dumps(
            {
                "format_version": 1,
                "projects": {
                    "123": {
                        "lock_sha256": hashlib.sha256(
                            (workspace / "pnpm-lock.yaml").read_bytes()
                        ).hexdigest(),
                        "config_sha256": hashlib.sha256(
                            (workspace / "vitest.config.ts").read_bytes()
                        ).hexdigest(),
                        "runtime": unit,
                    }
                },
                "gitlab_mcp": mcp,
            }
        )
    )
    descriptor.chmod(0o600)
    return replace(settings, execution_runtime_file=descriptor), workspace


def test_prepared_runtime_configuration_is_opt_in_without_creating_state(tmp_path):
    root = tmp_path / "configuration"
    (root / "config").mkdir(parents=True)
    (root / "config/projects.toml").write_text("[[projects]]\nid=123\npath='team/service'\n")

    loaded = Settings.load(
        root,
        environ={
            "STATE_DIR": "state",
            "WORKSPACE_DIR": "workspaces",
            "EXECUTION_RUNTIME_FILE": "prepared/runtime.json",
        },
    )

    assert loaded.execution_runtime_file == root / "prepared/runtime.json"
    assert not loaded.state_dir.exists()
    assert not loaded.workspace_dir.exists()


def test_execution_identity_changes_when_prepared_runtime_descriptor_changes(settings, tmp_path):
    directory = tmp_path / "prepared"
    directory.mkdir(mode=0o700)
    descriptor = directory / "runtime.json"
    descriptor.write_text('{"format_version":1}')
    descriptor.chmod(0o600)
    configured = replace(settings, execution_runtime_file=descriptor)
    before = configuration_digest(configured)

    descriptor.write_text('{"format_version":2}')

    assert configuration_digest(configured) != before


def test_prepared_runtime_supplies_workspace_tools_and_literal_mcp_node_modules(settings, tmp_path):
    from autofix.verification_runtimes import VerificationRuntimes

    configured, workspace = prepared(settings, tmp_path)
    profile = SimpleNamespace(
        checks=(SimpleNamespace(kind="unit", path="regression.unit.test.ts"),)
    )

    lease = VerificationRuntimes(configured).prepare(
        configured.projects[123], profile, workspace, "autofix-" + "a" * 32
    )

    assert (
        json.loads((workspace / "node_modules/vitest/package.json").read_text())["version"]
        == "3.2.4"
    )
    command = lease.mcp_server()["command"]
    assert command[0] == "node"
    assert "node_modules/@zereight/mcp-gitlab/build/index.js" in command[1]
    assert (workspace / "node_modules/vitest").resolve().is_relative_to(configured.state_dir)


def test_prepared_runtime_refuses_changed_source_assets_before_mcp_launch(settings, tmp_path):
    from autofix.verification_runtimes import VerificationRuntimeError, VerificationRuntimes

    configured, workspace = prepared(settings, tmp_path)
    profile = SimpleNamespace(
        checks=(SimpleNamespace(kind="unit", path="regression.unit.test.ts"),)
    )
    lease = VerificationRuntimes(configured).prepare(
        configured.projects[123], profile, workspace, "autofix-" + "b" * 32
    )
    source = configured.execution_runtime_file.parent / "gitlab/node_modules/pino/package.json"
    source.write_text('{"name":"pino","version":"different"}')

    with pytest.raises(VerificationRuntimeError, match="changed"):
        lease.mcp_server()


def test_worker_command_uses_fresh_tools_and_retains_the_agent_view(settings, tmp_path):
    from autofix.verification_runtimes import VerificationRuntimes

    configured, workspace = prepared(settings, tmp_path)
    check = SimpleNamespace(kind="unit", path="regression.unit.test.ts")
    lease = VerificationRuntimes(configured).prepare(
        configured.projects[123], SimpleNamespace(checks=(check,)), workspace, "autofix-" + "c" * 32
    )
    agent_cli = workspace / "node_modules/vitest/vitest.mjs"
    agent_cli.chmod(0o600)
    agent_cli.write_text("agent-modified runtime\n")

    command = lease.unit_command(check)

    assert Path(command[1]).read_text() == "// fixture CLI; never executed\n"
    retained = Path(lease.evidence["retained_agent_view"])
    assert (retained / "vitest/vitest.mjs").read_text() == "agent-modified runtime\n"
    assert (
        workspace / "node_modules/vitest/vitest.mjs"
    ).read_text() == "// fixture CLI; never executed\n"


def test_runner_preflight_uses_prepared_mcp_without_npx_or_installation(settings, tmp_path):
    from autofix.runner import Runner
    from autofix.targets import ExecutionTarget
    from autofix.verification_runtimes import VerificationRuntimes

    configured, workspace = prepared(settings, tmp_path)
    check = SimpleNamespace(kind="unit", path="regression.unit.test.ts")
    marker = "autofix-" + "d" * 32
    lease = VerificationRuntimes(configured).prepare(
        configured.projects[123], SimpleNamespace(checks=(check,)), workspace, marker
    )

    class OfflineMCPTransport:
        def __init__(self, server, *_args):
            self.server = server

        def verify(self, *_args, **_kwargs):
            command = self.server["command"]
            return {
                "verified": command[0] == "node" and Path(command[1]).is_file(),
                "read_only": self.server["environment"]["GITLAB_READ_ONLY_MODE"],
                "token_scoped": self.server["environment"]["GITLAB_ALLOWED_PROJECT_IDS"],
            }

        def close(self):
            pass

    runner = Runner(configured, mcp_probe_factory=OfflineMCPTransport)
    target = ExecutionTarget(123, "fix/example", "main", "pipeline_repair", "a" * 40, 45)

    proof = runner.preflight(
        configured.projects[123],
        target,
        workspace,
        marker,
        threading.Event(),
        execution_runtime=lease,
    )

    assert proof == {"verified": True, "read_only": "true", "token_scoped": "123"}


def test_real_worker_checks_use_cached_cli_and_offline_environment(settings, tmp_path, git_repo):
    from test_general_automation_checks import Reporter

    from autofix.models import Event, Job
    from autofix.repair_checks import RepairChecks, RepairProfile, RequiredCheck
    from autofix.targets import ExecutionTarget
    from autofix.verification_runtimes import VerificationRuntimes
    from autofix.workspaces import git, safe_environment

    workspace, _ = git_repo
    configured, workspace = prepared(settings, tmp_path, workspace)
    (workspace / ".gitignore").write_text("node_modules/\n")
    (workspace / "regression.unit.test.ts").write_text("owned test fixture\n")
    environment = safe_environment()
    git(workspace, "add", ".", env=environment)
    git(workspace, "commit", "-m", "test: disposable runtime inputs", env=environment)
    base = git(workspace, "rev-parse", "HEAD", env=environment)
    (workspace / "source.txt").write_text("prepared correction\n")
    git(workspace, "commit", "-am", "fix: disposable candidate", env=environment)
    profile_path = tmp_path / "profile.json"
    profile_path.write_text("owned profile fixture\n")
    profile = RepairProfile(
        profile_path,
        hashlib.sha256(profile_path.read_bytes()).hexdigest(),
        123,
        45,
        "fix/example",
        "main",
        base,
        "unit fixture only",
        ("source.txt",),
        (RequiredCheck("unit", "regression.unit.test.ts", 2),),
    )
    marker = "autofix-" + "e" * 32
    lease = VerificationRuntimes(configured).prepare(
        configured.projects[123], profile, workspace, marker
    )
    target = ExecutionTarget(123, "fix/example", "main", "pipeline_repair", base, 45)
    job = Job(1, "fixture", Event("mr_fix", 123, 45, 900, base, "fix/example"))

    class OfflineReporter(Reporter):
        def run(self, command, *, env, **kwargs):
            assert command[0] == "node"
            assert "--import=" in env["NODE_OPTIONS"]
            return super().run(command, env=env, **kwargs)

    checked = RepairChecks(configured, supervisor=OfflineReporter()).run(
        job, target, profile, workspace, base, marker, threading.Event(), execution_runtime=lease
    )

    assert checked.evidence["verified"] is True
    assert checked.evidence["checks"][0]["executed_cases"] == 2
    assert lease.evidence["fresh_worker_view"] is True


def test_normal_agent_run_prepares_runtime_without_a_custom_execution_factory(
    settings, store, tmp_path
):
    from general_automation_helpers import claim_manual, policy_worker

    from autofix.runner import Runner
    from autofix.verification_runtimes import runtime_identity

    inputs = tmp_path / "inputs"
    inputs.mkdir(mode=0o700)
    configured, example = prepared(settings, inputs)
    worker_root = tmp_path / "worker"
    worker_root.mkdir(mode=0o700)

    class OfflineMCPTransport:
        def __init__(self, server, *_args):
            assert server["command"][0] == "node"

        def verify(self, *_args, **_kwargs):
            return {"verified": True, "fixture_only": True}

        def close(self):
            pass

    class OfflineProcessTransport:
        scoped = False

        def cleanup(self, *_args):
            pass

        def run(self, command, *, env, log_path, **_kwargs):
            assert command[:2] == ["opencode", "run"]
            assert env["OPENCODE_DB"] == ":memory:"
            assert Path(env["TMPDIR"]).is_relative_to(configured.state_dir)
            assert env["NPM_CONFIG_OFFLINE"] == "true"
            config = json.loads(Path(env["OPENCODE_CONFIG"]).read_text())
            assert config["mcp"]["servers"]["gitlab"]["command"][0] == "node"
            log_path.write_text("In-process model-output fixture; no model was launched.\n")
            summary = '<autofix_result>{"outcome":"needs_human","root_cause":"fixture stop"}</autofix_result>'
            output = json.dumps({"type": "text", "part": {"text": summary}})
            return SimpleNamespace(returncode=0, cancelled=False, peak_mb=0, output=output)

    runner = Runner(configured, automation=store.automation, mcp_probe_factory=OfflineMCPTransport)

    with policy_worker(
        configured,
        store,
        worker_root,
        runner=runner,
        supervisor=OfflineProcessTransport(),
        seed_files={
            "pnpm-lock.yaml": (example / "pnpm-lock.yaml").read_text(),
            "vitest.config.ts": (example / "vitest.config.ts").read_text(),
            ".gitignore": "node_modules/\n",
        },
    ) as fixture:
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        report = store.report(job.id)

    assert report["execution_runtime"]["descriptor_sha256"] == runtime_identity(
        configured.execution_runtime_file
    )
    assert report["outcome"] == "needs_human"
    assert report["publication"]["verified"] is False


def test_incomplete_mcp_dependencies_are_refused_before_a_lease_is_created(settings, tmp_path):
    from autofix.verification_runtimes import VerificationRuntimeError, VerificationRuntimes

    configured, workspace = prepared(settings, tmp_path)
    descriptor = configured.execution_runtime_file
    data = json.loads(descriptor.read_text())
    del data["gitlab_mcp"]["files"]["node_modules/pino/package.json"]
    (descriptor.parent / "gitlab/node_modules/pino/package.json").unlink()
    descriptor.write_text(json.dumps(data))
    profile = SimpleNamespace(
        checks=(SimpleNamespace(kind="unit", path="regression.unit.test.ts"),)
    )

    with pytest.raises(VerificationRuntimeError, match="dependency"):
        VerificationRuntimes(configured).prepare(
            configured.projects[123], profile, workspace, "autofix-" + "f" * 32
        )


def test_prepared_assets_can_be_validated_while_held_without_materializing(settings, tmp_path):
    from autofix.verification_runtimes import VerificationRuntimes, runtime_identity

    configured, workspace = prepared(settings, tmp_path)
    before = sorted(configured.state_dir.rglob("*"))

    identity = VerificationRuntimes(configured).validate()

    assert identity == runtime_identity(configured.execution_runtime_file)
    assert sorted(configured.state_dir.rglob("*")) == before
    assert not (workspace / "node_modules").exists()


def test_held_runtime_constructor_does_not_prepare_tools_or_start_external_work(
    settings, store, tmp_path, monkeypatch
):
    import subprocess

    import requests

    from autofix.runtime import Runtime

    configured, workspace = prepared(settings, tmp_path)
    before = sorted(configured.state_dir.rglob("*"))

    def forbidden(*_args, **_kwargs):
        pytest.fail("Held construction must not start a process or make a request")

    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(requests.Session, "request", forbidden)
    runtime = Runtime(configured, offline=True)

    assert runtime.automation.snapshot()["state"] == "held"
    assert runtime.worker is None and runtime.threads == []
    assert sorted(configured.state_dir.rglob("*")) == before
    assert not (workspace / "node_modules").exists()


def test_runtime_materialization_refuses_a_redirected_state_directory(settings, tmp_path):
    from autofix.verification_runtimes import VerificationRuntimeError, VerificationRuntimes

    configured, workspace = prepared(settings, tmp_path)
    external = tmp_path / "unrelated"
    external.mkdir(mode=0o700)
    runtime = configured.state_dir / "runtime"
    runtime.rmdir()  # Empty directory owned by this fixture, never operational state.
    runtime.symlink_to(external, target_is_directory=True)
    profile = SimpleNamespace(
        checks=(SimpleNamespace(kind="unit", path="regression.unit.test.ts"),)
    )

    with pytest.raises(VerificationRuntimeError, match="state"):
        VerificationRuntimes(configured).prepare(
            configured.projects[123], profile, workspace, "autofix-" + "1" * 32
        )
    assert list(external.iterdir()) == []


def test_project_identity_must_match_the_configured_runtime_scope(settings, tmp_path):
    from autofix.models import Project
    from autofix.verification_runtimes import VerificationRuntimeError, VerificationRuntimes

    configured, workspace = prepared(settings, tmp_path)
    profile = SimpleNamespace(
        checks=(SimpleNamespace(kind="unit", path="regression.unit.test.ts"),)
    )

    with pytest.raises(VerificationRuntimeError, match="project"):
        VerificationRuntimes(configured).prepare(
            Project(123, "different/project"), profile, workspace, "autofix-" + "2" * 32
        )


def test_release_qualification_refuses_changed_prepared_assets_without_enablement(
    settings, tmp_path
):
    from test_mr_release_qualification import qualification_fixture

    from autofix.automation import AutomationError
    from autofix.release_qualification import MRReleaseQualification

    inputs = tmp_path / "inputs"
    inputs.mkdir(mode=0o700)
    configured, _workspace = prepared(settings, inputs)
    fixtures = tmp_path / "qualification"
    fixtures.mkdir(mode=0o700)
    configuration, package, request, _ = qualification_fixture(configured, fixtures)
    qualification = MRReleaseQualification(configuration, package_dir=package)
    assert qualification.qualify(request).worker_controlled is True
    source = configured.execution_runtime_file.parent / "unit/node_modules/vitest/vitest.mjs"
    source.write_text("changed after owner review\n")

    with pytest.raises(AutomationError) as refused:
        qualification.qualify(request)

    assert refused.value.code == "execution_runtime_required"
    assert qualification.identities() == {"release_id": None, "policy_digest": None}


def test_worker_runtime_refuses_changed_workspace_dependency_inputs(settings, tmp_path):
    from autofix.verification_runtimes import VerificationRuntimeError, VerificationRuntimes

    configured, workspace = prepared(settings, tmp_path)
    check = SimpleNamespace(kind="unit", path="regression.unit.test.ts")
    lease = VerificationRuntimes(configured).prepare(
        configured.projects[123], SimpleNamespace(checks=(check,)), workspace, "autofix-" + "3" * 32
    )
    (workspace / "vitest.config.ts").write_text("unreviewed test configuration\n")

    with pytest.raises(VerificationRuntimeError, match="lock/config"):
        lease.unit_command(check)


def test_private_relative_virtual_store_links_remain_inside_the_owned_runtime(settings, tmp_path):
    from autofix.verification_runtimes import VerificationRuntimes

    configured, workspace = prepared(settings, tmp_path)
    descriptor = configured.execution_runtime_file
    data = json.loads(descriptor.read_text())
    unit = descriptor.parent / "unit"
    (unit / "packages").mkdir(mode=0o700)
    (unit / "node_modules/vitest").rename(unit / "packages/vitest")
    (unit / "node_modules/vitest").symlink_to("../packages/vitest", target_is_directory=True)
    runtime = data["projects"]["123"]["runtime"]
    runtime["files"] = {
        name.replace("node_modules/vitest/", "packages/vitest/"): value
        for name, value in runtime["files"].items()
    }
    runtime["links"] = {"node_modules/vitest": "../packages/vitest"}
    descriptor.write_text(json.dumps(data))
    check = SimpleNamespace(kind="unit", path="regression.unit.test.ts")
    lease = VerificationRuntimes(configured).prepare(
        configured.projects[123], SimpleNamespace(checks=(check,)), workspace, "autofix-" + "4" * 32
    )

    command = lease.unit_command(check)

    assert Path(command[1]).resolve().is_relative_to(configured.state_dir)
    assert Path(command[1]).read_text() == "// fixture CLI; never executed\n"


def test_normal_agent_run_carries_prepared_runtime_through_independent_checks(
    settings, store, tmp_path
):
    from general_automation_helpers import claim_manual, policy_worker
    from test_general_automation_checks import Reporter

    from autofix.publication import PublicationResult
    from autofix.runner import Runner
    from autofix.workspaces import git, safe_environment

    inputs = tmp_path / "inputs"
    inputs.mkdir(mode=0o700)
    configured, example = prepared(settings, inputs)
    fixtures = tmp_path / "worker"
    fixtures.mkdir(mode=0o700)

    class OfflineMCP:
        def __init__(self, server, *_args):
            assert server["command"][0] == "node"

        def verify(self, *_args, **_kwargs):
            return {"verified": True, "fixture_only": True}

        def close(self):
            pass

    class PreparedModelOutput:
        scoped = False

        def cleanup(self, *_args):
            pass

        def run(self, _command, *, cwd, log_path, **_kwargs):
            (cwd / "src/example.ts").write_text("owned prepared fixture\n")
            environment = safe_environment()
            git(cwd, "config", "user.name", "Fixture", env=environment)
            git(cwd, "config", "user.email", "fixture@example.invalid", env=environment)
            git(cwd, "commit", "-am", "fix: disposable candidate", env=environment)
            log_path.write_text("Fake model output; no model or provider call.\n")
            block = '<autofix_result>{"outcome":"prepared","branch":"fix/example"}</autofix_result>'
            return SimpleNamespace(
                returncode=0,
                cancelled=False,
                peak_mb=0,
                output=json.dumps({"type": "text", "part": {"text": block}}),
            )

    class IndependentReporter(Reporter):
        def run(self, command, **kwargs):
            assert command[0] == "node"
            return super().run(command, **kwargs)

    runner = Runner(configured, automation=store.automation, mcp_probe_factory=OfflineMCP)
    with policy_worker(
        configured,
        store,
        fixtures,
        runner=runner,
        supervisor=PreparedModelOutput(),
        check_supervisor=IndependentReporter(),
        seed_files={
            "pnpm-lock.yaml": (example / "pnpm-lock.yaml").read_text(),
            "vitest.config.ts": (example / "vitest.config.ts").read_text(),
            ".gitignore": "node_modules/\n",
        },
    ) as fixture:
        job = claim_manual(fixture)
        target = fixture.worker.resolver.resolve(job, fixture.settings.projects[123]).target
        assert store.bind_target(job, target)
        authorization = fixture.policies.authorize(job, target, intake_source="manual")
        completed = fixture.runs.execute(
            job,
            target,
            1,
            authorization=authorization,
            publish=lambda *_args: PublicationResult("reported", {"fixture_only": True}),
        )

    assert completed.details["worker_verification"]["verified"] is True
    assert completed.details["execution_runtime"]["fresh_worker_view"] is True
    assert completed.details["worker_verification"]["checks"][0]["executed_cases"] == 2
    assert list((configured.state_dir / "runtime").glob("*-execution")) == []


def test_verification_lease_close_removes_readonly_exec_dir_and_is_idempotent(settings, tmp_path):
    from autofix.verification_runtimes import VerificationRuntimes

    configured, workspace = prepared(settings, tmp_path)
    check = SimpleNamespace(kind="unit", path="regression.unit.test.ts")
    lease = VerificationRuntimes(configured).prepare(
        configured.projects[123], SimpleNamespace(checks=(check,)), workspace, "autofix-" + "5" * 32
    )
    outside = tmp_path / "outside"
    outside.mkdir(mode=0o700)
    preserved_target = outside / "keep.txt"
    preserved_target.write_text("do not delete\n")

    # Simulate Go-style read-only cache dirs (0o555), unreadable subdirs (0o000),
    # read-only files (0o444), and a symlink pointing outside the execution root.
    go_cache = lease.root / "go-state" / "gocache"
    go_cache.mkdir(parents=True, mode=0o700)
    cached_file = go_cache / "artifact.a"
    cached_file.write_text("cached\n")
    cached_file.chmod(0o444)
    go_cache.chmod(0o555)
    (lease.root / "go-state").chmod(0o555)

    locked = lease.root / "locked-dir"
    locked.mkdir(mode=0o700)
    (locked / "nested.txt").write_text("nested\n")
    locked.chmod(0o000)

    (lease.root / "escape-link").symlink_to(outside, target_is_directory=True)

    assert lease.root.exists()
    lease.close()
    assert lease.closed is True
    assert not lease.root.exists()
    assert preserved_target.read_text() == "do not delete\n"

    # Calling close() again is a no-op and never raises.
    lease.close()
    assert lease.closed is True


def test_verification_lease_close_refuses_symlinked_root(tmp_path):
    from autofix.verification_runtimes import VerificationLease

    target = tmp_path / "real-dir"
    target.mkdir(mode=0o700)
    sentinel = target / "sentinel.txt"
    sentinel.write_text("untouched\n")
    link = tmp_path / "symlink-execution"
    link.symlink_to(target, target_is_directory=True)

    lease = VerificationLease(
        tmp_path / "runtime.json",
        "0" * 64,
        None,
        None,
        link,
        tmp_path,
        tmp_path,
        None,
        "autofix-" + "6" * 32,
        (),
        {},
    )
    lease.close()

    assert lease.closed is True
    assert link.is_symlink()
    assert sentinel.read_text() == "untouched\n"


def test_verification_runtime_prepare_cleans_up_root_on_partial_failure(
    settings, tmp_path, monkeypatch
):
    from autofix.verification_runtimes import VerificationRuntimeError, VerificationRuntimes

    configured, workspace = prepared(settings, tmp_path)
    check = SimpleNamespace(kind="unit", path="regression.unit.test.ts")
    marker = "autofix-" + "7" * 32

    def fail_attach(_workspace, _materialized):
        raise OSError("simulated failure after materialization")

    monkeypatch.setattr("autofix.verification_runtimes._attach_modules", fail_attach)

    with pytest.raises(VerificationRuntimeError):
        VerificationRuntimes(configured).prepare(
            configured.projects[123], SimpleNamespace(checks=(check,)), workspace, marker
        )

    assert not (configured.state_dir / "runtime" / f"{marker}-execution").exists()
