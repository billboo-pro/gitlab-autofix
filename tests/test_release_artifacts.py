import hashlib
import io
import json
import tarfile
import zipfile
from pathlib import Path

import pytest

from autofix.release_artifacts import (
    ArtifactError,
    inspect_backend,
    inspect_frontend,
    inspect_packaged_pair,
)


def owned_directory(path):
    path.mkdir(mode=0o700)
    return path


def backend_artifacts(
    directory, contract, policy, prompts, *, kind="primary", release_id="1.0.0-rc.1"
):
    directory = owned_directory(directory)
    version = release_id.replace("-rc.", "rc")
    wheel = directory / f"gitlab_autofix-{version}-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("autofix/monitoring-openapi.json", contract)
        archive.writestr("autofix/standing-automation-policy-v1.schema.json", policy)
        for name, content in prompts.items():
            archive.writestr(f"autofix/prompts/{name}", content)
        archive.writestr("autofix/__init__.py", f"__version__='{version}'\n")
        archive.writestr(
            "autofix/release.json",
            json.dumps(
                {
                    "version": version,
                    "kind": "held-fallback" if kind == "fallback" else "primary",
                }
            ),
        )
    wheel.chmod(0o600)
    sdist = directory / f"gitlab_autofix-{version}.tar.gz"
    sdist_members = {
        f"gitlab_autofix-{version}/docs/v2-monitoring-openapi.json": contract,
        f"gitlab_autofix-{version}/release/release.json": json.dumps(
            {
                "version": version,
                "kind": "held-fallback" if kind == "fallback" else "primary",
            }
        ).encode(),
    }
    with tarfile.open(sdist, "w:gz") as archive:
        for name, content in sdist_members.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            info.mode = 0o600
            archive.addfile(info, io.BytesIO(content))
    sdist.chmod(0o600)
    return directory


def frontend_artifacts(
    directory, contract, *, kind="primary", release_id="1.0.0-rc.1", private_origin=None
):
    directory = owned_directory(directory)
    (directory / "assets").mkdir(mode=0o700)
    assets = {"index.html": b"<script src='/assets/app.js'></script>", "assets/app.js": b"owned()"}
    files = {}
    for name, content in assets.items():
        path = directory / name
        path.write_bytes(content)
        path.chmod(0o600)
        files[name] = hashlib.sha256(content).hexdigest()
    manifest = {
        "format_version": 1,
        "app": "gitlab-autofix-monitoring",
        "adapter": "backend",
        "package_version": release_id,
        "build_mode": "production" if kind == "primary" else "held-fallback",
        "source_sha256": "a" * 64,
        "contract_sha256": contract,
        "node_version": "v24.22.0",
        "allowed_browser_origins": [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            *([private_origin] if private_origin else []),
        ],
        "build_id": "sha256-" + "b" * 64,
        "files": files,
    }
    path = directory / "build-info.json"
    path.write_text(json.dumps(manifest, indent=2) + "\n")
    path.chmod(0o600)
    return directory, manifest


def fixture_inputs(tmp_path):
    contract = b'{"openapi":"3.1.0"}\n'
    policy = b'{"version":1}\n'
    prompts = {
        name: f"owned {name}\n".encode()
        for name in ("issue_fix.md", "mr_fix.md", "pipeline_report.md", "verification.md")
    }
    original = Path("docs/v2-monitoring-openapi.json")
    return contract, policy, prompts, original


def test_primary_template_inspection_accepts_exact_resources_and_hashes(tmp_path, monkeypatch):
    import autofix.release_artifacts as module

    contract = b'{"openapi":"3.1.0"}\n'
    policy = b'{"version":1}\n'
    prompts = {
        name: f"owned {name}\n".encode()
        for name in ("issue_fix.md", "mr_fix.md", "pipeline_report.md", "verification.md")
    }
    contract_path = tmp_path / "contract.json"
    contract_path.write_bytes(contract)
    policy_path = tmp_path / "policy.json"
    policy_path.write_bytes(policy)
    monkeypatch.setattr(module, "CONTRACT", contract_path)
    monkeypatch.setattr(module, "POLICY", policy_path)
    backend = backend_artifacts(tmp_path / "backend", contract, policy, prompts)
    assert (
        inspect_backend(backend, kind="primary")["contract_sha256"]
        == hashlib.sha256(contract).hexdigest()
    )


def test_backend_inspection_binds_both_release_markers_to_rc2(tmp_path, monkeypatch):
    import autofix.release_artifacts as module

    contract, policy, prompts, _ = fixture_inputs(tmp_path)
    contract_path = tmp_path / "contract.json"
    contract_path.write_bytes(contract)
    policy_path = tmp_path / "policy.json"
    policy_path.write_bytes(policy)
    monkeypatch.setattr(module, "CONTRACT", contract_path)
    monkeypatch.setattr(module, "POLICY", policy_path)
    directory = backend_artifacts(
        tmp_path / "backend", contract, policy, prompts, release_id="1.0.0-rc.2"
    )
    accepted = inspect_backend(directory, kind="primary", release_id="1.0.0-rc.2")
    assert accepted["package_version"] == "1.0.0rc2"
    with pytest.raises(ArtifactError) as stale:
        inspect_backend(directory, kind="primary")
    assert stale.value.code == "release_kind_mismatch"


