"""Canonical local release identity; never publishes, signs or copies operational state."""

import hashlib
import json
import os
import re
import stat
import subprocess
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

MAX_FILE = 256 * 1024**2
MAX_ARTIFACTS = 64
VERSION = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+-rc\.[1-9][0-9]*$")
COMMIT = re.compile(r"^[a-f0-9]{40}$")
LOCAL_ORIGINS = ("http://localhost:5173", "http://127.0.0.1:5173")


class ManifestError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(f"G5 release refused: {code}; no publication or fallback is implied.")


def release_configuration(private_origin=None):
    """Exact non-secret origin inputs, not an operational configuration write."""
    origin = "" if private_origin is None else private_origin
    if not isinstance(origin, str):
        raise ManifestError("invalid_release_origin")
    if origin:
        try:
            parsed = urlsplit(origin)
            port = parsed.port
            host = parsed.hostname or ""
            try:
                ip_address(host)
                is_ip = True
            except ValueError:
                is_ip = False
            canonical = f"https://{host}" + (f":{port}" if port and port != 443 else "")
        except ValueError:
            raise ManifestError("invalid_release_origin") from None
        if (
            parsed.scheme != "https"
            or "." not in host
            or is_ip
            or any(
                not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                for label in host.split(".")
            )
            or parsed.username
            or parsed.password
            or parsed.path
            or parsed.query
            or parsed.fragment
            or (port is not None and not 1 <= port <= 65535)
            or origin != canonical
        ):
            raise ManifestError("invalid_release_origin")
    return {
        "monitoring_origins": list(LOCAL_ORIGINS),
        "monitoring_private_origin": origin,
        "frontend_allowed_browser_origins": [*LOCAL_ORIGINS, *([origin] if origin else [])],
    }


def git(repository, *arguments):
    environment = {
        "PATH": os.defpath,
        "HOME": os.environ.get("HOME", str(repository)),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
        "LANG": "C.UTF-8",
    }
    try:
        result = subprocess.run(
            ["git", *arguments],
            capture_output=True,
            text=True,
            env=environment,
            timeout=30,
            check=False,
            cwd=repository,
        )
    except (OSError, subprocess.SubprocessError):
        raise ManifestError("git_inspection_failed") from None
    return result


def artifact_inventory(directory):
    directory = Path(directory)
    if directory.is_symlink() or not directory.is_dir():
        raise ManifestError("unsafe_artifact_directory")
    if directory.stat().st_uid != os.getuid() or directory.stat().st_mode & 0o077:
        raise ManifestError("unsafe_artifact_directory")
    result, total = [], 0
    for path in sorted(directory.rglob("*")):
        relative = path.relative_to(directory)
        info = path.lstat()
        if info.st_uid != os.getuid():
            raise ManifestError("unsafe_artifact_owner")
        if stat.S_ISDIR(info.st_mode):
            if stat.S_IMODE(info.st_mode) & 0o077:
                raise ManifestError("unsafe_artifact_permissions")
            continue
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) & 0o077
            or info.st_size > MAX_FILE
        ):
            raise ManifestError("unsafe_artifact")
        digest = hashlib.sha256()
        with path.open("rb") as file:
            while data := file.read(1024 * 1024):
                digest.update(data)
        total += info.st_size
        result.append(
            {
                "path": relative.as_posix(),
                "sha256": digest.hexdigest(),
                "size": info.st_size,
            }
        )
        if len(result) > MAX_ARTIFACTS:
            raise ManifestError("artifact_inventory_exceeded")
    if not result:
        raise ManifestError("empty_artifact_inventory")
    return {"artifacts": result, "bytes": total}


class ReleaseManifest:
    def __init__(self, data, sha256=None):
        self.data = data
        self.sha256 = sha256

    @classmethod
    def create(
        cls,
        *,
        release_id,
        repositories,
        tags,
        toolchain,
        primary,
        fallback,
        policy,
        private_origin=None,
    ):
        if not isinstance(release_id, str) or not VERSION.fullmatch(release_id):
            raise ManifestError("invalid_release_version")
        if not isinstance(repositories, dict) or set(repositories) != {"backend", "frontend"}:
            raise ManifestError("paired_repositories_required")
        if set(tags) != set(repositories) or not isinstance(toolchain, dict) or not toolchain:
            raise ManifestError("incomplete_release_identity")
        configuration = release_configuration(private_origin)
        sources = {}
        for name, root in repositories.items():
            if tags[name] != f"v{release_id}":
                raise ManifestError("tag_mismatch")
            root = Path(root)
            status = git(root, "status", "--porcelain=v1", "--untracked-files=all")
            if status.returncode or status.stdout.strip():
                raise ManifestError("dirty_source")
            head = git(root, "rev-parse", "HEAD")
            tag = git(root, "rev-list", "-n", "1", f"refs/tags/{tags[name]}")
            remote = git(root, "remote")
            if head.returncode or tag.returncode or not COMMIT.fullmatch(head.stdout.strip()):
                raise ManifestError("missing_commit")
            if tag.stdout.strip() != head.stdout.strip():
                raise ManifestError("tag_mismatch")
            configured = remote.stdout.strip().splitlines() if remote.returncode == 0 else []
            if remote.returncode or (name == "frontend" and configured):
                raise ManifestError("remote_not_allowed")
            if name == "backend" and configured not in ([], ["origin"]):
                raise ManifestError("unexpected_remote")
            sources[name] = {
                "commit": head.stdout.strip(),
                "tag": tags[name],
                "version": release_id,
                "remote": "origin_recorded_unpublished" if configured else "absent",
                "dirty": False,
            }
        accepted_policy = {"files": [], "absent": True}
        if policy:
            raise ManifestError("operational_policy_not_in_release")
        return cls(
            {
                "format_version": 1,
                "release_id": release_id,
                "repositories": sources,
                "toolchain": dict(sorted(toolchain.items())),
                "configuration": configuration,
                "policy": accepted_policy,
                "primary": artifact_inventory(primary),
                "fallback": {**artifact_inventory(fallback), "compatible_schema": "v3"},
                "activation": False,
                "remote_publication": False,
            }
        )

    @classmethod
    def load(cls, path):
        path = Path(path)
        if path.is_symlink() or not path.is_file():
            raise ManifestError("unsafe_manifest")
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError, TypeError):
            raise ManifestError("invalid_manifest") from None
        if (
            not isinstance(data, dict)
            or data.get("format_version") != 1
            or not VERSION.fullmatch(str(data.get("release_id", "")))
            or data.get("activation") is not False
            or data.get("remote_publication") is not False
        ):
            raise ManifestError("invalid_manifest")
        if "configuration" in data:
            configuration = data["configuration"]
            try:
                expected = release_configuration(configuration["monitoring_private_origin"])
            except (KeyError, TypeError, ManifestError):
                raise ManifestError("invalid_release_configuration") from None
            if configuration != expected:
                raise ManifestError("invalid_release_configuration")
        return cls(data, hashlib.sha256(path.read_bytes()).hexdigest())

    def write(self, path):
        path = Path(path)
        if path.exists() or path.is_symlink():
            raise ManifestError("manifest_destination_exists")
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w") as output:
            json.dump(self.data, output, sort_keys=True, indent=2, allow_nan=False)
            output.write("\n")
