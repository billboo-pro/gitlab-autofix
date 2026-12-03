#!/usr/bin/env python3
"""Prepare private, hashed Go/Node execution bundles for the prepared-runtime path.

This is an owner-run preparation tool. It downloads official toolchain archives,
verifies their published SHA-256 digests, installs the pinned GitLab MCP and Node
test CLIs into the bundles, inventories every file/link, and writes a
``format_version: 2`` descriptor. It never contains credentials, enables
automation, selects a project approval or runs a model.

The emitted descriptor is bound to a project's lock/config hashes. Radar 7971
lockfiles are read-only discovery data, so prepare a fixture workspace now and
re-bind the descriptor with the real project inputs under live-readiness
approval.
"""

import argparse
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path, PurePosixPath

GO_DL = "https://go.dev/dl/?mode=json&include=all"
NODE_DIST = "https://nodejs.org/dist"
GITLAB_MCP_VERSION = "2.3.7"
JEST_VERSION = "29.7.0"
PLAYWRIGHT_VERSION = "1.56.1"
GO_PRUNE = ("api", "doc", "misc", "test", "pkg/obj")


class PreparationError(RuntimeError):
    pass


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def fetch(url: str, *, limit: int) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "gitlab-autofix-prepare/1"})
    with urllib.request.urlopen(request, timeout=120) as response:
        body = response.read(limit + 1)
    if len(body) > limit:
        raise PreparationError(f"Response exceeded {limit} bytes: {url}")
    return body


def download(url: str, destination: Path, expected_sha256: str) -> None:
    if destination.is_file() and sha256_file(destination) == expected_sha256:
        return
    temporary = destination.with_suffix(destination.suffix + ".part")
    try:
        with urllib.request.urlopen(
            urllib.request.Request(
                url, headers={"User-Agent": "gitlab-autofix-prepare/1"}
            ),
            timeout=600,
        ) as response, temporary.open("wb") as target:
            shutil.copyfileobj(response, target, length=1024 * 1024)
        if sha256_file(temporary) != expected_sha256:
            raise PreparationError(f"Downloaded digest mismatch: {url}")
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def go_download(version: str) -> tuple[str, str]:
    body = fetch(GO_DL, limit=4 * 1024 * 1024)
    for release in json.loads(body):
        if release.get("version") != version:
            continue
        for item in release.get("files", []):
            if item.get("filename") == f"{version}.linux-amd64.tar.gz":
                return item["filename"], item["sha256"]
    raise PreparationError(f"Unsupported Go release {version}")


def node_download(version: str) -> tuple[str, str]:
    name = f"node-{version}-linux-x64.tar.xz"
    sums = fetch(f"{NODE_DIST}/{version}/SHASUMS256.txt", limit=1024 * 1024).decode()
    for line in sums.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == name:
            return name, parts[0]
    raise PreparationError(f"Unsupported Node release {version}")


def safe_extract(archive: Path, destination: Path) -> str:
    with tarfile.open(archive, "r:*") as tar:
        members = tar.getmembers()
        if not members:
            raise PreparationError("Empty toolchain archive")
        top = members[0].name.split("/", 1)[0]
        if not top or any(member.name.split("/", 1)[0] != top for member in members):
            raise PreparationError("Toolchain archive has an unexpected layout")
        for member in members:
            if member.name.startswith("/") or ".." in PurePosixPath(member.name).parts:
                raise PreparationError("Toolchain archive contains an unsafe path")
        tar.extractall(destination, filter="data")
    return top


def chmod_private(root: Path) -> None:
    for path in sorted(root.rglob("*"), key=lambda item: len(item.parts), reverse=True):
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode):
            continue
        if stat.S_ISDIR(info.st_mode):
            path.chmod(0o700)
        elif stat.S_ISREG(info.st_mode):
            path.chmod(0o600 | (info.st_mode & 0o100))