@pytest.mark.parametrize("damage", ["missing_policy", "secret", "map", "test_file"])
def test_backend_inspection_refuses_missing_resources_secrets_maps_and_tests(
    tmp_path, monkeypatch, damage
):
    import autofix.release_artifacts as module

    contract = b'{"openapi":"3.1.0"}\n'
    policy = b'{"version":1}\n'
    prompts = {
        name: f"owned {name}\n".encode()
        for name in ("issue_fix.md", "mr_fix.md", "pipeline_report.md", "verification.md")
    }
    contract_path = tmp_path / "contract.json"
    contract_path.write_bytes(contract)
    policy_path = tmp_path / "policy.json"
    policy_path.write_bytes(policy)
    monkeypatch.setattr(module, "CONTRACT", contract_path)
    monkeypatch.setattr(module, "POLICY", policy_path)

    if damage == "missing_policy":
        wheel_dir = tmp_path / "backend"
        owned_directory(wheel_dir)
        with zipfile.ZipFile(wheel_dir / "a-py3-none-any.whl", "w") as archive:
            archive.writestr("autofix/monitoring-openapi.json", contract)
        (wheel_dir / "a-py3-none-any.whl").chmod(0o600)
        (wheel_dir / "a.tar.gz").write_bytes(b"owned")
        (wheel_dir / "a.tar.gz").chmod(0o600)
        with pytest.raises(ArtifactError) as blocked:
            inspect_backend(wheel_dir, kind="primary")
        assert blocked.value.code == "missing_packaged_resource"
        return
    backend = backend_artifacts(tmp_path / "backend", contract, policy, prompts)
    wheel = next(backend.glob("*.whl"))
    with zipfile.ZipFile(wheel, "a") as archive:
        if damage == "secret":
            archive.writestr("autofix/prompts/extra.md", "fixture-only-password")
        elif damage == "map":
            archive.writestr("autofix/app.js.map", "{}")
        else:
            archive.writestr("tests/test_owned.py", "owned")
    with pytest.raises(ArtifactError) as blocked:
        inspect_backend(backend, kind="primary")
    assert blocked.value.code in {
        "test_or_mapping_content_included",
        "fixture_or_secret_content_included",
    }


def test_frontend_inspection_binds_contract_assets_and_local_origins(tmp_path, monkeypatch):
    _contract, _policy, _prompts, _original = fixture_inputs(tmp_path)
    contract_hash = "c" * 64
    directory, manifest = frontend_artifacts(tmp_path / "frontend", contract_hash)
    assert (
        inspect_frontend(directory, kind="primary", backend_contract=contract_hash)["build_id"]
        == manifest["build_id"]
    )
    (directory / "assets/app.js").write_bytes(b"changed")
    with pytest.raises(ArtifactError) as blocked:
        inspect_frontend(directory, kind="primary", backend_contract=contract_hash)
    assert blocked.value.code == "frontend_asset_hash_mismatch"
    (directory / "assets/app.js").write_bytes(b"owned()")
    manifest["allowed_browser_origins"] = ["https://guessed.invalid"]
    (directory / "build-info.json").write_text(json.dumps(manifest))
    with pytest.raises(ArtifactError) as guessed:
        inspect_frontend(directory, kind="primary", backend_contract=contract_hash)
    assert guessed.value.code == "frontend_identity_mismatch"


def test_frontend_inspection_binds_rc2_to_the_explicit_private_origin_and_version(tmp_path):
    origin = "https://dashboard.example.test"
    directory, metadata = frontend_artifacts(
        tmp_path / "frontend", "c" * 64, release_id="1.0.0-rc.2", private_origin=origin
    )
    accepted = inspect_frontend(
        directory,
        kind="primary",
        backend_contract="c" * 64,
        release_id="1.0.0-rc.2",
        private_origin=origin,
    )
    assert accepted["package_version"] == "1.0.0-rc.2"
    assert accepted["allowed_browser_origins"] == [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        origin,
    ]
    with pytest.raises(ArtifactError) as different_origin:
        inspect_frontend(
            directory,
            kind="primary",
            backend_contract="c" * 64,
            release_id="1.0.0-rc.2",
            private_origin="https://other.example.test",
        )
    assert different_origin.value.code == "frontend_identity_mismatch"
    with pytest.raises(ArtifactError) as unapproved:
        inspect_frontend(directory, kind="primary", backend_contract="c" * 64)
    assert unapproved.value.code == "frontend_identity_mismatch"
    metadata["package_version"] = "1.0.0-rc.1"
    (directory / "build-info.json").write_text(json.dumps(metadata))
    with pytest.raises(ArtifactError) as version:
        inspect_frontend(
            directory,
            kind="primary",
            backend_contract="c" * 64,
            release_id="1.0.0-rc.2",
            private_origin=origin,
        )
    assert version.value.code == "frontend_identity_mismatch"


