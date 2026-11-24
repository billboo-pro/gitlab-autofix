"""Manual Banter V1 ready-issue inventory: bounded reads, shared cache, truthful can_run."""

import io
import json
import time

from automation_helpers import FixtureExecutionFactory
from monitoring_helpers import sign_in
from test_manual_banter_admission import _enable, _runtime, manual_qualification_fixture

from autofix.browser_auth import BrowserAuthentication
from autofix.gitlab import GitLab
from autofix.monitoring import MonitoringQueries
from autofix.monitoring_app import create_monitoring_app


class ReadyAPI:
    def __init__(self):
        self.reads = 0

    def ready_issues(self, project, owner, *, page, deadline):
        assert (project, owner, page) == (123, 7, 1)
        self.reads += 1
        return {
            "items": [
                {
                    "iid": 45,
                    "project_id": 123,
                    "state": "opened",
                    "title": "Prepare the Banter fix",
                    "assignees": [{"id": 7}],
                    "labels": ["ready-for-agent"],
                    "issue_type": "issue",
                    "updated_at": "2026-11-20T00:00:00Z",
                }
            ],
            "next_page": None,
        }


def test_held_ready_issue_list_is_unavailable_without_dependency_reads(settings, store, tmp_path):
    configuration, package, _request = manual_qualification_fixture(settings, tmp_path)
    runtime = _runtime(configuration, package, FixtureExecutionFactory())
    try:
        runtime.start()
        result = MonitoringQueries(configuration, store, runtime).ready_issues(123)

        assert result["items"] == []
        assert result["availability"] == "unavailable"
        assert result["stale"] is True
        assert runtime.api is None
    finally:
        runtime.stop()


def test_ready_issue_snapshot_is_shared_and_goes_stale_when_held(settings, store, tmp_path):
    configuration, package, _request = manual_qualification_fixture(settings, tmp_path)
    api = ReadyAPI()
    runtime = _runtime(configuration, package, FixtureExecutionFactory(api=api))
    queries = MonitoringQueries(configuration, store, runtime)
    try:
        runtime.start()
        _enable(runtime)

        first = queries.ready_issues(123)
        second = queries.ready_issues(123)

        assert first["items"][0]["issue_iid"] == 45
        assert first["items"][0]["readiness"] == "ready"
        assert first["items"][0]["assigned_owner_id"] == 7
        assert first["items"][0]["can_run"] is True
        assert api.reads == 1
        assert second["items"][0]["issue_iid"] == 45

        runtime.automation.hold(runtime.automation.runtime_id)
        held = queries.ready_issues(123)

        assert held["items"][0]["can_run"] is False
        assert held["stale"] is True
        assert held["availability"] == "cached"
        assert api.reads == 1
    finally:
        runtime.stop()


def test_ready_issue_route_serves_the_contracted_page_when_held(settings, store, tmp_path):
    configuration, package, _request = manual_qualification_fixture(settings, tmp_path)
    runtime = _runtime(configuration, package, FixtureExecutionFactory())
    authentication = BrowserAuthentication(store)
    authentication.provision("operator", "a-new-local-fixture-password")
    client = create_monitoring_app(
        configuration, authentication, MonitoringQueries(configuration, store, runtime)
    ).test_client()
    sign_in(client)
    try:
        runtime.start()
        response = client.get(
            "/api/v1/projects/123/ready-issues", base_url="http://localhost:5173"
        )

        assert response.status_code == 200
        assert response.json["items"] == []
        assert response.json["availability"] == "unavailable"
        assert response.json["page"] == 1
        assert response.json["page_size"] == 10
    finally:
        runtime.stop()


def test_ready_issue_read_is_bounded_and_filtered(settings, monkeypatch):
    metadata = {
        "iid": 45,
        "project_id": 123,
        "state": "opened",
        "title": "Prepare the Banter fix",
        "assignees": [{"id": 7}],
        "labels": ["ready-for-agent"],
        "issue_type": "issue",
    }
    calls = []

    class Response:
        status_code = 200
        headers = {"X-Next-Page": ""}

        def __init__(self, value):
            self.body = io.BytesIO(json.dumps(value).encode())
            self.raw = self

        def read(self, amount, decode_content):
            return self.body.read(amount)

        def close(self):
            pass

    class Session:
        def __init__(self):
            self.headers = {}
            self.trust_env = True

        def mount(self, prefix, adapter):
            assert adapter.max_retries.total == 0

        def get(self, url, **options):
            assert self.trust_env is False
            assert options["allow_redirects"] is False
            assert options["stream"] is True
            calls.append((url, options.get("params")))
            return Response([metadata])

        def close(self):
            pass

    monkeypatch.setattr("autofix.gitlab.requests.Session", Session)
    result = GitLab("https://gitlab.example.com", "fixture-token").ready_issues(
        123, 7, page=1, deadline=time.monotonic() + 5
    )

    assert result["items"][0]["iid"] == 45
    assert calls[0][1]["assignee_id"] == 7
    assert calls[0][1]["labels"] == "ready-for-agent"
    assert calls[0][1]["state"] == "opened"
    assert calls[0][1]["per_page"] == 10