def prune(root: Path, relative: tuple[str, ...]) -> None:
    for name in relative:
        target = root / name
        if target.is_dir():
            shutil.rmtree(target)
        elif target.is_file():
            target.unlink()


def copy_private_tree(source: Path, destination: Path) -> None:
    source = source.expanduser().resolve()
    if not source.is_dir():
        raise PreparationError(f"Dependency source is not a directory: {source}")
    if destination.exists():
        raise PreparationError(f"Dependency destination already exists: {destination}")
    shutil.copytree(source, destination, symlinks=True)
    chmod_private(destination)
    destination.chmod(0o700)


def inventory(root: Path) -> tuple[dict[str, str], dict[str, str], int]:
    files: dict[str, str] = {}
    links: dict[str, str] = {}
    total = 0
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root).as_posix()
        info = path.lstat()
        if info.st_uid != os.getuid():
            raise PreparationError(f"Toolchain member has a different owner: {name}")
        if stat.S_ISLNK(info.st_mode):
            target = os.readlink(path)
            if PurePosixPath(target).is_absolute() or not path.resolve().is_relative_to(
                root.resolve()
            ):
                raise PreparationError(f"Toolchain link escapes its bundle: {name}")
            links[name] = target
        elif stat.S_ISDIR(info.st_mode):
            if info.st_mode & 0o077:
                raise PreparationError(f"Toolchain directory is not private: {name}")
            continue
        elif stat.S_ISREG(info.st_mode):
            if info.st_mode & 0o077:
                raise PreparationError(f"Toolchain file is not private: {name}")
            if info.st_nlink != 1:
                raise PreparationError(f"Toolchain file is hard-linked: {name}")
            total += info.st_size
            files[name] = sha256_file(path)
        else:
            raise PreparationError(f"Unsupported toolchain member: {name}")
    return files, links, total


SENSITIVE_ENV = {
    "MA_KIT_TOKEN",
    "NPM_TOKEN",
    "NODE_AUTH_TOKEN",
    "CI_JOB_TOKEN",
    "GITLAB_TOKEN",
    "GITLAB_PERSONAL_ACCESS_TOKEN",
    "WEBHOOK_SECRET",
    "MODEL_PROVIDER_SECRET",
}


def run(argv: list[str], *, env: dict, cwd: Path, secrets: tuple[str, ...] = ()) -> None:
    result = subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True)
    if result.returncode:
        output = (result.stderr or result.stdout)[-4000:]
        message = (
            f"Command failed ({result.returncode}): {' '.join(argv[:3])}...\n" + output
        )
        for secret in secrets:
            if secret:
                message = message.replace(secret, "[redacted]")
        raise PreparationError(message)


def node_environment(node: Path, cache: Path, home: Path) -> dict:
    base = {
        key: value
        for key, value in os.environ.items()
        if key not in SENSITIVE_ENV and not key.startswith("TEST_PG_")
    }
    return {
        **base,
        "PATH": f"{node / 'bin'}:/usr/bin:/bin",
        "HOME": str(home),
        "npm_config_cache": str(cache),
        "npm_config_audit": "false",
        "npm_config_fund": "false",
        "npm_config_update_notifier": "false",
        "npm_config_fetch_retries": "5",
        "npm_config_fetch_retry_mintimeout": "20000",
        "npm_config_fetch_retry_maxtimeout": "120000",
        "npm_config_maxsockets": "3",
        "PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD": "1",
    }


def scoped_npmrc(host: str, project: str, token: str) -> str:
    registry = f"https://{host}/api/v4/projects/{project}/packages/npm/"
    return (
        "registry=https://registry.npmjs.org/\n"
        f"@devops:registry={registry}\n"
        f"//{host}/api/v4/projects/{project}/packages/npm/:_authToken={token}\n"
        "legacy-peer-deps=true\n"
        "strict-peer-deps=false\n"
        "auto-install-peers=true\n"
    )


