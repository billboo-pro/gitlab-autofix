"""Radar V1.1 no-model fixtures: Go/Jest/Playwright checks and prepared toolchains."""

import hashlib
import json
import subprocess
import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_standing_automation_policies import policy_data, write_policy

from autofix.automation_policies import StandingAutomationPolicies
from autofix.models import Event, Identity, Job, Project
from autofix.repair_checks import RepairChecks, RepairError, RepairProfile, RequiredCheck
from autofix.targets import ExecutionTarget, TargetResolver


def git(path, *args):
    return subprocess.run(
        ["git", *args], cwd=path, capture_output=True, text=True, check=True
    ).stdout.strip()


class RadarReporter:
    """Owned in-process supervisor fixture; it starts no real toolchain."""

    def __init__(self, *, fail="", returncode=0):
        self.fail = fail
        self.returncode = returncode
        self.commands = []

    def cleanup(self, *_):
        pass

    def run(self, command, *, cwd, **kwargs):
        argv = list(command)
        self.commands.append(argv)
        if argv[-1] == "version" or "--version" in argv:
            if argv[0] == "go" or argv[0].endswith("/bin/go"):
                output = "go version go1.25.3 linux/amd64\n"
            elif any("jest" in value for value in argv):
                output = "29.7.0\n"
            else:
                output = "Version 1.56.1\n"
            return SimpleNamespace(returncode=0, peak_mb=0, cancelled=False, output=output)
        if "test" in argv and "-json" in argv:
            action = "fail" if self.fail == "go" else "pass"
            lines = [
                {"Action": "run", "Test": "TestRadarOne"},
                {"Action": action, "Test": "TestRadarOne"},
                {"Action": "run", "Test": "TestRadarTwo"},
                {"Action": action, "Test": "TestRadarTwo"},
            ]
            return SimpleNamespace(
                returncode=self.returncode if self.fail == "go" else 0,
                peak_mb=0,
                cancelled=False,
                output="\n".join(json.dumps(line) for line in lines) + "\n",
            )
        if "jest" in argv:
            selected = next(value[2:] for value in argv if value.startswith("./"))
            report = (
                next(value.split("=", 1)[1] for value in argv if value.startswith("--outputFile="))
                if any(value.startswith("--outputFile=") for value in argv)
                else argv[argv.index("--outputFile") + 1]
            )
            data = {
                "success": self.fail != "jest",
                "numTotalTests": 2,
                "numPassedTests": 2 if self.fail != "jest" else 1,
                "numFailedTests": 1 if self.fail == "jest" else 0,
                "numPendingTests": 0,
                "numTodoTests": 0,
                "testResults": [
                    {
                        "name": str(cwd / selected),
                        "assertionResults": [
                            {"fullName": "radar one", "status": "passed"},
                            {
                                "fullName": "radar two",
                                "status": "failed" if self.fail == "jest" else "passed",
                            },
                        ],
                    }
                ],
            }
            Path(report).write_text(json.dumps(data))
            return SimpleNamespace(
                returncode=self.returncode if self.fail == "jest" else 0,
                peak_mb=0,
                cancelled=False,
            )
        if "playwright" in argv:
            selected = next(value for value in argv if value.endswith(".spec.ts"))
            output = json.dumps(
                {
                    "stats": {
                        "expected": 2 if self.fail != "playwright" else 1,
                        "unexpected": 1 if self.fail == "playwright" else 0,
                        "skipped": 0,
                        "flaky": 0,
                    },
                    "suites": [{"file": str(Path(cwd) / selected), "specs": []}],
                }
            )
            return SimpleNamespace(
                returncode=self.returncode if self.fail == "playwright" else 0,
                peak_mb=0,
                cancelled=False,
                output=output,
            )
        return SimpleNamespace(
            returncode=self.returncode if self.fail else 0,
            peak_mb=0,
            cancelled=False,
        )


