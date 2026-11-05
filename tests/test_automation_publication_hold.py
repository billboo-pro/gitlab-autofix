import threading
from dataclasses import replace
from types import SimpleNamespace

import pytest
from automation_helpers import (
    POLICY,
    RELEASE,
    FixtureExecutionFactory,
    fixture_qualification,
    request_fixture_enable,
)

from autofix.agent_runs import AgentRunError, AgentRuns
from autofix.automation import AutomationError
from autofix.models import AgentResult, Event, Identity
from autofix.processes import Supervisor
from autofix.publication import PublicationVerifier
from autofix.runtime import Runtime
from autofix.targets import ExecutionTarget
from autofix.workspaces import WorkspaceError

BASE = "c" * 40
CANDIDATE = "d" * 40


class FixturePublicationAPI:
    def __init__(self):
        self.head = BASE
        self.read_hook = None
        self.source_branch = "fix/example"
        self.target_branch = "main"

    def mr(self, *_):
        if self.read_hook:
            hook, self.read_hook = self.read_hook, None
            hook()
        return {
            "iid": 45,
            "project_id": 123,
            "source_project_id": 123,
            "state": "opened",
            "author": {"id": 7},
            "source_branch": self.source_branch,
            "target_branch": self.target_branch,
            "diff_refs": {"head_sha": self.head},
        }

    def branch(self, *_):
        return {"commit": {"id": self.head}}

    def project(self, *_):
        return {"ssh_url_to_repo": "ssh://git@example.invalid/team/service.git"}

    def validate_clone_url(self, value, *_):
        return value

    def link(self, project, kind, iid):
        return f"https://gitlab.example.test/team/service/-/merge_requests/{iid}"


class FixtureGit:
    def __init__(self, api):
        self.api = api
        self.pushes = 0
        self.push_hook = None

    def __call__(self, _workspace, *arguments, **_):
        if "push" in arguments:
            self.pushes += 1
            if self.push_hook:
                self.push_hook()
            self.api.head = CANDIDATE
            return ""
        if arguments == ("rev-parse", "HEAD"):
            return CANDIDATE
        if arguments == ("branch", "--show-current"):
            return "fix/example"
        if arguments == ("status", "--porcelain"):
            return ""
        raise AssertionError("Unexpected effect at the owned fake Git seam")


class FixtureChecked:
    revision = SimpleNamespace(commit=CANDIDATE)

    def assert_current(self, *_):
        pass  # G1 admission fixture, not evidence of actual Required Checks/G2.


@pytest.fixture
def prepared(settings, store, request):
    kind = getattr(request, "param", "pipeline_repair")
    factory = FixtureExecutionFactory(blocked=True)
    runtime = Runtime(
        settings,
        release_id=RELEASE,
        policy_digest=POLICY,
        memory_available=lambda: 8192,
        qualifier=fixture_qualification,
        execution_factory=factory,
    )
    runtime.start()
    try:
        request_fixture_enable(runtime)
        runtime.process_owner_requests()
        event = Event(
            "issue_fix" if kind.startswith("issue_") else "mr_fix",
            123,
            10 if kind.startswith("issue_") else 45,
            0 if kind.startswith("issue_") else 900,
            BASE,
            "fix/example",
        )
        assert store.enqueue(event, "fixture-candidate")
        assert factory.worker.entered.wait(2)
        job = factory.worker.jobs[0]
        target = ExecutionTarget(
            123, "fix/example", "main", kind, BASE, None if kind == "issue_new" else 45
        )
        assert store.bind_target(job, target)
        api = FixturePublicationAPI()
        git = FixtureGit(api)
        yield runtime, job, target, api, git
    finally:
        if factory.worker:
            factory.worker.release.set()
        runtime.stop()


def deliver(settings, prepared):
    runtime, job, target, api, git = prepared
    publisher = PublicationVerifier(
        api, Identity(7, "fixture-owner"), automation=runtime.automation, git_command=git
    )
    return publisher.deliver(
        job,
        target,
        settings.projects[123],
        settings.workspace_dir,
        BASE,
        AgentResult("prepared", "fixture", "fixture", "fixture", "fixture"),
        FixtureChecked(),
        threading.Event(),
        "autofix-" + "f" * 32,
    )


