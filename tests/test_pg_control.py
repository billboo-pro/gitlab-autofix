import subprocess
from types import SimpleNamespace

import pytest

from autofix.config import PostgresConfig
from autofix.postgres_setup import bootstrap_sql
from autofix.test_databases import DatabaseError, PsqlControl

MARKER = "autofix-" + "a" * 32
OWNER = "b" * 64
INSTANCE = "00000000-0000-4000-8000-000000000001"


def config():
    return PostgresConfig(instance_id=INSTANCE, password="fixture-controller-pw-" + "c" * 32)


def test_psql_credentials_are_environment_only_and_errors_are_not_echoed(monkeypatch):
    pg = config()
    recorded = []

    def run(command, **kwargs):
        recorded.append((command, kwargs))
        return SimpleNamespace(returncode=1, stdout="", stderr=pg.password)

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(DatabaseError) as caught:
        PsqlControl(pg).query("fixture check", "SELECT 1;")
    assert pg.password not in str(caught.value)
    command, kwargs = recorded[0]
    assert pg.password not in " ".join(command)
    assert kwargs["env"]["PGPASSWORD"] == pg.password
    assert "-X" in command and "-w" in command
    assert kwargs["timeout"] == 8


def test_server_identity_is_verified_before_resource_creation(monkeypatch):
    control = PsqlControl(config())
    calls = []

    def query(operation, script, *args, **kwargs):
        calls.append(operation)
        return {"instance_id": "wrong", "format": 1, "major": 17}

    monkeypatch.setattr(control, "query", query)
    with pytest.raises(DatabaseError, match="identity"):
        control.create(MARKER, OWNER, 123, "generated-role-secret")
    assert calls == ["identity check"]


@pytest.mark.parametrize(
    "change", [{"owner_id": "other"}, {"role_name": "postgres"}, {"role_oid": 999}]
)
def test_cleanup_checks_exact_registry_owner_role_and_oid_before_mutation(monkeypatch, change):
    control = PsqlControl(config())
    monkeypatch.setattr(control, "verify", lambda: None)
    role = "af_" + "a" * 32
    value = {
        "lease": {"owner_id": OWNER, "role_name": role, "role_oid": 123, **change},
        "role_oid": 123,
        "database_exists": True,
    }
    operations = []

    def query(operation, script, *args, **kwargs):
        operations.append(operation)
        return value

    monkeypatch.setattr(control, "query", query)
    with pytest.raises(DatabaseError):
        control.drop(MARKER, OWNER)
    assert operations == ["fixture ownership check"]


def test_cleanup_drops_nested_databases_by_role_owner_not_name_prefix(monkeypatch):
    control = PsqlControl(config())
    monkeypatch.setattr(control, "verify", lambda: None)
    role = "af_" + "a" * 32
    operations = []

    def query(operation, script, variables=None, secret=None, **kwargs):
        operations.append((operation, variables))
        if operation == "fixture ownership check":
            return {
                "lease": {"owner_id": OWNER, "role_name": role, "role_oid": 123},
                "role_oid": 123,
                "database_exists": True,
            }
        if operation == "fixture session cleanup":
            assert "datdba=:'oid'::oid" in script
            return ["af_db_" + "a" * 32, "prove_some_random_name", "banter_test_msg_nested"]
        if operation == "fixture registry cleanup":
            return {"role_exists": False, "lease_exists": False}
        return {}

    monkeypatch.setattr(control, "query", query)
    control.drop(MARKER, OWNER)
    deleted = [item[1]["database"] for item in operations if item[0] == "owned database deletion"]
    assert deleted == ["af_db_" + "a" * 32, "prove_some_random_name", "banter_test_msg_nested"]
    assert operations[1][0] == "fixture revocation"


def test_bootstrap_is_guarded_and_contains_no_password_literal():
    pg = config()
    script = bootstrap_sql(pg)
    assert pg.password not in script
    assert "AUTOFIX_CONTROLLER_PASSWORD" in script
    assert "cluster_name" in script and "server_version_num" in script
    assert "REVOKE CONNECT ON DATABASE autofix_control FROM PUBLIC" in script
    assert "role_oid oid NOT NULL" in script
