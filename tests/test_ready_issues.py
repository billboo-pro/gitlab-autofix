"""Manual Banter V1 ready-issue inventory: bounded reads, shared cache, truthful can_run."""

import io
import json
import time
from dataclasses import replace

from automation_helpers import FixtureExecutionFactory
from monitoring_helpers import assert_contract, sign_in
from test_manual_banter_admission import _enable, _runtime, manual_qualification_fixture

from autofix.browser_auth import BrowserAuthentication
from autofix.gitlab import GitLab
from autofix.models import Identity, Project
from autofix.monitoring import MonitoringQueries
from autofix.monitoring_app import create_monitoring_app
from autofix.ready_issues import ReadyIssues


class ReadyAPI:
    def __init__(self):
        self.reads = 0

    def ready_issues(self, project, owner, *, page, deadline, label="ready-for-agent"):
        assert (project, owner, page) == (123, 7, 1)
        assert label == "ready-for-agent"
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
                    "created_at": "2026-11-18T09:30:00Z",
                    "updated_at": "2026-11-20T00:00:00Z",
                    "blocked_by": [
                        {
                            "iid": 12,
                            "project_id": 123,
                            "state": "closed",
                            "title": "Earlier prerequisite access_token=fixture-gitlab-secret",
                            "link_type": "is_blocked_by",
                        },
                        {
                            "iid": 9,
                            "project_id": 999,
                            "state": "opened",
                            "title": "Cross-project contract",
                            "references": {"full": "platform/core#9"},
                            "web_url": "https://gitlab.example.com/platform/core/-/issues/9",
                            "link_type": "is_blocked_by",
                        },
                        {
                            "iid": 10,
                            "project_id": 999,
                            "state": "opened",
                            "title": "Untrusted external link",
                            "references": {"full": "evil/repo#10"},
                            "web_url": "https://evil.invalid/evil/repo/-/issues/10",
                            "link_type": "is_blocked_by",
                        },
                    ],
                }
            ],
            "next_page": None,
        }


def test_ready_issue_snapshot_uses_the_project_owner_and_label(settings):
    configured = replace(
        settings,
        user_id=7,
        projects={
            123: Project(123, "team/service"),
            7971: Project(
                7971,
                "devops/scripts/radar",
                automation_owner_id=2611,
                issue_label="radar-ready",
            ),
        },
    )

    class RadarAPI:
        def __init__(self):
            self.reads = []

        def ready_issues(self, project, owner, *, page, deadline, label):
            self.reads.append((project, owner, page, label))
            assert (project, owner, label) == (7971, 2611, "radar-ready")
            return {
                "items": [
                    {
                        "iid": 313,
                        "project_id": 7971,
                        "state": "opened",
                        "title": "Radar cleanup",
                        "assignees": [{"id": 2611}],
                        "labels": ["radar-ready"],
                        "issue_type": "issue",
                        "updated_at": "2026-11-24T00:00:00Z",
                    }
                ],
                "next_page": None,
            }

    api = RadarAPI()
    inventory = ReadyIssues(
        configured, lambda: (api, Identity(7, "token-owner"), "runtime-epoch")
    )

    result = inventory.snapshot(7971)

    assert api.reads == [(7971, 2611, 1, "radar-ready")]
    assert result["owner_id"] == 2611
    assert result["items"][0]["issue_iid"] == 313
    assert result["items"][0]["assigned_owner_id"] == 2611
    assert result["items"][0]["readiness"] == "ready"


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

        assert_contract("ReadyIssuePage", first)
        assert first["items"][0]["issue_iid"] == 45
        assert first["items"][0]["readiness"] == "ready"
        assert first["items"][0]["assigned_owner_id"] == 7
        assert first["items"][0]["created_at"] == "2026-11-18T09:30:00.000000Z"
        assert first["items"][0]["updated_at"] == "2026-11-20T00:00:00.000000Z"
        assert first["items"][0]["blocker_status"] == "blocked"
        blockers = first["items"][0]["blocked_by"]
        assert len(blockers) == 3
        assert blockers[0]["reference"] == "#12"
        assert blockers[0]["state"] == "closed"
        assert blockers[0]["web_url"] == "https://gitlab.example.com/team/service/-/issues/12"
        assert "fixture-gitlab-secret" not in blockers[0]["title"]
        assert blockers[1] == {
            "project_id": 999,
            "issue_iid": 9,
            "reference": "platform/core#9",
            "title": "Cross-project contract",
            "state": "opened",
            "web_url": "https://gitlab.example.com/platform/core/-/issues/9",
        }
        assert blockers[2]["web_url"] is None
        assert first["items"][0]["can_run"] is False
        assert first["items"][0]["run_block_reason"] == "Issue is blocked by open prerequisites."
        assert api.reads == 1
        assert second["items"][0]["issue_iid"] == 45

        runtime.automation.hold(runtime.automation.runtime_id)
        held = queries.ready_issues(123)

        assert held["items"][0]["can_run"] is False
        assert held["items"][0]["run_block_reason"] == "Automation is held."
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
        response = client.get("/api/v1/projects/123/ready-issues", base_url="http://localhost:5173")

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
    assert len(calls) == 1
    assert calls[0][1]["assignee_id"] == 7
    assert calls[0][1]["labels"] == "ready-for-agent"
    assert calls[0][1]["state"] == "opened"
    assert calls[0][1]["per_page"] == 10