def radar_workspace(tmp_path):
    path = tmp_path / "radar"
    path.mkdir()
    git(path, "init", "-b", "fix/example")
    git(path, "config", "user.name", "Fixture")
    git(path, "config", "user.email", "fixture@example.invalid")
    (path / "backend").mkdir()
    (path / "frontend/src").mkdir(parents=True)
    (path / "frontend/e2e").mkdir(parents=True)
    (path / "backend/main.go").write_text("package main\n")
    (path / "frontend/src/app.test.tsx").write_text("// owned Jest fixture\n")
    (path / "frontend/e2e/radar.spec.ts").write_text("// owned Playwright fixture\n")
    git(path, "add", ".")
    git(path, "commit", "-m", "test: Radar check base")
    base = git(path, "rev-parse", "HEAD")
    (path / "backend/main.go").write_text("package main\n\nfunc main() {}\n")
    git(path, "commit", "-am", "fix: Radar candidate")
    return path, base


def radar_profile(tmp_path, base):
    profile_path = tmp_path / "radar-profile.json"
    profile_path.write_text("owned Radar profile fixture\n")
    profile_path.chmod(0o600)
    return RepairProfile(
        profile_path,
        hashlib.sha256(profile_path.read_bytes()).hexdigest(),
        123,
        45,
        "fix/example",
        "main",
        base,
        "Radar Go/Jest/Playwright fixture only",
        ("backend/*", "frontend/*"),
        (
            RequiredCheck("go-vet", "backend", 1),
            RequiredCheck("go-build", "backend", 1),
            RequiredCheck("go-test", "backend", 2),
            RequiredCheck("jest", "frontend/src/app.test.tsx", 2),
            RequiredCheck("playwright", "frontend/e2e/radar.spec.ts", 2),
        ),
    )


def test_project_scope_and_overrides_change_the_configuration_identity(settings):
    from autofix.automation import configuration_digest

    base = configuration_digest(settings)
    with_radar = replace(
        settings,
        projects={
            123: Project(123, "team/service"),
            7971: Project(7971, "devops/scripts/radar"),
        },
    )
    with_label = replace(
        settings,
        projects={123: Project(123, "team/service", issue_label="radar-ready")},
    )

    assert configuration_digest(with_radar) != base
    assert configuration_digest(with_label) != base


def test_radar_policy_accepts_go_jest_and_playwright_kinds(settings):
    data = policy_data()
    data["rules"][0]["allowed_changes"] = ["backend/*", "frontend/*"]
    data["rules"][0]["checks"] = [
        {"kind": "go-vet", "path": "backend", "minimum_cases": 1, "create": False},
        {"kind": "go-build", "path": "backend", "minimum_cases": 1, "create": False},
        {"kind": "go-test", "path": "backend", "minimum_cases": 2, "create": False},
        {
            "kind": "jest",
            "path": "frontend/src/app.test.tsx",
            "minimum_cases": 2,
            "create": False,
        },
        {
            "kind": "playwright",
            "path": "frontend/e2e/radar.spec.ts",
            "minimum_cases": 2,
            "create": False,
        },
    ]
    write_policy(settings, data)
    policies = StandingAutomationPolicies.load(settings, Identity(7, "fixture-owner"))
    job = Job(1, "fixture", Event("mr_fix", 123, 45, 900, "a" * 40, "fix/example"))

    bound = policies.authorize(
        job,
        ExecutionTarget(123, "fix/example", "main", "pipeline_repair", "a" * 40, 45),
        intake_source="webhook",
    )

    assert [check.kind for check in bound.verification.checks] == [
        "go-vet",
        "go-build",
        "go-test",
        "jest",
        "playwright",
    ]


