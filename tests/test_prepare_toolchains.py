"""No-network tests for the private toolchain preparation tool."""

import io
import json
import os
import runpy
import sys
import tarfile
import urllib.error
from email.message import Message
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def preparation():
    return runpy.run_path(str(ROOT / "scripts/prepare_toolchains.py"))


def test_inventory_hashes_private_files_and_relative_links(tmp_path):
    tools = preparation()
    bundle = tmp_path / "bundle"
    (bundle / "bin").mkdir(parents=True, mode=0o700)
    bundle.chmod(0o700)
    (bundle / "bin").chmod(0o700)
    executable = bundle / "bin/tool"
    executable.write_text("owned tool\n")
    executable.chmod(0o700)
    (bundle / "bin/tool-link").symlink_to("tool")

    files, links, total = tools["inventory"](bundle)

    assert files == {"bin/tool": tools["sha256_bytes"](b"owned tool\n")}
    assert links == {"bin/tool-link": "tool"}
    assert total == len(b"owned tool\n")


@pytest.mark.parametrize("damage", ["public_file", "outside_link", "hard_link"])
def test_inventory_refuses_unsafe_bundle_members(tmp_path, damage):
    tools = preparation()
    bundle = tmp_path / "bundle"
    bundle.mkdir(mode=0o700)
    target = bundle / "tool"
    target.write_text("owned\n")
    target.chmod(0o600)
    if damage == "public_file":
        target.chmod(0o644)
    elif damage == "outside_link":
        (bundle / "escape").symlink_to("/etc/passwd")
    else:
        (bundle / "second").hardlink_to(target)

    with pytest.raises(tools["PreparationError"]):
        tools["inventory"](bundle)


def test_safe_extract_rejects_parent_traversal(tmp_path):
    tools = preparation()
    archive = tmp_path / "toolchain.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        member = tarfile.TarInfo("../escape")
        member.size = 1
        tar.addfile(member, io.BytesIO(b"x"))

    with pytest.raises(tools["PreparationError"]):
        tools["safe_extract"](archive, tmp_path / "out")


def test_scoped_npmrc_limits_registry_and_is_preparation_only():
    tools = preparation()
    text = tools["scoped_npmrc"]("registry.example.test", "8219", "scoped-token")

    assert (
        "@devops:registry=https://registry.example.test/api/v4/projects/8219/packages/npm/"
        in text
    )
    assert (
        "//registry.example.test/api/v4/projects/8219/packages/npm/:_authToken=scoped-token"
        in text
    )
    assert text.count("@devops:registry") == 1
    assert "legacy-peer-deps=true" in text


def test_frontend_install_fails_closed_without_a_scoped_token(tmp_path):
    tools = preparation()
    with pytest.raises(tools["PreparationError"], match="token"):
        tools["install_frontend_dependencies"](
            tmp_path / "frontend",
            tmp_path / "bundle",
            node_bundle=tmp_path / "node",
            cache=tmp_path / "cache",
            home=tmp_path,
            staging=tmp_path,
            host="registry.example.test",
            project="8219",
            token="",
        )


def test_node_environment_strips_host_credentials_and_run_redacts(
    monkeypatch, tmp_path
):
    tools = preparation()
    monkeypatch.setenv("MA_KIT_TOKEN", "host-registry-secret")
    monkeypatch.setenv("GITLAB_PERSONAL_ACCESS_TOKEN", "host-gitlab-secret")
    env = tools["node_environment"](tmp_path / "node", tmp_path / "cache", tmp_path)

    assert "MA_KIT_TOKEN" not in env
    assert "GITLAB_PERSONAL_ACCESS_TOKEN" not in env
    assert env["npm_config_audit"] == "false"

    with pytest.raises(tools["PreparationError"]) as failed:
        tools["run"](
            [
                sys.executable,
                "-c",
                "import sys; print('supersecret'); sys.exit(1)",
            ],
            env=os.environ,
            cwd=tmp_path,
            secrets=("supersecret",),
        )
    assert "supersecret" not in str(failed.value)
    assert "[redacted]" in str(failed.value)


def test_copy_private_tree_preserves_relative_links_and_private_modes(tmp_path):
    tools = preparation()
    source = tmp_path / "cache"
    (source / "pkg").mkdir(parents=True)
    (source / "pkg/file.txt").write_text("cached\n")
    (source / "pkg/link").symlink_to("file.txt")
    destination = tmp_path / "bundle"

    tools["copy_private_tree"](source, destination)

    files, links, total = tools["inventory"](destination)
    assert files == {"pkg/file.txt": tools["sha256_bytes"](b"cached\n")}
    assert links == {"pkg/link": "file.txt"}
    assert total == len(b"cached\n")
    assert destination.stat().st_mode & 0o077 == 0


