from dataclasses import replace

import pytest
from monitoring_helpers import assert_contract, sign_in
from test_monitoring_auth import ORIGIN

from autofix.browser_auth import BrowserAuthentication
from autofix.controls import OperatorControls, local_actor
from autofix.monitoring import MonitoringQueries
from autofix.monitoring_app import create_monitoring_app
from autofix.monitoring_types import APIError


def test_execution_limits_http_save_conflict_replay_and_budget_reflection(settings, store):
    configuration = replace(settings, monitoring_enabled=True, monitoring_origins=(ORIGIN,))
    auth = BrowserAuthentication(store)
    auth.provision("operator", "a-new-local-fixture-password")
    queries = MonitoringQueries(configuration, store)
    controls = OperatorControls(configuration, store)
    app = create_monitoring_app(configuration, auth, queries, controls=controls)
    client = app.test_client()
    csrf = sign_in(client, origin=ORIGIN)

    # 1. Initial GET /api/v1/settings includes bootstrapped execution_limits and matches contract.
    initial = client.get("/api/v1/settings", base_url=ORIGIN)
    assert initial.status_code == 200
    body = initial.get_json()
    assert_contract("ModelSettings", body)
    limits = body["execution_limits"]
    assert limits["default_step_limit"] == 150
    assert limits["retry_step_limit"] == 60
    assert limits["repair_attempt_limit"] == configuration.max_mr_attempts
    assert limits["auto_recovery_enabled"] is True
    assert limits["job_reviewer_enabled"] is True
    assert limits["job_reviewer_model"] == "litellm/gpt-6.1-sol"
    assert limits["revision"] == 0

    # 2. Save new execution limits via PUT /api/v1/settings/execution-limits (allowed while held).
    headers = {"Origin": ORIGIN, "X-CSRF-Token": csrf, "Idempotency-Key": "limits-save-1"}
    saved = client.put(
        "/api/v1/settings/execution-limits",
        base_url=ORIGIN,
        json={
            "default_step_limit": 200,
            "retry_step_limit": 90,
            "repair_attempt_limit": 8,
            "auto_recovery_enabled": False,
            "job_reviewer_enabled": True,
            "job_reviewer_model": "litellm/gemini-4-neon",
            "revision": 0,
        },
        headers=headers,
    )
    assert saved.status_code == 200
    receipt = saved.get_json()
    assert_contract("ControlReceipt", receipt)
    assert receipt["state"] == "applied"
    assert receipt["result"]["effect"] == "execution_limits_saved"
    assert receipt["result"]["settings_revision"] == 1
    current_limits = store.execution_limits.get_limits(configuration)
    assert current_limits["auto_recovery_enabled"] is False
    assert current_limits["job_reviewer_enabled"] is True
    assert current_limits["job_reviewer_model"] == "litellm/gemini-4-neon"

    # 3. Matching idempotency replay returns the historical receipt without bumping revision.
    replayed = client.put(
        "/api/v1/settings/execution-limits",
        base_url=ORIGIN,
        json={
            "default_step_limit": 200,
            "retry_step_limit": 90,
            "repair_attempt_limit": 8,
            "auto_recovery_enabled": False,
            "job_reviewer_enabled": True,
            "job_reviewer_model": "litellm/gemini-4-neon",
            "revision": 0,
        },
        headers=headers,
    )
    assert replayed.status_code == 200
    assert replayed.get_json()["replayed"] is True
    assert replayed.get_json()["result"]["settings_revision"] == 1

    # 4. Stale revision returns 409 settings_revision_conflict.
    conflict = client.put(
        "/api/v1/settings/execution-limits",
        base_url=ORIGIN,
        json={
            "default_step_limit": 210,
            "retry_step_limit": 90,
            "repair_attempt_limit": 8,
            "revision": 0,
        },
        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf, "Idempotency-Key": "limits-stale"},
    )
    assert conflict.status_code == 409
    assert conflict.get_json()["error"]["code"] == "settings_revision_conflict"

    # 5. Out-of-range values return 422 invalid_fields.
    bad = client.put(
        "/api/v1/settings/execution-limits",
        base_url=ORIGIN,
        json={
            "default_step_limit": 5,
            "retry_step_limit": 90,
            "repair_attempt_limit": 8,
            "revision": 1,
        },
        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf, "Idempotency-Key": "limits-bad"},
    )
    assert bad.status_code == 422
    assert bad.get_json()["error"]["code"] == "invalid_fields"

    # 6. Saving identical values returns no_op without bumping revision.
    noop = client.put(
        "/api/v1/settings/execution-limits",
        base_url=ORIGIN,
        json={
            "default_step_limit": 200,
            "retry_step_limit": 90,
            "repair_attempt_limit": 8,
            "revision": 1,
        },
        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf, "Idempotency-Key": "limits-noop"},
    )
    assert noop.status_code == 200
    assert noop.get_json()["state"] == "no_op"
    assert noop.get_json()["result"]["effect"] == "execution_limits_unchanged"
    assert noop.get_json()["result"]["settings_revision"] == 1

    # 7. Budgets immediately reflect the updated repair_attempt_limit.
    queries = MonitoringQueries(configuration, store)
    mr_budget = queries.budget(123, 45)
    assert_contract("AttemptBudget", mr_budget)
    assert mr_budget["attempt_limit"] == 8
    assert mr_budget["remaining_attempts"] == 8

    issue_budget = queries.issue_budget(123, 10)
    assert issue_budget["attempt_limit"] == 8
    assert issue_budget["remaining_attempts"] == 8


def test_execution_limits_bounds_validation(settings, store):
    controls = OperatorControls(settings, store)
    for bad_payload in (
        {"default_step_limit": 9, "retry_step_limit": 60, "repair_attempt_limit": 5, "revision": 0},
        {
            "default_step_limit": 501,
            "retry_step_limit": 60,
            "repair_attempt_limit": 5,
            "revision": 0,
        },
        {"default_step_limit": 150, "retry_step_limit": 9, "repair_attempt_limit": 5, "revision": 0},
        {
            "default_step_limit": 150,
            "retry_step_limit": 501,
            "repair_attempt_limit": 5,
            "revision": 0,
        },
        {
            "default_step_limit": 150,
            "retry_step_limit": 60,
            "repair_attempt_limit": 0,
            "revision": 0,
        },
        {
            "default_step_limit": 150,
            "retry_step_limit": 60,
            "repair_attempt_limit": 21,
            "revision": 0,
        },
    ):
        with pytest.raises(APIError) as exc:
            controls.apply(
                "set_execution_limits",
                bad_payload,
                key=f"bad-{bad_payload['default_step_limit']}-{bad_payload['retry_step_limit']}-{bad_payload['repair_attempt_limit']}",
                actor=local_actor(),
            )
        assert exc.value.status == 422
        assert exc.value.code == "invalid_fields"