def test_go_jest_and_playwright_checks_bind_worker_evidence(settings, tmp_path):
    workspace, base = radar_workspace(tmp_path)
    job = Job(1, "fixture", Event("mr_fix", 123, 45, 900, base, "fix/example"))
    target = ExecutionTarget(123, "fix/example", "main", "pipeline_repair", base, 45)
    reporter = RadarReporter()

    checked = RepairChecks(settings, supervisor=reporter).run(
        job,
        target,
        radar_profile(tmp_path, base),
        workspace,
        base,
        "autofix-" + "a" * 32,
        threading.Event(),
    )

    evidence = checked.evidence
    assert evidence["verified"] is True
    assert evidence["owner"] == "worker"
    assert [item["kind"] for item in evidence["checks"]] == [
        "go-vet",
        "go-build",
        "go-test",
        "jest",
        "playwright",
    ]
    assert [item["executed_cases"] for item in evidence["checks"]] == [1, 1, 2, 2, 2]
    assert {
        item["runner_version"] for item in evidence["checks"]
    } == {"1.25.3", "29.7.0", "1.56.1"}
    checked.assert_current(job, target, workspace, base)


def test_library_only_go_build_falls_back_without_writing_a_binary(settings, tmp_path):
    workspace, base = radar_workspace(tmp_path)
    job = Job(1, "fixture", Event("mr_fix", 123, 45, 900, base, "fix/example"))
    target = ExecutionTarget(123, "fix/example", "main", "pipeline_repair", base, 45)
    (tmp_path / "library-profile.json").write_text("owned fixture\n")
    profile = RepairProfile(
        tmp_path / "library-profile.json",
        hashlib.sha256((tmp_path / "library-profile.json").read_bytes()).hexdigest(),
        123,
        45,
        "fix/example",
        "main",
        base,
        "library-only Go build fixture",
        ("backend/*",),
        (RequiredCheck("go-build", "backend", 1),),
    )

    class LibraryReporter(RadarReporter):
        def run(self, command, *, cwd, **kwargs):
            argv = list(command)
            if "build" in argv and "-o" in argv:
                return SimpleNamespace(
                    returncode=1,
                    peak_mb=0,
                    cancelled=False,
                    output="go: no main packages to build\n",
                )
            if "build" in argv:
                return SimpleNamespace(returncode=0, peak_mb=0, cancelled=False)
            return super().run(command, cwd=cwd, **kwargs)

    checked = RepairChecks(settings, supervisor=LibraryReporter()).run(
        job,
        target,
        profile,
        workspace,
        base,
        "autofix-" + "f" * 32,
        threading.Event(),
    )

    assert checked.evidence["checks"][0]["kind"] == "go-build"
    assert checked.evidence["checks"][0]["passed"] is True


@pytest.mark.parametrize("failure", ["go", "jest", "playwright"])
def test_failed_radar_check_blocks_certification_and_preserves_candidate(
    settings, tmp_path, failure
):
    workspace, base = radar_workspace(tmp_path)
    job = Job(1, "fixture", Event("mr_fix", 123, 45, 900, base, "fix/example"))
    target = ExecutionTarget(123, "fix/example", "main", "pipeline_repair", base, 45)

    with pytest.raises(RepairError) as blocked:
        RepairChecks(settings, supervisor=RadarReporter(fail=failure, returncode=1)).run(
            job,
            target,
            radar_profile(tmp_path, base),
            workspace,
            base,
            "autofix-" + "b" * 32,
            threading.Event(),
        )

    assert blocked.value.evidence["verified"] is False
    assert git(workspace, "rev-parse", "HEAD") != base


def _bundle(directory, name, version, contents):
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


def test_radar_issue_target_requires_project_label_and_refuses_ambiguous_mrs():
    project = Project(
        7971,
        "devops/scripts/radar",
        automation_owner_id=2611,
        issue_label="radar-ready",
    )

    class RadarAPI:
        def __init__(self, labels, mrs):
            self.labels = labels
            self.mrs = mrs

        def issue(self, project_id, iid):
            return {
                "iid": iid,
                "project_id": project_id,
                "state": "opened",
                "assignees": [{"id": 2611}],
                "labels": self.labels,
                "issue_type": "issue",
            }

        def existing_issue_mrs(self, project_id, branch):
            return self.mrs

        def issue_open_mrs(self, project_id, iid):
            return []

    job = Job(1, "fixture", Event("issue_fix", 7971, 313, branch="fix/issue-313"))
    resolver = TargetResolver(RadarAPI(["ready-for-agent"], []), Identity(7, "token-owner"))

    wrong_label = resolver.resolve(job, project)
    assert wrong_label.target is None
    assert "radar-ready" in wrong_label.reason

    ambiguous = TargetResolver(
        RadarAPI(
            ["radar-ready"],
            [
                {"project_id": 7971, "iid": 700, "author": {"id": 2611}},
                {"project_id": 7971, "iid": 701, "author": {"id": 2611}},
            ],
        ),
        Identity(7, "token-owner"),
    ).resolve(job, project)
    assert ambiguous.outcome == "needs_human"
    assert "ambiguous" in ambiguous.reason


