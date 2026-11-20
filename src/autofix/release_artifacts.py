"""Offline inspection of packaged primary/fallback artifacts; never deploys them."""

import hashlib
import json
import os
import re
import stat
import tarfile
import zipfile
from pathlib import Path

from .release_manifest import VERSION, ManifestError, release_configuration

CONTRACT = Path(__file__).with_name("monitoring-openapi.json")
if not CONTRACT.is_file():
    CONTRACT = Path(__file__).resolve().parents[2] / "docs/v2-monitoring-openapi.json"
POLICY = Path(__file__).with_name("standing-automation-policy-v1.schema.json")
if not POLICY.is_file():
    POLICY = Path(__file__).resolve().parents[2] / "docs/standing-automation-policy-v1.schema.json"
PROMPTS = ("issue_fix.md", "mr_fix.md", "pipeline_report.md", "verification.md")
REQUIRED_BACKEND = {
    "autofix/monitoring-openapi.json",
    "autofix/standing-automation-policy-v1.schema.json",
    "autofix/release.json",
    *(f"autofix/prompts/{name}" for name in PROMPTS),
}
FORBIDDEN_NAMES = {".env", ".env.local", "projects.toml", "opencode.local.json"}
# Assembled at runtime so the detector's own packaged source stays match-free.
SECRET_MARKERS = (
    "-".join(("fixture", "only", "password")),
    "-".join(("fixture", "invitee", "password")),
    "sk" + "-live-",
    " ".join(("BEGIN", "PRIVATE", "KEY")),
)


class ArtifactError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(f"G5 artifact refused: {code}; no deployment is authorized.")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def _owned(path):
    info = path.lstat()
    return (
        stat.S_ISREG(info.st_mode)
        and info.st_uid == os.getuid()
        and info.st_nlink == 1
        and not info.st_mode & 0o077
    )


def _read_zip(path):
    if not _owned(path):
        raise ArtifactError("unsafe_artifact_file")
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            if len(names) > 4096 or len(set(names)) != len(names):
                raise ArtifactError("unsafe_archive_inventory")
            contents = {}
            for name in names:
                if (
                    name.startswith("/")
                    or ".." in Path(name).parts
                    or "\\" in name
                    or Path(name).name in FORBIDDEN_NAMES
                ):
                    raise ArtifactError("unsafe_archive_member")
                info = archive.getinfo(name)
                if info.file_size > 16 * 1024**2 or info.compress_size > 16 * 1024**2:
                    raise ArtifactError("archive_member_too_large")
                if stat.S_ISLNK(info.external_attr >> 16):
                    raise ArtifactError("unsafe_archive_member")
                contents[name] = archive.read(name)
            return contents
    except (OSError, zipfile.BadZipFile, RuntimeError, ValueError):
        raise ArtifactError("invalid_archive") from None


def _read_tar(path):
    if not _owned(path):
        raise ArtifactError("unsafe_artifact_file")
    try:
        with tarfile.open(path, "r:gz") as archive:
            members = archive.getmembers()
            if len(members) > 4096:
                raise ArtifactError("unsafe_archive_inventory")
            contents = {}
            for member in members:
                name = member.name
                if (
                    not member.isreg()
                    or name.startswith("/")
                    or ".." in Path(name).parts
                    or "\\" in name
                    or Path(name).name in FORBIDDEN_NAMES
                    or member.size > 16 * 1024**2
                    or name in contents
                ):
                    raise ArtifactError("unsafe_archive_member")
                file = archive.extractfile(member)
                if file is None:
                    raise ArtifactError("invalid_archive")
                content = file.read(16 * 1024**2 + 1)
                if len(content) != member.size:
                    raise ArtifactError("invalid_archive")
                contents[name] = content
            return contents
    except (OSError, tarfile.TarError) as error:
        raise ArtifactError("invalid_archive") from error


