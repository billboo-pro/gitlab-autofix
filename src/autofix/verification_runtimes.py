"""Prepared, project-bound execution tools; never grant authority, install or contact a provider."""

import hashlib
import json
import logging
import os
import re
import shlex
import shutil
import stat
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

log = logging.getLogger(__name__)

MAX_DESCRIPTOR = 64 * 1024**2
MAX_FILES = 65536
MAX_BYTES = 256 * 1024**2
MAX_DEPENDENCY_FILES = 262144
MAX_DEPENDENCY_BYTES = 2048 * 1024**2
DEPENDENCY_KINDS = {"go-modules", "node-modules"}
DEPENDENCY_VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
HASH = re.compile(r"^[a-f0-9]{64}$")
MARKER = re.compile(r"^autofix-[a-f0-9]{32}$")


class VerificationRuntimeError(RuntimeError):
    pass


TOOLCHAIN_VERSIONS = {
    "go": re.compile(r"1\.(?:25|26)\.[0-9]+"),
    "node": re.compile(r"22\.[0-9]+\.[0-9]+"),
    "python": re.compile(r"3\.12\.[0-9]+"),
}
TOOLCHAIN_ENTRIES = {"go": "bin/go", "node": "bin/node", "python": "bin/python3"}
TOOLCHAIN_FIELDS = {
    "version",
    "lock_sha256",
    "config_sha256",
    "lock_file",
    "config_file",
    "offline_cache",
    "network_allowlist",
    "runtime",
}
TOOLCHAIN_OPTIONAL_FIELDS = {"allowed_lock_sha256", "allowed_config_sha256"}
TOOLCHAIN_ENTRY_NAMES = {"go": "go", "node": "node", "python": "python3"}


def _private_bytes(path):
    path = Path(path)
    try:
        if not path.is_absolute() or ".." in path.parts:
            raise VerificationRuntimeError("Unsafe prepared execution-runtime path")
        if any(parent.is_symlink() for parent in (path, *path.parents)):
            raise VerificationRuntimeError("Prepared execution-runtime links are not allowed")
        info = path.lstat()
        parent = path.parent.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
            or info.st_nlink != 1
            or info.st_size > MAX_DESCRIPTOR
            or not stat.S_ISDIR(parent.st_mode)
            or parent.st_uid != os.getuid()
            or parent.st_mode & 0o077
        ):
            raise VerificationRuntimeError("Prepared execution-runtime file must be private")
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(descriptor, "rb") as source:
            opened = os.fstat(source.fileno())
            if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                raise VerificationRuntimeError("Prepared execution-runtime file changed")
            content = source.read(MAX_DESCRIPTOR + 1)
        if len(content) > MAX_DESCRIPTOR:
            raise VerificationRuntimeError("Prepared execution-runtime file is too large")
        return content
    except OSError as error:
        raise VerificationRuntimeError("Prepared execution-runtime file is unavailable") from error


def runtime_identity(path):
    """Opaque content identity for held construction; no preparation or activation implied."""
    try:
        return hashlib.sha256(_private_bytes(path)).hexdigest()
    except VerificationRuntimeError:
        return None