def prepared_toolchains(
    settings, tmp_path, *, include_node=True, include_dependencies=False, go_dir=".", node_dir="."
):
    workspace = tmp_path / "rig"
    workspace.mkdir(parents=True, mode=0o700)
    (workspace / ".git").mkdir(mode=0o700)
    inputs = {
        "go.sum": "locked Go modules\n",
        "go.mod": "module radar/backend\n\ngo 1.25\n",
        "package-lock.json": "locked npm packages\n",
        "package.json": '{"name":"radar-frontend","version":"1.0.0"}\n',
    }
    for name, value in inputs.items():
        directory = go_dir if name.startswith("go.") else node_dir
        target = workspace / directory / name
        target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        target.write_text(value)

    def joined(directory, name):
        return name if directory == "." else f"{directory}/{name}"

    go_lock_file = joined(go_dir, "go.sum")
    go_config_file = joined(go_dir, "go.mod")
    node_lock_file = joined(node_dir, "package-lock.json")
    node_config_file = joined(node_dir, "package.json")
    directory = tmp_path / "prepared"
    directory.mkdir(parents=True, mode=0o700)
    go = _bundle(
        directory,
        "go",
        "1.25.3",
        {"bin/go": "#!/bin/sh\n", "cache/go/pkg/mod.txt": "cached Go module\n"},
    )
    node = _bundle(
        directory,
        "node",
        "22.12.0",
        {
            "bin/node": "#!/bin/sh\n",
            "bin/jest": "#!/bin/sh\n",
            "bin/playwright": "#!/bin/sh\n",
            "cache/node/packages.txt": "cached npm package\n",
        },
    )
    mcp = _bundle(
        directory,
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
            "node_modules/@zereight/mcp-gitlab/build/index.js": "// fixture server\n",
            "node_modules/pino/package.json": json.dumps(
                {"name": "pino", "version": "9.14.0"}
            ),
        },
    )
    toolchains = {
        "go": {
            "version": "1.25.3",
            "lock_sha256": hashlib.sha256(inputs["go.sum"].encode()).hexdigest(),
            "config_sha256": hashlib.sha256(inputs["go.mod"].encode()).hexdigest(),
            "lock_file": go_lock_file,
            "config_file": go_config_file,
            "offline_cache": "cache/go",
            "network_allowlist": ["proxy.golang.org"],
            "runtime": go,
        }
    }
    if include_node:
        toolchains["node"] = {
            "version": "22.12.0",
            "lock_sha256": hashlib.sha256(inputs["package-lock.json"].encode()).hexdigest(),
            "config_sha256": hashlib.sha256(inputs["package.json"].encode()).hexdigest(),
            "lock_file": node_lock_file,
            "config_file": node_config_file,
            "offline_cache": "cache/node",
            "network_allowlist": [],
            "runtime": node,
        }
    descriptor = directory / "runtime.json"
    project = {
        "lock_sha256": toolchains["go"]["lock_sha256"],
        "config_sha256": toolchains["go"]["config_sha256"],
        "toolchains": toolchains,
    }
    if include_dependencies:
        project["dependencies"] = {
            "go-modules": {
                "kind": "go-modules",
                "version": "go1.25.14",
                "runtime": _bundle(
                    directory,
                    "go-modules",
                    "go1.25.14",
                    {"cache/download/example/mod.txt": "cached module\n"},
                ),
            },
            "node-modules": {
                "kind": "node-modules",
                "version": "radar-frontend",
                "runtime": _bundle(
                    directory,
                    "node-modules",
                    "radar-frontend",
                    {
                        "node_modules/example-dep/package.json": json.dumps(
                            {"name": "example-dep", "version": "1.0.0"}
                        )
                    },
                ),
            },
        }
    descriptor.write_text(
        json.dumps(
            {
                "format_version": 2,
                "projects": {"123": project},
                "gitlab_mcp": mcp,
            }
        )
    )
    descriptor.chmod(0o600)
    return replace(settings, execution_runtime_file=descriptor), workspace


