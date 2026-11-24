import pytest
from automation_helpers import active_store
from monitoring_helpers import CONTRACT, assert_contract, sign_in
from test_monitoring_auth import ORIGIN, authenticated_app

from autofix.models import Event
from autofix.targets import ExecutionTarget


@pytest.fixture
def store(store):
    with active_store(store) as active:
        yield active


def test_job_polling_pages_are_newest_first_date_bounded_and_filter_bound(
    settings, store, monkeypatch
):
    clock = [1793448000.0]
    monkeypatch.setattr("autofix.store.time.time", lambda: clock[0])
    for iid in (1, 2, 3):
        store.enqueue(Event("issue_fix", 123, iid), f"job-{iid}")
        clock[0] += 1
    app, _ = authenticated_app(settings, store)
    client = app.test_client()
    assert client.get("/api/v1/jobs", base_url=ORIGIN).status_code == 401
    sign_in(client)
    first = client.get("/api/v1/jobs?limit=2", base_url=ORIGIN)
    assert first.status_code == 200
    assert_contract("JobPage", first.json)
    assert [job["id"] for job in first.json["items"]] == [3, 2]
    cursor = first.json["next_cursor"]
    second = client.get(
        "/api/v1/jobs", base_url=ORIGIN, query_string={"limit": 2, "cursor": cursor}
    )
    assert [job["id"] for job in second.json["items"]] == [1]
    assert second.json["next_cursor"] is None
    changed = client.get(
        "/api/v1/jobs", base_url=ORIGIN, query_string={"cursor": cursor, "project_id": 999}
    )
    assert changed.status_code == 400
    selected = client.get(
        "/api/v1/jobs",
        base_url=ORIGIN,
        query_string={
            "created_from": "2026-10-31T12:00:01Z",
            "created_before": "2026-10-31T12:00:02Z",
        },
    )
    assert [job["id"] for job in selected.json["items"]] == [2]


def test_overview_projects_and_budget_are_safe_consistent_local_snapshots(settings, store):
    store.enqueue(Event("issue_fix", 123, 10), "bound")
    bound = store.claim()
    store.bind_target(bound, ExecutionTarget(123, "actual", "main", "issue_existing", mr_iid=45))
    store.reserve_attempt("mr:123:45", 3)
    store.enqueue(Event("issue_fix", 123, 11), "unresolved")
    app, _ = authenticated_app(settings, store)
    client = app.test_client()
    sign_in(client)
    overview = client.get("/api/v1/overview", base_url=ORIGIN)
    assert overview.status_code == 200
    assert_contract("Overview", overview.json)
    assert overview.json["health"]["queued_jobs"] == 1
    assert overview.json["health"]["running_jobs"] == 1
    projects = client.get("/api/v1/projects", base_url=ORIGIN).json
    assert_contract("ProjectList", projects)
    assert projects["items"] == [
        {"id": 123, "path": "team/service", "web_url": "https://gitlab.example.com/team/service"}
    ]
    guarded = client.get(
        "/api/v1/projects/123/merge-requests/45/attempt-budget", base_url=ORIGIN
    ).json
    assert_contract("AttemptBudget", guarded)
    assert guarded["attempts_used"] == 1 and guarded["blocking_job_ids"] == [bound.id]
    assert guarded["can_reset"] is False
    other = client.get(
        "/api/v1/projects/123/merge-requests/46/attempt-budget", base_url=ORIGIN
    ).json
    assert other["can_reset"] is True


def test_every_agreed_local_operation_exists_and_only_bootstrap_is_anonymous(settings, store):
    app, _ = authenticated_app(settings, store)
    client = app.test_client()
    for path, item in CONTRACT["paths"].items():
        path = "/api/v1" + path.format(
            job_id=1,
            artifact_id="00000000-0000-4000-8000-000000000001",
            action_id="00000000-0000-4000-8000-000000000002",
            project_id=123,
            mr_iid=45,
        )
        for method, operation in item.items():
            if method not in {"get", "post", "put"}:
                continue
            response = client.open(
                path,
                method=method.upper(),
                base_url=ORIGIN,
                headers={"Origin": ORIGIN},
                json={} if method != "get" else None,
            )
            expected = (
                200
                if operation["operationId"] == "get_session"
                else 403
                if operation["operationId"] == "login"
                else 401
            )
            assert response.status_code == expected, (method, path, response.status_code)
            assert response.headers["Cache-Control"] == "no-store"
            if expected != 200:
                assert_contract("ErrorResponse", response.json)