def _unique(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise VerificationRuntimeError("Duplicate prepared execution-runtime field")
        result[name] = value
    return result


def _relative(name):
    if not isinstance(name, str) or not name or "\\" in name:
        raise VerificationRuntimeError("Unsafe prepared runtime member")
    path = Path(name)
    if path.is_absolute() or ".." in path.parts or path.as_posix() != name:
        raise VerificationRuntimeError("Unsafe prepared runtime member")
    return path


def _hash(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _dependencies(package, root, seen=None):
    seen = set() if seen is None else seen
    package = package.resolve()
    if package in seen:
        return
    seen.add(package)
    metadata = json.loads((package / "package.json").read_text())
    dependencies = metadata.get("dependencies", {})
    if not isinstance(dependencies, dict):
        raise VerificationRuntimeError("Invalid prepared runtime dependency metadata")
    for name in dependencies:
        _relative(name)
        selected = None
        for parent in (package, *package.parents):
            if not parent.is_relative_to(root):
                break
            candidate = parent / "node_modules" / name
            if (candidate / "package.json").is_file() and candidate.resolve().is_relative_to(root):
                selected = candidate
                break
        if selected is None:
            raise VerificationRuntimeError("Prepared runtime dependency is missing")
        _dependencies(selected, root, seen)


class _Bundle:
    def __init__(self, parent, descriptor, kind):
        if not isinstance(descriptor, dict) or set(descriptor) != {
            "path",
            "version",
            "files",
            "links",
        }:
            raise VerificationRuntimeError("Invalid prepared runtime bundle")
        name = descriptor["path"]
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", name):
            raise VerificationRuntimeError("Prepared runtime bundle must be a sibling directory")
        self.root = parent / name
        self.kind = kind
        self.version = descriptor["version"]
        self.max_files = MAX_DEPENDENCY_FILES if kind in DEPENDENCY_KINDS else MAX_FILES
        self.max_bytes = MAX_DEPENDENCY_BYTES if kind in DEPENDENCY_KINDS else MAX_BYTES
        if kind in TOOLCHAIN_VERSIONS:
            supported = isinstance(self.version, str) and bool(
                TOOLCHAIN_VERSIONS[kind].fullmatch(self.version)
            )
        elif kind in DEPENDENCY_KINDS:
            supported = isinstance(self.version, str) and bool(
                DEPENDENCY_VERSION.fullmatch(self.version)
            )
        elif kind == "unit":
            supported = isinstance(self.version, str) and bool(
                re.fullmatch(r"3\.2\.[0-9]+", self.version)
            )
        else:
            supported = self.version == "2.3.7"
        if not supported:
            raise VerificationRuntimeError("Unsupported prepared runtime version")
        self.files, self.links = descriptor["files"], descriptor["links"]
        if (
            not isinstance(self.files, dict)
            or not self.files
            or not isinstance(self.links, dict)
            or len(self.files) + len(self.links) > self.max_files
            or set(self.files) & set(self.links)
        ):
            raise VerificationRuntimeError("Invalid prepared runtime inventory")
        for name, value in self.files.items():
            _relative(name)
            if not isinstance(value, str) or not HASH.fullmatch(value):
                raise VerificationRuntimeError("Invalid prepared runtime file digest")
        for name, target in self.links.items():
            _relative(name)
            if not isinstance(target, str) or Path(target).is_absolute() or "\\" in target:
                raise VerificationRuntimeError("Unsafe prepared runtime link")

    def verify(self, root=None):
        root = self.root if root is None else root
        try:
            info = root.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise VerificationRuntimeError("Prepared runtime directory must be private")
            observed_files, observed_links, total = {}, {}, 0
            for path in root.rglob("*"):
                name = path.relative_to(root).as_posix()
                info = path.lstat()
                if info.st_uid != os.getuid():
                    raise VerificationRuntimeError("Prepared runtime owner differs")
                if stat.S_ISLNK(info.st_mode):
                    target = os.readlink(path)
                    if Path(target).is_absolute() or not path.resolve().is_relative_to(root):
                        raise VerificationRuntimeError("Prepared runtime link escapes its bundle")
                    observed_links[name] = target
                elif stat.S_ISDIR(info.st_mode):
                    if info.st_mode & 0o077:
                        raise VerificationRuntimeError("Prepared runtime directory must be private")
                elif stat.S_ISREG(info.st_mode):
                    total += info.st_size
                    if info.st_mode & 0o077 or info.st_nlink != 1 or total > self.max_bytes:
                        raise VerificationRuntimeError("Unsafe prepared runtime file")
                    observed_files[name] = _hash(path)
                else:
                    raise VerificationRuntimeError("Unsupported prepared runtime file type")
            if observed_files != self.files or observed_links != self.links:
                raise VerificationRuntimeError("Prepared runtime bytes or inventory changed")
            if self.kind in DEPENDENCY_KINDS:
                return
            if self.kind in TOOLCHAIN_ENTRIES:
                if not (root / TOOLCHAIN_ENTRIES[self.kind]).is_file():
                    raise VerificationRuntimeError("Prepared toolchain entry is missing")
                return
            package = (
                root / "node_modules/vitest"
                if self.kind == "unit"
                else root / "node_modules/@zereight/mcp-gitlab"
            )
            metadata = json.loads((package / "package.json").read_text())
            expected = "vitest" if self.kind == "unit" else "@zereight/mcp-gitlab"
            entry = package / ("vitest.mjs" if self.kind == "unit" else "build/index.js")
            if (
                metadata.get("name") != expected
                or metadata.get("version") != self.version
                or not entry.is_file()
            ):
                raise VerificationRuntimeError("Prepared runtime entry/version differs")
            _dependencies(package, root)
        except (OSError, ValueError, RuntimeError) as error:
            if isinstance(error, VerificationRuntimeError):
                raise
            raise VerificationRuntimeError("Prepared runtime bundle is unavailable") from error

    def materialize(self, destination):
        self.verify()
        destination.mkdir(parents=True, mode=0o700)
        for name in self.files:
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            shutil.copyfile(self.root / name, target)
            executable = (self.root / name).stat().st_mode & 0o111
            target.chmod(0o500 if executable else 0o400)
        for name, target in self.links.items():
            link = destination / name
            link.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            link.symlink_to(target)
        for path in destination.rglob("*"):
            if path.is_dir() and not path.is_symlink():
                path.chmod(0o700)
        self.verify(destination)
        return destination


class _Toolchain:
    """One pinned toolchain bundle with an offline cache and preparation allowlist."""

    def __init__(self, parent, name, descriptor):
        if name not in TOOLCHAIN_VERSIONS:
            raise VerificationRuntimeError("Unsupported prepared toolchain")
        if not isinstance(descriptor, dict) or not (
            TOOLCHAIN_FIELDS <= set(descriptor) <= TOOLCHAIN_FIELDS | TOOLCHAIN_OPTIONAL_FIELDS
        ):
            raise VerificationRuntimeError("Invalid prepared toolchain descriptor")
        if not isinstance(descriptor["version"], str) or not TOOLCHAIN_VERSIONS[name].fullmatch(
            descriptor["version"]
        ):
            raise VerificationRuntimeError("Unsupported prepared toolchain version")
        for field in ("lock_sha256", "config_sha256"):
            if not isinstance(descriptor[field], str) or not HASH.fullmatch(descriptor[field]):
                raise VerificationRuntimeError("Invalid prepared toolchain input digest")
        extra_digests: dict[str, tuple[str, ...]] = {}
        for opt_field in ("allowed_lock_sha256", "allowed_config_sha256"):
            raw_extra = descriptor.get(opt_field)
            if raw_extra is None:
                extra_digests[opt_field] = ()
            else:
                if (
                    not isinstance(raw_extra, list)
                    or not 1 <= len(raw_extra) <= 16
                    or any(
                        not isinstance(item, str) or not HASH.fullmatch(item)
                        for item in raw_extra
                    )
                    or len(set(raw_extra)) != len(raw_extra)
                ):
                    raise VerificationRuntimeError("Invalid prepared toolchain input digest list")
                extra_digests[opt_field] = tuple(raw_extra)
        inputs = (descriptor["lock_file"], descriptor["config_file"])
        if (
            not all(isinstance(value, str) and value for value in inputs)
            or inputs[0] == inputs[1]
        ):
            raise VerificationRuntimeError("Prepared toolchain input names are unsupported")
        for value in inputs:
            if _relative(value).as_posix() != value:
                raise VerificationRuntimeError("Prepared toolchain input path is not canonical")
        lock_file, config_file = inputs
        cache = descriptor["offline_cache"]
        if not isinstance(cache, str) or not cache:
            raise VerificationRuntimeError("Prepared toolchain requires an offline cache")
        _relative(cache)
        allowlist = descriptor["network_allowlist"]
        if (
            not isinstance(allowlist, list)
            or len(allowlist) > 16
            or any(
                not isinstance(host, str)
                or not re.fullmatch(
                    r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?", host
                )
                for host in allowlist
            )
            or len(set(allowlist)) != len(allowlist)
        ):
            raise VerificationRuntimeError("Prepared toolchain network allowlist is invalid")
        self.name = name
        self.version = descriptor["version"]
        self.lock_sha256 = descriptor["lock_sha256"]
        self.config_sha256 = descriptor["config_sha256"]
        self.allowed_lock_sha256 = frozenset(
            {self.lock_sha256, *extra_digests["allowed_lock_sha256"]}
        )
        self.allowed_config_sha256 = frozenset(
            {self.config_sha256, *extra_digests["allowed_config_sha256"]}
        )
        self.lock_file = inputs[0]
        self.config_file = inputs[1]
        self.offline_cache = cache
        self.network_allowlist = tuple(allowlist)
        self.bundle = _Bundle(parent, descriptor["runtime"], name)
        if not self.bundle.files or not any(
            path == cache or path.startswith(cache.rstrip("/") + "/")
            for path in self.bundle.files
        ):
            raise VerificationRuntimeError("Prepared toolchain offline cache is not inventoried")

    def verify(self):
        self.bundle.verify()

    @property
    def evidence(self):
        return {
            "toolchain": self.name,
            "version": self.version,
            "lock_sha256": self.lock_sha256,
            "config_sha256": self.config_sha256,
            "lock_file": self.lock_file,
            "config_file": self.config_file,
            "offline_cache": self.offline_cache,
            "network_allowlist": list(self.network_allowlist),
            "bundle_sha256": hashlib.sha256(
                json.dumps(self.bundle.files, sort_keys=True).encode()
            ).hexdigest(),
        }


class VerificationRuntimes:
    """Optional prepared tools; constructing this module never prepares state or makes requests."""

    def __init__(self, settings):
        self.settings = settings

    def _descriptor(self):
        content = _private_bytes(self.settings.execution_runtime_file)
        try:
            data = json.loads(content, object_pairs_hook=_unique)
            if (
                not isinstance(data, dict)
                or set(data) != {"format_version", "projects", "gitlab_mcp"}
                or type(data["format_version"]) is not int
                or data["format_version"] not in {1, 2}
                or not isinstance(data["projects"], dict)
                or not data["projects"]
            ):
                raise VerificationRuntimeError("Invalid prepared execution-runtime descriptor")
            for key, project in data["projects"].items():
                expected = {"lock_sha256", "config_sha256", "runtime"}
                if data["format_version"] == 2:
                    expected = {"lock_sha256", "config_sha256", "toolchains"}
                    if isinstance(project, dict) and "runtime" in project:
                        expected.add("runtime")
                    if isinstance(project, dict) and "dependencies" in project:
                        expected.add("dependencies")
                if (
                    not re.fullmatch(r"[1-9][0-9]{0,18}", key)
                    or int(key) not in self.settings.projects
                    or not isinstance(project, dict)
                    or set(project) != expected
                    or any(
                        not isinstance(project[name], str) or not HASH.fullmatch(project[name])
                        for name in ("lock_sha256", "config_sha256")
                    )
                ):
                    raise VerificationRuntimeError(
                        "Invalid or unconfigured prepared project runtime"
                    )
                if data["format_version"] == 2:
                    toolchains = project["toolchains"]
                    if (
                        not isinstance(toolchains, dict)
                        or not toolchains
                        or set(toolchains) - set(TOOLCHAIN_VERSIONS)
                    ):
                        raise VerificationRuntimeError(
                            "Invalid prepared project toolchain set"
                        )
                    dependencies = project.get("dependencies", {})
                    if dependencies and (
                        not isinstance(dependencies, dict)
                        or set(dependencies) - DEPENDENCY_KINDS
                        or any(
                            not isinstance(descriptor, dict)
                            or set(descriptor) != {"kind", "version", "runtime"}
                            or descriptor["kind"] != name
                            or not isinstance(descriptor["version"], str)
                            or not DEPENDENCY_VERSION.fullmatch(descriptor["version"])
                            for name, descriptor in dependencies.items()
                        )
                    ):
                        raise VerificationRuntimeError(
                            "Invalid prepared project dependency set"
                        )
            return data, content
        except (ValueError, TypeError, KeyError) as error:
            raise VerificationRuntimeError(
                "Invalid prepared execution-runtime descriptor"
            ) from error

    def validate(self):
        """Read-only preparation/evidence check; it creates no lease or activation."""
        if self.settings.execution_runtime_file is None:
            return None
        data, content = self._descriptor()
        parent = self.settings.execution_runtime_file.parent
        for project in data["projects"].values():
            if "runtime" in project:
                _Bundle(parent, project["runtime"], "unit").verify()
            for name, descriptor in project.get("toolchains", {}).items():
                _Toolchain(parent, name, descriptor).verify()
            for name, descriptor in project.get("dependencies", {}).items():
                _Bundle(parent, descriptor["runtime"], name).verify()
        _Bundle(parent, data["gitlab_mcp"], "gitlab").verify()
        return hashlib.sha256(content).hexdigest()

    def prepare(self, project, profile, workspace, marker):
        path = self.settings.execution_runtime_file
        if path is None:
            return None
        try:
            configured = self.settings.projects.get(project.id)
            if configured is None or (project.path, project.default_branch) != (
                configured.path,
                configured.default_branch,
            ):
                raise VerificationRuntimeError("Prepared runtime project identity differs")
            data, content = self._descriptor()
            selected = data["projects"].get(str(project.id))
            if selected is None:
                return None
            if not MARKER.fullmatch(marker):
                raise VerificationRuntimeError("Prepared runtime requires an owned run marker")
            workspace = Path(workspace)
            if workspace.is_symlink() or Path(path).is_relative_to(workspace):
                raise VerificationRuntimeError(
                    "Prepared runtime must be outside the agent workspace"
                )
            if not profile or not profile.checks:
                raise VerificationRuntimeError("Prepared runtime requires approved checks")
            unit_only = all(check.kind == "unit" for check in profile.checks)
            toolchain_only = all(
                check.kind in {"go-vet", "go-build", "go-test", "jest", "playwright"}
                for check in profile.checks
            )
            if not (unit_only or toolchain_only):
                raise VerificationRuntimeError(
                    "Prepared runtime supports approved unit/Go/Jest/Playwright checks only"
                )
            if unit_only:
                if "runtime" not in selected:
                    raise VerificationRuntimeError(
                        "Prepared unit runtime is missing from the descriptor"
                    )
                if (
                    _hash(workspace / "pnpm-lock.yaml") != selected["lock_sha256"]
                    or _hash(workspace / "vitest.config.ts") != selected["config_sha256"]
                ):
                    raise VerificationRuntimeError(
                        "Workspace lock/config differs from prepared runtime"
                    )
                unit = _Bundle(Path(path).parent, selected["runtime"], "unit")
                mcp = _Bundle(Path(path).parent, data["gitlab_mcp"], "gitlab")
                unit.verify()
                mcp.verify()
                parent = self.settings.state_dir / "runtime"
                info = parent.lstat()
                if (
                    not stat.S_ISDIR(info.st_mode)
                    or info.st_uid != os.getuid()
                    or info.st_mode & 0o077
                    or any(path.is_symlink() for path in (parent, *parent.parents))
                ):
                    raise VerificationRuntimeError("Prepared runtime state directory is unsafe")
                root = parent / (marker + "-execution")
                root.mkdir(mode=0o700)
                try:
                    agent = unit.materialize(root / "agent")
                    server = mcp.materialize(root / "gitlab")
                    (root / "tmp").mkdir(mode=0o700)
                    (root / "network-denials.jsonl").touch(mode=0o600)
                    (root / "empty-npmrc").touch(mode=0o600)
                    inode = _attach_modules(workspace, agent)
                    return VerificationLease(
                        path,
                        hashlib.sha256(content).hexdigest(),
                        unit,
                        mcp,
                        root,
                        workspace,
                        server,
                        inode,
                        marker,
                        profile.checks,
                        {
                            "pnpm-lock.yaml": selected["lock_sha256"],
                            "vitest.config.ts": selected["config_sha256"],
                        },
                    )
                except Exception:
                    _remove_execution_root(root)
                    raise
            if data["format_version"] != 2:
                raise VerificationRuntimeError(
                    "Prepared Go/Node toolchains require descriptor format_version 2"
                )
            needed = set()
            if any(check.kind.startswith("go-") for check in profile.checks):
                needed.add("go")
            if any(check.kind in {"jest", "playwright"} for check in profile.checks):
                needed.add("node")
            descriptors = selected.get("toolchains", {})
            if needed - set(descriptors):
                raise VerificationRuntimeError("Prepared toolchain coverage is missing")
            toolchains = {
                name: _Toolchain(Path(path).parent, name, descriptors[name])
                for name in sorted(needed)
            }
            observed_inputs: dict[str, str] = {}
            for toolchain in toolchains.values():
                observed_lock = _hash(workspace / toolchain.lock_file)
                observed_config = _hash(workspace / toolchain.config_file)
                mismatched = []
                if observed_lock not in toolchain.allowed_lock_sha256:
                    mismatched.append(toolchain.lock_file)
                if observed_config not in toolchain.allowed_config_sha256:
                    mismatched.append(toolchain.config_file)
                if mismatched:
                    raise VerificationRuntimeError(
                        "Workspace lock/config differs from the prepared toolchain ("
                        + ", ".join(mismatched)
                        + ")"
                    )
                observed_inputs[toolchain.lock_file] = observed_lock
                observed_inputs[toolchain.config_file] = observed_config
                toolchain.verify()
            dependencies = {
                name: _Bundle(Path(path).parent, descriptor["runtime"], name)
                for name, descriptor in selected.get("dependencies", {}).items()
            }
            for dependency in dependencies.values():
                dependency.verify()
            mcp = _Bundle(Path(path).parent, data["gitlab_mcp"], "gitlab")
            mcp.verify()
            parent = self.settings.state_dir / "runtime"
            info = parent.lstat()
            if (
                not stat.S_ISDIR(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_mode & 0o077
                or any(path.is_symlink() for path in (parent, *parent.parents))
            ):
                raise VerificationRuntimeError("Prepared runtime state directory is unsafe")
            root = parent / (marker + "-execution")
            root.mkdir(mode=0o700)
            try:
                materialized = {
                    name: toolchain.bundle.materialize(root / name)
                    for name, toolchain in toolchains.items()
                }
                dependency_roots = {
                    name: dependency.materialize(root / "deps" / name)
                    for name, dependency in dependencies.items()
                    if (name == "go-modules" and "go" in needed)
                    or (name == "node-modules" and "node" in needed)
                }
                node_directory = ""
                node_modules_inode = None
                if "node" in toolchains:
                    parent_path = PurePosixPath(toolchains["node"].config_file).parent
                    node_directory = "" if str(parent_path) == "." else str(parent_path)
                    if "node-modules" in dependency_roots:
                        target = workspace / node_directory if node_directory else workspace
                        node_modules_inode = _attach_modules(
                            target, dependency_roots["node-modules"]
                        )
                server = mcp.materialize(root / "gitlab")
                (root / "tmp").mkdir(mode=0o700)
                (root / "network-denials.jsonl").touch(mode=0o600)
                (root / "empty-npmrc").touch(mode=0o600)
                return VerificationLease(
                    path,
                    hashlib.sha256(content).hexdigest(),
                    None,
                    mcp,
                    root,
                    workspace,
                    server,
                    None,
                    marker,
                    profile.checks,
                    observed_inputs,
                    toolchains=toolchains,
                    toolchain_roots=materialized,
                    dependencies=dependencies,
                    dependency_roots=dependency_roots,
                    node_directory=node_directory,
                    node_modules_inode=node_modules_inode,
                )
            except Exception:
                _remove_execution_root(root)
                raise
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise VerificationRuntimeError(
                "Prepared execution runtime could not be prepared"
            ) from error


def _attach_modules(workspace, materialized):
    modules = workspace / "node_modules"
    modules.mkdir(mode=0o700)
    for package in (materialized / "node_modules").iterdir():
        if package.name.startswith("."):
            continue
        if package.name.startswith("@"):
            namespace = modules / package.name
            namespace.mkdir(mode=0o700)
            for child in package.iterdir():
                (namespace / child.name).symlink_to(child.resolve(), target_is_directory=True)
        else:
            (modules / package.name).symlink_to(package.resolve(), target_is_directory=True)
    return modules.stat().st_ino


def _make_writable_dir(path: Path, boundary: Path) -> None:
    if path != boundary and boundary not in path.parents:
        return
    try:
        info = path.lstat()
    except OSError:
        return
    if stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid():
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass


def _remove_execution_root(root: Path) -> None:
    root = Path(root)
    try:
        info = root.lstat()
    except FileNotFoundError:
        return
    except OSError:
        log.warning("Could not inspect execution runtime directory for cleanup: %s", root)
        return
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        log.warning("Refusing to remove non-owned execution runtime path: %s", root)
        return

    def _onexc(func, failed_path, exc):
        if isinstance(exc, FileNotFoundError):
            return
        if isinstance(exc, PermissionError) and func in (os.unlink, os.rmdir):
            target = Path(failed_path)
            _make_writable_dir(target.parent, root)
            _make_writable_dir(target, root)
            func(failed_path)
            return
        raise exc

    try:
        _make_writable_dir(root, root)
        shutil.rmtree(root, onexc=_onexc)
    except FileNotFoundError:
        return
    except OSError:
        try:
            for current, dirs, _files in os.walk(root, followlinks=False):
                current_path = Path(current)
                _make_writable_dir(current_path, root)
                for name in dirs:
                    _make_writable_dir(current_path / name, root)
            shutil.rmtree(root, onexc=_onexc)
        except FileNotFoundError:
            return
        except OSError:
            log.warning(
                "Could not fully remove execution runtime directory: %s", root, exc_info=True
            )


class VerificationLease:
    def __init__(
        self,
        descriptor,
        identity,
        unit,
        mcp,
        root,
        workspace,
        server,
        inode,
        marker,
        checks,
        workspace_inputs,
        *,
        toolchains=None,
        toolchain_roots=None,
        dependencies=None,
        dependency_roots=None,
        node_directory="",
        node_modules_inode=None,
    ):
        self.descriptor, self.identity = descriptor, identity
        self.unit, self.mcp = unit, mcp
        self.root, self.workspace, self.server = root, workspace, server
        self.inode, self.marker = inode, marker
        self.checks = {(check.kind, check.path) for check in checks}
        self.workspace_inputs = workspace_inputs
        self.toolchains = toolchains or {}
        self.toolchain_roots = toolchain_roots or {}
        self.dependencies = dependencies or {}
        self.dependency_roots = dependency_roots or {}
        self.node_directory = node_directory
        self.node_modules_inode = node_modules_inode
        self.node_modules_current_inode = node_modules_inode
        self.node_worker = None
        self.node_retained = None
        self.worker = None
        self.retained = None
        self.closed = False

    def _node_modules_path(self):
        base = self.workspace / self.node_directory if self.node_directory else self.workspace
        return base / "node_modules"

    def _ensure_node_worker(self):
        if self.node_modules_inode is None or self.node_worker is not None:
            return
        modules = self._node_modules_path()
        info = modules.lstat()
        git = self.workspace / ".git"
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_ino != self.node_modules_inode
            or git.is_symlink()
            or not git.is_dir()
        ):
            raise VerificationRuntimeError("Owned node dependency view was replaced")
        self.node_retained = git / (self.marker + "-agent-node-modules")
        if self.node_retained.exists():
            raise VerificationRuntimeError("Agent node dependency view has already been retained")
        dependency = self.dependencies.get("node-modules")
        if dependency is None:
            raise VerificationRuntimeError("Prepared node dependency bundle is missing")
        self.node_worker = dependency.materialize(self.root / "deps" / "node-modules-worker")
        modules.rename(self.node_retained)
        base = self.workspace / self.node_directory if self.node_directory else self.workspace
        self.node_modules_current_inode = _attach_modules(base, self.node_worker)

    def mcp_server(self):
        self.verify()
        self.mcp.verify(self.server)
        return {
            "command": [
                "node",
                str(self.server / "node_modules/@zereight/mcp-gitlab/build/index.js"),
            ],
            "environment": {
                "TMPDIR": str(self.root / "tmp"),
                "NODE_COMPILE_CACHE": str(self.root / "compile-cache"),
            },
        }

    def verify(self):
        if self.closed or runtime_identity(self.descriptor) != self.identity:
            raise VerificationRuntimeError("Prepared execution runtime changed or closed")
        try:
            if any(
                _hash(self.workspace / name) != value
                for name, value in self.workspace_inputs.items()
            ):
                raise VerificationRuntimeError("Workspace lock/config changed after preparation")
        except OSError as error:
            raise VerificationRuntimeError("Workspace lock/config is unavailable") from error
        if self.unit is not None:
            self.unit.verify()
        for name, toolchain in self.toolchains.items():
            toolchain.verify()
            if self.toolchain_roots.get(name) is not None:
                toolchain.bundle.verify(self.toolchain_roots[name])
        for name, dependency in self.dependencies.items():
            dependency.verify()
            if name != "node-modules" and self.dependency_roots.get(name) is not None:
                dependency.verify(self.dependency_roots[name])
        if self.node_worker is not None:
            self.dependencies["node-modules"].verify(self.node_worker)
        if self.node_modules_inode is not None:
            modules = self._node_modules_path()
            info = modules.lstat()
            if (
                not stat.S_ISDIR(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_ino != self.node_modules_current_inode
            ):
                raise VerificationRuntimeError("Node dependency view changed after preparation")
        self.mcp.verify()
        if self.worker is not None and self.unit is not None:
            self.unit.verify(self.worker)
        if (self.root / "network-denials.jsonl").stat().st_size:
            raise VerificationRuntimeError("Required check attempted unapproved network access")

    def _toolchain_environment(self):
        environment = {}
        path_entries = []
        if "go" in self.toolchains:
            go_root = self.toolchain_roots["go"]
            go_state = self.root / "go-state"
            go_state.mkdir(mode=0o700, exist_ok=True)
            path_entries.append(str(go_root / "bin"))
            environment.update(
                {
                    "GOROOT": str(go_root),
                    "GOPATH": str(go_state / "gopath"),
                    "GOCACHE": str(go_state / "gocache"),
                    "GOMODCACHE": str(
                        self.dependency_roots.get("go-modules")
                        or (go_state / "gomodcache")
                    ),
                    "GOPROXY": "off",
                    "GOFLAGS": "-mod=readonly",
                    "GOTOOLCHAIN": "local",
                }
            )
        if "node" in self.toolchains:
            path_entries.append(str(self.toolchain_roots["node"] / "bin"))
        if path_entries:
            base_path = os.environ.get("PATH", "")
            environment["PATH"] = ":".join(
                [*path_entries, *([base_path] if base_path else [])]
            )
        return environment

    def check_environment(self, *, heap_mb: int = 3072):
        self.verify()
        environment = {
            "NODE_OPTIONS": f"--max-old-space-size={heap_mb} --import="
            + str(Path(__file__).with_name("verification_network_guard.mjs")),
            "AUTOFIX_RUNTIME_NETWORK_LOG": str(self.root / "network-denials.jsonl"),
            "TMPDIR": str(self.root / "tmp"),
            "NODE_COMPILE_CACHE": str(self.root / "compile-cache"),
            "NPM_CONFIG_OFFLINE": "true",
            "COREPACK_ENABLE_NETWORK": "0",
        }
        environment.update(self._toolchain_environment())
        return environment

    def toolchain_directory(self, name):
        """Workspace-relative project directory declared by the toolchain config input."""
        self.verify()
        toolchain = self.toolchains.get(name)
        if toolchain is None:
            raise VerificationRuntimeError("Prepared toolchain is not available")
        parent = PurePosixPath(toolchain.config_file).parent
        return "" if str(parent) == "." else str(parent)

    def _toolchain_binary(self, check):
        if (check.kind, check.path) not in self.checks:
            raise VerificationRuntimeError("Check is outside the prepared runtime scope")
        if check.kind.startswith("go-") and "go" in self.toolchains:
            return [str(self.toolchain_roots["go"] / "bin/go")]
        if check.kind == "jest" and "node" in self.toolchains:
            return [str(self.toolchain_roots["node"] / "bin/jest")]
        if check.kind == "playwright" and "node" in self.toolchains:
            return [str(self.toolchain_roots["node"] / "bin/playwright")]
        raise VerificationRuntimeError("Check has no prepared toolchain command")

    def toolchain_command(self, check):
        self.verify()
        binary = self._toolchain_binary(check)
        if check.kind in {"jest", "playwright"} and "node" in self.toolchains:
            self._ensure_node_worker()
        return binary

    def model_environment(self):
        self.verify()
        environment = {
            "TMPDIR": str(self.root / "tmp"),
            "NODE_COMPILE_CACHE": str(self.root / "compile-cache"),
            "NPM_CONFIG_CACHE": str(self.root / "npm-cache"),
            "NPM_CONFIG_USERCONFIG": str(self.root / "empty-npmrc"),
            "NPM_CONFIG_GLOBALCONFIG": str(self.root / "empty-npmrc"),
            "NPM_CONFIG_OFFLINE": "true",
            "COREPACK_ENABLE_NETWORK": "0",
        }
        environment.update(self._toolchain_environment())
        return environment

    @property
    def instructions(self):
        if self.toolchains:
            self.verify()
            commands = []
            node_directory = ""
            if "node" in self.toolchains:
                node_directory = self.toolchain_directory("node")

            def node_command(kind, path, *arguments):
                selected = self._toolchain_binary(SimpleNamespace(kind=kind, path=path))
                # model_environment() prepends the prepared toolchain bin directories to PATH.
                # Using bare executable names keeps private state_dir paths out of agent shell
                # commands so OpenCode's state_dir shell-deny boundary stays strict.
                executable = Path(selected[0]).name
                relative = (
                    PurePosixPath(path).relative_to(node_directory).as_posix()
                    if node_directory
                    else path
                )
                return (
                    "(cd "
                    + (node_directory or ".")
                    + " && "
                    + " ".join([executable, *arguments, "./" + relative])
                    + ")"
                )

            for kind, path in sorted(self.checks):
                if kind.startswith("go-"):
                    selected = self._toolchain_binary(SimpleNamespace(kind=kind, path=path))
                    executable = Path(selected[0]).name
                    operation = {
                        "go-vet": "vet",
                        "go-build": "build",
                        "go-test": "test -json",
                    }[kind]
                    command = " ".join([executable, operation, "./..."])
                    commands.append("(cd " + path + " && " + command + ")")
                elif kind == "jest":
                    commands.append(
                        node_command(kind, path, "--ci", "--runTestsByPath")
                    )
                elif kind == "playwright":
                    commands.append(node_command(kind, path, "test"))
            return (
                "The app supplied prepared verification toolchains on PATH (go, jest, playwright). "
                "Do not install dependencies or bootstrap package managers. No check pass is "
                "preclaimed. Use only the approved focused commands from the clone root: "
                + "; ".join(commands)
                + ". The worker independently reruns required checks with a fresh owned "
                "runtime after agent teardown."
            )
        commands = "; ".join(
            "node node_modules/vitest/vitest.mjs run "
            + shlex.quote("./" + path)
            + " --pool=forks --poolOptions.forks.singleFork --no-file-parallelism"
            " --maxWorkers=1 --minWorkers=1"
            for _, path in sorted(self.checks)
        )
        return (
            "The app supplied prepared verification tools. Do not install dependencies or "
            "bootstrap pnpm/npm/npx. No check pass is preclaimed. Use only the approved "
            "focused commands from the clone root: " + commands + ". The worker independently "
            "reruns required checks with a fresh owned runtime after agent teardown."
        )

    def unit_command(self, check):
        self.verify()
        if (check.kind, check.path) not in self.checks or check.kind != "unit":
            raise VerificationRuntimeError("Check is outside the prepared runtime scope")
        if self.worker is None:
            modules = self.workspace / "node_modules"
            info = modules.lstat()
            git = self.workspace / ".git"
            if (
                not stat.S_ISDIR(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_ino != self.inode
                or git.is_symlink()
                or not git.is_dir()
            ):
                raise VerificationRuntimeError("Owned agent runtime view was replaced")
            self.retained = git / (self.marker + "-agent-node-modules")
            if self.retained.exists():
                raise VerificationRuntimeError("Agent runtime view has already been retained")
            self.worker = self.unit.materialize(self.root / "worker")
            modules.rename(self.retained)
            _attach_modules(self.workspace, self.worker)
        return ["node", str(self.worker / "node_modules/vitest/vitest.mjs")]

    @property
    def evidence(self):
        evidence = {
            "descriptor_sha256": self.identity,
            "vitest_version": self.unit.version if self.unit is not None else None,
            "mcp_version": self.mcp.version,
            "retained_agent_view": str(self.retained) if self.retained else None,
            "fresh_worker_view": self.worker is not None,
        }
        if self.toolchains:
            evidence["toolchains"] = {
                name: toolchain.evidence for name, toolchain in self.toolchains.items()
            }
            evidence["network_policy"] = "deny_all_during_verification"
        if self.dependencies:
            evidence["dependencies"] = {
                name: {
                    "version": dependency.version,
                    "files": len(dependency.files),
                    "links": len(dependency.links),
                    "materialized": name in self.dependency_roots,
                }
                for name, dependency in self.dependencies.items()
            }
            evidence["node_modules_attached"] = self.node_modules_inode is not None
        return evidence

    def close(self):
        self.closed = True
        _remove_execution_root(self.root)
