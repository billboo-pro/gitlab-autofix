"""Prepared, project-bound execution tools; never grant authority, install or contact a provider."""

import hashlib
import json
import os
import re
import shlex
import shutil
import stat
from pathlib import Path

MAX_DESCRIPTOR = 8 * 1024**2
MAX_FILES = 65536
MAX_BYTES = 256 * 1024**2
HASH = re.compile(r"^[a-f0-9]{64}$")
MARKER = re.compile(r"^autofix-[a-f0-9]{32}$")


class VerificationRuntimeError(RuntimeError):
    pass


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
        supported = (
            isinstance(self.version, str) and re.fullmatch(r"3\.2\.[0-9]+", self.version)
            if kind == "unit"
            else self.version == "2.3.7"
        )
        if not supported:
            raise VerificationRuntimeError("Unsupported prepared runtime version")
        self.files, self.links = descriptor["files"], descriptor["links"]
        if (
            not isinstance(self.files, dict)
            or not self.files
            or not isinstance(self.links, dict)
            or len(self.files) + len(self.links) > MAX_FILES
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
                    if info.st_mode & 0o077 or info.st_nlink != 1 or total > MAX_BYTES:
                        raise VerificationRuntimeError("Unsafe prepared runtime file")
                    observed_files[name] = _hash(path)
                else:
                    raise VerificationRuntimeError("Unsupported prepared runtime file type")
            if observed_files != self.files or observed_links != self.links:
                raise VerificationRuntimeError("Prepared runtime bytes or inventory changed")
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
                or data["format_version"] != 1
                or not isinstance(data["projects"], dict)
                or not data["projects"]
            ):
                raise VerificationRuntimeError("Invalid prepared execution-runtime descriptor")
            for key, project in data["projects"].items():
                if (
                    not re.fullmatch(r"[1-9][0-9]{0,18}", key)
                    or int(key) not in self.settings.projects
                    or not isinstance(project, dict)
                    or set(project) != {"lock_sha256", "config_sha256", "runtime"}
                    or any(
                        not isinstance(project[name], str) or not HASH.fullmatch(project[name])
                        for name in ("lock_sha256", "config_sha256")
                    )
                ):
                    raise VerificationRuntimeError(
                        "Invalid or unconfigured prepared project runtime"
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
            _Bundle(parent, project["runtime"], "unit").verify()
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
            selected = data["projects"][str(project.id)]
            if not MARKER.fullmatch(marker):
                raise VerificationRuntimeError("Prepared runtime requires an owned run marker")
            workspace = Path(workspace)
            if workspace.is_symlink() or Path(path).is_relative_to(workspace):
                raise VerificationRuntimeError(
                    "Prepared runtime must be outside the agent workspace"
                )
            if (
                not profile
                or not profile.checks
                or any(check.kind != "unit" for check in profile.checks)
            ):
                raise VerificationRuntimeError(
                    "Prepared runtime supports approved unit checks only"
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
    ):
        self.descriptor, self.identity = descriptor, identity
        self.unit, self.mcp = unit, mcp
        self.root, self.workspace, self.server = root, workspace, server
        self.inode, self.marker = inode, marker
        self.checks = {(check.kind, check.path) for check in checks}
        self.workspace_inputs = workspace_inputs
        self.worker = None
        self.retained = None
        self.closed = False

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
        self.unit.verify()
        self.mcp.verify()
        if self.worker is not None:
            self.unit.verify(self.worker)
            if (self.root / "network-denials.jsonl").stat().st_size:
                raise VerificationRuntimeError("Required check attempted unapproved network access")

    def check_environment(self, *, heap_mb: int = 3072):
        self.verify()
        return {
            "NODE_OPTIONS": f"--max-old-space-size={heap_mb} --import="
            + str(Path(__file__).with_name("verification_network_guard.mjs")),
            "AUTOFIX_RUNTIME_NETWORK_LOG": str(self.root / "network-denials.jsonl"),
            "TMPDIR": str(self.root / "tmp"),
            "NODE_COMPILE_CACHE": str(self.root / "compile-cache"),
            "NPM_CONFIG_OFFLINE": "true",
            "COREPACK_ENABLE_NETWORK": "0",
        }

    def model_environment(self):
        self.verify()
        return {
            "TMPDIR": str(self.root / "tmp"),
            "NODE_COMPILE_CACHE": str(self.root / "compile-cache"),
            "NPM_CONFIG_CACHE": str(self.root / "npm-cache"),
            "NPM_CONFIG_USERCONFIG": str(self.root / "empty-npmrc"),
            "NPM_CONFIG_GLOBALCONFIG": str(self.root / "empty-npmrc"),
            "NPM_CONFIG_OFFLINE": "true",
            "COREPACK_ENABLE_NETWORK": "0",
        }

    @property
    def instructions(self):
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
        return {
            "descriptor_sha256": self.identity,
            "vitest_version": self.unit.version,
            "mcp_version": self.mcp.version,
            "retained_agent_view": str(self.retained) if self.retained else None,
            "fresh_worker_view": self.worker is not None,
        }

    def close(self):
        self.closed = True
