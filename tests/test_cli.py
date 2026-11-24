import fcntl
import json
import sqlite3

import pytest
from test_monitoring_storage import monitoring_v1_database

from autofix import cli
from autofix.browser_auth import BrowserAuthentication
from autofix.models import Event
from autofix.monitoring import MonitoringQueries
from autofix.runtime import Runtime


@pytest.mark.skip(reason="Legacy one-shot CLI path; manual V1 uses the operator queue.")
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


@pytest.mark.skip(reason="Legacy one-shot CLI path; manual V1 uses the operator queue.")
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


def test_local_account_listing_and_revocation_never_expose_credentials(settings, store, capsys):
    authentication = BrowserAuthentication(store)
    password = "owned-cli-account-fixture-password"
    owner = authentication.provision("owner", password)
    invitee = authentication.provision("invitee", password)
    bootstrap = authentication.session()
    session = authentication.login(bootstrap.cookie, bootstrap.csrf_token, "owner", password)
    cli.dispatch(settings, cli.parser().parse_args(["monitoring", "account-list"]))
    output = capsys.readouterr().out
    assert owner["id"] in output and invitee["id"] in output
    assert password not in output and "password_hash" not in output and "csrf_token" not in output
    cli.dispatch(
        settings,
        cli.parser().parse_args(["monitoring", "session-revoke", "--username", "owner"]),
    )
    assert authentication.session(session.cookie).operator is None
    cli.dispatch(
        settings,
        cli.parser().parse_args(["monitoring", "account-disable", "--username", "invitee"]),
    )
    assert authentication.accounts() == [{**invitee, "enabled": False}, {**owner, "enabled": True}]


def test_offline_migration_reports_reserved_request_ownership_counts_without_keys(settings, capsys):
    monitoring_v1_database(settings.db_path)
    action_id = "00000000-0000-4000-8000-000000000010"
    with sqlite3.connect(settings.db_path) as connection:
        connection.execute(
            "INSERT INTO operator_actions(id,kind,state,actor,requested,result,response_status) "
            "VALUES (?,'start','applied',?,1,'{}',202)",
            (action_id, json.dumps({"kind": "local_cli", "id": "1000", "label": "fixture"})),
        )
        connection.executemany(
            "INSERT INTO control_requests VALUES (?,?,?,'applied','{}',202)",
            [("a" * 64, "c" * 64, action_id), ("b" * 64, "d" * 64, "expired-action")],
        )

    cli.dispatch(settings, cli.parser().parse_args(["monitoring", "migrate"]))
    output = capsys.readouterr().out
    assert "Request ownership: 1 principal-owned; 1 owner unavailable" in output
    assert "a" * 64 not in output and "b" * 64 not in output
    cli.dispatch(settings, cli.parser().parse_args(["monitoring", "migrate"]))
    repeated = capsys.readouterr().out
    assert "Schema is current; no migration or backup was needed" in repeated
    assert "Request ownership: 1 principal-owned; 1 owner unavailable" in repeated