def inspect_backend(directory, *, kind, release_id="1.0.0-rc.1"):
    if not isinstance(release_id, str) or not VERSION.fullmatch(release_id):
        raise ArtifactError("invalid_release_version")
    version = release_id.replace("-rc.", "rc")
    directory = Path(directory)
    if directory.is_symlink() or not directory.is_dir():
        raise ArtifactError("unsafe_backend_directory")
    if directory.stat().st_uid != os.getuid() or directory.stat().st_mode & 0o077:
        raise ArtifactError("unsafe_backend_directory")
    wheels = sorted(directory.glob("*.whl"))
    sdists = sorted(directory.glob("*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        raise ArtifactError("incomplete_backend_artifacts")
    contents = _read_zip(wheels[0])
    missing = REQUIRED_BACKEND - set(contents)
    if missing:
        raise ArtifactError("missing_packaged_resource")
    expected_kind = {"primary": "primary", "fallback": "held-fallback"}[kind]
    try:
        identity = json.loads(contents["autofix/release.json"])
    except (KeyError, ValueError, TypeError):
        raise ArtifactError("missing_release_identity") from None
    if identity != {"version": version, "kind": expected_kind}:
        raise ArtifactError("release_kind_mismatch")
    if contents["autofix/monitoring-openapi.json"] != CONTRACT.read_bytes():
        raise ArtifactError("contract_resource_mismatch")
    if contents["autofix/standing-automation-policy-v1.schema.json"] != POLICY.read_bytes():
        raise ArtifactError("policy_resource_mismatch")
    if any(
        name.startswith(("tests/", "fixtures/")) or name.endswith((".map", ".sqlite3"))
        for name in contents
    ):
        raise ArtifactError("test_or_mapping_content_included")
    for name, content in contents.items():
        if name.endswith((".env", ".sqlite3", ".map")):
            raise ArtifactError("forbidden_packaged_content")
        if name.endswith((".py", ".json", ".md")) and any(
            marker.encode() in content for marker in SECRET_MARKERS
        ):
            raise ArtifactError("fixture_or_secret_content_included")
    first = _read_tar(sdists[0])
    if not any(name.endswith("docs/v2-monitoring-openapi.json") for name in first):
        raise ArtifactError("sdist_contract_missing")
    identity_member = next((name for name in first if name.endswith("release/release.json")), None)
    if identity_member is None:
        raise ArtifactError("missing_release_identity")
    try:
        packaged_identity = json.loads(first[identity_member])
    except (ValueError, TypeError):
        raise ArtifactError("missing_release_identity") from None
    if packaged_identity != {"version": version, "kind": expected_kind}:
        raise ArtifactError("release_kind_mismatch")
    return {
        "kind": kind,
        "wheel_sha256": sha256(wheels[0].read_bytes()),
        "sdist_sha256": sha256(sdists[0].read_bytes()),
        "contract_sha256": sha256(CONTRACT.read_bytes()),
        "policy_sha256": sha256(POLICY.read_bytes()),
        "prompt_sha256": {name: sha256(contents[f"autofix/prompts/{name}"]) for name in PROMPTS},
        "schema": "v3",
        "held_start_default": True,
        "release_kind": expected_kind,
        "package_version": version,
    }


def inspect_frontend(
    directory, *, kind, backend_contract, release_id="1.0.0-rc.1", private_origin=None
):
    if not isinstance(release_id, str) or not VERSION.fullmatch(release_id):
        raise ArtifactError("invalid_release_version")
    try:
        origins = release_configuration(private_origin)["frontend_allowed_browser_origins"]
    except ManifestError:
        raise ArtifactError("invalid_release_origin") from None
    directory = Path(directory)
    if directory.is_symlink() or not directory.is_dir():
        raise ArtifactError("unsafe_frontend_directory")
    if directory.stat().st_uid != os.getuid() or directory.stat().st_mode & 0o077:
        raise ArtifactError("unsafe_frontend_directory")
    manifest_path = directory / "build-info.json"
    if not _owned(manifest_path):
        raise ArtifactError("unsafe_build_info")
    try:
        manifest = json.loads(manifest_path.read_text())
    except (OSError, ValueError):
        raise ArtifactError("invalid_build_info") from None
    if (
        not isinstance(manifest, dict)
        or manifest.get("format_version") != 1
        or manifest.get("app") != "gitlab-autofix-monitoring"
        or manifest.get("adapter") != "backend"
        or manifest.get("build_mode")
        != {"primary": "production", "fallback": "held-fallback"}[kind]
        or manifest.get("contract_sha256") != backend_contract
        or manifest.get("package_version") != release_id
        or manifest.get("allowed_browser_origins") != origins
        or not re.fullmatch(r"sha256-[a-f0-9]{64}", manifest.get("build_id", ""))
    ):
        raise ArtifactError("frontend_identity_mismatch")
    files = manifest.get("files")
    if not isinstance(files, dict) or "index.html" not in files or not 1 <= len(files) <= 512:
        raise ArtifactError("frontend_inventory_invalid")
    total = 0
    for name, digest in files.items():
        if (
            name != "index.html"
            and not re.fullmatch(r"assets/[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\.(?:js|css)", name)
        ) or not isinstance(digest, str):
            raise ArtifactError("frontend_inventory_invalid")
        path = directory / name
        if not _owned(path):
            raise ArtifactError("unsafe_frontend_asset")
        content = path.read_bytes()
        total += len(content)
        if sha256(content) != digest:
            raise ArtifactError("frontend_asset_hash_mismatch")
        if any(marker.encode() in content for marker in SECRET_MARKERS):
            raise ArtifactError("fixture_or_secret_content_included")
    if total > 32 * 1024**2:
        raise ArtifactError("frontend_bundle_too_large")
    return {
        "kind": kind,
        "build_id": manifest["build_id"],
        "source_sha256": manifest["source_sha256"],
        "contract_sha256": manifest["contract_sha256"],
        "package_version": manifest["package_version"],
        "allowed_browser_origins": manifest["allowed_browser_origins"],
        "bytes": total,
    }


def inspect_pair(
    primary_backend,
    primary_frontend,
    fallback_backend,
    fallback_frontend,
    *,
    release_id="1.0.0-rc.1",
    private_origin=None,
):
    backend_primary = inspect_backend(primary_backend, kind="primary", release_id=release_id)
    backend_fallback = inspect_backend(fallback_backend, kind="fallback", release_id=release_id)
    if any(
        backend_primary[name] != backend_fallback[name]
        for name in ("contract_sha256", "policy_sha256", "prompt_sha256", "schema")
    ):
        raise ArtifactError("primary_fallback_resource_mismatch")
    frontend_primary = inspect_frontend(
        primary_frontend,
        kind="primary",
        backend_contract=backend_primary["contract_sha256"],
        release_id=release_id,
        private_origin=private_origin,
    )
    frontend_fallback = inspect_frontend(
        fallback_frontend,
        kind="fallback",
        backend_contract=backend_fallback["contract_sha256"],
        release_id=release_id,
        private_origin=private_origin,
    )
    if frontend_primary["contract_sha256"] != frontend_fallback["contract_sha256"]:
        raise ArtifactError("primary_fallback_contract_mismatch")
    return {
        "backend": {"primary": backend_primary, "fallback": backend_fallback},
        "frontend": {"primary": frontend_primary, "fallback": frontend_fallback},
        "compatible": True,
    }


def inspect_packaged_pair(
    primary_release, fallback_release, *, release_id="1.0.0-rc.1", private_origin=None
):
    """Inspect the approved four directories plus their canonical manifests."""
    primary_release, fallback_release = Path(primary_release), Path(fallback_release)
    result = inspect_pair(
        primary_release / "backend",
        primary_release / "frontend",
        fallback_release / "backend",
        fallback_release / "frontend",
        release_id=release_id,
        private_origin=private_origin,
    )
    manifest = primary_release.parent / "manifest.json"
    if not _owned(manifest):
        raise ArtifactError("unsafe_release_manifest")
    try:
        data = json.loads(manifest.read_text())
    except (OSError, ValueError):
        raise ArtifactError("invalid_release_manifest") from None
    if (
        not isinstance(data, dict)
        or data.get("release_id") != release_id
        or data.get("activation") is not False
        or data.get("remote_publication") is not False
    ):
        raise ArtifactError("invalid_release_manifest")
    if (private_origin or "configuration" in data) and data.get(
        "configuration"
    ) != release_configuration(private_origin):
        raise ArtifactError("release_configuration_mismatch")
    for section, release in (("primary", primary_release), ("fallback", fallback_release)):
        inventory = {
            path.relative_to(release).as_posix(): sha256(path.read_bytes())
            for path in sorted(release.rglob("*"))
            if path.is_file()
        }
        recorded = {
            item["path"]: item["sha256"] for item in data.get(section, {}).get("artifacts", [])
        }
        if not inventory or set(inventory) != set(recorded):
            raise ArtifactError("release_manifest_inventory_mismatch")
        if any(recorded[name] != digest for name, digest in inventory.items()):
            raise ArtifactError("release_manifest_hash_mismatch")
    return result


def verify_installed_backend(package, wheel):
    """Bind the running package files to the inventoried wheel, not merely its version."""
    package = Path(package)
    if package.is_symlink() or not package.is_dir():
        raise ArtifactError("unsafe_installed_package")
    contents = {
        name.removeprefix("autofix/"): content
        for name, content in _read_zip(wheel).items()
        if name.startswith("autofix/") and not name.endswith("/")
    }
    observed = {}
    for path in package.rglob("*"):
        if "__pycache__" in path.parts or path.suffix == ".pyc":
            continue
        info = path.lstat()
        if info.st_uid != os.getuid() or info.st_mode & 0o022 or stat.S_ISLNK(info.st_mode):
            raise ArtifactError("unsafe_installed_package")
        if stat.S_ISDIR(info.st_mode):
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_size > 16 * 1024**2:
            raise ArtifactError("unsafe_installed_package")
        observed[path.relative_to(package).as_posix()] = path.read_bytes()
    if not contents or observed != contents:
        raise ArtifactError("installed_package_mismatch")