def test_prepared_go_and_node_toolchains_are_pinned_and_offline(settings, tmp_path):
    from autofix.verification_runtimes import VerificationRuntimes

    configured, workspace = prepared_toolchains(settings, tmp_path)
    profile = SimpleNamespace(
        checks=(
            SimpleNamespace(kind="go-test", path="backend"),
            SimpleNamespace(kind="jest", path="frontend/src/app.test.tsx"),
            SimpleNamespace(kind="playwright", path="frontend/e2e/radar.spec.ts"),
        )
    )

    identity = VerificationRuntimes(configured).validate()
    lease = VerificationRuntimes(configured).prepare(
        configured.projects[123], profile, workspace, "autofix-" + "c" * 32
    )

    assert identity is not None
    assert lease.evidence["toolchains"]["go"]["version"] == "1.25.3"
    assert lease.evidence["toolchains"]["go"]["network_allowlist"] == ["proxy.golang.org"]
    assert lease.evidence["toolchains"]["node"]["version"] == "22.12.0"
    assert lease.evidence["network_policy"] == "deny_all_during_verification"
    environment = lease.check_environment()
    assert environment["GOPROXY"] == "off"
    assert environment["GOFLAGS"] == "-mod=readonly"
    assert environment["GOTOOLCHAIN"] == "local"
    assert environment["GOMODCACHE"].endswith("/gomodcache")
    go_command = lease.toolchain_command(SimpleNamespace(kind="go-test", path="backend"))
    assert go_command[0].endswith("/bin/go")
    assert str(configured.state_dir) in go_command[0]


def test_prepared_toolchains_bind_monorepo_input_paths(settings, tmp_path):
    from autofix.verification_runtimes import VerificationRuntimes

    configured, workspace = prepared_toolchains(
        settings, tmp_path, go_dir="backend", node_dir="frontend"
    )
    profile = SimpleNamespace(
        checks=(
            SimpleNamespace(kind="go-test", path="backend"),
            SimpleNamespace(kind="jest", path="frontend/src/app.test.tsx"),
        )
    )

    lease = VerificationRuntimes(configured).prepare(
        configured.projects[123], profile, workspace, "autofix-" + "d" * 32
    )

    assert lease.evidence["toolchains"]["go"]["lock_file"] == "backend/go.sum"
    assert lease.evidence["toolchains"]["go"]["config_file"] == "backend/go.mod"
    assert lease.evidence["toolchains"]["node"]["lock_file"] == "frontend/package-lock.json"
    assert lease.evidence["toolchains"]["node"]["config_file"] == "frontend/package.json"
    assert lease.toolchain_directory("node") == "frontend"


