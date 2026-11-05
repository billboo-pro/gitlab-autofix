import fcntl
import os
import shutil
import sqlite3
from pathlib import Path
from urllib.parse import unquote

import pytest

from autofix.state_rehearsal import RehearsalError, StateRehearsal
from autofix.state_snapshot import SnapshotError, StateSnapshot


def owned_database(tmp_path):
    root = tmp_path / "original"
    root.mkdir(mode=0o700)
    source = root / "autofix.sqlite3"
    source.touch(mode=0o600)
    (root / "service.lock").touch(mode=0o600)
    with sqlite3.connect(source) as connection:
        connection.execute("CREATE TABLE witness(id INTEGER PRIMARY KEY,value TEXT)")
        connection.execute("INSERT INTO witness VALUES (1,'owned confidential fixture')")
    return source


def test_capture_uses_only_filesystem_reads_on_original_and_returns_private_consistent_baseline(
    tmp_path, monkeypatch
):
    source = owned_database(tmp_path)
    original = sqlite3.connect

    def copied_connections_only(database, *args, **kwargs):
        name = os.fspath(database)
        if name.startswith("file:"):
            name = unquote(name[5:].split("?", 1)[0])
        assert Path(name).absolute() != source, "Original must never enter SQLite"
        return original(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", copied_connections_only)
    with StateSnapshot.capture(source, tmp_path / "snapshot") as snapshot:
        assert snapshot.verify_original()
        assert snapshot.baseline.stat().st_mode & 0o777 == 0o600
        assert snapshot.root.stat().st_mode & 0o777 == 0o700
        with sqlite3.connect(snapshot.baseline) as connection:
            assert connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            assert (
                connection.execute("SELECT value FROM witness").fetchone()[0]
                == "owned confidential fixture"
            )
        assert snapshot.verify_original()


def test_capture_retains_uncheckpointed_committed_wal_without_connecting_to_original(tmp_path):
    builder = tmp_path / "builder"
    builder.mkdir(mode=0o700)
    live = builder / "autofix.sqlite3"
    live.touch(mode=0o600)
    source_root = tmp_path / "original"
    source_root.mkdir(mode=0o700)
    source = source_root / "autofix.sqlite3"
    connection = sqlite3.connect(live)
    try:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA wal_autocheckpoint=0")
        connection.execute("CREATE TABLE witness(value TEXT)")
        connection.execute("INSERT INTO witness VALUES ('wal-only-committed')")
        connection.commit()
        for suffix in ("", "-wal"):
            copied = Path(str(source) + suffix)
            shutil.copyfile(Path(str(live) + suffix), copied)
            copied.chmod(0o600)
    finally:
        connection.close()
    (source_root / "service.lock").touch(mode=0o600)
    with StateSnapshot.capture(source, tmp_path / "snapshot") as snapshot:
        assert snapshot.identities["-wal"]["size"] > 0
        with sqlite3.connect(snapshot.baseline) as copied:
            assert copied.execute("SELECT value FROM witness").fetchall() == [
                ("wal-only-committed",)
            ]
        assert snapshot.verify_original()


@pytest.mark.parametrize(
    "damage",
    [
        "missing_lock",
        "busy_lock",
        "symlink",
        "hardlink",
        "shared_file",
        "journal",
        "oversized",
        "existing_destination",
    ],
)
def test_capture_refuses_unsafe_scope_without_repairing_original(tmp_path, damage):
    source = owned_database(tmp_path)
    destination = tmp_path / "snapshot"
    lock = None
    arguments = {}
    if damage == "missing_lock":
        (source.parent / "service.lock").unlink()
    elif damage == "busy_lock":
        lock = (source.parent / "service.lock").open("rb")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    elif damage == "symlink":
        actual = source.with_name("owned-actual.sqlite3")
        source.rename(actual)
        source.symlink_to(actual)
    elif damage == "hardlink":
        os.link(source, source.with_name("owned-link.sqlite3"))
    elif damage == "shared_file":
        source.chmod(0o644)
    elif damage == "journal":
        Path(str(source) + "-journal").touch(mode=0o600)
    elif damage == "oversized":
        arguments["max_input"] = 1
    else:
        destination.mkdir(mode=0o700)
        (destination / "owner-work").write_text("preserve owner work")
    before = source.lstat()
    try:
        with pytest.raises(SnapshotError):
            StateSnapshot.capture(source, destination, **arguments)
    finally:
        if lock:
            lock.close()
    after = source.lstat()
    assert (before.st_ino, before.st_mode, before.st_size, before.st_mtime_ns) == (
        after.st_ino,
        after.st_mode,
        after.st_size,
        after.st_mtime_ns,
    )
    if damage == "existing_destination":
        assert (destination / "owner-work").read_text() == "preserve owner work"


def test_original_change_is_detected_and_never_undone_by_snapshot(tmp_path):
    source = owned_database(tmp_path)
    with StateSnapshot.capture(source, tmp_path / "snapshot") as snapshot:
        with source.open("ab") as writer:
            writer.write(b"owned concurrent fixture effect")
        size = source.stat().st_size
        with pytest.raises(SnapshotError) as changed:
            snapshot.verify_original()
        assert changed.value.code == "original_changed"
        assert source.stat().st_size == size


def test_capture_does_not_change_original_access_modify_or_change_timestamps(tmp_path):
    source = owned_database(tmp_path)
    before = source.stat()
    with StateSnapshot.capture(source, tmp_path / "snapshot") as snapshot:
        assert snapshot.verify_original()
    after = source.stat()
    assert (before.st_atime_ns, before.st_mtime_ns, before.st_ctime_ns) == (
        after.st_atime_ns,
        after.st_mtime_ns,
        after.st_ctime_ns,
    )


def test_unexpected_table_columns_are_unexplained_and_do_not_get_ignored(store, tmp_path):
    with store.transaction() as connection:
        connection.execute("ALTER TABLE jobs ADD COLUMN owner_work TEXT")
        connection.execute("UPDATE jobs SET owner_work='private unrecognized value'")
    from automation_helpers import historical_job

    historical_job(store)
    with StateSnapshot.capture(store.path, tmp_path / "snapshot") as snapshot:
        rehearsal = StateRehearsal(snapshot)
        with pytest.raises(RehearsalError) as blocked:
            rehearsal.upgrade()
        assert blocked.value.code in {"unsupported_schema_mapping", "unexplained_row_change"}
