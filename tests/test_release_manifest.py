import hashlib
import json
import subprocess

import pytest

from autofix.release_manifest import ManifestError, ReleaseManifest


def git(repository, *arguments):
    return subprocess.run(
        ["git", *arguments],
        check=True,
        capture_output=True,
        text=True,
        cwd=repository,
    ).stdout.strip()


def owned_source(root, release_id="1.0.0-rc.1"):
    root.mkdir(mode=0o700)
    (root / "README.md").write_text("owned release fixture\n")
    (root / "pyproject.toml").write_text(
        f'[project]\nname="owned-release-fixture"\nversion="{release_id.replace("-rc.", "rc")}"\n'
    )
    git(root, "init", "-q", "-b", "release")
    git(root, "config", "user.name", "Owned Release Fixture")
    git(root, "config", "user.email", "owned@example.invalid")
    git(root, "add", "README.md", "pyproject.toml")
    git(root, "commit", "--quiet", "-m", "fixture: initial release source")
    return root


def test_manifest_binds_local_tag_primary_fallback_and_exact_build_inputs(tmp_path):
    root = owned_source(tmp_path / "backend")
    git(root, "tag", "-a", "v1.0.0-rc.1", "-m", "owned local release candidate")
    primary = tmp_path / "primary"
    fallback = tmp_path / "fallback"
    for parent, artifact in (
        (primary, b"owned primary wheel"),
        (fallback, b"owned fallback wheel"),
    ):
        parent.mkdir(mode=0o700)
        (parent / "artifact.whl").write_bytes(artifact)
        (parent / "artifact.whl").chmod(0o600)

    frontend = owned_source(tmp_path / "frontend")
    git(frontend, "tag", "-a", "v1.0.0-rc.1", "-m", "owned frontend candidate")
    manifest = ReleaseManifest.create(
        release_id="1.0.0-rc.1",
        repositories={"backend": root, "frontend": frontend},
        tags={"backend": "v1.0.0-rc.1", "frontend": "v1.0.0-rc.1"},
        toolchain={"python": "3.12.3"},
        primary=primary,
        fallback=fallback,
        policy={},
    )
    assert manifest.data["repositories"]["backend"]["commit"] == git(root, "rev-parse", "HEAD")
    assert manifest.data["repositories"]["backend"]["dirty"] is False
    assert (
        manifest.data["primary"]["artifacts"][0]["sha256"]
        == hashlib.sha256(b"owned primary wheel").hexdigest()
    )
    assert (
        manifest.data["fallback"]["artifacts"][0]["sha256"]
        == hashlib.sha256(b"owned fallback wheel").hexdigest()
    )
    assert manifest.data["policy"] == {"files": [], "absent": True}

    target = tmp_path / "manifest.json"
    manifest.write(target)
    assert target.stat().st_mode & 0o777 == 0o600
    assert ReleaseManifest.load(target).sha256 == hashlib.sha256(target.read_bytes()).hexdigest()


def test_rc2_manifest_binds_the_approved_backend_and_frontend_origin_inputs(tmp_path):
    repositories = {
        name: owned_source(tmp_path / name, "1.0.0-rc.2") for name in ("backend", "frontend")
    }
    for repository in repositories.values():
        git(repository, "tag", "-a", "v1.0.0-rc.2", "-m", "owned rc2 candidate")
    primary, fallback = tmp_path / "primary", tmp_path / "fallback"
    for directory in (primary, fallback):
        directory.mkdir(mode=0o700)
        (directory / "artifact.whl").write_bytes(b"owned artifact")
        (directory / "artifact.whl").chmod(0o600)
    manifest = ReleaseManifest.create(
        release_id="1.0.0-rc.2",
        repositories=repositories,
        tags={name: "v1.0.0-rc.2" for name in repositories},
        toolchain={"python": "3.12.3"},
        primary=primary,
        fallback=fallback,
        policy={},
        private_origin="https://dashboard.example.test",
    )
    assert manifest.data["release_id"] == "1.0.0-rc.2"
    assert manifest.data["configuration"] == {
        "monitoring_origins": ["http://localhost:5173", "http://127.0.0.1:5173"],
        "monitoring_private_origin": "https://dashboard.example.test",
        "frontend_allowed_browser_origins": [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "https://dashboard.example.test",
        ],
    }
    path = tmp_path / "manifest.json"
    manifest.write(path)
    assert ReleaseManifest.load(path).data["configuration"] == manifest.data["configuration"]


@pytest.mark.parametrize("damage", ["different_frontend_origin", "noncanonical_backend_origin"])
def test_loaded_manifest_refuses_origin_binding_drift(tmp_path, damage):
    configuration = {
        "monitoring_origins": ["http://localhost:5173", "http://127.0.0.1:5173"],
        "monitoring_private_origin": "https://dashboard.example.test",
        "frontend_allowed_browser_origins": [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "https://dashboard.example.test",
        ],
    }
    if damage == "different_frontend_origin":
        configuration["frontend_allowed_browser_origins"][-1] = "https://other.example.test"
    else:
        configuration["monitoring_private_origin"] = "https://dashboard.example.test:443"
    path = tmp_path / "manifest.json"
    path.write_text(
        json.dumps(
            {
                "format_version": 1,
                "release_id": "1.0.0-rc.2",
                "activation": False,
                "remote_publication": False,
                "configuration": configuration,
            }
        )
    )
    with pytest.raises(ManifestError) as drift:
        ReleaseManifest.load(path)
    assert drift.value.code == "invalid_release_configuration"


