import json
from dataclasses import replace

import pytest
from automation_helpers import active_store
from monitoring_helpers import assert_contract

from autofix.models import Event
from autofix.monitoring import MonitoringQueries
from autofix.monitoring_types import APIError
from autofix.observation import ExecutionObservation


@pytest.fixture
def store(store):
    with active_store(store) as active:
        yield active


def test_incremental_logs_are_redacted_byte_bounded_and_generation_scoped(settings, store):
    store.enqueue(Event("issue_fix", 123, 10), "one")
    job = store.claim()
    observation = ExecutionObservation(settings, store)
    capture = observation.start_log(job.id, output_format="text", secrets=("fixture-split-secret",))
    capture.feed(b"first line fixture-split-")
    capture.feed(b"secret\nsecond line\n")
    queries = MonitoringQueries(settings, store)
    first = queries.logs(job.id, {"position": "beginning", "limit_bytes": 12})
    assert_contract("LogChunk", first)
    assert len(first["text"].encode()) <= 12
    rest = queries.logs(job.id, {"cursor": first["next_cursor"]})
    assert "fixture-split-secret" not in first["text"] + rest["text"]
    assert "[redacted]" in first["text"] + rest["text"]
    eof = rest["next_cursor"]
    observation.start_log(job.id, output_format="text").feed(b"replacement\n")
    with pytest.raises(APIError) as changed:
        queries.logs(job.id, {"cursor": eof})
    assert changed.value.status == 409 and changed.value.code == "log_generation_changed"


def test_agent_reasoning_is_withheld_and_secrets_split_across_display_events_are_redacted(
    settings, store
):
    store.enqueue(Event("issue_fix", 123, 10), "one")
    job = store.claim()
    capture = ExecutionObservation(settings, store).start_log(
        job.id, secrets=("fixture-split-secret",)
    )
    for event in [
        {"type": "reasoning", "part": {"text": "private thinking must not be a log"}},
        {"type": "text", "part": {"text": "output fixture-split-"}},
        {"type": "text", "part": {"text": "secret finished\n"}},
    ]:
        capture.feed((json.dumps(event) + "\n").encode())
    capture.finish()
    chunk = MonitoringQueries(settings, store).logs(job.id, {"position": "beginning"})
    assert "private thinking" not in chunk["text"]
    assert "fixture-split-" not in chunk["text"] and "[redacted]" in chunk["text"]


def test_capped_and_rewritten_logs_never_silently_join_incompatible_streams(settings, store):
    configuration = replace(settings, log_max_bytes=12)
    store.enqueue(Event("issue_fix", 123, 10), "one")
    job = store.claim()
    capture = ExecutionObservation(configuration, store).start_log(job.id, output_format="text")
    capture.feed(b"a long line beyond capture limit\n")
    capture.finish()
    queries = MonitoringQueries(configuration, store)
    chunk = queries.logs(job.id)
    assert chunk["capture_state"] == "capped" and len(chunk["text"].encode()) == 12
    path = (
        configuration.state_dir
        / "monitoring-files"
        / f"job-{job.id}"
        / f"{capture.artifact_id}.txt"
    )
    path.write_bytes(b"other stream")
    with pytest.raises(APIError) as rewritten:
        queries.logs(job.id)
    assert rewritten.value.code == "log_generation_changed"