@pytest.mark.parametrize(
    ("release_id", "private_origin"),
    [("1.0.0-rc.1", None), ("1.0.0-rc.2", "https://dashboard.example.test")],
)
def test_packaged_pair_compatibility_requires_matching_resources_and_manifests(
    tmp_path, monkeypatch, release_id, private_origin
):
    import autofix.release_artifacts as module

    contract = b'{"openapi":"3.1.0"}\n'
    policy = b'{"version":1}\n'
    prompts = {
        name: f"owned {name}\n".encode()
        for name in ("issue_fix.md", "mr_fix.md", "pipeline_report.md", "verification.md")
    }
    contract_path = tmp_path / "contract.json"
    contract_path.write_bytes(contract)
    policy_path = tmp_path / "policy.json"
    policy_path.write_bytes(policy)
    monkeypatch.setattr(module, "CONTRACT", contract_path)
    monkeypatch.setattr(module, "POLICY", policy_path)
    contract_hash = hashlib.sha256(contract).hexdigest()
    primary, fallback = tmp_path / "primary-release", tmp_path / "fallback-release"
    for release, label in ((primary, "primary"), (fallback, "fallback")):
        owned_directory(release)
        backend_artifacts(
            release / "backend",
            contract,
            policy,
            prompts,
            kind="primary" if release == primary else "fallback",
            release_id=release_id,
        )
        frontend_artifacts(
            release / "frontend",
            contract_hash,
            kind="primary" if release == primary else "fallback",
            release_id=release_id,
            private_origin=private_origin,
        )
        assert label in {"primary", "fallback"}
    manifest = tmp_path / "manifest.json"
    sections = {}
    for name, release in (("primary", primary), ("fallback", fallback)):
        inventory = {
            path.relative_to(release).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(release.rglob("*"))
            if path.is_file()
        }
        sections[name] = {
            "artifacts": [{"path": name, "sha256": digest} for name, digest in inventory.items()]
        }
    manifest.write_text(
        json.dumps(
            {
                "release_id": release_id,
                "configuration": {
                    "monitoring_origins": ["http://localhost:5173", "http://127.0.0.1:5173"],
                    "monitoring_private_origin": private_origin or "",
                    "frontend_allowed_browser_origins": [
                        "http://localhost:5173",
                        "http://127.0.0.1:5173",
                        *([private_origin] if private_origin else []),
                    ],
                },
                "activation": False,
                "remote_publication": False,
                **sections,
            }
        )
    )
    manifest.chmod(0o600)
    options = (
        {}
        if private_origin is None
        else {
            "release_id": release_id,
            "private_origin": private_origin,
        }
    )
    accepted = inspect_packaged_pair(primary, fallback, **options)
    assert accepted["compatible"] and accepted["backend"]["fallback"]["held_start_default"]
    (fallback / "backend").joinpath(next((fallback / "backend").glob("*.whl")).name).rename(
        fallback / "backend" / "not-a-wheel.txt"
    )
    with pytest.raises(ArtifactError) as blocked:
        inspect_packaged_pair(primary, fallback, **options)
    assert blocked.value.code == "incomplete_backend_artifacts"


def test_sdist_links_and_traversal_are_refused(tmp_path, monkeypatch):
    import autofix.release_artifacts as module

    contract = b'{"openapi":"3.1.0"}\n'
    policy = b'{"version":1}\n'
    prompts = {
        name: f"owned {name}\n".encode()
        for name in ("issue_fix.md", "mr_fix.md", "pipeline_report.md", "verification.md")
    }
    contract_path = tmp_path / "contract.json"
    contract_path.write_bytes(contract)
    policy_path = tmp_path / "policy.json"
    policy_path.write_bytes(policy)
    monkeypatch.setattr(module, "CONTRACT", contract_path)
    monkeypatch.setattr(module, "POLICY", policy_path)
    backend = backend_artifacts(tmp_path / "backend", contract, policy, prompts)
    sdist = next(backend.glob("*.tar.gz"))
    sdist.unlink()
    with tarfile.open(sdist, "w:gz") as archive:
        link = tarfile.TarInfo("gitlab_autofix-1.0.0rc1/autofix/evil")
        link.type = tarfile.SYMTYPE
        link.linkname = "/etc/passwd"
        archive.addfile(link)
        traversal = tarfile.TarInfo("../escape")
        traversal.size = 1
        archive.addfile(traversal, io.BytesIO(b"x"))
    sdist.chmod(0o600)
    with pytest.raises(ArtifactError) as blocked:
        inspect_backend(backend, kind="primary")
    assert blocked.value.code == "unsafe_archive_member"
