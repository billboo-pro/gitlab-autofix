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
    assert validate()[0] == 23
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