def test_ready_issue_parses_markdown_blocked_by_and_batches_single_state_lookup(
    settings, store, tmp_path
):
    class MarkdownReadyAPI:
        def __init__(self):
            self.batch_calls = []

        def ready_issues(self, project, owner, *, page, deadline):
            base = {
                "project_id": 123,
                "state": "opened",
                "assignees": [{"id": 7}],
                "labels": ["ready-for-agent"],
                "issue_type": "issue",
                "created_at": "2026-11-28T00:00:00Z",
                "updated_at": "2026-11-28T01:00:00Z",
                "blocked_by": [],
            }
            return {
                "items": [
                    {
                        **base,
                        "iid": 2691,
                        "title": "feat(webhooks): allow mention-only bot Web Push",
                        "description": (
                            "## Scope\n\nImplement slice 5 (#2600 is background context).\n\n"
                            "## Blocked by\n\n"
                            "This body list is the blocking source of truth because this GitLab "
                            "license rejects native blocking links (HTTP 403).\n\n"
                            "- [feat(webhooks): resolve exact email mentions and render suffix]"
                            "(https://gitlab.example.com/team/service/-/issues/2694)\n"
                            "- [feat(webhooks): govern bot channel-wide mentions]"
                            "(https://gitlab.example.com/team/service/-/work_items/2692)\n"
                        ),
                    },
                    {
                        **base,
                        "iid": 2694,
                        "title": "feat(webhooks): resolve exact email mentions and render suffix",
                        "description": (
                            "## Blocked by\n\n"
                            "- [feat(webhooks): add mention contract and scope schema]"
                            "(https://gitlab.example.com/team/service/-/issues/2696)\n"
                        ),
                    },
                    {
                        **base,
                        "iid": 2692,
                        "title": "feat(webhooks): govern bot channel-wide mentions",
                        "description": (
                            "## Blocked by\n\n"
                            "- [feat(webhooks): add mention contract and scope schema]"
                            "(https://gitlab.example.com/team/service/-/issues/2696)\n"
                            "- #2694\n"
                        ),
                    },
                    {
                        **base,
                        "iid": 2708,
                        "title": "Release post build",
                        "description": (
                            "## Blocked by\n\n"
                            "None for the build. Its first real post waits for #2707 (the setup).\n"
                        ),
                    },
                    {
                        **base,
                        "iid": 2711,
                        "title": "Inline blocked ticket",
                        "description": (
                            "```markdown\n## Blocked by\n- #8888\n```\n"
                            "Blocked by: #2710, platform/core#42\n"
                        ),
                    },
                ],
                "next_page": None,
            }

        def issues_by_iids(self, project, iids, *, deadline):
            self.batch_calls.append((project, list(iids)))
            return {
                2692: {
                    "iid": 2692,
                    "project_id": 123,
                    "state": "opened",
                    "title": "Govern bot mentions",
                },
                2694: {
                    "iid": 2694,
                    "project_id": 123,
                    "state": "opened",
                    "title": "Resolve email mentions",
                },
                2696: {
                    "iid": 2696,
                    "project_id": 123,
                    "state": "closed",
                    "title": "Mention contract schema",
                },
                2710: {
                    "iid": 2710,
                    "project_id": 123,
                    "state": "closed",
                    "title": "Inbound envelope",
                },
            }

    api = MarkdownReadyAPI()
    configuration, package, _request = manual_qualification_fixture(settings, tmp_path)
    runtime = _runtime(configuration, package, FixtureExecutionFactory(api=api))
    queries = MonitoringQueries(configuration, store, runtime)
    try:
        runtime.start()
        _enable(runtime)
        page = queries.ready_issues(123)
        assert_contract("ReadyIssuePage", page)

        # Single batched lookup across all issues on the page with deduplicated IIDs.
        assert api.batch_calls == [(123, [2692, 2694, 2696, 2710])]

        items = {item["issue_iid"]: item for item in page["items"]}

        assert items[2691]["blocker_status"] == "blocked"
        assert items[2691]["can_run"] is False
        assert items[2691]["run_block_reason"] == "Issue is blocked by open prerequisites."
        assert items[2691]["blocked_by"] == [
            {
                "project_id": 123,
                "issue_iid": 2694,
                "reference": "#2694",
                "title": "feat(webhooks): resolve exact email mentions and render suffix",
                "state": "opened",
                "web_url": "https://gitlab.example.com/team/service/-/issues/2694",
            },
            {
                "project_id": 123,
                "issue_iid": 2692,
                "reference": "#2692",
                "title": "feat(webhooks): govern bot channel-wide mentions",
                "state": "opened",
                "web_url": "https://gitlab.example.com/team/service/-/issues/2692",
            },
        ]

        # #2694's sole blocker (#2696) is closed -> status becomes "unblocked" and can_run is True
        assert items[2694]["blocker_status"] == "unblocked"
        assert items[2694]["can_run"] is True
        assert items[2694]["run_block_reason"] is None
        assert [(b["reference"], b["state"]) for b in items[2694]["blocked_by"]] == [
            ("#2696", "closed")
        ]

        # #2692 has one closed (#2696) and one open (#2694, with fallback title filled) -> "blocked"
        assert items[2692]["blocker_status"] == "blocked"
        assert [(b["reference"], b["state"], b["title"]) for b in items[2692]["blocked_by"]] == [
            ("#2696", "closed", "feat(webhooks): add mention contract and scope schema"),
            ("#2694", "opened", "Resolve email mentions"),
        ]

        # #2708 has explicit "None ..." -> "none"
        assert items[2708]["blocker_status"] == "none"
        assert items[2708]["blocked_by"] == []

        # #2711 has one closed same-project (#2710) + one unknown cross-project -> "blocked"
        assert items[2711]["blocker_status"] == "blocked"
        assert [
            (b["project_id"], b["reference"], b["state"]) for b in items[2711]["blocked_by"]
        ] == [
            (123, "#2710", "closed"),
            (None, "platform/core#42", "unknown"),
        ]
    finally:
        runtime.stop()


