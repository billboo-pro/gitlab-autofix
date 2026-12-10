import json
import os
import runpy
from dataclasses import replace
from pathlib import Path

from jsonschema import Draft202012Validator
from monitoring_helpers import assert_contract, sign_in

from autofix.browser_auth import BrowserAuthentication
from autofix.runtime import Runtime
from autofix.serving import HTTPServing

ORIGIN = "http://localhost:5173"
PASSWORD = "owned-disposable-account-password"


def test_two_operators_have_symmetric_authenticated_hold_without_http_enable(settings, store):
    configuration = replace(settings, monitoring_enabled=True, monitoring_origins=(ORIGIN,))
    authentication = BrowserAuthentication(store)
    authentication.provision("owner", PASSWORD)
    authentication.provision("invitee", PASSWORD)
    runtime = Runtime(configuration, memory_available=lambda: 8192)
    try:
        runtime.start()
        app = HTTPServing.for_runtime(runtime).applications["monitoring"]
        for username in ("owner", "invitee"):
            client = app.test_client()
            csrf = sign_in(client, username=username, password=PASSWORD)
            health = client.get("/api/v1/health", base_url=ORIGIN).json
            assert_contract("Health", health)
            assert health["automation"]["state"] == "held"
            response = client.post(
                "/api/v1/automation/hold",
                base_url=ORIGIN,
                json={"runtime_id": health["automation"]["runtime_id"]},
                headers={
                    "Origin": ORIGIN,
                    "X-CSRF-Token": csrf,
                    "Idempotency-Key": f"{username}-hold",
                },
            )
            assert response.status_code == 200
            assert_contract("ControlReceipt", response.json)
            assert response.json["job_id"] is None
            assert response.json["result"]["effect"] == "hold_requested"
            assert (
                client.post(
                    "/api/v1/automation/enable",
                    base_url=ORIGIN,
                    json={},
                    headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
                ).status_code
                == 404
            )
        assert store.status()["jobs"] == []
    finally:
        runtime.stop()


def test_source_monitoring_contract_and_policy_schema_are_locally_valid():
    root = Path(__file__).resolve().parents[1]
    validate = runpy.run_path(str(root / "scripts/validate_monitoring_contract.py"))["validate"]
    assert validate()[0] == 27
    backend = (root / "docs/v2-monitoring-openapi.json").read_bytes()
    default_frontend = root.parent / "gitlab-autofix-frontend-radar"
    if not (default_frontend / "docs/v2-monitoring-openapi.json").is_file():
        default_frontend = root.parent / "gitlab-autofix-frontend"
    frontend_root = Path(os.environ.get("GITLAB_AUTOFIX_FRONTEND", default_frontend))
    frontend = (frontend_root / "docs/v2-monitoring-openapi.json").read_bytes()
    assert backend == frontend
    schema = json.loads((root / "docs/standing-automation-policy-v1.schema.json").read_text())
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    policy = {
        "version": 1,
        "id": "fixture-policy",
        "project_id": 123,
        "project_path": "team/service",
        "automation_owner_id": 7,
        "rules": [
            {
                "id": "fixture-coding",
                "intake_sources": ["webhook", "manual"],
                "event_classes": ["mr_fix"],
                "target_classes": ["pipeline_repair"],
                "target_branches": ["main"],
                "source_branches": ["fix/*"],
                "scope": "Owned synthetic repair only",
                "allowed_changes": ["src/*"],
                "checks": [
                    {
                        "kind": "unit",
                        "path": "tests/fixture.test.ts",
                        "minimum_cases": 1,
                        "create": False,
                    }
                ],
                "human_gates": [],
                "delivery": "worker_non_force_mr",
            }
        ],
    }
    validator.validate(policy)
    policy["rules"][0]["checks"] = []
    assert list(validator.iter_errors(policy))


def test_monitoring_queries_expose_observed_and_missing_usage_with_contract_validation(
    settings, store
):
    from automation_helpers import active_store

    from autofix.models import Event
    from autofix.monitoring import MonitoringQueries

    with active_store(store) as active:
        active.enqueue(Event("issue_fix", 123, 10, branch="fix/issue-10"), "usage-observed")
        job_obs = active.claim()
        active.finish(
            job_obs,
            "published",
            {
                "usage": {
                    "steps_used": 66,
                    "tokens_input": 12000,
                    "tokens_output": 18000,
                    "tokens_reasoning": 5000,
                    "tokens_cache_read": 4200000,
                    "tokens_cache_write": 250000,
                    "peak_step_input_tokens": 203238,
                    "estimated_cost_usd": 3.1577,
                    "cost_status": "observed",
                    "model": "litellm/tencent-kimi-k3.1-pro",
                    "duration_seconds": 1420.5,
                }
            },
        )
        active.enqueue(Event("issue_fix", 123, 11, branch="fix/issue-11"), "usage-missing")
        job_miss = active.claim()
        active.finish(
            job_miss,
            "needs_human",
            {
                "requires_human_review": True,
                "usage": {
                    "steps_used": 1,
                    "tokens_input": 100,
                    "tokens_output": 20,
                    "tokens_reasoning": 0,
                    "tokens_cache_read": 0,
                    "tokens_cache_write": 0,
                    "peak_step_input_tokens": 100,
                    "estimated_cost_usd": 0.0,
                    "cost_status": "observed",
                    "model": "litellm/unpriced",
                    "duration_seconds": 4.2,
                },
            },
        )
        active.enqueue(Event("issue_fix", 123, 12, branch="fix/issue-12"), "usage-legacy")
        job_legacy = active.claim()
        active.finish(job_legacy, "dry_run", {"reason": "dry run"})

        queries = MonitoringQueries(settings, active)
        page = queries.jobs()
        assert_contract("JobPage", page)
        by_id = {item["id"]: item for item in page["items"]}
        assert by_id[job_obs.id]["usage"]["estimated_cost_usd"] == 3.1577
        assert by_id[job_obs.id]["usage"]["cost_status"] == "observed"
        assert by_id[job_obs.id]["usage"]["peak_step_input_tokens"] == 203238
        assert by_id[job_obs.id]["usage"]["step_limit"] is None
        # $0.00 must be downgraded to missing rather than reported as free.
        assert by_id[job_miss.id]["usage"]["cost_status"] == "missing"
        assert by_id[job_miss.id]["usage"]["estimated_cost_usd"] is None
        assert by_id[job_legacy.id]["usage"] is None

        detail = queries.job(job_obs.id)
        assert_contract("JobDetail", detail)
        assert detail["job"]["usage"] == by_id[job_obs.id]["usage"]

        # Job with an explicit step_limit passes contract validation and preserves the bound.
        active.enqueue(Event("issue_fix", 123, 13, branch="fix/issue-13"), "usage-step-limit")
        job_limited = active.claim()
        active.finish(
            job_limited,
            "needs_human",
            {
                "requires_human_review": True,
                "usage": {
                    "steps_used": 150,
                    "step_limit": 150,
                    "tokens_input": 1000,
                    "tokens_output": 200,
                    "tokens_reasoning": 0,
                    "tokens_cache_read": 0,
                    "tokens_cache_write": 0,
                    "peak_step_input_tokens": 500,
                    "estimated_cost_usd": 1.25,
                    "cost_status": "observed",
                    "model": "litellm/tencent-deepseek-v4-pro",
                    "duration_seconds": 600.0,
                },
            },
        )
        limited_detail = queries.job(job_limited.id)
        assert_contract("JobDetail", limited_detail)
        assert limited_detail["job"]["usage"]["step_limit"] == 150
