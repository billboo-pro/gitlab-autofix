import json
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_standing_automation_policies import policy_data, write_policy

from autofix.automation_policies import PolicyRule, StandingAutomationPolicies
from autofix.models import Event, Identity, Job
from autofix.repair_checks import RepairChecks, RepairError
from autofix.targets import ExecutionTarget


def git(path, *args):
    return subprocess.run(
        ["git", *args], cwd=path, capture_output=True, text=True, check=True
    ).stdout.strip()


class E2EReporter:
    def __init__(
        self,
        verdict="passed",
        *,
        version="Version 1.52.0\n",
        vitest_version="vitest/3.2.4 linux-x64 node-v22\n",
    ):
        self.verdict = verdict
        self.version = version
        self.vitest_version = vitest_version
        self.commands = []
        self.envs = []

    def cleanup(self, *_):
        pass

    def run(self, command, *, cwd, env, **kwargs):
        self.commands.append(list(command))
        self.envs.append(dict(env))
        if "--version" in command:
            return SimpleNamespace(
                returncode=0,
                peak_mb=0,
                cancelled=False,
                output=self.version if "playwright" in command else self.vitest_version,
            )
        if "playwright" in command:
            report = Path(env["PLAYWRIGHT_JSON_OUTPUT_NAME"])
            spec_arg = next(item for item in command if item.startswith("./"))
            spec_file = str(Path(spec_arg[2:]).relative_to("e2e"))
            payload = {
                "config": {"rootDir": str((cwd / "apps/web/e2e").resolve())},
                "stats": {"expected": 2, "unexpected": 0, "skipped": 0, "flaky": 0},
                "suites": [
                    {
                        "specs": [
                            {
                                "file": spec_file,
                                "ok": True,
                                "tests": [
                                    {
                                        "expectedStatus": "passed",
                                        "results": [{"status": "passed", "retry": 0}],
                                    },
                                    {
                                        "expectedStatus": "passed",
                                        "results": [{"status": "passed", "retry": 0}],
                                    },
                                ],
                            }
                        ]
                    }
                ],
            }
            if self.verdict == "failed":
                payload["stats"]["unexpected"] = 1
            elif self.verdict == "skipped":
                payload["stats"]["skipped"] = 1
            elif self.verdict == "wrong_file":
                payload["suites"][0]["specs"][0]["file"] = "other.spec.ts"
            report.write_text(json.dumps(payload))
            return SimpleNamespace(
                returncode=1 if self.verdict == "failed" else 0, peak_mb=128, cancelled=False
            )
        out = Path(next(v.split("=", 1)[1] for v in command if v.startswith("--outputFile=")))
        selected = str(cwd / next(v[2:] for v in command if v.startswith("./")))
        out.write_text(
            json.dumps(
                {
                    "success": True,
                    "numTotalTests": 2,
                    "numPassedTests": 2,
                    "numFailedTests": 0,
                    "numPendingTests": 0,
                    "numTodoTests": 0,
                    "testResults": [
                        {
                            "name": selected,
                            "assertionResults": [
                                {"fullName": "case one", "status": "passed"},
                                {"fullName": "case two", "status": "passed"},
                            ],
                        }
                    ],
                }
            )
        )
        return SimpleNamespace(returncode=0, peak_mb=64, cancelled=False)


def seed_repo(tmp_path, *, include_config=True):
    path = tmp_path / "clone"
    (path / "apps/web/e2e").mkdir(parents=True)
    (path / "apps/web/src").mkdir(parents=True)
    (path / "packages/app").mkdir(parents=True)
    (path / "tests").mkdir(parents=True)
    if include_config:
        (path / "apps/web/e2e/playwright.config.ts").write_text("module.exports = {}\n")
    (path / "apps/web/e2e/halus-shell.spec.ts").write_text("owned e2e spec\n")
    (path / "apps/web/src/shell.tsx").write_text("before\n")
    (path / "packages/app/logic.ts").write_text("before\n")
    (path / "tests/repair.test.ts").write_text("owned unit check\n")
    git(path, "init", "-b", "feat/example")
    git(path, "config", "user.name", "Fixture")
    git(path, "config", "user.email", "fixture@example.invalid")
    git(path, "add", ".")
    git(path, "commit", "-m", "test: base")
    return path, git(path, "rev-parse", "HEAD")


def authorize_e2e(settings, base):
    data = policy_data()
    data["rules"][0].update(
        {
            "intake_sources": ["manual"],
            "source_branches": ["feat/*", "fix/*"],
            "allowed_changes": ["apps/web/**", "packages/**"],
            "checks": [
                {"kind": "unit", "path": "tests/repair.test.ts", "minimum_cases": 2, "create": False},
                {
                    "kind": "e2e",
                    "path": "apps/web/e2e/halus-shell.spec.ts",
                    "minimum_cases": 2,
                    "create": False,
                    "required_if_changed": ["apps/web/**"],
                },
            ],
        }
    )
    write_policy(settings, data)
    job = Job(1, "fixture", Event("mr_fix", 123, 45, 900, base, "feat/example"))
    target = ExecutionTarget(123, "feat/example", "main", "pipeline_repair", base, 45)
    authority = StandingAutomationPolicies.load(settings, Identity(7, "fixture-owner")).authorize(
        job, target, intake_source="manual"
    )
    return job, target, authority