def test_prepared_dependency_bundles_supply_modules_and_fresh_worker_view(settings, tmp_path):
    from autofix.verification_runtimes import VerificationRuntimes

    configured, workspace = prepared_toolchains(
        settings,
        tmp_path,
        include_dependencies=True,
        go_dir="backend",
        node_dir="frontend",
    )
    profile = SimpleNamespace(
        checks=(
            SimpleNamespace(kind="go-test", path="backend"),
            SimpleNamespace(kind="jest", path="frontend/src/app.test.tsx"),
        )
    )

    lease = VerificationRuntimes(configured).prepare(
        configured.projects[123], profile, workspace, "autofix-" + "e" * 32
    )

    assert lease.evidence["dependencies"]["go-modules"]["materialized"] is True
    assert lease.evidence["dependencies"]["node-modules"]["materialized"] is True
    assert lease.evidence["node_modules_attached"] is True
    assert lease.check_environment()["GOMODCACHE"].endswith("/deps/go-modules")
    modules = workspace / "frontend/node_modules"
    agent_inode = modules.stat().st_ino
    agent_pkg = modules / "example-dep/package.json"
    assert agent_pkg.is_file()
    agent_pkg.chmod(0o600)
    agent_pkg.write_text('{"name":"tampered"}\n')

    command = lease.toolchain_command(
        SimpleNamespace(kind="jest", path="frontend/src/app.test.tsx")
    )

    assert command[0].endswith("/bin/jest")
    assert modules.stat().st_ino != agent_inode
    assert json.loads((modules / "example-dep/package.json").read_text()) == {
        "name": "example-dep",
        "version": "1.0.0",
    }
    assert any(workspace.rglob("*agent-node-modules*"))


def test_prepared_dependency_kind_must_match_its_key(settings, tmp_path):
    from autofix.verification_runtimes import VerificationRuntimeError, VerificationRuntimes

    configured, workspace = prepared_toolchains(settings, tmp_path, include_dependencies=True)
    descriptor = json.loads(configured.execution_runtime_file.read_text())
    descriptor["projects"]["123"]["dependencies"]["node-modules"]["kind"] = "go-modules"
    configured.execution_runtime_file.write_text(json.dumps(descriptor))

    with pytest.raises(VerificationRuntimeError):
        VerificationRuntimes(configured).validate()


def test_prepared_node_checks_run_from_the_declared_project_directory(settings, tmp_path):
    workspace, base = radar_workspace(tmp_path)
    profile_path = tmp_path / "node-profile.json"
    profile_path.write_text("owned Node cwd fixture\n")
    profile = RepairProfile(
        profile_path,
        hashlib.sha256(profile_path.read_bytes()).hexdigest(),
        123,
        45,
        "fix/example",
        "main",
        base,
        "Node cwd fixture",
        ("backend/*", "frontend/*"),
        (RequiredCheck("jest", "frontend/src/app.test.tsx", 1),),
    )

    class Lease:
        def __init__(self):
            self.root = tmp_path / "lease"

        def check_environment(self, *, heap_mb=3072):
            return {}

        def toolchain_command(self, check):
            return [str(self.root / "bin/jest")]

        def toolchain_directory(self, name):
            assert name == "node"
            return "frontend"

        def verify(self):
            pass

    class Reporter:
        def __init__(self):
            self.calls = []

        def cleanup(self, *_):
            pass

        def run(self, command, *, cwd, **kwargs):
            argv = list(command)
            self.calls.append((argv, cwd))
            if "--version" in argv:
                return SimpleNamespace(
                    returncode=0, peak_mb=0, cancelled=False, output="29.7.0\n"
                )
            selected = argv[argv.index("--runTestsByPath") + 1]
            report = argv[argv.index("--outputFile") + 1]
            path = (cwd / selected).resolve()
            Path(report).write_text(
                json.dumps(
                    {
                        "success": True,
                        "numTotalTests": 1,
                        "numPassedTests": 1,
                        "numFailedTests": 0,
                        "numPendingTests": 0,
                        "numTodoTests": 0,
                        "testResults": [
                            {
                                "name": str(path),
                                "assertionResults": [
                                    {"fullName": "frontend cwd", "status": "passed"}
                                ],
                            }
                        ],
                    }
                )
            )
            return SimpleNamespace(returncode=0, peak_mb=0, cancelled=False)

    reporter = Reporter()
    checked = RepairChecks(settings, supervisor=reporter).run(
        Job(1, "fixture", Event("mr_fix", 123, 45, 900, base, "fix/example")),
        ExecutionTarget(123, "fix/example", "main", "pipeline_repair", base, 45),
        profile,
        workspace,
        base,
        "autofix-" + "f" * 32,
        threading.Event(),
        execution_runtime=Lease(),
    )

    run = next(argv for argv, _cwd in reporter.calls if "--version" not in argv)
    run_cwd = next(cwd for argv, cwd in reporter.calls if "--version" not in argv)
    assert run[run.index("--runTestsByPath") + 1] == "./src/app.test.tsx"
    assert run_cwd == workspace / "frontend"
    assert checked.evidence["checks"][0]["passed"] is True


