import json
import threading
from dataclasses import replace

import pytest

from autofix.config import ConfigError, Settings
from autofix.test_databases import DatabaseError, PostgresConfig
from autofix.test_databases import TestDatabases as Fixtures

MARKER = "autofix-" + "a" * 32
OTHER = "autofix-" + "b" * 32
INSTANCE = "00000000-0000-4000-8000-000000000001"


class Control:
    def __init__(self):
        self.leases = {}
        self.removed = []
        self.unavailable = False
        self.lose_create_ack = False
        self.stop = None

    def verify(self):
        if self.unavailable:
            raise DatabaseError("Test PostgreSQL is unavailable")

    def create(self, marker, owner, project_id, password):
        self.verify()
        self.leases[marker] = (owner, project_id, password)
        if self.stop:
            self.stop.set()
        if self.lose_create_ack:
            raise DatabaseError("Create acknowledgement was lost")

    def owned(self, owner):
        self.verify()
        return [marker for marker, item in self.leases.items() if item[0] == owner]

    def drop(self, marker, owner):
        self.verify()
        if marker in self.leases:
            assert self.leases[marker][0] == owner
            self.removed.append(marker)
            del self.leases[marker]


def configured(settings):
    pg = PostgresConfig(
        projects=frozenset({123}),
        password="fixture-controller-password-never-forwarded",
        instance_id=INSTANCE,
    )
    return replace(settings, max_agents=1, test_postgres=pg)


def test_disabled_and_unapproved_projects_do_not_contact_database(settings):
    control = Control()
    fixtures = Fixtures(settings, control=control)
    assert fixtures.acquire(123, MARKER, threading.Event()) is None
    assert not control.leases
    fixtures = Fixtures(configured(settings), control=control)
    assert fixtures.acquire(999, MARKER, threading.Event()) is None
    assert not control.leases


def test_lease_contains_only_generated_credentials_and_owned_helper(settings, tmp_path):
    settings = configured(settings)
    control = Control()
    fixtures = Fixtures(settings, control=control)
    lease = fixtures.acquire(123, MARKER, threading.Event())
    assert lease is not None
    env = lease.environment
    assert env["PGHOST"] == "127.0.0.1"
    assert env["PGUSER"] == "af_" + "a" * 32
    assert env["PGDATABASE"] == "af_db_" + "a" * 32
    assert len(env["PGPASSWORD"]) >= 32
    assert settings.test_postgres.password not in env.values()
    record = settings.state_dir / "test-databases" / (MARKER + ".json")
    assert record.stat().st_mode & 0o777 == 0o600
    assert env["PGPASSWORD"] not in record.read_text()
    workspace = tmp_path / "workspace"
    (workspace / ".git").mkdir(parents=True)
    instructions = lease.prepare(workspace, 2)
    assert "python3 .git/" in instructions
    assert "PostgreSQL test capability" in instructions
    assert env["PGPASSWORD"] not in instructions
    assert lease.helper_path.is_file()
    lease.close()
    assert not lease.helper_path.exists()
    assert not record.exists()
    assert control.removed == [MARKER]
    lease.close()
    assert control.removed == [MARKER]


def test_browser_capability_is_explicit_owned_and_removed_with_lease(settings, tmp_path):
    fixtures = Fixtures(configured(settings), control=Control())
    lease = fixtures.acquire(123, MARKER, threading.Event())
    workspace = tmp_path / "workspace"
    (workspace / ".git").mkdir(parents=True)
    instructions = lease.prepare(workspace, 1, browser=True)
    helper = lease.browser_helper_path
    assert helper.is_file() and helper.stat().st_mode & 0o777 == 0o500
    assert "Native browser test capability" in instructions
    assert "not login/MFA" in instructions and "no provider" in instructions
    assert lease.password not in instructions
    lease.close()
    assert not helper.exists()


def test_cleanup_failure_keeps_lease_for_restart_recovery(settings):
    control = Control()
    fixtures = Fixtures(configured(settings), control=control)
    lease = fixtures.acquire(123, MARKER, threading.Event())
    control.unavailable = True
    with pytest.raises(DatabaseError):
        lease.close()
    assert (settings.state_dir / "test-databases" / (MARKER + ".json")).exists()
    control.unavailable = False
    restarted = Fixtures(configured(settings), control=control)
    assert restarted.recover() == []
    assert not control.leases
    assert not list((settings.state_dir / "test-databases").glob("*.json"))


def test_recovery_does_not_retain_raw_helper_secrets_after_password_is_lost(settings):
    control = Control()
    settings = configured(settings)
    fixtures = Fixtures(settings, control=control)
    lease = fixtures.acquire(123, MARKER, threading.Event())
    evidence = settings.state_dir / "check-evidence" / MARKER / "interrupted-helper"
    evidence.mkdir(parents=True, mode=0o700)
    report = evidence / "vitest-1.json"
    report.write_text(json.dumps({"credential_diagnostic": lease.password}))
    recovered = Fixtures(settings, control=control)
    assert recovered.recover() == []
    assert lease.password not in report.read_text()
    assert "interruption" in report.read_text()
    assert json.loads(report.read_text())["verified"] is False
    assert not control.leases


