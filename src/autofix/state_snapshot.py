"""Bounded stopped-owner filesystem snapshot; original state never enters SQLite."""

import fcntl
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
from contextlib import closing
from pathlib import Path

MAX_INPUT = 256 * 1024**2
MAX_STORAGE = 2 * 1024**3
CHUNK = 1024 * 1024


class SnapshotError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(
            f"G4 snapshot refused: {code}; no repair or automatic retry is authorized."
        )


def directory_descriptor(path):
    path = Path(path).absolute()
    if ".." in path.parts:
        raise SnapshotError("unsafe_path")
    descriptor = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parts[1:]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def file_identity(info):
    return {
        "device": info.st_dev,
        "inode": info.st_ino,
        "mode": stat.S_IMODE(info.st_mode),
        "uid": info.st_uid,
        "gid": info.st_gid,
        "links": info.st_nlink,
        "size": info.st_size,
        "atime_ns": info.st_atime_ns,
        "mtime_ns": info.st_mtime_ns,
        "ctime_ns": info.st_ctime_ns,
    }


class StateSnapshot:
    def __init__(self, source, root, parent, lock, max_input, max_storage):
        self.source = source
        self.root = root
        self.baseline = root / "baseline.sqlite3"
        self._parent = parent
        self._lock = lock
        self.max_input = max_input
        self.max_storage = max_storage
        self.identities = {}
        self._clones = {}
        self._clone_identities = {}

    @classmethod
    def capture(cls, source, private_directory, *, max_input=MAX_INPUT, max_storage=MAX_STORAGE):
        source = Path(source).absolute()
        root = Path(private_directory).absolute()
        if (
            type(max_input) is not int
            or not 0 < max_input <= MAX_INPUT
            or type(max_storage) is not int
            or not 0 < max_storage <= MAX_STORAGE
            or not root.is_relative_to(Path("/tmp/opencode"))
            or root == source.parent
            or root.is_relative_to(source.parent)
            or source.is_relative_to(root)
        ):
            raise SnapshotError("unsafe_scope")
        parent = lock = None
        snapshot = None
        try:
            parent = directory_descriptor(source.parent)
            info = os.fstat(parent)
            if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
                raise SnapshotError("source_directory_not_private_owner")
            lock = cls._read_descriptor(parent, "service.lock")
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise SnapshotError("source_busy") from None
            output_parent = directory_descriptor(root.parent)
            try:
                os.mkdir(root.name, mode=0o700, dir_fd=output_parent)
            finally:
                os.close(output_parent)
            snapshot = cls(source, root, parent, lock, max_input, max_storage)
            (root / "raw").mkdir(mode=0o700)
            snapshot.identities = snapshot._read_sources(copy=True)
            snapshot.verify_original()
            snapshot._canonical_baseline()
            snapshot.check_storage()
            snapshot.verify_original()
            snapshot.write_metadata(
                "snapshot.json",
                {
                    "source": str(source),
                    "original_files": snapshot.identities,
                    "original_sqlite_connection": False,
                    "original_preserved": True,
                    "raw_images_retained": True,
                    "baseline_bytes": snapshot.baseline.stat().st_size,
                },
            )
            return snapshot
        except SnapshotError:
            if snapshot is not None:
                snapshot.close()
            else:
                if lock is not None:
                    os.close(lock)
                if parent is not None:
                    os.close(parent)
            raise
        except (OSError, sqlite3.Error, ValueError):
            if snapshot is not None:
                snapshot.close()
            else:
                if lock is not None:
                    os.close(lock)
                if parent is not None:
                    os.close(parent)
            raise SnapshotError("capture_or_integrity_failed") from None

    @staticmethod
    def _read_descriptor(parent, name):
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) & 0o077
        ):
            raise SnapshotError("unsafe_source_file")
        descriptor = os.open(
            name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOATIME, dir_fd=parent
        )
        if file_identity(os.fstat(descriptor)) != file_identity(info):
            os.close(descriptor)
            raise SnapshotError("source_replaced")
        return descriptor

    def _read_sources(self, *, copy=False):
        # A rollback journal is an additional approved metadata-only stop condition.
        try:
            os.stat(self.source.name + "-journal", dir_fd=self._parent, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise SnapshotError("rollback_journal_present")
        result, total = {}, 0
        for suffix in ("", "-wal", "-shm", "lock"):
            name = "service.lock" if suffix == "lock" else self.source.name + suffix
            try:
                descriptor = self._read_descriptor(self._parent, name)
            except FileNotFoundError:
                if suffix in {"-wal", "-shm"}:
                    result[suffix] = None
                    continue
                raise SnapshotError("required_source_missing") from None
            destination = None
            try:
                before = file_identity(os.fstat(descriptor))
                if suffix in {"", "-wal"}:
                    total += before["size"]
                    if total > self.max_input:
                        raise SnapshotError("input_size_exceeded")
                elif before["size"] > self.max_input:
                    raise SnapshotError("coordination_file_size_exceeded")
                if copy and suffix in {"", "-wal"}:
                    path = self.root / "raw" / ("autofix.sqlite3" + suffix)
                    destination = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                digest, seen = hashlib.sha256(), 0
                while data := os.read(descriptor, CHUNK):
                    seen += len(data)
                    if seen > self.max_input:
                        raise SnapshotError("source_grew")
                    digest.update(data)
                    if destination is not None:
                        remaining = memoryview(data)
                        while remaining:
                            remaining = remaining[os.write(destination, remaining) :]
                after = file_identity(os.fstat(descriptor))
                named = file_identity(os.stat(name, dir_fd=self._parent, follow_symlinks=False))
                if before != after or after != named or seen != before["size"]:
                    raise SnapshotError("source_changed")
                if destination is not None:
                    os.fsync(destination)
                result[suffix] = {**before, "sha256": digest.hexdigest()}
            finally:
                os.close(descriptor)
                if destination is not None:
                    os.close(destination)
        if file_identity(os.fstat(self._lock)) != {
            key: value for key, value in result["lock"].items() if key != "sha256"
        }:
            raise SnapshotError("ownership_lock_replaced")
        return result

    def verify_original(self):
        if self._parent is None or self._lock is None:
            raise SnapshotError("snapshot_closed")
        current = os.stat(self.source.parent, follow_symlinks=False)
        opened = os.fstat(self._parent)
        if (current.st_dev, current.st_ino) != (opened.st_dev, opened.st_ino):
            raise SnapshotError("source_directory_replaced")
        if self._read_sources() != self.identities:
            raise SnapshotError("original_changed")
        return True

    def _canonical_baseline(self):
        material = self.root / "materialize"
        material.mkdir(mode=0o700)
        for path in (self.root / "raw").iterdir():
            copied = material / path.name
            shutil.copyfile(path, copied)
            copied.chmod(0o600)
            path.chmod(0o400)
        self.baseline.touch(mode=0o600, exist_ok=False)
        with closing(sqlite3.connect(material / "autofix.sqlite3")) as source:
            source.execute("PRAGMA trusted_schema=OFF")
            with closing(sqlite3.connect(self.baseline)) as destination:
                source.backup(destination)
                if destination.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise SnapshotError("copied_integrity_failed")
                destination.execute("PRAGMA journal_mode=DELETE")
        self._clones["materialize"] = material
        info = material.stat()
        self._clone_identities["materialize"] = (info.st_dev, info.st_ino)

    def clone(self, label):
        if not isinstance(label, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", label):
            raise SnapshotError("invalid_clone_identity")
        self.check_storage(reserve=self.baseline.stat().st_size)
        path = self.root / label
        path.mkdir(mode=0o700)
        destination = path / "autofix.sqlite3"
        shutil.copyfile(self.baseline, destination)
        destination.chmod(0o600)
        self._clones[label] = path
        info = path.stat()
        self._clone_identities[label] = (info.st_dev, info.st_ino)
        return destination

    def cleanup_transients(self):
        self.check_storage()
        for label, path in self._clones.items():
            info = path.lstat()
            if (
                not stat.S_ISDIR(info.st_mode)
                or (info.st_dev, info.st_ino) != self._clone_identities[label]
            ):
                raise SnapshotError("cleanup_identity_changed")
            for child in path.rglob("*"):
                relative = child.relative_to(path)
                if child.is_dir():
                    if relative.parts != ("backups",):
                        raise SnapshotError("cleanup_unknown_entry")
                elif len(relative.parts) == 1:
                    if child.name not in {
                        "autofix.sqlite3",
                        "autofix.sqlite3-wal",
                        "autofix.sqlite3-shm",
                        "autofix.sqlite3-journal",
                        "service.lock",
                    }:
                        raise SnapshotError("cleanup_unknown_entry")
                elif not (
                    relative.parts[0] == "backups"
                    and len(relative.parts) == 2
                    and re.fullmatch(r"autofix-[0-9]+-[a-f0-9]{32}\.sqlite3", child.name)
                ):
                    raise SnapshotError("cleanup_unknown_entry")
        removed = len(self._clones)
        for path in self._clones.values():
            shutil.rmtree(
                path
            )  # Exact verified run-created clone only; baseline/raw never included.
        self._clones.clear()
        self._clone_identities.clear()
        return removed

    def check_storage(self, *, reserve=0):
        total = 0
        for path in self.root.rglob("*"):
            info = path.lstat()
            if info.st_uid != os.getuid() or stat.S_ISLNK(info.st_mode):
                raise SnapshotError("unsafe_copy_storage")
            if stat.S_ISREG(info.st_mode):
                if info.st_nlink != 1 or stat.S_IMODE(info.st_mode) & 0o077:
                    raise SnapshotError("unsafe_copy_storage")
                total += info.st_size
            elif not stat.S_ISDIR(info.st_mode):
                raise SnapshotError("unsafe_copy_storage")
        space = os.statvfs(self.root)
        if total + reserve > self.max_storage or space.f_bavail * space.f_frsize < reserve:
            raise SnapshotError("storage_bound_exceeded")
        return total

    def write_metadata(self, name, data):
        if not re.fullmatch(r"[a-z][a-z0-9-]*\.json", name):
            raise SnapshotError("invalid_evidence_name")
        descriptor = os.open(self.root / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w") as output:
            json.dump(data, output, sort_keys=True, indent=2, allow_nan=False)
        self.check_storage()

    def close(self):
        for name in ("_lock", "_parent"):
            descriptor = getattr(self, name)
            if descriptor is not None:
                os.close(descriptor)
                setattr(self, name, None)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
