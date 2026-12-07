"""Fixing-model launch through the Runner's public execution seam, without inference."""

import json
import threading
from pathlib import Path
from types import SimpleNamespace

from automation_helpers import active_store

from autofix.models import Event
from autofix.processes import ProcessResult
from autofix.runner import Runner


def test_runner_uses_the_pinned_model_without_changing_compaction_or_shared_settings(
    settings, store, tmp_path
):
    before = json.loads(settings.opencode_config.read_text())
    captured = []

    def execute(command, **kwargs):
        config = json.loads(open(kwargs["env"]["OPENCODE_CONFIG"]).read())
        captured.append((command, config))
        text = (
            '<autofix_result>{"outcome":"prepared","root_cause":"fixture","discussions":"","fix_applied":"fixture","verification":"fixture","branch":"fix/a","commit":"'
            + "a" * 40
            + '"}</autofix_result>'
        )
        return ProcessResult(0, json.dumps({"type": "text", "part": {"text": text}}), 0)

    with active_store(store):
        for index, model in enumerate(
            ("litellm/fixture-alternative", "litellm/tencent-kimi-k3.1-pro")
        ):
            store.enqueue(Event("issue_fix", 123, 10 + index), f"model-job-{index}", model=model)
            job = store.claim()
            result = Runner(settings, automation=store.automation).run(
                job,
                settings.projects[123],
                tmp_path,
                "Owned fixture",
                "autofix-" + str(index) * 32,
                threading.Event(),
                supervisor=SimpleNamespace(run=execute),
                managed_publication=True,
            )
            command, config = captured[-1]
            assert command[command.index("--model") + 1] == model
            assert config["agents"]["build"]["model"] == model
            assert result.usage["model"] == model
            assert config["agents"]["compaction"] == before["agents"]["compaction"]
            assert config["compaction"] == before["compaction"]
            assert (
                config["providers"]["litellm"]["models"]["tencent-minimax-m3.1-flash"]
                == before["providers"]["litellm"]["models"]["tencent-minimax-m3.1-flash"]
            )
            store.finish(job, "needs_human", {"reason": "Fixture only"})
    assert json.loads(settings.opencode_config.read_text()) == before
    assert settings.model == "litellm/tencent-kimi-k3.1-pro"


def test_selecting_the_summary_model_for_fixing_uses_a_private_alias_and_leaves_summary_tools_unchanged(
    settings, store, tmp_path
):
    config = json.loads(settings.opencode_config.read_text())
    model_id = "tencent-minimax-m3.1-flash"
    reference = "litellm/" + model_id
    config["providers"]["litellm"]["models"][model_id]["capabilities"] = {
        "tools": False,
        "input": ["text"],
        "output": ["text"],
    }
    settings.opencode_config.write_text(json.dumps(config))
    captured = {}

    def execute(command, **kwargs):
        captured["command"] = command
        captured["config"] = json.loads(Path(kwargs["env"]["OPENCODE_CONFIG"]).read_text())
        text = '<autofix_result>{"outcome":"prepared","root_cause":"fixture","discussions":"","fix_applied":"fixture","verification":"fixture"}</autofix_result>'
        return ProcessResult(0, json.dumps({"type": "text", "part": {"text": text}}), 0)

    with active_store(store):
        store.enqueue(Event("issue_fix", 123, 10), "summary-model-fixing", model=reference)
        job = store.claim()
        result = Runner(settings, automation=store.automation).run(
            job,
            settings.projects[123],
            tmp_path,
            "Owned fixture",
            "autofix-" + "a" * 32,
            threading.Event(),
            supervisor=SimpleNamespace(run=execute),
            managed_publication=True,
        )
    runtime = captured["config"]
    runtime_reference = captured["command"][captured["command"].index("--model") + 1]
    assert runtime_reference != reference
    fixing = runtime["providers"]["litellm"]["models"][runtime_reference.split("/", 1)[1]]
    assert fixing["modelID"] == model_id and fixing["capabilities"]["tools"] is True
    assert runtime["agents"]["compaction"] == config["agents"]["compaction"]
    assert (
        runtime["providers"]["litellm"]["models"][model_id]
        == config["providers"]["litellm"]["models"][model_id]
    )
    assert result.usage["model"] == reference and job.model_selection.model == reference