def test_prepared_toolchain_tamper_and_missing_coverage_fail_closed(settings, tmp_path):
    from autofix.verification_runtimes import VerificationRuntimeError, VerificationRuntimes

    configured, workspace = prepared_toolchains(settings, tmp_path)
    (configured.execution_runtime_file.parent / "go/bin/go").write_text("changed\n")
    with pytest.raises(VerificationRuntimeError):
        VerificationRuntimes(configured).validate()

    configured, workspace = prepared_toolchains(settings, tmp_path / "missing-node", include_node=False)
    profile = SimpleNamespace(checks=(SimpleNamespace(kind="jest", path="a.test.ts"),))
    with pytest.raises(VerificationRuntimeError, match="coverage"):
        VerificationRuntimes(configured).prepare(
            configured.projects[123], profile, workspace, "autofix-" + "d" * 32
        )


def test_prepared_runtime_is_per_project_opt_in_so_banter_native_checks_stay_untouched(
    settings, tmp_path
):
    from autofix.verification_runtimes import VerificationRuntimes

    configured, workspace = prepared_toolchains(settings, tmp_path)
    both_projects = replace(
        configured,
        projects={
            123: configured.projects[123],
            7718: Project(7718, "devops/scripts/banter"),
        },
    )
    banter_profile = SimpleNamespace(
        checks=(SimpleNamespace(kind="pg", path="packages/app/example.pg.test.ts"),)
    )
    radar_profile = SimpleNamespace(
        checks=(SimpleNamespace(kind="go-test", path="backend"),)
    )

    assert VerificationRuntimes(both_projects).validate() is not None
    assert (
        VerificationRuntimes(both_projects).prepare(
            both_projects.projects[7718],
            banter_profile,
            workspace,
            "autofix-" + "1" * 32,
        )
        is None
    )
    lease = VerificationRuntimes(both_projects).prepare(
        both_projects.projects[123],
        radar_profile,
        workspace,
        "autofix-" + "2" * 32,
    )
    assert lease is not None


def test_model_environment_supplies_go_and_node_and_instructions_do_not_swap_worker_view(
    settings, tmp_path
):
    from autofix.verification_runtimes import VerificationRuntimes

    configured, workspace = prepared_toolchains(
        settings,
        tmp_path,
        include_dependencies=True,
        go_dir="backend",
        node_dir="frontend",
    )
    profile = SimpleNamespace(
        checks=(
            SimpleNamespace(kind="go-test", path="backend"),
            SimpleNamespace(kind="jest", path="frontend/src/app.test.tsx"),
        )
    )
    lease = VerificationRuntimes(configured).prepare(
        configured.projects[123], profile, workspace, "autofix-" + "3" * 32
    )
    modules = workspace / "frontend/node_modules"
    agent_inode = modules.stat().st_ino

    model_env = lease.model_environment()
    assert model_env["GOPROXY"] == "off"
    assert model_env["GOFLAGS"] == "-mod=readonly"
    assert model_env["GOTOOLCHAIN"] == "local"
    assert model_env["GOMODCACHE"].endswith("/deps/go-modules")
    assert "/go/bin" in model_env["PATH"]
    assert "/node/bin" in model_env["PATH"]

    # Reading instructions before launching the agent must NOT rotate the worker node_modules view.
    instructions = lease.instructions
    assert "(cd backend && go test -json ./...)" in instructions
    assert "(cd frontend && jest --ci --runTestsByPath ./src/app.test.tsx)" in instructions
    # Agent shell commands must not embed state_dir paths blocked by OpenCode's shell deny policy.
    assert str(configured.state_dir) not in instructions
    from fnmatch import fnmatchcase

    from autofix.runner import Runner

    cfg_path = Runner(configured)._config(
        "autofix-radar-policy-check", configured.projects[123], managed_publication=True
    )
    try:
        profile_cfg = json.loads(cfg_path.read_text())
    finally:
        cfg_path.unlink(missing_ok=True)
    shell_denials = [
        item["resource"].removeprefix("shell:")
        for item in profile_cfg["policies"]
        if item["action"] == "tool.use"
        and item["effect"] == "deny"
        and item["resource"].startswith("shell:")
    ]
    for cmd in (
        "(cd backend && go test -json ./...)",
        "(cd frontend && jest --ci --runTestsByPath ./src/app.test.tsx)",
    ):
        assert not any(fnmatchcase(cmd, pat) for pat in shell_denials), f"Policy blocked: {cmd}"
    assert lease.node_worker is None
    assert modules.stat().st_ino == agent_inode

    # After agent teardown, toolchain_command performs the fresh worker swap.
    lease.toolchain_command(SimpleNamespace(kind="jest", path="frontend/src/app.test.tsx"))
    assert lease.node_worker is not None
    assert modules.stat().st_ino != agent_inode


