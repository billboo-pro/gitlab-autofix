"""Owned policy-bound worker fixtures; no native agent/check/GitLab capability."""

import fcntl
import threading
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace

from test_general_automation_checks import Reporter
from test_general_automation_worker import Candidate, FixtureGitLab
from test_standing_automation_policies import policy_data, write_policy

from autofix.agent_runs import AgentRuns
from autofix.automation import ActivationGrant, configuration_digest
from autofix.automation_policies import StandingAutomationPolicies
from autofix.models import Event
from autofix.worker import Worker
from autofix.workspaces import Workspaces, git, safe_environment


@contextmanager
def policy_worker(
    settings,
    store,
    tmp_path,
    *,
    kind="pipeline_repair",
    supervisor=None,
    runner=None,
    check_supervisor=None,
    checks=None,
    test_databases=None,
    api_factory=FixtureGitLab,
    grant_transform=None,
    seed_files=None,
    intake_sources=("manual", "webhook"),
    policy=None,
):
    settings = replace(settings, dry_run=False)
    data = policy if policy is not None else policy_data()
    if checks is not None:
        data["rules"][0]["checks"] = checks
    seed = tmp_path / "seed"
    seed.mkdir()
    env = safe_environment()
    git(seed, "init", "-b", "main", env=env)
    git(seed, "config", "user.name", "Fixture", env=env)
    git(seed, "config", "user.email", "fixture@example.invalid", env=env)
    (seed / "src").mkdir()
    (seed / "tests").mkdir()
    (seed / "src/example.ts").write_text("base\n")
    for check in data["rules"][0]["checks"]:
        path = seed / check["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("owned fixture selectors\n")
    for name, content in (seed_files or {}).items():
        path = seed / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    git(seed, "add", ".", env=env)
    git(seed, "commit", "-m", "test: fixture base", env=env)
    if kind != "issue_new":
        git(seed, "branch", "fix/example", env=env)
    remote = tmp_path / "remote.git"
    git(tmp_path, "clone", "--bare", str(seed), str(remote), env=env)
    api = api_factory(remote, kind)
    event_kind = "issue_fix" if kind.startswith("issue_") else "mr_fix"
    if policy is None:
        data["rules"][0].update(
            {
                "intake_sources": list(intake_sources),
                "event_classes": [event_kind],
                "target_classes": [kind],
            }
        )
    write_policy(settings, data)
    policies = StandingAutomationPolicies.load(settings, api.identity())
    config = configuration_digest(settings)
    stop = threading.Event()
    runner = runner or Candidate(settings)
    supervisor = supervisor or SimpleNamespace(scoped=False, cleanup=lambda *_: None)
    runs = AgentRuns(
        settings,
        store,
        runner,
        Workspaces(settings, api),
        stop,
        supervisor=supervisor,
        test_databases=test_databases or SimpleNamespace(acquire=lambda *_: None),
        policies=policies,
        check_supervisor=check_supervisor or Reporter(),
    )
    worker = Worker(settings, store, api, api.identity(), runs, stop, policies=policies)
    with (settings.state_dir / "service.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        runtime_id = store.automation.begin_runtime(
            release_id="a" * 64, config_digest=config, policy_digest=policies.digest
        )
        store.automation.request_enable(
            runtime_id=runtime_id,
            release_id="a" * 64,
            config_digest=config,
            policy_digest=policies.digest,
            readiness_ref="fixture-only",
            reconciliation_ref="fixture-only",
        )
        request = store.automation.pending_enable_requests()[0]
        grant = ActivationGrant(
            runtime_id,
            "a" * 64,
            config,
            policies.digest,
            7,
            (123,),
            (event_kind,),
            tuple(intake_sources),
            (kind,),
            True,
            policies.coverage(),
        )
        if grant_transform is not None:
            grant = grant_transform(grant)
        effect = store.automation.prepare_enable(request, grant)
        store.automation.commit_enable(request, grant, effect)
        branch = "fix/issue-10" if kind == "issue_new" else "fix/example"
        fixture = SimpleNamespace(
            settings=settings,
            store=store,
            api=api,
            policies=policies,
            runner=runner,
            runs=runs,
            worker=worker,
            seed=seed,
            stop=stop,
            event=Event(
                event_kind,
                123,
                10 if kind.startswith("issue_") else 45,
                0 if kind.startswith("issue_") else 900,
                api.initial,
                branch,
            ),
        )
        try:
            yield fixture
        finally:
            store.automation.hold(runtime_id, reason="fixture_finished")
            runs.close()


def claim_manual(fixture, key="fixture-general"):
    assert fixture.store.enqueue(fixture.event, key)
    job = fixture.store.claim(key=key)
    assert job is not None
    return job


class AfterCheck(Reporter):
    """Change an owned external observation after producing its fake check result."""

    def __init__(self, change):
        super().__init__()
        self.change = change

    def run(self, command, *, cwd, **kwargs):
        result = super().run(command, cwd=cwd, **kwargs)
        if any(value.startswith("--outputFile=") for value in command):
            self.change(cwd)
        return result
