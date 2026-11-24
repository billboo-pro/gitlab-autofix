import hashlib
import sqlite3
from dataclasses import replace

import pytest
from automation_helpers import active_store
from monitoring_helpers import sign_in
from test_monitoring_storage import legacy_database
from werkzeug.security import generate_password_hash

from autofix.browser_auth import BrowserAuthentication
from autofix.controls import OperatorControls
from autofix.models import Event
from autofix.monitoring import MonitoringQueries
from autofix.monitoring_app import create_monitoring_app
from autofix.monitoring_types import APIError
from autofix.observation import ExecutionObservation
from autofix.store import Store


@pytest.fixture
def store(store):
    with active_store(store) as active:
        yield active


PASSWORD = "owned-account-fixture-password"


def login(authentication, username):
    bootstrap = authentication.session()
    return authentication.login(bootstrap.cookie, bootstrap.csrf_token, username, PASSWORD)


def test_two_dashboard_accounts_have_distinct_identity_and_independent_sessions(store):
    authentication = BrowserAuthentication(store)
    owner = authentication.provision("owner", PASSWORD)
    invitee = authentication.provision("invitee", PASSWORD)

    owner_session = login(authentication, "owner")
    invitee_session = login(authentication, "invitee")
    assert owner["id"] != invitee["id"]
    assert owner_session.operator == owner
    assert invitee_session.operator == invitee
    assert authentication.require(owner_session.cookie).operator == owner
    assert authentication.require(invitee_session.cookie).operator == invitee


def test_monitoring_validation_refuses_an_invalid_second_enabled_account(store):
    authentication = BrowserAuthentication(store)
    authentication.provision("owner", PASSWORD)
    authentication.provision("invitee", PASSWORD)
    # A damaged persisted credential must not hide behind the valid first account.
    with store.connect() as connection:
        connection.execute(
            "UPDATE dashboard_accounts SET password_hash='invalid-fixture-hash' "
            "WHERE username='invitee'"
        )

    with pytest.raises(RuntimeError, match="account"):
        authentication.validate_account()


def test_single_account_upgrade_preserves_owner_sessions_history_and_budget(settings):
    legacy_database(settings.db_path)
    owner_id = "00000000-0000-4000-8000-000000000001"
    token = "a" * 43
    with sqlite3.connect(settings.db_path) as connection:
        connection.executescript("""
        CREATE TABLE dashboard_account (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1),
            id TEXT NOT NULL UNIQUE, username TEXT NOT NULL, password_hash TEXT NOT NULL,
            version INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE browser_sessions (
            token_hash TEXT PRIMARY KEY, csrf_token TEXT NOT NULL, account_id TEXT,
            account_version INTEGER, created REAL NOT NULL
        );
        INSERT INTO meta VALUES ('schema:monitoring:1', 'complete');
        """)
        connection.execute(
            "INSERT INTO dashboard_account VALUES (1,?,?,?,7)",
            (owner_id, "owner", generate_password_hash(PASSWORD, method="scrypt:32768:8:1")),
        )
        connection.execute(
            "INSERT INTO browser_sessions VALUES (?,?,?,?,1)",
            (
                hashlib.sha256(token.encode()).hexdigest(),
                "legacy-fixture-csrf-" + "x" * 32,
                owner_id,
                7,
            ),
        )

    upgraded = Store.upgrade(settings.db_path)
    authentication = BrowserAuthentication(upgraded)
    assert authentication.require(token).operator == {"id": owner_id, "username": "owner"}
    assert login(authentication, "owner").operator["id"] == owner_id
    assert authentication.provision("invitee", PASSWORD)["id"] != owner_id
    assert upgraded.status()["attempts"] == {"mr:123:45": 2}
    assert upgraded.pipeline_claimed(123, 900)
    assert upgraded.report(1)["root_cause"] == "original evidence"
    assert upgraded.migration_backup is not None
    assert upgraded.migration_backup.stat().st_mode & 0o777 == 0o600


def test_password_reset_revokes_only_the_selected_dashboard_account(store):
    authentication = BrowserAuthentication(store)
    owner = authentication.provision("owner", PASSWORD)
    invitee = authentication.provision("invitee", PASSWORD)
    owner_session = login(authentication, "owner")
    invitee_session = login(authentication, "invitee")

    authentication.reset_password("replacement-account-fixture-password", username="owner")
    with pytest.raises(APIError) as revoked:
        authentication.require(owner_session.cookie)
    assert revoked.value.status == 401
    assert authentication.require(invitee_session.cookie).operator == invitee
    bootstrap = authentication.session()
    renewed = authentication.login(
        bootstrap.cookie, bootstrap.csrf_token, "owner", "replacement-account-fixture-password"
    )
    assert renewed.operator == owner