def test_hold_winning_fresh_authority_read_prevents_new_publication_admission(settings, prepared):
    runtime, _, _, api, git = prepared
    api.read_hook = lambda: runtime.automation.hold(runtime.automation.runtime_id)
    result = deliver(settings, prepared)
    assert result.outcome == "needs_human"
    assert "Hold" in result.reason or "held" in result.reason
    assert git.pushes == 0
    assert runtime.automation.snapshot()["publication_in_flight"] == 0


def test_already_admitted_publication_can_complete_and_keeps_its_observations(settings, prepared):
    runtime, _, _, _, git = prepared
    observed = []

    def hold_in_flight():
        assert runtime.automation.snapshot()["publication_in_flight"] == 1
        observed.append(runtime.automation.hold(runtime.automation.runtime_id))

    git.push_hook = hold_in_flight
    result = deliver(settings, prepared)
    assert result.outcome == "published"
    assert result.evidence["verified"] is True
    assert observed[0]["state"] == "draining"
    assert observed[0]["publication_in_flight"] == 1
    assert git.pushes == 1
    assert runtime.automation.snapshot()["publication_in_flight"] == 0
    assert runtime.automation.snapshot()["state"] == "draining"


def test_unknown_publication_outcome_holds_and_preserves_reconciliation_requirement(
    settings, prepared
):
    runtime, _, _, api, git = prepared

    def lost_delivery_result():
        api.head = CANDIDATE
        raise WorkspaceError("Owned fixture delivery result is unknown")

    git.push_hook = lost_delivery_result
    result = deliver(settings, prepared)
    assert result.outcome == "needs_human"
    assert result.evidence["verified"] is False
    assert git.pushes == 1
    assert runtime.automation.enabled() is False
    assert runtime.automation.snapshot()["reconciliation_required"] is True
    assert runtime.automation.snapshot()["reason_code"] == "unknown_effect"


def test_public_process_launcher_refuses_late_agent_admission_before_popen(settings, prepared):
    runtime, job, target, _, _ = prepared
    runtime.automation.hold(runtime.automation.runtime_id)
    supervisor = Supervisor("off")
    with pytest.raises(AutomationError, match="Hold"):
        supervisor.run(
            ["forbidden-real-agent"],
            cwd=settings.workspace_dir,
            env={},
            marker="autofix-" + "f" * 32,
            stop=threading.Event(),
            log_path=settings.state_dir / "logs" / "fixture-agent.log",
            log_limit=1024,
            launch_admission=lambda: runtime.automation.effect(job, "agent_launch", target=target),
        )


def test_worker_publication_never_delivers_to_the_default_branch(settings, prepared):
    runtime, job, original, api, git = prepared
    target = replace(original, branch="main", target_branch="release")
    assert runtime.store.bind_target(job, target)
    api.source_branch, api.target_branch = "main", "release"
    result = deliver(settings, (runtime, job, target, api, git))
    assert result.outcome == "needs_human"
    assert git.pushes == 0


@pytest.mark.parametrize(
    "prepared", ["pipeline_repair", "issue_new", "issue_existing"], indirect=True
)
def test_missing_coding_coverage_never_falls_back_to_legacy_agent_execution(settings, prepared):
    runtime, job, target, _, _ = prepared

    class ForbiddenExecution:
        def __getattr__(self, name):
            raise AssertionError(f"Unsupported coding must not reach the execution adapter: {name}")

    unavailable = ForbiddenExecution()
    supervisor = SimpleNamespace(scoped=False, cleanup=lambda *_: None)
    runs = AgentRuns(
        settings,
        runtime.store,
        unavailable,
        unavailable,
        threading.Event(),
        supervisor=supervisor,
        test_databases=unavailable,
    )
    try:
        with pytest.raises(AgentRunError, match="worker-controlled coverage"):
            runs.execute(job, target, 1)
        assert runtime.store.status()["attempts"] == {}
    finally:
        runs.close()
