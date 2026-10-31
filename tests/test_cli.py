from autofix import cli
from autofix.models import Event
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
