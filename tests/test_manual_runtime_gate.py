"""Step 6: minimum Required Checks and runtime gate under the manual grant."""

import logging
from dataclasses import replace
from types import SimpleNamespace

import pytest
from general_automation_helpers import AfterCheck, claim_manual
from test_general_automation_checks import Reporter
from test_manual_worker_wiring import manual_worker

from autofix.config import Settings
from autofix.processes import Supervisor
from autofix.repair_checks import RepairChecks
from autofix.text import summary_text

PROVIDER_SECRET = "fake-provider-credential-0123456789abcdef"


def write_projects(root):
    config = root / "config"
    config.mkdir(parents=True, exist_ok=True)
    (config / "projects.toml").write_text(
        '[[projects]]\nid = 123\npath = "team/service"\ndefault_branch = "main"\n'
    )
    return config / "projects.toml"


def load_settings(root, **env):
    write_projects(root)
    return Settings.load(
        root,
        environ={
            "GITLAB_TOKEN": "fixture-token",
            "WEBHOOK_SECRET": "w" * 32,
            "PROJECTS_FILE": "config/projects.toml",
            **env,
        },
    )


def test_selected_provider_secret_is_loaded_into_redaction_secrets(tmp_path):
    settings = load_settings(tmp_path, MODEL_PROVIDER_SECRET=PROVIDER_SECRET)

    assert settings.provider_secret == PROVIDER_SECRET
    assert PROVIDER_SECRET in settings.secrets

    redacted = summary_text(f"provider echoed {PROVIDER_SECRET} then stopped", 500, settings.secrets)
    assert PROVIDER_SECRET not in redacted
    assert "[redacted]" in redacted
    assert f"provider echoed {PROVIDER_SECRET}" not in redacted


def test_confirmed_v1_resource_limits_are_present(tmp_path):
    settings = load_settings(tmp_path)

    assert settings.max_agents == 1
    assert settings.agent_memory_mb == 4096
    assert settings.check_memory_mb == 4096
    assert settings.min_available_mb == 4096
    assert settings.vitest_workers == 1
    assert Supervisor("off", settings.agent_memory_mb).memory_mb == 4096

    checks = RepairChecks(replace(settings, systemd_scope="off"))
    assert checks.supervisor.memory_mb == 4096


@pytest.mark.parametrize("verdict", ["empty", "skipped"])
def test_failed_or_missing_required_check_blocks_manual_publication(
    settings, store, tmp_path, verdict, caplog
):
    caplog.set_level(logging.INFO)
    with manual_worker(
        settings, store, tmp_path, kind="pipeline_repair", check_supervisor=Reporter(verdict)
    ) as fixture:
        job = claim_manual(fixture, key=f"gate-{verdict}")
        fixture.worker.process(job, 1)
        report = store.report(job.id)

        assert report["outcome"] == "needs_human"
        assert report["publication"]["verified"] is False
        assert fixture.api.branch(123, "fix/example")["commit"]["id"] == fixture.api.initial
        assert any("peak_memory_mb=" in record.getMessage() for record in caplog.records)


def test_unverified_check_teardown_blocks_manual_publication(settings, store, tmp_path):
    class FailedTeardown(Reporter):
        def cleanup(self, *_):
            raise RuntimeError("Owned fixture check teardown could not be verified")

    with manual_worker(
        settings, store, tmp_path, kind="pipeline_repair", check_supervisor=FailedTeardown()
    ) as fixture:
        job = claim_manual(fixture, key="gate-teardown")
        fixture.worker.process(job, 1)
        report = store.report(job.id)

        assert report["outcome"] == "needs_human"
        assert report["publication"]["verified"] is False
        assert fixture.api.branch(123, "fix/example")["commit"]["id"] == fixture.api.initial


def test_timed_out_or_cancelled_check_blocks_manual_publication(settings, store, tmp_path):
    class CancelledChecks(Reporter):
        def run(self, command, *, cwd, **kwargs):
            if any(value.startswith("--outputFile=") for value in command):
                return SimpleNamespace(returncode=0, peak_mb=0, cancelled=True)
            return super().run(command, cwd=cwd, **kwargs)

    with manual_worker(
        settings, store, tmp_path, kind="pipeline_repair", check_supervisor=CancelledChecks()
    ) as fixture:
        job = claim_manual(fixture, key="gate-cancelled")
        fixture.worker.process(job, 1)
        report = store.report(job.id)

        assert report["outcome"] == "needs_human"
        assert report["publication"]["verified"] is False


def test_candidate_changed_after_checks_blocks_manual_publication(settings, store, tmp_path):
    with manual_worker(
        settings,
        store,
        tmp_path,
        kind="pipeline_repair",
        check_supervisor=AfterCheck(lambda cwd: (cwd / "src/example.ts").write_text("changed\n")),
    ) as fixture:
        job = claim_manual(fixture, key="gate-mutated")
        fixture.worker.process(job, 1)
        report = store.report(job.id)

        assert report["outcome"] == "needs_human"
        assert report["publication"]["verified"] is False
        assert fixture.api.branch(123, "fix/example")["commit"]["id"] == fixture.api.initial
