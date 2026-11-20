import io
import json
from dataclasses import replace

from automation_helpers import (
    POLICY,
    RELEASE,
    FixtureAPI,
    FixtureExecutionFactory,
    request_fixture_enable,
)
from monitoring_helpers import sign_in
from test_mr_only_admission import mr_qualification
from test_mr_release_qualification import arm_runtime_pipeline, qualification_fixture

from autofix.browser_auth import BrowserAuthentication
from autofix.gitlab import GitLab, GitLabError
from autofix.monitoring import MonitoringQueries
from autofix.monitoring_app import create_monitoring_app
from autofix.release_qualification import MRReleaseQualification
from autofix.runtime import Runtime


def test_authenticated_held_owned_mr_list_is_unavailable_without_dependency_reads(settings, store):
    configuration = replace(
        settings,
        user_id=7,
        monitoring_enabled=True,
        monitoring_origins=("http://localhost:5173",),
    )
    runtime = Runtime(configuration, memory_available=lambda: 8192)
    authentication = BrowserAuthentication(store)
    authentication.provision("operator", "a-new-local-fixture-password")
    queries = MonitoringQueries(configuration, store, runtime)
    client = create_monitoring_app(configuration, authentication, queries).test_client()
    sign_in(client)

    response = client.get("/api/v1/projects/123/merge-requests", base_url="http://localhost:5173")

    assert response.status_code == 200
    assert response.json["items"] == []
    assert response.json["availability"] == "unavailable"
    assert response.json["stale"] is True
    assert runtime.api is None
    assert runtime.worker is None


class InventoryAPI(FixtureAPI):
    def __init__(self):
        self.inventory_reads = 0

    def owned_merge_requests(self, project, owner, *, page, deadline):
        assert (project, owner, page) == (123, 7, 1)
        self.inventory_reads += 1
        return {
            "items": [
                {
                    "iid": 45,
                    "project_id": 123,
                    "source_project_id": 123,
                    "target_project_id": 123,
                    "author": {"id": 7},
                    "state": "opened",
                    "title": "Owned unit repair",
                    "source_branch": "fix/example",
                    "target_branch": "main",
                    "sha": "c" * 40,
                    "web_url": "https://gitlab.example.com/team/service/-/merge_requests/45",
                    "updated_at": "2026-11-20T00:00:00Z",
                    "head_pipeline": {"id": 900, "sha": "c" * 40, "status": "failed"},
                }
            ],
            "next_page": None,
        }


def test_owned_mr_snapshot_is_shared_and_becomes_stale_without_reads_when_held(settings, store):
    configuration = replace(
        settings, user_id=7, monitoring_enabled=True, monitoring_origins=("http://localhost:5173",)
    )
    api = InventoryAPI()
    runtime = Runtime(
        configuration,
        release_id=RELEASE,
        policy_digest=POLICY,
        qualifier=mr_qualification,
        execution_factory=FixtureExecutionFactory(api=api),
        memory_available=lambda: 8192,
    )
    authentication = BrowserAuthentication(store)
    authentication.provision("operator", "a-new-local-fixture-password")
    client = create_monitoring_app(
        configuration, authentication, MonitoringQueries(configuration, store, runtime)
    ).test_client()
    sign_in(client)
    try:
        runtime.start()
        request_fixture_enable(runtime)
        runtime.process_owner_requests()
        first = client.get("/api/v1/projects/123/merge-requests", base_url="http://localhost:5173")
        second = client.get("/api/v1/projects/123/merge-requests", base_url="http://localhost:5173")

        assert first.status_code == second.status_code == 200
        assert first.json["items"][0]["mr_iid"] == 45
        assert first.json["items"][0]["pipeline_status"] == "failed"
        assert first.json["items"][0]["can_run"] is True
        assert api.inventory_reads == 1

        runtime.automation.hold(runtime.automation.runtime_id)
        held = client.get("/api/v1/projects/123/merge-requests", base_url="http://localhost:5173")

        assert held.json["items"][0]["mr_iid"] == 45
        assert held.json["items"][0]["can_run"] is False
        assert held.json["stale"] is True
        assert held.json["availability"] == "cached"
        assert api.inventory_reads == 1
    finally:
        runtime.stop()