def test_multi_account_password_reset_requires_a_subject_without_revoking_either_account(store):
    authentication = BrowserAuthentication(store)
    authentication.provision("owner", PASSWORD)
    authentication.provision("invitee", PASSWORD)
    owner = login(authentication, "owner")
    invitee = login(authentication, "invitee")
    with pytest.raises(APIError) as ambiguous:
        authentication.reset_password("replacement-fixture-password")
    assert ambiguous.value.code == "account_required"
    assert authentication.require(owner.cookie).operator == owner.operator
    assert authentication.require(invitee.cookie).operator == invitee.operator


def test_disable_winning_password_verification_race_cannot_create_a_session(store, monkeypatch):
    authentication = BrowserAuthentication(store)
    authentication.provision("owner", PASSWORD)
    bootstrap = authentication.session()

    def revoke_during_verification(_encoded, _password):
        authentication.disable("owner")
        return True

    monkeypatch.setattr("autofix.browser_auth.check_password_hash", revoke_during_verification)
    with pytest.raises(APIError) as disabled:
        authentication.login(bootstrap.cookie, bootstrap.csrf_token, "owner", PASSWORD)
    assert disabled.value.status == 401
    assert authentication.session(bootstrap.cookie).operator is None


def test_disabling_one_account_blocks_its_sessions_and_login_but_not_other_operators(store):
    authentication = BrowserAuthentication(store)
    authentication.provision("owner", PASSWORD)
    invitee = authentication.provision("invitee", PASSWORD)
    owner_session = login(authentication, "owner")
    invitee_session = login(authentication, "invitee")

    authentication.disable("owner")
    with pytest.raises(APIError) as revoked:
        authentication.require(owner_session.cookie)
    assert revoked.value.status == 401
    with pytest.raises(APIError) as denied:
        login(authentication, "owner")
    assert denied.value.status == 401 and denied.value.code == "login_invalid"
    assert authentication.require(invitee_session.cookie).operator == invitee


def test_one_accounts_failed_logins_do_not_lock_out_another_operator(store):
    authentication = BrowserAuthentication(store)
    authentication.provision("owner", PASSWORD)
    invitee = authentication.provision("invitee", PASSWORD)
    for _ in range(5):
        bootstrap = authentication.session()
        with pytest.raises(APIError) as wrong:
            authentication.login(
                bootstrap.cookie, bootstrap.csrf_token, "owner", "wrong-fixture-password"
            )
        assert wrong.value.status == 401
    with pytest.raises(APIError) as throttled:
        login(authentication, "owner")
    assert throttled.value.status == 429
    assert login(authentication, "invitee").operator == invitee


def test_revocation_between_http_authentication_and_control_admission_has_no_effect(
    settings, store
):
    origin = "http://localhost:5173"
    configuration = replace(settings, monitoring_enabled=True, monitoring_origins=(origin,))
    authentication = BrowserAuthentication(store)
    authentication.provision("owner", PASSWORD)
    queries = MonitoringQueries(configuration, store)

    class RevokingControls(OperatorControls):
        def apply(self, *args, **kwargs):
            authentication.disable("owner")
            return super().apply(*args, **kwargs)

    app = create_monitoring_app(
        configuration, authentication, queries, RevokingControls(configuration, store)
    )
    client = app.test_client()
    bootstrap = client.get("/api/v1/auth/session", base_url=origin).json
    signed = client.post(
        "/api/v1/auth/login",
        base_url=origin,
        json={"username": "owner", "password": PASSWORD},
        headers={"Origin": origin, "X-CSRF-Token": bootstrap["csrf_token"]},
    ).json
    response = client.post(
        "/api/v1/jobs",
        base_url=origin,
        json={"project_id": 123, "resource_type": "issue", "resource_iid": 10},
        headers={
            "Origin": origin,
            "X-CSRF-Token": signed["csrf_token"],
            "Idempotency-Key": "revoked",
        },
    )
    assert response.status_code == 401
    assert store.status()["jobs"] == []
    assert queries.actions()["items"] == []


