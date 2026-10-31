import json
import runpy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
validator = runpy.run_path(str(ROOT / "scripts/validate_monitoring_contract.py"))["validator"]
CONTRACT = json.loads((ROOT / "docs/v2-monitoring-openapi.json").read_text())


def assert_contract(name, value):
    validator(CONTRACT, CONTRACT["components"]["schemas"][name]).validate(value)


def sign_in(
    client,
    *,
    origin="http://localhost:5173",
    password="a-new-local-fixture-password",
    username="operator",
):
    bootstrap = client.get("/api/v1/auth/session", base_url=origin)
    response = client.post(
        "/api/v1/auth/login",
        base_url=origin,
        json={"username": username, "password": password},
        headers={"Origin": origin, "X-CSRF-Token": bootstrap.json["csrf_token"]},
    )
    assert response.status_code == 200, response.json
    return response.json["csrf_token"]