def test_batched_issues_by_iids_uses_single_request_with_deduplicated_iids(monkeypatch):
    calls = []

    class Response:
        status_code = 200
        headers = {}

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
            calls.append((url, options.get("params")))
            return Response(
                [
                    {"iid": 12, "project_id": 123, "state": "closed", "title": "Closed"},
                    {"iid": 45, "project_id": 123, "state": "opened", "title": "Open"},
                ]
            )

        def close(self):
            pass

    monkeypatch.setattr("autofix.gitlab.requests.Session", Session)
    by_iid = GitLab("https://gitlab.example.com", "fixture-token").issues_by_iids(
        123, [45, 12, 45], deadline=time.monotonic() + 5
    )

    assert len(calls) == 1
    assert calls[0][0].endswith("/api/v4/projects/123/issues")
    assert calls[0][1]["iids[]"] == [12, 45]
    assert calls[0][1]["state"] == "all"
    assert calls[0][1]["per_page"] == 100
    assert by_iid[12]["state"] == "closed"
    assert by_iid[45]["state"] == "opened"


def test_controls_refuse_queue_fix_for_blocked_issue_and_admit_unblocked_issue(
    settings, store, tmp_path
):
    import pytest

    from autofix.controls import local_actor
    from autofix.monitoring_types import APIError

    class AdmissionAPI:
        def issue(self, project, iid):
            assert project == 123
            description = (
                "## Blocked by\n\n- #2694\n" if iid == 2691 else "## Blocked by\n\n- #2696\n"
            )
            return {
                "iid": iid,
                "project_id": 123,
                "state": "opened",
                "title": f"Issue #{iid}",
                "assignees": [{"id": 7}],
                "labels": ["ready-for-agent"],
                "issue_type": "issue",
                "description": description,
            }

        def issues_by_iids(self, project, iids, *, deadline):
            return {
                2694: {"iid": 2694, "project_id": 123, "state": "opened", "title": "Open blocker"},
                2696: {
                    "iid": 2696,
                    "project_id": 123,
                    "state": "closed",
                    "title": "Closed blocker",
                },
            }

    configuration, package, _request = manual_qualification_fixture(settings, tmp_path)
    runtime = _runtime(
        configuration, package, FixtureExecutionFactory(blocked=True, api=AdmissionAPI())
    )
    try:
        runtime.start()
        _enable(runtime)

        with pytest.raises(APIError) as blocked:
            runtime.controls.apply(
                "start",
                {"project_id": 123, "resource_type": "issue", "resource_iid": 2691},
                key="blocked-issue-start",
                actor=local_actor(),
            )
        assert blocked.value.status == 409
        assert blocked.value.code == "issue_blocked"

        admitted = runtime.controls.apply(
            "start",
            {"project_id": 123, "resource_type": "issue", "resource_iid": 2694},
            key="unblocked-issue-start",
            actor=local_actor(),
        )
        assert admitted.status == 202
        assert admitted.body["state"] == "applied"
    finally:
        runtime.stop()
