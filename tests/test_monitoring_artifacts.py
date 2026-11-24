import struct
import zlib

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


def test_only_registered_job_owned_display_safe_evidence_is_available(settings, store):
    store.enqueue(Event("issue_fix", 123, 10), "one")
    job = store.claim()
    private = settings.state_dir / "runtime" / "credentials.json"
    private.write_text('{"token":"never expose"}')
    observations = ExecutionObservation(settings, store)
    artifact_id = observations.register_artifact(
        job.id,
        "check_result",
        b'{"passed":true,"password":"hidden","message":"glpat-topsecret"}',
        media_type="application/json",
        display_name="Required unit check",
    )
    queries = MonitoringQueries(settings, store)
    manifest = queries.artifacts(job.id)
    assert_contract("ArtifactPage", manifest)
    assert [item["id"] for item in manifest["items"]] == [artifact_id]
    assert manifest["items"][0]["confidential"] is True
    assert "relative_path" not in manifest["items"][0]
    content = queries.artifact(job.id, artifact_id)
    assert b'"passed": true' in content.content
    assert b"topsecret" not in content.content and b"hidden" not in content.content


def tiny_png():
    def chunk(kind, data):
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00\xff"))
        + chunk(b"IEND", b"")
    )


def test_native_png_is_confidential_and_active_content_or_symlink_access_is_withheld(
    settings, store
):
    store.enqueue(Event("issue_fix", 123, 10), "one")
    job = store.claim()
    observations = ExecutionObservation(settings, store)
    png = observations.register_artifact(
        job.id,
        "browser_failure_screenshot",
        tiny_png(),
        media_type="image/png",
        display_name="Browser failure",
    )
    queries = MonitoringQueries(settings, store)
    assert queries.artifact(job.id, png).content == tiny_png()
    invalid = observations.register_artifact(
        job.id,
        "browser_failure_screenshot",
        b"<svg onload='active()'/>",
        media_type="image/png",
        display_name="Invalid screenshot",
    )
    with pytest.raises(APIError) as withheld:
        queries.artifact(job.id, invalid)
    assert withheld.value.status == 409
    text = observations.register_artifact(
        job.id, "check_log", b"safe text", media_type="text/plain", display_name="Check log"
    )
    path = settings.state_dir / "monitoring-files" / f"job-{job.id}" / f"{text}.txt"
    secret = settings.state_dir / "runtime" / "credential-file"
    secret.write_text("do not read this")
    path.unlink()
    path.symlink_to(secret)
    with pytest.raises(APIError) as unsafe:
        queries.artifact(job.id, text)
    assert unsafe.value.status == 409
    with pytest.raises(APIError) as unknown:
        queries.artifact(job.id + 1, png)
    assert unknown.value.status == 404
