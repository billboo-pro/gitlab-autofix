import pytest
from automation_helpers import FixtureExecutionFactory, request_fixture_enable

from autofix import __version__
from autofix.release import ReleaseIdentityError, release_identity
from autofix.runtime import Runtime


def test_development_identity_is_a_primary_source_build():
    assert release_identity()["source"] == "development"
    assert release_identity()["kind"] == "primary"
    assert release_identity()["version"] == __version__


def test_packaged_held_fallback_refuses_owner_enable_and_creates_no_adapters(
    settings, store, monkeypatch
):
    identity = {"version": "1.0.0rc1", "kind": "held-fallback", "source": "packaged"}
    monkeypatch.setattr("autofix.runtime.release_identity", lambda: identity)
    factory = FixtureExecutionFactory()
    runtime = Runtime(
        settings,
        release_id="a" * 64,
        policy_digest="b" * 64,
        memory_available=lambda: 8192,
        qualifier=lambda _request: pytest.fail("Held fallback must ignore supplied qualifiers"),
        execution_factory=factory,
    )
    try:
        runtime.start()
        assert runtime.release_kind == "held-fallback"
        request_id = request_fixture_enable(runtime)
        runtime.process_owner_requests()
        result = runtime.automation.request_status(request_id)
        assert result["state"] == "rejected" and result["reason_code"] == "held_fallback"
        assert runtime.automation.snapshot()["state"] == "held"
        assert factory.calls == 0 and runtime.worker is None
        assert store.status()["jobs"] == []
    finally:
        runtime.stop()


def test_invalid_packaged_identity_fails_before_runtime_construction(settings, monkeypatch):
    import autofix.release as release

    monkeypatch.setattr(release.Path, "is_file", lambda _self: True)
    monkeypatch.setattr(
        release.Path, "read_text", lambda _self: '{"version":"1.0.0","kind":"untrusted"}'
    )
    release.release_identity.cache_clear()
    with pytest.raises(ReleaseIdentityError):
        release.release_identity()
    release.release_identity.cache_clear()