def test_owned_mr_listing_does_not_offer_run_outside_qualified_branch_scope(
    settings, store, tmp_path
):
    class OutsideScope(InventoryAPI):
        def owned_merge_requests(self, project, owner, *, page, deadline):
            result = super().owned_merge_requests(project, owner, page=page, deadline=deadline)
            result["items"][0]["source_branch"] = "outside/approved-scope"
            return result

    configuration, package, _request, _evidence = qualification_fixture(settings, tmp_path)
    qualification = MRReleaseQualification(configuration, package_dir=package)
    identities = qualification.identities()
    runtime = Runtime(
        configuration,
        release_id=identities["release_id"],
        policy_digest=identities["policy_digest"],
        qualifier=qualification.qualify,
        execution_factory=FixtureExecutionFactory(api=OutsideScope()),
        memory_available=lambda: 8192,
    )
    try:
        runtime.start()
        state = runtime.automation.snapshot()
        runtime.automation.request_enable(
            runtime_id=state["runtime_id"],
            release_id=state["release_id"],
            config_digest=state["config_digest"],
            policy_digest=state["policy_digest"],
            readiness_ref="approved",
            reconciliation_ref="reconciled",
        )
        runtime.process_owner_requests()

        arm_runtime_pipeline(runtime)
        row = MonitoringQueries(configuration, store, runtime).owned_merge_requests(123)["items"][0]

        assert row["can_run"] is False
        assert "qualified" in row["run_block_reason"]
    finally:
        runtime.stop()


def test_inventory_uses_bounded_read_only_http_without_retries_or_redirects(
    settings, store, monkeypatch
):
    metadata = InventoryAPI().owned_merge_requests(123, 7, page=1, deadline=1)["items"][0]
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
            if url.endswith("/merge_requests"):
                return Response(
                    [{key: value for key, value in metadata.items() if key != "head_pipeline"}]
                )
            assert url.endswith("/merge_requests/45")
            return Response(metadata)

        def close(self):
            pass

    monkeypatch.setattr("autofix.gitlab.requests.Session", Session)
    configuration = replace(settings, user_id=7)
    runtime = Runtime(
        configuration,
        release_id=RELEASE,
        policy_digest=POLICY,
        qualifier=mr_qualification,
        execution_factory=FixtureExecutionFactory(api=GitLab(settings.gitlab_url, "fixture-token")),
        memory_available=lambda: 8192,
    )
    try:
        runtime.start()
        request_fixture_enable(runtime)
        runtime.process_owner_requests()

        snapshot = MonitoringQueries(configuration, store, runtime).owned_merge_requests(123)

        assert snapshot["items"][0]["pipeline_status"] == "failed"
        assert len(calls) == 2
        assert calls[0][1]["author_id"] == 7
        assert calls[0][1]["state"] == "opened"
        assert calls[0][1]["per_page"] == 10
    finally:
        runtime.stop()


def test_unavailable_inventory_is_throttled_instead_of_retried_on_every_poll(settings, store):
    class Unavailable(InventoryAPI):
        def owned_merge_requests(self, project, owner, *, page, deadline):
            self.inventory_reads += 1
            raise GitLabError("Synthetic metadata outage")

    configuration = replace(settings, user_id=7)
    api = Unavailable()
    runtime = Runtime(
        configuration,
        release_id=RELEASE,
        policy_digest=POLICY,
        qualifier=mr_qualification,
        execution_factory=FixtureExecutionFactory(api=api),
        memory_available=lambda: 8192,
    )
    queries = MonitoringQueries(configuration, store, runtime)
    try:
        runtime.start()
        request_fixture_enable(runtime)
        runtime.process_owner_requests()

        first = queries.owned_merge_requests(123)
        second = queries.owned_merge_requests(123)

        assert first["items"] == second["items"] == []
        assert first["stale"] and second["stale"]
        assert first["availability"] == "unavailable"
        assert api.inventory_reads == 1
    finally:
        runtime.stop()