def test_recovery_uses_registry_owner_not_role_or_database_name_prefix(settings, tmp_path):
    control = Control()
    first = Fixtures(configured(settings), control=control)
    first.acquire(123, MARKER, threading.Event())
    other = Fixtures(
        replace(configured(settings), state_dir=tmp_path / "other-state"), control=control
    )
    other.acquire(123, OTHER, threading.Event())
    assert first.recover() == []
    assert MARKER not in control.leases
    assert OTHER in control.leases
    assert control.removed == [MARKER]


def test_lost_create_ack_and_cancel_during_preparation_are_cleaned(settings):
    control = Control()
    fixtures = Fixtures(configured(settings), control=control)
    control.lose_create_ack = True
    with pytest.raises(DatabaseError, match="acknowledgement"):
        fixtures.acquire(123, MARKER, threading.Event())
    assert not control.leases
    assert not list((settings.state_dir / "test-databases").glob("*.json"))
    control.lose_create_ack = False
    control.stop = threading.Event()
    with pytest.raises(DatabaseError, match="Stopped"):
        fixtures.acquire(123, OTHER, control.stop)
    assert not control.leases


def test_registry_recovers_crash_even_without_local_file(settings):
    control = Control()
    fixtures = Fixtures(configured(settings), control=control)
    fixtures.acquire(123, MARKER, threading.Event())
    (settings.state_dir / "test-databases" / (MARKER + ".json")).unlink()
    assert fixtures.recover() == []
    assert not control.leases


def test_invalid_lease_file_and_wrong_server_identity_fail_closed(settings):
    control = Control()
    fixtures = Fixtures(configured(settings), control=control)
    fixtures.acquire(123, MARKER, threading.Event())
    file = settings.state_dir / "test-databases" / (MARKER + ".json")
    value = json.loads(file.read_text())
    value["instance_id"] = "00000000-0000-4000-8000-000000000002"
    file.write_text(json.dumps(value))
    assert fixtures.recover()
    assert MARKER in control.leases
    assert not control.removed


def test_config_is_explicit_project_scoped_and_redacts_controller_secret(tmp_path):
    projects = tmp_path / "projects.toml"
    projects.write_text('[[projects]]\nid=123\npath="team/service"\n')
    env = {
        "PROJECTS_FILE": str(projects),
        "MAX_AGENTS": "1",
        "TEST_PG_PROJECT_IDS": "123",
        "TEST_PG_INSTANCE_ID": INSTANCE,
        "TEST_PG_ADMIN_PASSWORD": "fixture-controller-password-never-forwarded",
    }
    settings = Settings.load(tmp_path, env)
    assert settings.test_postgres.projects == frozenset({123})
    assert env["TEST_PG_ADMIN_PASSWORD"] in settings.secrets
    assert env["TEST_PG_ADMIN_PASSWORD"] not in repr(settings)
    with pytest.raises(ConfigError):
        Settings.load(tmp_path, {**env, "TEST_PG_HOST": "production.example.com"})
    with pytest.raises(ConfigError):
        Settings.load(tmp_path, {**env, "TEST_PG_PROJECT_IDS": "999"})
    assert Settings.load(tmp_path, {**env, "MAX_AGENTS": "2"}).max_agents == 2
    with pytest.raises(ConfigError):
        Settings.load(tmp_path, {**env, "MAX_AGENTS": "3"})
    with pytest.raises(ConfigError):
        Settings.load(tmp_path, {**env, "MAX_AGENTS": "0"})
    with pytest.raises(ConfigError):
        Settings.load(tmp_path, {**env, "TEST_PG_ADMIN_PASSWORD": ""})
    assert Settings.load(tmp_path, {"PROJECTS_FILE": str(projects)}).test_postgres is None


def test_two_worker_slots_hold_independent_pg_leases_while_orphans_still_refuse(settings):
    two_slots = replace(configured(settings), max_agents=2)
    control = Control()
    fixtures = Fixtures(two_slots, control=control)
    marker_a = "autofix-" + "a" * 32
    marker_b = "autofix-" + "b" * 32
    marker_c = "autofix-" + "c" * 32

    lease_a = fixtures.acquire(123, marker_a, threading.Event())
    lease_b = fixtures.acquire(123, marker_b, threading.Event())
    assert lease_a.environment["PGDATABASE"] != lease_b.environment["PGDATABASE"]

    # Exceeding max_agents=2 is refused
    with pytest.raises(DatabaseError, match="concurrency limit"):
        fixtures.acquire(123, marker_c, threading.Event())

    lease_a.close()
    assert marker_a not in control.leases and marker_b in control.leases

    # An unowned orphan .json file on disk still blocks further acquisitions
    orphan = two_slots.state_dir / "test-databases" / ("autofix-" + "d" * 32 + ".json")
    orphan.write_text("{}")
    with pytest.raises(DatabaseError, match="Outstanding test leases"):
        fixtures.acquire(123, marker_c, threading.Event())
    orphan.unlink()

    lease_c = fixtures.acquire(123, marker_c, threading.Event())
    lease_b.close()
    lease_c.close()
    assert not control.leases
