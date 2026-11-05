"""One explicitly approved G4 filesystem snapshot/rehearsal, never original SQLite."""

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
from collections import Counter
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
APPROVED_DATABASE = Path("/home/hrywi/.local/state/gitlab-autofix/autofix.sqlite3")


def install_guards(copy_root):
    def guard(event, args):
        if event in {
            "socket.bind",
            "socket.connect",
            "socket.getaddrinfo",
            "subprocess.Popen",
            "os.system",
            "os.fork",
            "os.posix_spawn",
            "os.kill",
            "os.killpg",
        }:
            raise RuntimeError("G4 native/network effect forbidden")
        if event == "sqlite3.connect":
            value = os.fspath(args[0])
            if value.startswith("file:"):
                value = unquote(value[5:].split("?", 1)[0])
            if not Path(value).absolute().resolve().is_relative_to(copy_root):
                raise RuntimeError("G4 SQLite is confined to new protected copies")
        if event == "open" and isinstance(args[0], (str, bytes, os.PathLike)):
            path = Path(os.fsdecode(args[0]))
            if path.name == ".env" or str(path).startswith("/proc/"):
                raise RuntimeError("G4 operational environment/process probe forbidden")
            if path.is_absolute() and path.parent == APPROVED_DATABASE.parent:
                if path.name not in {
                    APPROVED_DATABASE.name,
                    APPROVED_DATABASE.name + "-wal",
                    APPROVED_DATABASE.name + "-shm",
                    "service.lock",
                } or args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
                    raise RuntimeError("G4 original file access exceeds read-only scope")

    sys.addaudithook(guard)
    original_connect = sqlite3.connect

    def copied_connection(*args, **kwargs):
        connection = original_connect(*args, **kwargs)
        connection.enable_load_extension(False)

        def authorizer(action, first, second, *_):
            if action in {sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH}:
                return sqlite3.SQLITE_DENY
            if (
                action == sqlite3.SQLITE_FUNCTION
                and (second or first or "").lower() == "load_extension"
            ):
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        connection.set_authorizer(authorizer)
        return connection

    sqlite3.connect = copied_connection


def write_private(path, data):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as output:
        json.dump(data, output, sort_keys=True, indent=2, allow_nan=False)


def main():
    parser = argparse.ArgumentParser(description="G4 approved copy-only state rehearsal")
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--approval-ref", required=True)
    arguments = parser.parse_args()
    if arguments.database != APPROVED_DATABASE or arguments.approval_ref != "owner-g4-2026-11-05":
        raise SystemExit("The exact recorded G4 database/approval scope is required")
    os.umask(0o077)
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT / "src"))
    evidence = Path(tempfile.mkdtemp(prefix="live-readiness-g4-protected-", dir="/tmp/opencode"))
    copy_root = evidence / "state"
    install_guards(copy_root)
    from autofix.state_rehearsal import RehearsalError, StateRehearsal
    from autofix.state_snapshot import SnapshotError, StateSnapshot

    source_paths = [
        *sorted((ROOT / "src/autofix").glob("*.py")),
        ROOT / "scripts/rehearse_state.py",
        ROOT / "docs/live-readiness-g4-spec.md",
    ]
    source = {
        path.relative_to(ROOT).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in source_paths
    }
    write_private(evidence / "source-identities.json", source)
    summary = {
        "stage": "G4 copy-only rehearsal",
        "approval_ref": arguments.approval_ref,
        "evidence_directory": str(evidence),
        "source_digest": hashlib.sha256(json.dumps(source, sort_keys=True).encode()).hexdigest(),
        "status": "blocked",
        "operational_sqlite_connected": False,
        "operational_store_initialized": False,
        "operational_mutation": False,
        "live_readiness_or_activation": False,
    }
    snapshot = None
    try:
        snapshot = StateSnapshot.capture(APPROVED_DATABASE, copy_root)
        rehearsal = StateRehearsal(snapshot)
        inventory = rehearsal.inventory()
        proposals = rehearsal.dispositions()
        snapshot.write_metadata("inventory.json", inventory)
        snapshot.write_metadata(
            "proposed-dispositions.json", {"proposals": proposals, "applied": False}
        )
        preservation = rehearsal.upgrade()
        snapshot.write_metadata("preservation.json", preservation)
        rollback = rehearsal.failure_rollback()
        snapshot.write_metadata("rollback.json", rollback)
        effect = rehearsal.commit_fixture_effect()
        fallback = rehearsal.held_fallback()
        try:
            rehearsal.restore_before_effects()
        except RehearsalError as refusal:
            if refusal.code != "newer_effects_preserved":
                raise
        else:
            raise RehearsalError("older_restore_not_refused")
        if not rehearsal.effect_present(effect):
            raise RehearsalError("newer_effect_lost")
        snapshot.write_metadata(
            "held-fallback.json",
            {**fallback, "old_restore_refused": True, "synthetic_effect": True},
        )
        snapshot.verify_original()
        removed = snapshot.cleanup_transients()
        snapshot.verify_original()
        summary.update(
            {
                "status": "source_rehearsal_passed_owner_review_pending",
                "original_preserved": True,
                "inventory": inventory,
                "preservation": preservation,
                "proposed_dispositions": dict(Counter(item["decision"] for item in proposals)),
                "rollback": rollback,
                "fallback": fallback,
                "old_restore_refused": True,
                "transient_copies_removed": removed,
                "baseline_and_raw_backup_retained": True,
                "external_file_process_policy_resources_uninspected": True,
                "packaged_primary_fallback_deferred": True,
            }
        )
    except (SnapshotError, RehearsalError) as error:
        summary["reason_code"] = error.code
    except (OSError, sqlite3.Error, ValueError, RuntimeError):
        summary["reason_code"] = "copy_or_rehearsal_failed"
    finally:
        if snapshot is not None:
            try:
                summary["original_preserved"] = snapshot.verify_original()
            except (SnapshotError, OSError):
                summary["original_preserved"] = False
                summary["status"] = "blocked"
                summary["reason_code"] = "original_verification_failed"
            snapshot.close()
    changed = [
        name
        for name, digest in source.items()
        if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != digest
    ]
    if changed:
        summary.update({"status": "blocked", "reason_code": "source_changed"})
    write_private(evidence / "rehearsal-result.json", summary)
    print(
        json.dumps(
            {
                key: value
                for key, value in summary.items()
                if key not in {"inventory", "preservation"}
            },
            sort_keys=True,
        )
    )
    return 0 if summary["status"] != "blocked" else 1


if __name__ == "__main__":
    raise SystemExit(main())