def local_file_dependencies(project_dir: Path, workspace: Path) -> tuple[Path, ...]:
    """Return validated workspace-local tarball dependencies referenced via file:."""
    workspace = workspace.expanduser().resolve()
    project_dir = project_dir.expanduser().resolve()
    if not project_dir.is_relative_to(workspace):
        raise PreparationError("Frontend project directory must stay inside --workspace")
    for name in ("package.json", "package-lock.json"):
        if not (project_dir / name).is_file():
            raise PreparationError(f"Frontend install input is missing: {name}")
    manifest = json.loads((project_dir / "package.json").read_text())
    lock = json.loads((project_dir / "package-lock.json").read_text())
    specs: set[str] = set()
    for section in ("dependencies", "devDependencies", "optionalDependencies"):
        for value in (manifest.get(section) or {}).values():
            if isinstance(value, str) and value.startswith("file:"):
                specs.add(value)
    packages = lock.get("packages") or {}
    root_entry = packages.get("") if isinstance(packages, dict) else None
    if isinstance(root_entry, dict):
        for section in ("dependencies", "devDependencies", "optionalDependencies"):
            for value in (root_entry.get(section) or {}).values():
                if isinstance(value, str) and value.startswith("file:"):
                    specs.add(value)
    if isinstance(packages, dict):
        for key, entry in packages.items():
            if not key or not isinstance(entry, dict):
                continue
            resolved_spec = entry.get("resolved")
            if isinstance(resolved_spec, str) and resolved_spec.startswith("file:"):
                specs.add(resolved_spec)
    tarballs: set[Path] = set()
    for spec in sorted(specs):
        relative = spec.removeprefix("file:")
        if not relative or "\\" in relative or PurePosixPath(relative).is_absolute():
            raise PreparationError(f"Unsupported local file dependency: {spec}")
        candidate = Path(os.path.normpath(project_dir / relative))
        if not candidate.is_relative_to(workspace):
            raise PreparationError(
                f"Local file dependency escapes --workspace: {spec}"
            )
        if any(
            parent.is_symlink()
            for parent in (candidate, *candidate.parents)
            if parent.is_relative_to(workspace)
        ):
            raise PreparationError(
                f"Local file dependency uses a symlink: {spec}"
            )
        resolved = candidate.resolve()
        if not resolved.is_relative_to(workspace):
            raise PreparationError(
                f"Local file dependency escapes --workspace: {spec}"
            )
        if not resolved.is_file() or not resolved.name.endswith((".tgz", ".tar.gz")):
            raise PreparationError(
                f"Local file dependency is missing or not a tarball: {spec}"
            )
        tarballs.add(resolved)
    return tuple(sorted(tarballs))


def stage_frontend_install(
    project_dir: Path, staging: Path, *, workspace: Path | None = None
) -> Path:
    project_dir = project_dir.expanduser().resolve()
    workspace_root = (workspace or project_dir).expanduser().resolve()
    tarballs = local_file_dependencies(project_dir, workspace_root)
    staged_root = staging / "workspace"
    install = staged_root / project_dir.relative_to(workspace_root)
    install.mkdir(parents=True, exist_ok=True, mode=0o700)
    for name in ("package.json", "package-lock.json"):
        shutil.copyfile(project_dir / name, install / name)
        (install / name).chmod(0o600)
    for tarball in tarballs:
        target = staged_root / tarball.relative_to(workspace_root)
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        shutil.copyfile(tarball, target)
        target.chmod(0o600)
    return install


