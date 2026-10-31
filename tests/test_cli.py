import fcntl

from autofix import cli
from autofix.browser_auth import BrowserAuthentication
from autofix.models import Event
from autofix.monitoring import MonitoringQueries
from autofix.runtime import Runtime


def test_once_cli_executes_only_requested_mr_without_receiver_or_queue_drain(
    settings, store, monkeypatch, capsys
):
    store.enqueue(Event("mr_fix", 123, 46, 901, branch="other"), "webhook:older")

    class ReadOnlyAPI:
        def mr(self, *_):
            return {"source_branch": "fix/example"}

        def mr_pipelines(self, *_):
            return [{"id": 900, "status": "failed", "sha": "source"}]

    def forbidden_start(*_args, **_kwargs):
        raise AssertionError("One-shot must not start receiver/pool or recover unrelated jobs")

    monkeypatch.setattr(cli, "api_for", lambda _: ReadOnlyAPI())
    monkeypatch.setattr(cli, "Runtime", lambda config: Runtime(config, offline=True))
    monkeypatch.setattr(Runtime, "start", forbidden_start)
    from autofix.agent_runs import AgentRuns

    monkeypatch.setattr(AgentRuns, "recover", forbidden_start)
    args = cli.parser().parse_args(["run", "mr", "45", "--project", "123", "--once"])
    cli.dispatch(settings, args)
    jobs = store.status()["jobs"]
    assert [(row["resource"], row["status"]) for row in jobs] == [
        ("mr:123:45", "dry_run"),
        ("mr:123:46", "queued"),
    ]
    assert store.status()["attempts"] == {}
    assert not store.pipeline_claimed(123, 900)
    assert "service remains stopped" in capsys.readouterr().out
    actions = MonitoringQueries(settings, store).actions()["items"]
    assert len(actions) == 1 and actions[0]["kind"] == "start" and actions[0]["job_id"] == 2


def test_ordinary_cli_controls_share_durable_identity_guards_and_audit(settings, store):
    with (settings.state_dir / "service.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        args = cli.parser().parse_args(["run", "issue", "10", "--idempotency-key", "cli-start"])
        cli.dispatch(settings, args)
        cli.dispatch(settings, args)
    assert len(store.status()["jobs"]) == 1
    job_id = store.status()["jobs"][0]["id"]
    cli.dispatch(
        settings,
        cli.parser().parse_args(["cancel", str(job_id), "--idempotency-key", "cli-cancel"]),
    )
    cli.dispatch(
        settings,
        cli.parser().parse_args(["acknowledge", str(job_id), "--idempotency-key", "cli-ack"]),
    )
    cli.dispatch(
        settings,
        cli.parser().parse_args(["reset-attempts", "45", "--idempotency-key", "cli-reset"]),
    )
    actions = MonitoringQueries(settings, store).actions()["items"]
    assert len(actions) == 4
    assert {action["actor"]["kind"] for action in actions} == {"local_cli"}
    assert sum(action["replay_count"] for action in actions) == 1


def test_local_account_commands_take_hidden_passwords_and_revoke_sessions(
    settings, store, monkeypatch, capsys
):
    entries = iter(["private-fixture-password", "private-fixture-password"])
    monkeypatch.setattr("autofix.cli.getpass.getpass", lambda _prompt: next(entries))
    cli.dispatch(
        settings,
        cli.parser().parse_args(["monitoring", "account-create", "--username", "operator"]),
    )
    authentication = BrowserAuthentication(store)
    bootstrap = authentication.session()
    logged_in = authentication.login(
        bootstrap.cookie, bootstrap.csrf_token, "operator", "private-fixture-password"
    )
    entries = iter(["replacement-fixture-password", "replacement-fixture-password"])
    cli.dispatch(settings, cli.parser().parse_args(["monitoring", "password-reset"]))
    assert authentication.session(logged_in.cookie).operator is None
    assert "private-fixture-password" not in capsys.readouterr().out