@pytest.mark.parametrize("revocation", ["disable", "password_reset", "session_revoke"])
def test_revocation_during_dependency_reads_blocks_effect_and_preserves_other_accounts(
    settings, store, revocation
):
    authentication = BrowserAuthentication(store)
    owner = authentication.provision("owner", PASSWORD)
    invitee = authentication.provision("invitee", PASSWORD)
    owner_session = login(authentication, "owner")
    invitee_session = login(authentication, "invitee")

    class RevokingAPI:
        def mr(self, *_):
            return {"source_branch": "fixture-branch"}

        def mr_pipelines(self, *_):
            if revocation == "disable":
                authentication.disable("owner")
            elif revocation == "password_reset":
                authentication.reset_password("replacement-fixture-password", username="owner")
            else:
                authentication.revoke_sessions("owner")
            return [{"id": 900, "status": "failed", "sha": "a" * 40}]

    controls = OperatorControls(settings, store, RevokingAPI())
    resource = {"project_id": 123, "resource_type": "merge_request", "resource_iid": 45}
    with pytest.raises(APIError) as revoked:
        controls.apply("start", resource, key="revoked-during-read", actor=owner_session)
    assert revoked.value.status == 401 and revoked.value.code == "authentication_required"
    assert store.status()["jobs"] == []
    action = MonitoringQueries(settings, store).action(revoked.value.action_id)["action"]
    assert action["state"] == "rejected" and action["actor"]["id"] == owner["id"]
    assert authentication.require(invitee_session.cookie).operator == invitee

    with pytest.raises(APIError) as different_owner:
        controls.apply("start", resource, key="revoked-during-read", actor=invitee_session)
    assert different_owner.value.code == "idempotency_actor_conflict"
    accepted = controls.apply("start", resource, key="invitee-deliberate", actor=invitee_session)
    assert accepted.body["result"]["effect"] == "queued"
    assert len(store.status()["jobs"]) == 1


@pytest.mark.parametrize("revocation", ["disable", "password_reset", "session_revoke"])
def test_selected_account_revocation_blocks_http_reads_downloads_replays_and_new_controls(
    settings, store, revocation
):
    origin = "http://localhost:5173"
    configuration = replace(settings, monitoring_enabled=True, monitoring_origins=(origin,))
    authentication = BrowserAuthentication(store)
    authentication.provision("owner", PASSWORD)
    authentication.provision("invitee", PASSWORD + "-distinct")
    store.enqueue(Event("issue_fix", 123, 42), "fixture-evidence")
    job = store.claim()
    artifact_id = ExecutionObservation(configuration, store).register_artifact(
        job.id,
        "check_log",
        b"private fixture evidence",
        media_type="text/plain",
        display_name="Check",
    )
    store.finish(job, "needs_human", {"requires_human_review": True})
    app = create_monitoring_app(
        configuration,
        authentication,
        MonitoringQueries(configuration, store),
        OperatorControls(configuration, store),
    )
    owner, invitee = app.test_client(), app.test_client()
    owner_csrf = sign_in(owner, username="owner", password=PASSWORD)
    invitee_csrf = sign_in(invitee, username="invitee", password=PASSWORD + "-distinct")
    paths = [f"/api/v1/jobs/{job.id}", f"/api/v1/jobs/{job.id}/artifacts/{artifact_id}"]
    for client in (owner, invitee):
        for path in paths:
            assert client.get(path, base_url=origin).status_code == 200
    body = {"project_id": 123, "resource_type": "issue", "resource_iid": 10}
    owner_headers = {
        "Origin": origin,
        "X-CSRF-Token": owner_csrf,
        "Idempotency-Key": "owner-intent",
    }
    original = owner.post("/api/v1/jobs", base_url=origin, json=body, headers=owner_headers)
    assert original.status_code == 202

    if revocation == "disable":
        authentication.disable("owner")
    elif revocation == "password_reset":
        authentication.reset_password("replacement-fixture-password", username="owner")
    else:
        authentication.revoke_sessions("owner")
    for path in paths:
        assert owner.get(path, base_url=origin).status_code == 401
        assert invitee.get(path, base_url=origin).status_code == 200
    assert (
        owner.post("/api/v1/jobs", base_url=origin, json=body, headers=owner_headers).status_code
        == 401
    )
    owner_headers["Idempotency-Key"] = "revoked-new-intent"
    assert (
        owner.post(
            "/api/v1/jobs",
            base_url=origin,
            json={**body, "resource_iid": 11},
            headers=owner_headers,
        ).status_code
        == 401
    )
    invitee_headers = {
        "Origin": origin,
        "X-CSRF-Token": invitee_csrf,
        "Idempotency-Key": "owner-intent",
    }
    conflict = invitee.post("/api/v1/jobs", base_url=origin, json=body, headers=invitee_headers)
    assert conflict.status_code == 409
    assert conflict.json["error"]["code"] == "idempotency_actor_conflict"
    invitee_headers["Idempotency-Key"] = "invitee-deliberate"
    accepted = invitee.post(
        "/api/v1/jobs", base_url=origin, json={**body, "resource_iid": 11}, headers=invitee_headers
    )
    assert accepted.status_code == 202
    assert [row["status"] for row in store.status()["jobs"]] == ["queued", "queued", "needs_human"]