def verify_frontend_registry(
    project_dir: Path,
    *,
    host: str,
    project: str,
    token: str,
    token_env: str = "AUTOFIX_FRONTEND_REGISTRY_TOKEN",
) -> None:
    """Fail fast before large downloads when the private npm registry rejects the token."""
    if not token:
        raise PreparationError("A scoped frontend registry token is required")
    lock_path = project_dir.expanduser().resolve() / "package-lock.json"
    if not lock_path.is_file():
        raise PreparationError("Frontend install input is missing: package-lock.json")
    prefix = f"https://{host}/api/v4/projects/{project}/packages/npm/"
    lock = json.loads(lock_path.read_text())
    urls = sorted(
        {
            entry["resolved"]
            for key, entry in (lock.get("packages") or {}).items()
            if key
            and isinstance(entry, dict)
            and isinstance(entry.get("resolved"), str)
            and entry["resolved"].startswith(prefix)
        }
    )
    if not urls:
        return
    request = urllib.request.Request(
        urls[0],
        headers={
            "Authorization": f"Bearer {token}",
            "User-Agent": "gitlab-autofix-prepare/1",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            response.read(1024)
    except urllib.error.HTTPError as error:
        if error.code in {401, 403}:
            raise PreparationError(
                f"Private npm registry rejected {token_env} (HTTP {error.code}) for "
                f"{prefix}: supply a Deploy Token secret with read_package_registry "
                f"on project {project} (or its parent group), or an Access Token with "
                f"read_api and access to project {project}. Tokens scoped only to "
                "project 7971 or with only read_registry (Container Registry) return 401."
            ) from None
        raise PreparationError(
            f"Private npm registry preflight failed (HTTP {error.code}) for {prefix}"
        ) from None
    except urllib.error.URLError as error:
        reason = str(error.reason).replace(token, "[redacted]")
        raise PreparationError(
            f"Private npm registry preflight could not reach {host}: {reason}"
        ) from None


def install_frontend_dependencies(
    project_dir: Path,
    destination: Path,
    *,
    node_bundle: Path,
    cache: Path,
    home: Path,
    staging: Path,
    host: str,
    project: str,
    token: str,
    workspace: Path | None = None,
) -> None:
    """Run the project's npm ci with one scoped registry credential; never bundle it."""
    if not token:
        raise PreparationError("A scoped frontend registry token is required")
    install = stage_frontend_install(project_dir, staging, workspace=workspace)
    npmrc = home / "scoped.npmrc"
    empty = home / "empty.npmrc"
    npmrc.write_text(scoped_npmrc(host, project, token))
    npmrc.chmod(0o600)
    empty.touch(mode=0o600)
    env = node_environment(node_bundle, cache, home)
    env.update(
        {
            "npm_config_userconfig": str(npmrc),
            "npm_config_globalconfig": str(empty),
            "PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD": "1",
        }
    )
    try:
        run(
            [
                str(node_bundle / "bin/node"),
                str(node_bundle / "lib/node_modules/npm/bin/npm-cli.js"),
                "ci",
                "--prefer-offline",
                "--no-audit",
                "--no-fund",
            ],
            env=env,
            cwd=install,
            secrets=(token,),
        )
    finally:
        npmrc.unlink(missing_ok=True)
    modules = install / "node_modules"
    if not modules.is_dir():
        raise PreparationError("Frontend install produced no node_modules")
    destination.mkdir(parents=True, mode=0o700)
    copy_private_tree(modules, destination / "node_modules")
    files, _links, _total = inventory(destination)
    if any(PurePosixPath(name).name == ".npmrc" for name in files):
        raise PreparationError("Frontend dependency bundle contains registry credentials")


def install_node_tools(node: Path, bundle: Path, cache: Path, home: Path) -> None:
    env = node_environment(node, cache, home)
    npm_cli = node / "lib/node_modules/npm/bin/npm-cli.js"
    tools = bundle / "tools"
    run(
        [
            str(node / "bin/node"),
            str(npm_cli),
            "install",
            "--prefix",
            str(tools),
            "--ignore-scripts",
            "--no-audit",
            "--no-fund",
            f"jest@{JEST_VERSION}",
            f"@playwright/test@{PLAYWRIGHT_VERSION}",
        ],
        env=env,
        cwd=bundle,
    )
    shutil.rmtree(tools / "bin", ignore_errors=True)
    node_modules = tools / "node_modules"
    for name in ("jest", "@playwright/test"):
        if not (node_modules / name / "package.json").is_file():
            raise PreparationError(f"Node test CLI is missing: {name}")
    bin_dir = bundle / "bin"
    bin_dir.mkdir(mode=0o700, exist_ok=True)
    wrappers = {
        "jest": node_modules / "jest/bin/jest.js",
        "playwright": node_modules / "@playwright/test/cli.js",
    }
    for name, entry in wrappers.items():
        if not entry.is_file():
            raise PreparationError(f"Node test entry point is missing: {entry}")
        wrapper = bin_dir / name
        relative = entry.relative_to(node_modules)
        wrapper.write_text(
            "#!/bin/sh\nexec \"$(dirname \"$0\")/node\" "
            f"\"$(dirname \"$0\")/../tools/node_modules/{relative}\" \"$@\"\n"
        )
        wrapper.chmod(0o700)


NODE_PRUNE = (
    "include",
    "share",
    "lib/node_modules/corepack",
    "lib/node_modules/npm/docs",
    "lib/node_modules/npm/man",
    "lib/node_modules/npm/html",
)


def install_gitlab_mcp(
    node: Path, bundle: Path, cache: Path, home: Path, version: str
) -> None:
    env = node_environment(node, cache, home)
    npm_cli = node / "lib/node_modules/npm/bin/npm-cli.js"
    run(
        [
            str(node / "bin/node"),
            str(npm_cli),
            "install",
            "--prefix",
            str(bundle),
            "--ignore-scripts",
            "--no-audit",
            "--no-fund",
            f"@zereight/mcp-gitlab@{version}",
        ],
        env=env,
        cwd=bundle,
    )
    package = bundle / "node_modules/@zereight/mcp-gitlab"
    if not (package / "build/index.js").is_file():
        raise PreparationError("GitLab MCP entry point is missing")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--project-id", type=int, required=True)
    parser.add_argument("--project-path", required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--go-dir", default=".", help="Go module directory in the workspace")
    parser.add_argument("--node-dir", default=".", help="Node project directory in the workspace")
    parser.add_argument("--go-version", default="go1.25.14")
    parser.add_argument("--node-version", default="v22.23.5")
    parser.add_argument("--gitlab-mcp-version", default=GITLAB_MCP_VERSION)
    parser.add_argument(
        "--go-modules",
        type=Path,
        help="A prepared GOMODCACHE tree to bundle as the go-modules dependency",
    )
    parser.add_argument(
        "--node-modules",
        type=Path,
        help="A project node_modules tree to bundle as the node-modules dependency",
    )
    parser.add_argument(
        "--node-install-dir",
        type=Path,
        help="Frontend project directory to npm ci into the node-modules dependency",
    )
    parser.add_argument("--node-registry-host", default="gitrepo.xlaxiata.id")
    parser.add_argument("--node-registry-project", default="8219")
    parser.add_argument(
        "--node-registry-token-env", default="AUTOFIX_FRONTEND_REGISTRY_TOKEN"
    )
    parser.add_argument(
        "--downloads-dir",
        type=Path,
        help="Optional directory of cached toolchain archives (SHA-256 is still verified)",
    )
    parser.add_argument(
        "--npm-cache",
        type=Path,
        help="Optional existing npm cache directory to reuse during preparation",
    )
    args = parser.parse_args()

    output = args.output.expanduser().resolve()
    if output.exists() and any(output.iterdir()):
        raise PreparationError(f"Refusing to overwrite a non-empty output directory: {output}")
    workspace = args.workspace.expanduser().resolve()

    def joined(directory, name):
        if directory in ("", "."):
            return name
        path = PurePosixPath(directory)
        if path.is_absolute() or ".." in path.parts:
            raise PreparationError(f"Unsafe workspace directory: {directory}")
        return (path / name).as_posix()

    inputs = {
        "go": (joined(args.go_dir, "go.sum"), joined(args.go_dir, "go.mod")),
        "node": (
            joined(args.node_dir, "package-lock.json"),
            joined(args.node_dir, "package.json"),
        ),
    }
    for names in inputs.values():
        for name in names:
            if not (workspace / name).is_file():
                raise PreparationError(f"Workspace input is missing: {name}")

    if args.node_modules and args.node_install_dir:
        raise PreparationError("Choose either --node-modules or --node-install-dir")
    node_token = ""
    if args.node_install_dir:
        node_token = os.environ.get(args.node_registry_token_env, "").strip()
        if not node_token:
            raise PreparationError(
                f"Set {args.node_registry_token_env} to a scoped frontend registry token"
            )
        local_file_dependencies(args.node_install_dir, workspace)
        verify_frontend_registry(
            args.node_install_dir,
            host=args.node_registry_host,
            project=args.node_registry_project,
            token=node_token,
            token_env=args.node_registry_token_env,
        )

    output.mkdir(parents=True, mode=0o700, exist_ok=True)
    output.chmod(0o700)
    bundles = output
    downloads = (
        args.downloads_dir.expanduser().resolve()
        if args.downloads_dir
        else (output / "downloads")
    )
    downloads.mkdir(parents=True, mode=0o700, exist_ok=True)
    home = output / "home"
    home.mkdir(mode=0o700)
    npm_cache = (
        args.npm_cache.expanduser().resolve()
        if args.npm_cache
        else (home / "npm-cache")
    )

    with tempfile.TemporaryDirectory(prefix="toolchain-extract-", dir=output) as staging:
        staging_path = Path(staging)
        go_archive, go_sha = go_download(args.go_version)
        node_archive, node_sha = node_download(args.node_version)
        download(
            f"https://go.dev/dl/{go_archive}", downloads / go_archive, go_sha
        )
        download(
            f"{NODE_DIST}/{args.node_version}/{node_archive}", downloads / node_archive, node_sha
        )

        go_top = safe_extract(downloads / go_archive, staging_path)
        go_source = staging_path / go_top
        prune(go_source, GO_PRUNE)
        go_bundle = bundles / "go"
        go_source.rename(go_bundle)
        (go_bundle / "cache/go").mkdir(parents=True, mode=0o700)
        (go_bundle / "cache/go/.keep").write_text("prepared offline module cache\n")
        if not (go_bundle / "bin/go").is_file():
            raise PreparationError("Go bundle entry point is missing")

        node_top = safe_extract(downloads / node_archive, staging_path)
        node_source = staging_path / node_top
        prune(node_source, NODE_PRUNE)
        node_bundle = bundles / "node"
        node_source.rename(node_bundle)
        (node_bundle / "cache/node").mkdir(parents=True, mode=0o700)
        (node_bundle / "cache/node/.keep").write_text("prepared offline npm cache\n")
        install_node_tools(
            node_bundle, node_bundle, npm_cache, home
        )

        gitlab_bundle = bundles / "gitlab"
        gitlab_bundle.mkdir(mode=0o700)
        install_gitlab_mcp(
            node_bundle,
            gitlab_bundle,
            npm_cache,
            home,
            args.gitlab_mcp_version,
        )

    dependency_sources = {
        "go-modules": args.go_modules,
        "node-modules": args.node_modules,
    }
    dependency_bundles = {}
    for name, source in dependency_sources.items():
        if source is None:
            continue
        destination = bundles / name
        copy_private_tree(source, destination)
        dependency_bundles[name] = destination
    if args.node_install_dir:
        destination = bundles / "node-modules"
        with tempfile.TemporaryDirectory(prefix="frontend-install-", dir=output) as staging:
            install_frontend_dependencies(
                args.node_install_dir,
                destination,
                node_bundle=bundles / "node",
                cache=npm_cache,
                home=home,
                staging=Path(staging),
                host=args.node_registry_host,
                project=args.node_registry_project,
                token=node_token,
                workspace=workspace,
            )
        dependency_bundles["node-modules"] = destination

    for bundle in (
        bundles / "go",
        bundles / "node",
        bundles / "gitlab",
        *dependency_bundles.values(),
    ):
        chmod_private(bundle)
        bundle.chmod(0o700)

    go_files, go_links, go_total = inventory(bundles / "go")
    node_files, node_links, node_total = inventory(bundles / "node")
    mcp_files, mcp_links, mcp_total = inventory(bundles / "gitlab")
    for name, files, links, total in (
        ("go", go_files, go_links, go_total),
        ("node", node_files, node_links, node_total),
        ("gitlab", mcp_files, mcp_links, mcp_total),
    ):
        if len(files) + len(links) > 65536 or total > 256 * 1024**2:
            raise PreparationError(f"Prepared {name} bundle exceeds runtime limits")
    dependency_inventories = {}
    for name, bundle in dependency_bundles.items():
        files, links, total = inventory(bundle)
        if len(files) + len(links) > 262144 or total > 2048 * 1024**2:
            raise PreparationError(f"Prepared {name} dependency exceeds runtime limits")
        dependency_inventories[name] = (files, links, total)
    go_lock, go_config = (sha256_file(workspace / name) for name in inputs["go"])
    node_lock, node_config = (sha256_file(workspace / name) for name in inputs["node"])
    node_allowlist = (
        sorted({"registry.npmjs.org", args.node_registry_host})
        if args.node_install_dir
        else []
    )
    project = {
        "lock_sha256": go_lock,
        "config_sha256": go_config,
        "toolchains": {
            "go": {
                "version": args.go_version.removeprefix("go"),
                "lock_sha256": go_lock,
                "config_sha256": go_config,
                "lock_file": inputs["go"][0],
                "config_file": inputs["go"][1],
                "offline_cache": "cache/go",
                "network_allowlist": ["proxy.golang.org", "sum.golang.org"],
                "runtime": {
                    "path": "go",
                    "version": args.go_version.removeprefix("go"),
                    "files": go_files,
                    "links": go_links,
                },
            },
            "node": {
                "version": args.node_version.removeprefix("v"),
                "lock_sha256": node_lock,
                "config_sha256": node_config,
                "lock_file": inputs["node"][0],
                "config_file": inputs["node"][1],
                "offline_cache": "cache/node",
                "network_allowlist": node_allowlist,
                "runtime": {
                    "path": "node",
                    "version": args.node_version.removeprefix("v"),
                    "files": node_files,
                    "links": node_links,
                },
            },
        },
    }
    if dependency_inventories:
        project["dependencies"] = {
            name: {
                "kind": name,
                "version": "v1",
                "runtime": {
                    "path": name,
                    "version": "v1",
                    "files": files,
                    "links": links,
                },
            }
            for name, (files, links, _total) in dependency_inventories.items()
        }
    descriptor = {
        "format_version": 2,
        "projects": {str(args.project_id): project},
        "gitlab_mcp": {
            "path": "gitlab",
            "version": args.gitlab_mcp_version,
            "files": mcp_files,
            "links": mcp_links,
        },
    }
    descriptor_path = output / "runtime.json"
    descriptor_path.write_text(json.dumps(descriptor, sort_keys=True))
    descriptor_path.chmod(0o600)
    report = {
        "prepared_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "project_id": args.project_id,
        "project_path": args.project_path,
        "go_version": args.go_version,
        "node_version": args.node_version,
        "gitlab_mcp_version": args.gitlab_mcp_version,
        "descriptor_sha256": sha256_file(descriptor_path),
        "bundles": {
            "go": {"files": len(go_files), "links": len(go_links), "bytes": go_total},
            "node": {"files": len(node_files), "links": len(node_links), "bytes": node_total},
            "gitlab": {"files": len(mcp_files), "links": len(mcp_links), "bytes": mcp_total},
        },
        "dependencies": {
            name: {"files": len(files), "links": len(links), "bytes": total}
            for name, (files, links, total) in dependency_inventories.items()
        },
    }
    (output / "prepared.json").write_text(json.dumps(report, indent=2, sort_keys=True))
    (output / "prepared.json").chmod(0o600)
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
