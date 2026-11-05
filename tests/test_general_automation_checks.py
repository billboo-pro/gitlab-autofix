import json
import subprocess
import threading
from types import SimpleNamespace

import pytest
from test_standing_automation_policies import policy_data, write_policy, write_supplemental

from autofix.automation_policies import StandingAutomationPolicies
from autofix.models import Event, Identity, Job
from autofix.repair_checks import RepairChecks
from autofix.targets import ExecutionTarget


def git(path, *args):
    return subprocess.run(
        ["git", *args], cwd=path, capture_output=True, text=True, check=True
    ).stdout.strip()


class Reporter:
    def __init__(self, verdict="passed"):
        self.verdict = verdict

    def cleanup(self, *_):
        pass  # In-process owned adapter; it creates no child processes.

    def run(self, command, *, cwd, **kwargs):
        if "--version" in command:
            return SimpleNamespace(
                returncode=0,
                peak_mb=0,
                cancelled=False,
                output="Version 1.52.0\n"
                if "playwright" in command
                else "vitest/3.2.4 linux-x64 node-v22\n",
            )
        path = next(
            value.split("=", 1)[1] for value in command if value.startswith("--outputFile=")
        )
        selected = str(cwd / next(value[2:] for value in command if value.startswith("./")))
        data = {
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
                        {"fullName": "fixture behavior one", "status": "passed"},
                        {"fullName": "fixture behavior two", "status": "passed"},
                    ],
                }
            ],
        }
        if self.verdict == "empty":
            data.update(numTotalTests=0, numPassedTests=0)
            data["testResults"][0]["assertionResults"] = []
        if self.verdict == "skipped":
            data.update(numPassedTests=1, numPendingTests=1)
            data["testResults"][0]["assertionResults"][0]["status"] = "pending"
        if self.verdict == "aggregate":
            data.pop("testResults")
        if self.verdict == "wrong_file":
            data["testResults"][0]["name"] = str(cwd / "tests/wrong.test.ts")
        if self.verdict == "mutated":
            (cwd / "src/example.ts").write_text("changed after verification\n")
        if self.verdict == "unnamed":
            for assertion in data["testResults"][0]["assertionResults"]:
                assertion["fullName"] = "   "
        from pathlib import Path

        Path(path).write_text(json.dumps(data))
        return SimpleNamespace(returncode=0, peak_mb=0, cancelled=False)


@pytest.mark.parametrize(
    "verdict", ["passed", "empty", "skipped", "aggregate", "wrong_file", "mutated", "unnamed"]
)
def test_worker_checks_real_candidate_identity_and_owned_independent_results(
    settings, tmp_path, verdict
):
    path = tmp_path / "clone"
    path.mkdir()
    git(path, "init", "-b", "fix/example")
    git(path, "config", "user.name", "Fixture")
    git(path, "config", "user.email", "fixture@example.invalid")
    (path / "src").mkdir()
    (path / "tests").mkdir()
    (path / "src/example.ts").write_text("before\n")
    (path / "tests/repair.test.ts").write_text("owned check fixture\n")
    git(path, "add", ".")
    git(path, "commit", "-m", "test: base")
    base = git(path, "rev-parse", "HEAD")
    (path / "src/example.ts").write_text("after\n")
    git(path, "commit", "-am", "fix: prepared")
    write_policy(settings, policy_data())
    job = Job(1, "fixture", Event("mr_fix", 123, 45, 900, base, "fix/example"))
    target = ExecutionTarget(123, "fix/example", "main", "pipeline_repair", base, 45)
    authority = StandingAutomationPolicies.load(settings, Identity(7, "fixture-owner")).authorize(
        job, target, intake_source="webhook"
    )
    checks = RepairChecks(settings, supervisor=Reporter(verdict))
    if verdict != "passed":
        from autofix.repair_checks import RepairError

        with pytest.raises(RepairError):
            checks.run(
                job,
                target,
                authority.verification,
                path,
                base,
                "autofix-" + "a" * 32,
                threading.Event(),
                authorization=authority,
            )
        assert git(path, "rev-parse", "HEAD") != base  # Candidate remains preserved.
        return
    checked = checks.run(
        job,
        target,
        authority.verification,
        path,
        base,
        "autofix-" + "a" * 32,
        threading.Event(),
        authorization=authority,
    )
    assert checked.evidence["verified"] is True
    assert checked.evidence["standing_policy_id"] == "fixture-123"
    assert checked.evidence["checks"][0]["executed_cases"] == 2
    assert checked.evidence["checks"][0]["runner_version"] == "3.2.4"
    assert checked.revision.commit == git(path, "rev-parse", "HEAD")


