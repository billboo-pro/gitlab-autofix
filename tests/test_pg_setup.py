import hashlib
import subprocess
from pathlib import Path

import pytest
from dotenv import dotenv_values

from autofix.config import ConfigError
from autofix.postgres_setup import activate_config, normalize_cluster_config, repair_cluster_config


def stage(tmp_path):
    (tmp_path / "projects.toml").write_text('[[projects]]\nid=123\npath="team/service"\n')
    live = tmp_path / ".env"
    live.write_text(
        "PROJECTS_FILE=projects.toml\nMAX_AGENTS=2\nUNRELATED=keep-this\n# keep comment\n"
    )
    staged = tmp_path / "staged.env"
    staged.write_text(
        "TEST_PG_HOST=127.0.0.1\nTEST_PG_PORT=55432\nTEST_PG_ADMIN_USER=autofix_controller\n"
        "TEST_PG_ADMIN_PASSWORD=fixture-controller-password-never-forwarded\n"
        "TEST_PG_INSTANCE_ID=00000000-0000-4000-8000-000000000001\n"
        "TEST_PG_PSQL_BIN=/usr/bin/psql\nTEST_PG_MEMORY_MB=512\n"
    )
    return live, staged


def test_activation_preserves_unrelated_settings_and_keeps_disabled_until_verified(
    tmp_path, monkeypatch
):
    live, staged = stage(tmp_path)
    original = live.read_text()
    checks = []

    def verify(control):
        assert live.read_text() == original
        checks.append(control.config.projects)

    monkeypatch.setattr("autofix.test_databases.PsqlControl.verify", verify)
    activate_config(tmp_path, staged, "123")
    values = dotenv_values(live, interpolate=False)
    assert values["UNRELATED"] == "keep-this"
    assert "# keep comment" in live.read_text()
    assert values["TEST_PG_PROJECT_IDS"] == "123"
    assert values["MAX_AGENTS"] == "1"
    assert values["VITEST_WORKERS"] == "2"
    assert live.stat().st_mode & 0o777 == 0o600
    assert checks == [frozenset({123})]


def test_invalid_scope_does_not_touch_live_configuration(tmp_path):
    live, staged = stage(tmp_path)
    original = live.read_text()
    with pytest.raises(ConfigError):
        activate_config(tmp_path, staged, "999")
    assert live.read_text() == original


def test_wizard_uses_unmodified_library_and_parses_without_running():
    root = Path(__file__).resolve().parents[1]
    wizard = root / "deploy/setup-test-postgres.sh"
    prefix = wizard.read_text().split("run_wizard() {", 1)[0]
    assert (
        hashlib.sha256(prefix.encode()).hexdigest()
        == "0394d53662b5aa17057d3f58f15ac25a26a6f62baef227e4e86618759f43c510"
    )
    result = subprocess.run(["bash", "-n", str(wizard)], capture_output=True, timeout=5)
    assert result.returncode == 0
    stages = wizard.read_text().split("run_wizard() {", 1)[1]
    assert "TOTAL_STAGES=5" in stages
    assert "ask_secret TEST_PG_ADMIN_PASSWORD" in stages
    assert stages.count('\nstage "') == 5
    assert "test-pg smoke" in stages
    assert "test-pg activate" in stages
    assert "reset-attempts" not in stages


INSTANCE = "00000000-0000-4000-8000-000000000001"
CLUSTER = "autofix_test_" + INSTANCE.replace("-", "")


def broken_cluster_config():
    return (
        "# preserve operator comments\n"
        "listen_addresses = 127.0.0.1\t# loopback only\n"
        f"cluster_name = {CLUSTER}\n"
        "port = 55432\nshared_buffers = 64MB\n"
    )


def test_config_normalizer_repairs_only_known_owned_loopback_literal():
    original = broken_cluster_config()
    result = normalize_cluster_config(original, INSTANCE, 55432)
    assert "listen_addresses = '127.0.0.1'\t# loopback only" in result
    assert "# preserve operator comments" in result
    assert "shared_buffers = 64MB" in result
    assert normalize_cluster_config(result, INSTANCE, 55432) == result
    for wrong in (
        original.replace(CLUSTER, "some_other_cluster"),
        original.replace("55432", "5432"),
        original.replace("127.0.0.1", "*"),
    ):
        with pytest.raises(ConfigError):
            normalize_cluster_config(wrong, INSTANCE, 55432)


def test_native_postgres_parser_rejects_original_and_accepts_normalized_config(tmp_path):
    binary = Path("/usr/lib/postgresql/17/bin/postgres")
    if not binary.is_file():
        pytest.skip("Native PostgreSQL 17 is not installed; normalizer contract still tested")
    config = tmp_path / "postgresql.conf"
    original = broken_cluster_config()
    config.write_text(original)
    command = [
        str(binary),
        "-D",
        str(tmp_path),
        "-C",
        "listen_addresses",
        "-c",
        "config_file=" + str(config),
    ]
    rejected = subprocess.run(command, capture_output=True, text=True, timeout=5)
    assert rejected.returncode != 0
    assert 'near token ".0"' in rejected.stderr
    config.write_text(normalize_cluster_config(original, INSTANCE, 55432))
    accepted = subprocess.run(command, capture_output=True, text=True, timeout=5)
    assert accepted.returncode == 0, accepted.stderr
    assert accepted.stdout.strip() == "127.0.0.1"


def test_wizard_normalizes_known_legacy_config_and_validates_before_start():
    root = Path(__file__).resolve().parents[1]
    text = (root / "deploy/setup-test-postgres.sh").read_text()
    assert "test-pg repair-config" in text
    assert "('$cluster_name'|$cluster_name)" in text
    assert text.index("test-pg repair-config") < text.index(
        "sudo systemctl start postgresql@17-autofix.service"
    )
    assert text.index("-C listen_addresses") < text.index(
        "sudo systemctl start postgresql@17-autofix.service"
    )


def test_in_place_repair_preserves_original_backup_permissions_and_unrelated_settings(tmp_path):
    path = tmp_path / "postgresql.conf"
    original = broken_cluster_config()
    path.write_text(original)
    path.chmod(0o640)
    repair_cluster_config(path, INSTANCE, 55432)
    assert path.stat().st_mode & 0o777 == 0o640
    assert path.with_name(path.name + ".autofix-unquoted.bak").read_text() == original
    assert path.read_text() == normalize_cluster_config(original, INSTANCE, 55432)
    repair_cluster_config(path, INSTANCE, 55432)
    assert path.with_name(path.name + ".autofix-unquoted.bak").read_text() == original
