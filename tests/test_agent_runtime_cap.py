"""Bounded model/agent runtime: a wall-clock cap that stops a blocked serial queue."""

import threading
from contextlib import nullcontext

import pytest
from model_selection_helpers import fixture_model_job
from test_manual_runtime_gate import load_settings

from autofix.models import Event
from autofix.processes import ProcessResult, Supervisor, tagged_pids
from autofix.runner import AgentError, Runner


def test_agent_runtime_cap_setting_defaults_and_overrides(tmp_path):
    assert load_settings(tmp_path).agent_runtime_seconds == 5400
    assert (
        load_settings(tmp_path / "override", AGENT_RUNTIME_SECONDS="120").agent_runtime_seconds
        == 120
    )


def test_supervisor_stops_a_run_that_exceeds_its_wall_clock_cap(tmp_path):
    marker = "autofix-" + "a" * 32

    result = Supervisor("off", 0).run(
        ["sleep", "30"],
        cwd=tmp_path,
        env={"PATH": "/usr/bin:/bin"},
        marker=marker,
        stop=threading.Event(),
        log_path=tmp_path / "run.log",
        log_limit=1024,
        max_seconds=0.3,
    )

    assert result.timed_out is True
    assert result.cancelled is True
    assert tagged_pids(marker) == []


class FakeAutomation:
    def require_execution(self, job):
        pass

    def effect(self, job, kind):
        return nullcontext()


def run_agent(settings, store, tmp_path, result, capture=None):
    class Sup:
        def run(self, command, **kwargs):
            if capture is not None:
                capture.update(kwargs.get("env", {}))
            return result

    with fixture_model_job(store, Event("mr_success", 123, 45, branch="fix/example")) as job:
        return Runner(settings, automation=FakeAutomation(), models=store.model_selection).run(
            job,
            settings.projects[123],
            tmp_path,
            "fixture prompt",
            "autofix-" + "b" * 32,
            threading.Event(),
            report_only=True,
            supervisor=Sup(),
        )


def test_model_run_that_exceeds_the_cap_is_reported_as_a_runtime_limit(settings, store, tmp_path):
    with pytest.raises(AgentError) as refused:
        run_agent(
            settings, store, tmp_path, ProcessResult(0, "", 0, cancelled=True, timed_out=True)
        )

    assert "runtime limit" in str(refused.value)
    assert refused.value.details["runtime_limit_seconds"] == 5400


def test_agent_node_heap_uses_the_raised_cap(settings, store, tmp_path):
    captured = {}
    run_agent(
        settings,
        store,
        tmp_path,
        ProcessResult(0, '<autofix_result>{"outcome":"reported"}</autofix_result>', 0),
        capture=captured,
    )

    assert captured["NODE_OPTIONS"] == "--max-old-space-size=3072"


def test_shutdown_cancellation_is_not_reported_as_a_runtime_limit(settings, store, tmp_path):
    with pytest.raises(AgentError) as refused:
        run_agent(
            settings, store, tmp_path, ProcessResult(-15, "", 0, cancelled=True, timed_out=False)
        )

    assert "shutting down" in str(refused.value)