@pytest.mark.parametrize("scope", ["standing", "supplemental"])
def test_standing_scope_covers_reachable_history_even_before_a_handoff_scope_base(
    settings, git_repo, scope
):
    from autofix.repair_checks import RepairError

    path, _original = git_repo
    (path / "src").mkdir()
    (path / "tests").mkdir()
    (path / "src/example.ts").write_text("base\n")
    (path / "tests/repair.test.ts").write_text("owned fixture selector\n")
    git(path, "add", ".")
    git(path, "commit", "-m", "test: owned scope base")
    base = git(path, "rev-parse", "HEAD")
    outside = "unrelated.txt" if scope == "standing" else "src/extra.ts"
    (path / outside).write_text("owned out-of-scope fixture\n")
    git(path, "add", outside)
    git(path, "commit", "-m", "test: out-of-scope reviewed fixture")
    handoff_base = git(path, "rev-parse", "HEAD")
    (path / "src/example.ts").write_text("prepared\n")
    git(path, "commit", "-am", "fix: owned prepared correction")
    write_policy(settings, policy_data())
    if scope == "supplemental":
        write_supplemental(
            settings,
            base_sha=base,
            checks=[{"kind": "unit", "path": "tests/repair.test.ts", "minimum_cases": 2}],
        )
    job = Job(1, "fixture", Event("mr_fix", 123, 45, 900, base, "fix/example"))
    target = ExecutionTarget(123, "fix/example", "main", "pipeline_repair", base, 45)
    authority = StandingAutomationPolicies.load(settings, Identity(7, "fixture-owner")).authorize(
        job, target, intake_source="webhook"
    )
    with pytest.raises(RepairError, match="scope"):
        RepairChecks(settings, supervisor=Reporter()).run(
            job,
            target,
            authority.verification,
            path,
            base,
            "autofix-" + "a" * 32,
            threading.Event(),
            scope_base=handoff_base,
            authorization=authority,
        )
    assert git(path, "rev-parse", "HEAD") != base


@pytest.mark.parametrize(
    "output,exit_code",
    [
        ("vitest/4.1.12 linux-x64 node-v22\n", 0),
        ("vitest/3.1.0 linux-x64 node-v22\n", 0),
        ("vitest/3.2.4-beta linux-x64 node-v22\n", 0),
        ("", 0),
        ("vitest/3.2.4 linux-x64 node-v22\n", 127),
    ],
)
def test_unsupported_runner_version_cannot_certify_an_otherwise_passing_report(
    settings, store, tmp_path, output, exit_code
):
    from general_automation_helpers import claim_manual, policy_worker

    class UnsupportedVersion(Reporter):
        test_runs = 0

        def run(self, command, **kwargs):
            if "--version" in command:
                return SimpleNamespace(
                    returncode=exit_code, peak_mb=0, cancelled=False, output=output
                )
            self.test_runs += 1
            return super().run(command, **kwargs)

    reporter = UnsupportedVersion()
    with policy_worker(settings, store, tmp_path, check_supervisor=reporter) as fixture:
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["outcome"] == "needs_human"
        assert report["publication"]["verified"] is False
        assert "runner" in report["reason"].lower()
        assert fixture.api.branch(123, "fix/example")["commit"]["id"] == fixture.api.initial
        assert store.status()["attempts"] == {"mr:123:45": 1}
        assert reporter.test_runs == 0


def test_browser_helper_is_not_requested_with_an_unqualified_playwright_version(
    settings, store, tmp_path
):
    from general_automation_helpers import claim_manual, policy_worker
    from test_test_databases import Control, configured

    from autofix.test_databases import TestDatabases as Fixtures

    class BrowserProbe(Reporter):
        def run(self, command, **kwargs):
            if command == ["pnpm", "migrate"]:
                return SimpleNamespace(returncode=0, peak_mb=0, cancelled=False)
            if "--version" in command:
                return SimpleNamespace(
                    returncode=0, peak_mb=0, cancelled=False, output="Version 1.53.0\n"
                )
            kwargs.clear()
            pytest.fail("Unqualified browser helper must not be requested; no process is launched")

    source = configured(settings)
    control = Control()
    fixtures = Fixtures(source, control=control)
    checks = [
        {"kind": "browser", "path": "tests/owned.spec.cjs", "minimum_cases": 2, "create": False}
    ]
    with policy_worker(
        source,
        store,
        tmp_path,
        checks=checks,
        test_databases=fixtures,
        check_supervisor=BrowserProbe(),
    ) as fixture:
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["outcome"] == "needs_human"
        assert "Playwright runner" in report["reason"]
        assert report["publication"]["verified"] is False
        assert not control.leases
