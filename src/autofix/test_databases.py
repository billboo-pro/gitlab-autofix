"""Own native PostgreSQL fixture roles/databases without giving jobs controller credentials."""

import hashlib
import json
import logging
import os
import re
import secrets
import subprocess
import tempfile
import threading
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from urllib.parse import quote

from autofix.config import PostgresConfig, Settings
from autofix.workspaces import safe_environment

log = logging.getLogger(__name__)
MARKER = re.compile(r"autofix-[a-f0-9]{32}\Z")


class DatabaseError(RuntimeError):
    pass


def names(marker: str) -> tuple[str, str]:
    if not MARKER.fullmatch(marker):
        raise DatabaseError("Invalid PostgreSQL fixture ownership marker")
    return "af_" + marker[8:], "af_db_" + marker[8:]


class PsqlControl:
    def __init__(self, config: PostgresConfig):
        self.config = config

    def query(
        self, operation: str, script: str, variables=None, secret=None, database="autofix_control"
    ):
        command = [
            self.config.psql,
            "-X",
            "-w",
            "-q",
            "-A",
            "-t",
            "-h",
            self.config.host,
            "-p",
            str(self.config.port),
            "-U",
            self.config.user,
            "-d",
            database,
            "-v",
            "ON_ERROR_STOP=1",
        ]
        for key, value in (variables or {}).items():
            command.extend(["-v", f"{key}={value}"])
        env = safe_environment()
        env.update(
            {
                "PGPASSWORD": self.config.password,
                "PGCONNECT_TIMEOUT": "3",
                "PGOPTIONS": "-c statement_timeout=5000 -c lock_timeout=2000",
                "PGSSLMODE": "disable",
                "PGAPPNAME": "gitlab-autofix-controller",
            }
        )
        if secret is not None:
            env["AUTOFIX_TEST_ROLE_PASSWORD"] = secret
        try:
            result = subprocess.run(
                command,
                input=script,
                capture_output=True,
                text=True,
                env=env,
                timeout=8,
                start_new_session=True,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise DatabaseError(f"Test PostgreSQL {operation} failed or timed out") from exc
        if result.returncode:
            # PostgreSQL/psql error output can echo SQL/passwords. Never propagate it.
            raise DatabaseError(f"Test PostgreSQL {operation} failed; check the isolated server")
        try:
            lines = [line for line in result.stdout.splitlines() if line.strip()]
            return json.loads(lines[-1]) if lines else None
        except (ValueError, IndexError) as exc:
            raise DatabaseError(f"Test PostgreSQL {operation} returned invalid evidence") from exc

    def verify(self):
        value = self.query(
            "identity check",
            """
SELECT json_build_object('instance_id', instance_id::text, 'format', format_version,
                        'major', current_setting('server_version_num')::integer / 10000,
                        'cluster', current_setting('cluster_name'),
                        'controller_superuser',
                        (SELECT rolsuper FROM pg_roles WHERE rolname=current_user))
FROM autofix_test.instance WHERE singleton;
""",
        )
        if not isinstance(value, dict) or value != {
            "instance_id": self.config.instance_id,
            "format": 1,
            "major": 17,
            "cluster": "autofix_test_" + self.config.instance_id.replace("-", ""),
            "controller_superuser": True,
        }:
            raise DatabaseError(
                "Test PostgreSQL server identity/version mismatch; no resources changed"
            )

    def create(self, marker, owner, project_id, password):
        self.verify()
        role, database = names(marker)
        variables = {
            "marker": marker,
            "owner": owner,
            "project": project_id,
            "role": role,
            "database": database,
        }
        result = self.query(
            "fixture role creation",
            r"""
\getenv role_password AUTOFIX_TEST_ROLE_PASSWORD
BEGIN;
CREATE ROLE :"role" LOGIN CREATEDB NOSUPERUSER NOCREATEROLE NOINHERIT
  NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 24 PASSWORD :'role_password';
INSERT INTO autofix_test.leases(marker, owner_id, project_id, role_name, role_oid)
SELECT :'marker', :'owner', :'project'::bigint, :'role', oid FROM pg_roles WHERE rolname=:'role';
COMMIT;
SELECT json_build_object('registered', true) FROM autofix_test.leases
WHERE marker=:'marker' AND owner_id=:'owner';
""",
            variables,
            password,
        )
        if result != {"registered": True}:
            raise DatabaseError("Test fixture role ownership was not registered")
        self.query(
            "fixture database creation",
            """
CREATE DATABASE :"database" OWNER :"role";
SELECT json_build_object('created', true);
""",
            variables,
        )

    def owned(self, owner):
        self.verify()
        result = self.query(
            "lease listing",
            """
SELECT COALESCE(json_agg(marker), '[]'::json) FROM autofix_test.leases WHERE owner_id=:'owner';
""",
            {"owner": owner},
        )
        if not isinstance(result, list) or any(
            not isinstance(x, str) or not MARKER.fullmatch(x) for x in result
        ):
            raise DatabaseError("Invalid PostgreSQL fixture registry")
        return result

    def drop(self, marker, owner):
        self.verify()
        role, database = names(marker)
        variables = {"marker": marker, "owner": owner, "role": role, "database": database}
        value = self.query(
            "fixture ownership check",
            """
SELECT json_build_object(
 'lease', (SELECT row_to_json(l) FROM autofix_test.leases l WHERE marker=:'marker'),
 'role_oid', (SELECT oid FROM pg_roles WHERE rolname=:'role'),
 'database_exists', EXISTS(SELECT 1 FROM pg_database WHERE datname=:'database'));
""",
            variables,
        )
        if not isinstance(value, dict):
            raise DatabaseError("Missing fixture ownership evidence")
        lease = value.get("lease")
        if lease is None:
            if value.get("role_oid") is not None or value.get("database_exists"):
                raise DatabaseError("Unregistered test resources require manual review")
            return
        if not isinstance(lease, dict):
            raise DatabaseError("Invalid fixture registry evidence; no resources removed")
        if lease.get("owner_id") != owner or lease.get("role_name") != role:
            raise DatabaseError("Fixture ownership mismatch; no resources removed")
        oid = value.get("role_oid")
        if oid is None and value.get("database_exists"):
            raise DatabaseError("Fixture database ownership changed; manual review required")
        if oid is not None and oid != lease.get("role_oid"):
            raise DatabaseError("Fixture role identity changed; no resources removed")
        if oid is not None:
            # Revoke connection/creation before enumeration so no late child can add a DB.
            self.query(
                "fixture revocation",
                """
ALTER ROLE :"role" NOLOGIN NOCREATEDB;
SELECT json_build_object('revoked', true);
""",
                variables,
            )
            databases = self.query(
                "fixture session cleanup",
                """
SELECT pg_terminate_backend(pid) FROM pg_stat_activity
 WHERE usesysid=:'oid'::oid AND pid<>pg_backend_pid();
SELECT COALESCE(json_agg(datname), '[]'::json) FROM pg_database WHERE datdba=:'oid'::oid;
""",
                {**variables, "oid": oid},
            )
            if not isinstance(databases, list):
                raise DatabaseError("Invalid owned database evidence")
            for name in databases:
                if not isinstance(name, str) or name in {
                    "postgres",
                    "template0",
                    "template1",
                    "autofix_control",
                }:
                    raise DatabaseError(
                        "Protected/unexpected fixture database; manual review required"
                    )
                self.query(
                    "owned database deletion",
                    """
DROP DATABASE :"database" WITH (FORCE);
SELECT json_build_object('dropped', true);
""",
                    {**variables, "database": name},
                )
            self.query(
                "fixture role deletion",
                """
DROP ROLE :"role";
SELECT json_build_object('dropped', true);
""",
                variables,
            )
        result = self.query(
            "fixture registry cleanup",
            """
DELETE FROM autofix_test.leases WHERE marker=:'marker' AND owner_id=:'owner';
SELECT json_build_object('role_exists', EXISTS(SELECT 1 FROM pg_roles WHERE rolname=:'role'),
 'lease_exists', EXISTS(SELECT 1 FROM autofix_test.leases WHERE marker=:'marker'));
""",
            variables,
        )
        if result != {"role_exists": False, "lease_exists": False}:
            raise DatabaseError("Fixture teardown was not verified; lease retained for recovery")


@dataclass
class DatabaseLease:
    fixtures: "TestDatabases" = field(repr=False)
    marker: str
    project_id: int
    password: str = field(repr=False)
    helper_path: Path | None = None
    browser_helper_path: Path | None = None
    closed: bool = False

    @property
    def environment(self):
        config = self.fixtures.config
        role, database = names(self.marker)
        url = (
            f"postgresql://{role}:{quote(self.password, safe='')}"
            f"@{config.host}:{config.port}/{database}"
        )
        return {
            "PGHOST": config.host,
            "PGPORT": str(config.port),
            "PGUSER": role,
            "PGPASSWORD": self.password,
            "PGDATABASE": database,
            "DATABASE_URL": url,
            "NODE_ENV": "test",
            "AUTOFIX_TEST_PG_LEASE": self.marker,
            "AUTOFIX_TEST_PG_EVIDENCE_DIR": str(
                self.fixtures.settings.state_dir / "check-evidence" / self.marker
            ),
        }

    @property
    def secrets(self):
        return (self.password,)

    @property
    def evidence(self):
        role, database = names(self.marker)
        return {
            "kind": "isolated_postgresql",
            "host": self.fixtures.config.host,
            "port": self.fixtures.config.port,
            "role": role,
            "database": database,
        }

    def prepare(self, workspace: Path, workers: int, *, browser: bool = False) -> str:
        git_dir = workspace / ".git"
        if not git_dir.is_dir() or git_dir.is_symlink():
            raise DatabaseError("Test helper needs the authorized app-owned clone")
        path = git_dir / f"{self.marker}-pg.py"
        if path.exists() or path.is_symlink():
            raise DatabaseError("Refusing to replace an existing test helper")
        body = files("autofix").joinpath("test_pg_runner.py").read_text()
        with path.open("x") as file:
            file.write(body)
        path.chmod(0o500)
        self.helper_path = path
        instructions = (
            "PostgreSQL test capability is explicitly supplied for this job only. "
            "Use its generated PG* and DATABASE_URL; controller credentials are not supplied. "
            f"Run python3 .git/{path.name} --workers {workers} TEST_PATH [TEST_PATH ...]. "
            "The owned helper applies pnpm migrate, runs selected Vitest files serially, "
            "and rejects skips/todos/zero tests. Use only this budget-respecting wrapper. "
            "Use only these fixtures; do not start servers/Docker or reset another database. "
            "Test users are fixtures, not personal accounts. Return when checks finish; "
            "the app revokes the role and removes databases owned by that exact lease.\n"
        )
        if browser:
            helper = git_dir / f"{self.marker}-browser.py"
            if helper.exists() or helper.is_symlink():
                raise DatabaseError("Refusing to replace an existing browser helper")
            with helper.open("x") as file:
                file.write(files("autofix").joinpath("test_browser_runner.py").read_text())
            helper.chmod(0o500)
            self.browser_helper_path = helper
            instructions += (
                "Native browser test capability is explicitly authorized for this job only. "
                f"Run python3 .git/{helper.name} "
                "--report NEW_PRIVATE_DIRECTORY/playwright.json TEST_PATH. "
                "The helper uses project-pinned Playwright 1.52.0, one worker and zero retries; "
                "it builds/seeds a real loopback API/SPA with agents off and owns its shutdown. "
                "Write native specs using require(process.env.AUTOFIX_BROWSER_TEST_FIXTURE) "
                "for test/expect and per-test seeded admin/member/creator/tenant-b sessions. "
                "This is PG session bootstrap + real refresh, not login/MFA evidence; "
                "no provider activation, external delivery or physical-device acceptance. "
                "Do not intercept/mock API requests or substitute a rendered-only lane. "
                "Keep evidence outside the clone. "
                "No other servers or real accounts are authorized.\n"
            )
        return instructions

    def close(self):
        if self.closed:
            return
        try:
            self.fixtures.release(
                self.marker, secrets=self.secrets + (self.environment["DATABASE_URL"],)
            )
            self.closed = True
        finally:
            if self.helper_path:
                self.helper_path.unlink(missing_ok=True)
            if self.browser_helper_path:
                self.browser_helper_path.unlink(missing_ok=True)


class TestDatabases:
    def __init__(self, settings: Settings, *, control=None):
        self.settings = settings
        self.config = settings.test_postgres
        self.control = control or (PsqlControl(self.config) if self.config else None)
        self.folder = settings.state_dir / "test-databases"
        self.owner = hashlib.sha256(str(settings.state_dir.resolve()).encode()).hexdigest()
        self.errors: list[str] = []
        self._lock = threading.RLock()
        self._active_markers: set[str] = set()

    def _record(self, marker, project_id):
        if self.folder.is_symlink():
            raise DatabaseError("Refusing a symlinked test lease directory")
        self.folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.folder.chmod(0o700)
        path = self.folder / (marker + ".json")
        if path.exists() or path.is_symlink():
            raise DatabaseError("Test lease already exists")
        value = {
            "marker": marker,
            "owner": self.owner,
            "instance_id": self.config.instance_id,
            "project_id": project_id,
            "version": 1,
        }
        fd, temporary = tempfile.mkstemp(dir=self.folder, prefix="lease-")
        try:
            with os.fdopen(fd, "w") as file:
                json.dump(value, file)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)

    def acquire(self, project_id, marker, stop):
        with self._lock:
            if not self.config or project_id not in self.config.projects:
                return None
            names(marker)
            if stop.is_set():
                raise DatabaseError("Stopped before preparing test PostgreSQL")
            existing = (
                {path.stem for path in self.folder.glob("*.json")}
                if self.folder.exists()
                else set()
            )
            orphans = existing - self._active_markers
            if self.errors or orphans or marker in self._active_markers:
                raise DatabaseError(
                    "Outstanding test leases require cleanup before another database run"
                )
            if len(self._active_markers) >= max(1, self.settings.max_agents):
                raise DatabaseError("Test PostgreSQL lease concurrency limit reached")
            self.control.verify()
            self._record(
                marker, project_id
            )  # Durable before any create; no passwords in this record.
            self._active_markers.add(marker)
            password = secrets.token_urlsafe(32)
            try:
                self.control.create(marker, self.owner, project_id, password)
                if stop.is_set():
                    raise DatabaseError("Stopped during test PostgreSQL preparation")
                return DatabaseLease(self, marker, project_id, password)
            except Exception:
                self.release(marker)
                raise

    def release(self, marker, *, secrets: tuple[str, ...] | None = None):
        with self._lock:
            try:
                names(marker)
                evidence = self.settings.state_dir / "check-evidence" / marker
                if evidence.is_symlink() or evidence.parent.is_symlink():
                    raise DatabaseError("Refusing a symlinked owned helper evidence directory")
                for path in evidence.rglob("*.json") if evidence.exists() else ():
                    if path.is_symlink() or not path.is_file():
                        continue
                    if secrets is None or path.stat().st_size > 4 * 1024 * 1024:
                        # Recovery has no durable plaintext password; withhold raw helper
                        # payloads whose arbitrary strings cannot be safely attributed.
                        reason_msg = (
                            "interruption: raw helper diagnostics withheld; replay required"
                        )
                        path.write_text(json.dumps({"verified": False, "reason": reason_msg}))
                    else:
                        content = path.read_text()
                        for secret in secrets:
                            content = content.replace(secret, "[redacted]")
                        path.write_text(content)
                    path.chmod(0o600)
                self.control.drop(marker, self.owner)
                (self.folder / (marker + ".json")).unlink(missing_ok=True)
            finally:
                self._active_markers.discard(marker)

    def recover(self) -> list[str]:
        with self._lock:
            self.errors = []
            self._active_markers.clear()
            if not self.config:
                if self.folder.exists() and list(self.folder.glob("*.json")):
                    self.errors.append(
                        "Test leases remain but their controller configuration is unavailable"
                    )
                return self.errors
            try:
                markers = set()
                for path in self.folder.glob("*.json") if self.folder.exists() else ():
                    if path.is_symlink() or path.stat().st_size > 4096:
                        raise DatabaseError("Unsafe test lease record; manual review required")
                    value = json.loads(path.read_text())
                    if not isinstance(value, dict):
                        raise DatabaseError("Invalid test lease record; manual review required")
                    marker = value.get("marker", "")
                    names(marker)
                    if (
                        path.name != marker + ".json"
                        or value.get("owner") != self.owner
                        or value.get("instance_id") != self.config.instance_id
                        or value.get("version") != 1
                    ):
                        raise DatabaseError("Test lease identity mismatch; manual review required")
                    markers.add(marker)
                markers.update(self.control.owned(self.owner))
                for marker in sorted(markers):
                    self.release(marker)
            except (DatabaseError, OSError, ValueError) as exc:
                self.errors.append(
                    str(exc)
                    if isinstance(exc, DatabaseError)
                    else "Invalid/unreadable test lease record"
                )
            return self.errors