def test_manifest_refuses_stale_tag_names_even_when_the_commit_matches(tmp_path):
    repositories = {
        name: owned_source(tmp_path / name, "1.0.0-rc.2") for name in ("backend", "frontend")
    }
    for repository in repositories.values():
        git(repository, "tag", "-a", "v1.0.0-rc.1", "-m", "owned stale label")
    primary, fallback = tmp_path / "primary", tmp_path / "fallback"
    for directory in (primary, fallback):
        directory.mkdir(mode=0o700)
        (directory / "artifact.whl").write_bytes(b"owned artifact")
        (directory / "artifact.whl").chmod(0o600)
    with pytest.raises(ManifestError) as stale:
        ReleaseManifest.create(
            release_id="1.0.0-rc.2",
            repositories=repositories,
            tags={name: "v1.0.0-rc.1" for name in repositories},
            toolchain={"python": "3.12.3"},
            primary=primary,
            fallback=fallback,
            policy={},
        )
    assert stale.value.code == "tag_mismatch"


def test_dirty_source_or_nonlocal_or_wrong_tag_is_not_a_release(tmp_path):
    root = owned_source(tmp_path / "backend")
    git(root, "tag", "-a", "v0.9.0", "-m", "wrong version")
    (root / "README.md").write_text("uncommitted owned work\n")
    primary, fallback = tmp_path / "primary", tmp_path / "fallback"
    primary.mkdir(mode=0o700)
    fallback.mkdir(mode=0o700)
    (primary / "artifact.whl").write_bytes(b"primary")
    (fallback / "artifact.whl").write_bytes(b"fallback")
    (primary / "artifact.whl").chmod(0o600)
    (fallback / "artifact.whl").chmod(0o600)
    with pytest.raises(ManifestError) as blocked:
        ReleaseManifest.create(
            release_id="1.0.0-rc.1",
            repositories={"backend": root, "frontend": root.parent / "missing"},
            tags={"backend": "v0.9.0", "frontend": "v0.9.0"},
            toolchain={"python": "3.12.3"},
            primary=primary,
            fallback=fallback,
            policy={},
        )
    assert blocked.value.code in {"dirty_source", "tag_mismatch"}


def test_remote_uncommitted_version_and_unsafe_or_empty_artifact_inputs_are_refused(tmp_path):
    backend = owned_source(tmp_path / "backend")
    frontend = owned_source(tmp_path / "frontend")
    for root in (backend, frontend):
        git(root, "tag", "-a", "v1.0.0-rc.1", "-m", "owned candidate")
    primary, fallback = tmp_path / "primary", tmp_path / "fallback"
    primary.mkdir(mode=0o700)
    fallback.mkdir(mode=0o700)
    (primary / "artifact.whl").write_bytes(b"primary")
    (fallback / "artifact.whl").write_bytes(b"fallback")
    (primary / "artifact.whl").chmod(0o600)
    (fallback / "artifact.whl").chmod(0o600)
    arguments = dict(
        release_id="1.0.0-rc.1",
        repositories={"backend": backend, "frontend": frontend},
        tags={"backend": "v1.0.0-rc.1", "frontend": "v1.0.0-rc.1"},
        toolchain={"python": "3.12.3"},
        primary=primary,
        fallback=fallback,
        policy={},
    )

    foreign = tmp_path / "foreign.git"
    foreign.mkdir(mode=0o700)
    git(backend, "remote", "add", "origin", str(foreign))
    accepted = ReleaseManifest.create(**arguments)
    assert accepted.data["repositories"]["backend"]["remote"] == "origin_recorded_unpublished"
    git(frontend, "remote", "add", "origin", str(foreign))
    with pytest.raises(ManifestError) as remote:
        ReleaseManifest.create(**arguments)
    assert remote.value.code == "remote_not_allowed"
    git(frontend, "remote", "remove", "origin")
    with pytest.raises(ManifestError) as version:
        ReleaseManifest.create(**{**arguments, "release_id": "1.0.0-rc.0"})
    assert version.value.code == "invalid_release_version"
    (primary / "artifact.whl").unlink()
    with pytest.raises(ManifestError) as empty:
        ReleaseManifest.create(**arguments)
    assert empty.value.code == "empty_artifact_inventory"
    (primary / "artifact.whl").write_bytes(b"primary")
    (primary / "artifact.whl").chmod(0o644)
    with pytest.raises(ManifestError) as shared:
        ReleaseManifest.create(**arguments)
    assert shared.value.code == "unsafe_artifact"
    (primary / "artifact.whl").chmod(0o600)
    (primary / "alias.whl").symlink_to(primary / "artifact.whl")
    with pytest.raises(ManifestError) as symlinked:
        ReleaseManifest.create(**arguments)
    assert symlinked.value.code == "unsafe_artifact"