@pytest.mark.parametrize(
    "bad_path",
    [
        "apps/web/src/shell.spec.ts",
        "apps/web/e2e/halus-shell.spec.cjs",
        "apps/web/e2e/halus-shell.test.ts",
        "tests/halus-shell.spec.ts",
    ],
)
def test_policy_rejects_e2e_paths_outside_apps_web_e2e_spec_ts(bad_path):
    rule = policy_data()["rules"][0]
    rule["checks"] = [{"kind": "e2e", "path": bad_path, "minimum_cases": 1, "create": False}]
    with pytest.raises(RepairError):
        PolicyRule.parse(rule)


def test_e2e_check_runs_without_postgres_when_web_files_change(settings, tmp_path):
    path, base = seed_repo(tmp_path)
    (path / "apps/web/src/shell.tsx").write_text("after\n")
    git(path, "commit", "-am", "fix(web): shell")
    job, target, authority = authorize_e2e(settings, base)
    assert authority.verification.needs_postgres is False
    assert authority.verification.has_e2e is True
    assert "Playwright web e2e test capability is explicitly operator-provisioned" in (
        authority.verification.briefing
    )
    assert "./e2e/halus-shell.spec.ts" in authority.verification.briefing

    reporter = E2EReporter()
    checked = RepairChecks(settings, supervisor=reporter).run(
        job,
        target,
        authority.verification,
        path,
        base,
        "autofix-" + "a" * 32,
        threading.Event(),
        authorization=authority,
    )

    kinds = [item["kind"] for item in checked.checks]
    assert kinds == ["unit", "e2e"]
    e2e_record = checked.checks[1]
    assert e2e_record["passed"] is True
    assert e2e_record["executed_cases"] == 2
    assert e2e_record["runner_version"] == "1.52.0"
    pw_runs = [
        (cmd, env)
        for cmd, env in zip(reporter.commands, reporter.envs, strict=True)
        if "playwright" in cmd and "test" in cmd
    ]
    assert len(pw_runs) == 1
    cmd, env = pw_runs[0]
    assert "--config=e2e/playwright.config.ts" in cmd
    assert "./e2e/halus-shell.spec.ts" in cmd
    assert env["PLAYWRIGHT_LOCAL_WORKERS"] == "1"


def test_conditional_e2e_is_skipped_when_only_backend_files_change(settings, tmp_path):
    path, base = seed_repo(tmp_path)
    (path / "packages/app/logic.ts").write_text("after\n")
    git(path, "commit", "-am", "fix(app): logic")
    job, target, authority = authorize_e2e(settings, base)

    reporter = E2EReporter()
    checked = RepairChecks(settings, supervisor=reporter).run(
        job,
        target,
        authority.verification,
        path,
        base,
        "autofix-" + "a" * 32,
        threading.Event(),
        authorization=authority,
    )

    assert [item["kind"] for item in checked.checks] == ["unit"]
    assert not any("playwright" in cmd for cmd in reporter.commands)


def test_version_probes_tolerate_pnpm_11_workspace_preamble_and_disable_auto_install(
    settings, tmp_path
):
    path, base = seed_repo(tmp_path)
    (path / "apps/web/src/shell.tsx").write_text("after\n")
    git(path, "commit", "-am", "fix(web): shell")
    job, target, authority = authorize_e2e(settings, base)
    preamble = (
        "Scope: all 16 workspace projects\n"
        "Done in 3.4s using pnpm v11.8.0\n"
    )
    reporter = E2EReporter(
        version=preamble + "Version 1.52.0\n",
        vitest_version=preamble + "vitest/3.2.4 linux-x64 node-v24.22.0\n",
    )

    checked = RepairChecks(settings, supervisor=reporter).run(
        job,
        target,
        authority.verification,
        path,
        base,
        "autofix-" + "a" * 32,
        threading.Event(),
        authorization=authority,
    )

    assert [item["runner_version"] for item in checked.checks] == ["3.2.4", "1.52.0"]
    assert all(env.get("npm_config_verify_deps_before_run") == "false" for env in reporter.envs)


@pytest.mark.parametrize(
    "verdict,version,include_config",
    [
        ("failed", "Version 1.52.0\n", True),
        ("skipped", "Version 1.52.0\n", True),
        ("wrong_file", "Version 1.52.0\n", True),
        ("passed", "Version 1.56.1\n", True),
        ("passed", "Version 1.52.0\n", False),
    ],
)
def test_e2e_failures_version_mismatch_or_missing_config_block_certification(
    settings, tmp_path, verdict, version, include_config
):
    path, base = seed_repo(tmp_path, include_config=include_config)
    (path / "apps/web/src/shell.tsx").write_text("after\n")
    git(path, "commit", "-am", "fix(web): shell")
    job, target, authority = authorize_e2e(settings, base)

    reporter = E2EReporter(verdict=verdict, version=version)
    with pytest.raises(RepairError):
        RepairChecks(settings, supervisor=reporter).run(
            job,
            target,
            authority.verification,
            path,
            base,
            "autofix-" + "a" * 32,
            threading.Event(),
            authorization=authority,
        )