def test_prepared_toolchain_supports_multi_branch_allowed_config_digests_and_pins_observed_hash(
    settings, tmp_path
):
    import hashlib

    from autofix.verification_runtimes import VerificationRuntimeError, VerificationRuntimes

    configured, workspace = prepared_toolchains(
        settings, tmp_path, include_dependencies=False, go_dir="backend", node_dir="frontend"
    )
    main_go_mod = (workspace / "backend/go.mod").read_bytes()
    staging_go_mod = main_go_mod + b"\n// staging branch direct require\n"
    staging_sha = hashlib.sha256(staging_go_mod).hexdigest()

    descriptor = json.loads(configured.execution_runtime_file.read_text())
    descriptor["projects"]["123"]["toolchains"]["go"]["allowed_config_sha256"] = [staging_sha]
    configured.execution_runtime_file.write_text(json.dumps(descriptor))

    profile = SimpleNamespace(checks=(SimpleNamespace(kind="go-test", path="backend"),))

    # 1. Primary (main) config hash is accepted.
    lease_main = VerificationRuntimes(configured).prepare(
        configured.projects[123], profile, workspace, "autofix-" + "4" * 32
    )
    lease_main.verify()
    lease_main.close()

    # 2. Secondary (staging) config hash is accepted and pinned against post-prep mutation.
    (workspace / "backend/go.mod").write_bytes(staging_go_mod)
    lease_staging = VerificationRuntimes(configured).prepare(
        configured.projects[123], profile, workspace, "autofix-" + "5" * 32
    )
    lease_staging.verify()
    # Mutating go.mod after preparation (even back to main's hash!) must fail verify().
    (workspace / "backend/go.mod").write_bytes(main_go_mod)
    with pytest.raises(VerificationRuntimeError, match="changed after preparation"):
        lease_staging.verify()
    lease_staging.close()

    # 3. Any unapproved config hash is still rejected at prepare() with the exact filename.
    (workspace / "backend/go.mod").write_bytes(b"module unapproved\n")
    with pytest.raises(
        VerificationRuntimeError, match=r"differs from the prepared toolchain \(backend/go\.mod\)"
    ):
        VerificationRuntimes(configured).prepare(
            configured.projects[123], profile, workspace, "autofix-" + "6" * 32
        )


def test_go_1_26_toolchain_and_runner_version_are_accepted():
    from autofix.repair_checks import require_go_version
    from autofix.verification_runtimes import TOOLCHAIN_VERSIONS

    assert TOOLCHAIN_VERSIONS["go"].fullmatch("1.25.14")
    assert TOOLCHAIN_VERSIONS["go"].fullmatch("1.26.11")
    assert not TOOLCHAIN_VERSIONS["go"].fullmatch("1.24.9")
    assert require_go_version("go version go1.25.14 linux/amd64\n") == "1.25.14"
    assert require_go_version("go version go1.26.11 linux/amd64\n") == "1.26.11"
