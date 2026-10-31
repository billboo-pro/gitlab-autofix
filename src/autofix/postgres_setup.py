"""SQL for an operator to bootstrap only the explicitly identified native test cluster."""

import json
import os
import re
import tempfile
import uuid
from pathlib import Path

from dotenv import dotenv_values

from autofix.config import ConfigError, PostgresConfig, Settings


def normalize_cluster_config(text: str, instance_id: str, port: int) -> str:
    """Repair only the known loopback literal after validating this cluster's identity."""
    try:
        identity = str(uuid.UUID(instance_id))
    except ValueError as exc:
        raise ConfigError("Invalid test-cluster identity; configuration left unchanged") from exc
    expected = "autofix_test_" + identity.replace("-", "")

    def setting(name):
        pattern = re.compile(
            r"^([ \t]*" + name + r"[ \t]*=[ \t]*)([^#\n]+?)([ \t]*(?:#.*)?)$",
            re.MULTILINE,
        )
        matches = list(pattern.finditer(text))
        if len(matches) != 1:
            raise ConfigError(
                "Ambiguous/missing test-cluster setting; configuration left unchanged"
            )
        return matches[0]

    cluster = setting("cluster_name").group(2).strip()
    current_port = setting("port").group(2).strip()
    if cluster not in {expected, "'" + expected + "'"} or current_port != str(port):
        raise ConfigError("Test-cluster identity/port mismatch; configuration left unchanged")
    address = setting("listen_addresses")
    if address.group(2).strip() not in {"127.0.0.1", "'127.0.0.1'", "localhost"}:
        raise ConfigError("Unexpected listen address; configuration left unchanged")
    return text[: address.start(2)] + "'127.0.0.1'" + text[address.end(2) :]


def repair_cluster_config(path: Path, instance_id: str, port: int):
    if path.is_symlink() or not path.is_file():
        raise ConfigError("Refusing an unexpected test-cluster configuration path")
    original = path.read_text()
    corrected = normalize_cluster_config(original, instance_id, port)
    if corrected == original:
        return
    metadata = path.stat()
    backup = path.with_name(path.name + ".autofix-unquoted.bak")
    if not backup.exists():
        with backup.open("x") as file:
            file.write(original)
        backup.chmod(0o600)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".autofix-config-")
    try:
        os.fchmod(fd, metadata.st_mode & 0o777)
        os.fchown(fd, metadata.st_uid, metadata.st_gid)
        with os.fdopen(fd, "w") as file:
            file.write(corrected)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def bootstrap_sql(config: PostgresConfig) -> str:
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", config.user):
        raise ConfigError("Invalid controller role identifier")
    uuid.UUID(config.instance_id)
    role = config.user
    identity = config.instance_id
    cluster = "autofix_test_" + identity.replace("-", "")
    return rf"""\set ON_ERROR_STOP on
\getenv controller_password AUTOFIX_CONTROLLER_PASSWORD
SELECT 1 / CASE WHEN current_setting('server_version_num')::integer / 10000 = 17
 AND current_setting('cluster_name') = '{cluster}' THEN 1 ELSE 0 END;
SELECT format('CREATE ROLE %I LOGIN SUPERUSER PASSWORD %L', '{role}', :'controller_password')
 WHERE NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='{role}') \gexec
SELECT 'CREATE DATABASE autofix_control OWNER "{role}"'
 WHERE NOT EXISTS(SELECT 1 FROM pg_database WHERE datname='autofix_control') \gexec
REVOKE CONNECT ON DATABASE autofix_control FROM PUBLIC;
\connect autofix_control
CREATE SCHEMA IF NOT EXISTS autofix_test AUTHORIZATION "{role}";
REVOKE ALL ON SCHEMA autofix_test FROM PUBLIC;
CREATE TABLE IF NOT EXISTS autofix_test.instance (
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
 instance_id uuid NOT NULL,
 format_version integer NOT NULL CHECK(format_version=1)
);
INSERT INTO autofix_test.instance(singleton,instance_id,format_version)
 VALUES(true,'{identity}',1) ON CONFLICT DO NOTHING;
SELECT 1 / CASE WHEN instance_id='{identity}'::uuid AND format_version=1
 THEN 1 ELSE 0 END FROM autofix_test.instance WHERE singleton;
CREATE TABLE IF NOT EXISTS autofix_test.leases (
 marker text PRIMARY KEY CHECK(marker ~ '^autofix-[a-f0-9]{{32}}$'),
 owner_id text NOT NULL CHECK(owner_id ~ '^[a-f0-9]{{64}}$'),
 project_id bigint NOT NULL CHECK(project_id>0),
 role_name text NOT NULL UNIQUE CHECK(role_name ~ '^af_[a-f0-9]{{32}}$'),
 role_oid oid NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE autofix_test.instance OWNER TO "{role}";
ALTER TABLE autofix_test.leases OWNER TO "{role}";
REVOKE ALL ON ALL TABLES IN SCHEMA autofix_test FROM PUBLIC;
"""


def activate_config(root: Path, staged: Path, project_ids: str):
    from autofix.test_databases import PsqlControl

    keys = (
        "TEST_PG_HOST",
        "TEST_PG_PORT",
        "TEST_PG_ADMIN_USER",
        "TEST_PG_ADMIN_PASSWORD",
        "TEST_PG_INSTANCE_ID",
        "TEST_PG_PSQL_BIN",
        "TEST_PG_MEMORY_MB",
    )
    values = dotenv_values(staged, interpolate=False)
    update = {key: str(values.get(key) or "") for key in keys}
    update.update({"TEST_PG_PROJECT_IDS": project_ids, "MAX_AGENTS": "1", "VITEST_WORKERS": "2"})
    settings = Settings.load(root, update)
    if not settings.test_postgres or not settings.test_postgres.projects:
        raise ConfigError("Select configured project IDs before activating PostgreSQL tests")
    PsqlControl(settings.test_postgres).verify()
    target = (root / ".env").resolve()
    current = target.read_text() if target.exists() else ""
    lines = [line for line in current.splitlines() if line.split("=", 1)[0] not in update]
    lines.extend(key + "=" + json.dumps(value) for key, value in update.items())
    fd, temporary = tempfile.mkstemp(dir=target.parent, prefix=".autofix-pg-env-")
    try:
        with os.fdopen(fd, "w") as file:
            file.write("\n".join(lines) + "\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)