def test_pinned_release_metadata_is_parsed_from_official_sources(monkeypatch):
    tools = preparation()
    releases = [
        {
            "version": "go1.25.14",
            "files": [
                {
                    "filename": "go1.25.14.linux-amd64.tar.gz",
                    "sha256": "a" * 64,
                }
            ],
        }
    ]
    monkeypatch.setitem(
        tools["go_download"].__globals__,
        "fetch",
        lambda url, *, limit: json.dumps(releases).encode(),
    )
    assert tools["go_download"]("go1.25.14") == (
        "go1.25.14.linux-amd64.tar.gz",
        "a" * 64,
    )

    monkeypatch.setitem(
        tools["node_download"].__globals__,
        "fetch",
        lambda url, *, limit: (
            "b" * 64 + "  node-v22.23.5-linux-x64.tar.xz\n"
        ).encode(),
    )
    assert tools["node_download"]("v22.23.5") == (
        "node-v22.23.5-linux-x64.tar.xz",
        "b" * 64,
    )


def test_stage_frontend_install_copies_workspace_local_tarballs(tmp_path):
    tools = preparation()
    workspace = tmp_path / "radar"
    frontend = workspace / "frontend"
    sdk = workspace / "rum-sdk"
    frontend.mkdir(parents=True)
    sdk.mkdir(parents=True)
    tarball = sdk / "radar-js-core.tgz"
    with tarfile.open(tarball, "w:gz") as tar:
        payload = b'{"name":"@radar/js-core","version":"1.0.0"}'
        member = tarfile.TarInfo("package/package.json")
        member.size = len(payload)
        tar.addfile(member, io.BytesIO(payload))
    (frontend / "package.json").write_text(
        json.dumps(
            {
                "name": "radar-frontend",
                "dependencies": {"@radar/js-core": "file:../rum-sdk/radar-js-core.tgz"},
            }
        )
    )
    (frontend / "package-lock.json").write_text(
        json.dumps(
            {
                "name": "radar-frontend",
                "lockfileVersion": 3,
                "packages": {
                    "": {
                        "dependencies": {
                            "@radar/js-core": "file:../rum-sdk/radar-js-core.tgz"
                        }
                    },
                    "node_modules/@radar/js-core": {
                        "resolved": "file:../rum-sdk/radar-js-core.tgz"
                    },
                },
            }
        )
    )

    staging = tmp_path / "staging"
    install = tools["stage_frontend_install"](frontend, staging, workspace=workspace)

    assert install == staging / "workspace/frontend"
    assert (install / "package.json").is_file()
    assert (staging / "workspace/rum-sdk/radar-js-core.tgz").is_file()


@pytest.mark.parametrize("bad_kind", ["outside", "directory", "symlink"])
def test_local_file_dependencies_reject_escape_directory_or_symlink(tmp_path, bad_kind):
    tools = preparation()
    workspace = tmp_path / "radar"
    frontend = workspace / "frontend"
    frontend.mkdir(parents=True)
    if bad_kind == "outside":
        outside = tmp_path / "outside.tgz"
        outside.write_bytes(b"tar")
        spec = "file:../../outside.tgz"
    elif bad_kind == "directory":
        (workspace / "rum-sdk").mkdir()
        spec = "file:../rum-sdk"
    else:
        real = workspace / "real.tgz"
        real.write_bytes(b"tar")
        (workspace / "link.tgz").symlink_to(real)
        spec = "file:../link.tgz"
    (frontend / "package.json").write_text(
        json.dumps({"name": "fe", "dependencies": {"pkg": spec}})
    )
    (frontend / "package-lock.json").write_text(
        json.dumps({"name": "fe", "lockfileVersion": 3, "packages": {}})
    )

    with pytest.raises(tools["PreparationError"]):
        tools["local_file_dependencies"](frontend, workspace)


def test_verify_frontend_registry_rejects_unauthorized_token_without_leaking_secret(
    monkeypatch, tmp_path
):
    tools = preparation()
    frontend = tmp_path / "frontend"
    frontend.mkdir()
    url = (
        "https://registry.example.test/api/v4/projects/8219/packages/npm/"
        "@devops/managed-agents-client/-/@devops/managed-agents-client-2.1.1.tgz"
    )
    (frontend / "package-lock.json").write_text(
        json.dumps(
            {
                "name": "radar-frontend",
                "lockfileVersion": 3,
                "packages": {
                    "node_modules/@devops/managed-agents-client": {"resolved": url}
                },
            }
        )
    )

    def reject(request, timeout=30):
        assert request.get_header("Authorization") == "Bearer secret-401-token"
        raise urllib.error.HTTPError(url, 401, "Unauthorized", Message(), None)

    monkeypatch.setattr(tools["urllib"].request, "urlopen", reject)

    with pytest.raises(tools["PreparationError"], match="HTTP 401") as refused:
        tools["verify_frontend_registry"](
            frontend,
            host="registry.example.test",
            project="8219",
            token="secret-401-token",
        )
    assert "secret-401-token" not in str(refused.value)
    assert "8219" in str(refused.value)
