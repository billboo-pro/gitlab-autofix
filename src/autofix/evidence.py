"""Private file primitives for registered evidence; never a directory-serving interface."""

import json
import os
import re
import stat
import struct
import zlib
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from autofix.monitoring_types import display_text

MEDIA = {
    "execution_log": "text/plain",
    "check_log": "text/plain",
    "check_result": "application/json",
    "browser_failure_screenshot": "image/png",
}
EXTENSIONS = {"text/plain": "txt", "application/json": "json", "image/png": "png"}
MAX_ARTIFACT_BYTES = 8 * 1024 * 1024
SENSITIVE_KEYS = re.compile(
    r"password|secret|token|credential|authorization|cookie|environment", re.I
)
OWNED_NAME = re.compile(r"job-[1-9][0-9]*/[a-f0-9-]{36}\.(?:txt|json|png)")


@dataclass(frozen=True)
class ArtifactContent:
    content: bytes
    media_type: str
    filename: str


@contextmanager
def directory_fd(path):
    """Walk every ancestor without following symlinks, pinning directory identities."""
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts:
        raise OSError("Private evidence directory must be absolute")
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parts[1:]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise OSError("Evidence directories must be private and locally owned")
        yield fd
    finally:
        os.close(fd)


def ensure_directory(parent, name):
    with directory_fd(parent) as fd:
        try:
            os.mkdir(name, mode=0o700, dir_fd=fd)
        except FileExistsError:
            pass
    path = Path(parent) / name
    with directory_fd(path):
        pass
    return path


def write_owned(root, relative, content):
    if not OWNED_NAME.fullmatch(relative):
        raise OSError("Invalid registered evidence name")
    parent, filename = relative.split("/")
    directory = ensure_directory(root, parent)
    with directory_fd(directory) as fd:
        target = os.open(
            filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd
        )
        with os.fdopen(target, "wb") as file:
            file.write(content)


def append_owned(root, relative, job_id, content):
    if not OWNED_NAME.fullmatch(relative) or not relative.startswith(f"job-{job_id}/"):
        raise OSError("Invalid evidence ownership")
    parent, filename = relative.split("/")
    with directory_fd(Path(root) / parent) as fd:
        target = os.open(
            filename, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd
        )
    with os.fdopen(target, "ab") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & 0o077:
            raise OSError("Evidence must be a private, unlinked regular file")
        file.write(content)


def allowed_source(job_id, relative, role=None):
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts or len(path.parts) > 16:
        return False
    if role is None and re.fullmatch(
        rf"logs/job-{job_id}-(?:[a-f0-9]{{8}}|dry-run)\.log", relative
    ):
        return True
    if role is None and re.fullmatch(r"logs/autofix-[a-f0-9]{32}-mcp-preflight\.log", relative):
        return True
    prefix = rf"check-evidence/job-{job_id}-[a-f0-9]{{32}}/"
    choices = {
        "check_log": r"command-[1-9][0-9]*\.log",
        "check_result": r"(?:vitest-[1-9][0-9]*\.json|browser-[1-9][0-9]*/playwright\.json)",
        "browser_failure_screenshot": r"browser-[1-9][0-9]*/browser-artifacts/.+\.png",
    }
    if role is None:
        return any(re.fullmatch(prefix + rule, relative) for rule in choices.values()) or bool(
            re.fullmatch(
                prefix
                + r"(?:summary\.json|browser-[1-9][0-9]*/browser-(?:summary\.json|secrets\.jsonl))",
                relative,
            )
        )
    return role in choices and bool(re.fullmatch(prefix + choices[role], relative))


def read_source(root, relative):
    """Read a caller-whitelisted producer file, pinning all directories and the inode."""
    path = Path(relative)
    with directory_fd(root) as root_fd:
        fd = os.dup(root_fd)
        try:
            for part in path.parts[:-1]:
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd)
                fd = child
                if os.fstat(fd).st_uid != os.getuid():
                    raise OSError("Source directories must be locally owned")
            source = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            with os.fdopen(source, "rb") as file:
                info = os.fstat(file.fileno())
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_nlink != 1
                    or info.st_uid != os.getuid()
                    or info.st_size > MAX_ARTIFACT_BYTES
                ):
                    raise OSError("Source must be a bounded, owned regular file")
                os.fchmod(file.fileno(), 0o600)
                return file.read(MAX_ARTIFACT_BYTES + 1)
        finally:
            os.close(fd)


@contextmanager
def open_owned(root, relative, job_id):
    if not OWNED_NAME.fullmatch(relative) or not relative.startswith(f"job-{job_id}/"):
        raise OSError("Invalid evidence ownership")
    parent, filename = relative.split("/")
    with directory_fd(Path(root) / parent) as fd:
        target = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    with os.fdopen(target, "rb") as file:
        info = os.fstat(file.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            raise OSError("Evidence must be a private, owned, unlinked regular file")
        yield file


def sanitize(content, media_type, settings, secrets=()):
    if len(content) > MAX_ARTIFACT_BYTES:
        return None
    if media_type == "text/plain":
        return display_text(
            content.decode("utf-8", "replace"), settings, MAX_ARTIFACT_BYTES, secrets
        ).encode()
    if media_type == "application/json":

        def clean(value, depth=0):
            if depth > 16:
                return "[withheld nesting]"
            if isinstance(value, dict):
                return {
                    display_text(key, settings, 256, secrets): "[redacted]"
                    if SENSITIVE_KEYS.search(key)
                    else clean(item, depth + 1)
                    for key, item in list(value.items())[:1000]
                }
            if isinstance(value, list):
                return [clean(item, depth + 1) for item in value[:1000]]
            if isinstance(value, str):
                if value.startswith("/") and not value.startswith("/api/"):
                    return "[private path]"
                return display_text(value, settings, 65536, secrets)
            return value

        try:
            return json.dumps(
                clean(json.loads(content)), ensure_ascii=False, allow_nan=False
            ).encode()
        except (ValueError, TypeError, RecursionError):
            return None
    return content if media_type == "image/png" and valid_png(content) else None


def valid_png(content):
    if not content.startswith(b"\x89PNG\r\n\x1a\n"):
        return False
    offset, header, image = 8, False, False
    while offset + 12 <= len(content):
        size = struct.unpack(">I", content[offset : offset + 4])[0]
        kind = content[offset + 4 : offset + 8]
        end = offset + 12 + size
        if end > len(content) or not re.fullmatch(b"[A-Za-z]{4}", kind):
            return False
        data = content[offset + 8 : end - 4]
        if zlib.crc32(kind + data) != struct.unpack(">I", content[end - 4 : end])[0]:
            return False
        if kind == b"IHDR":
            if header or offset != 8 or size != 13:
                return False
            width, height, bits, color, compression, filtering, interlace = struct.unpack(
                ">IIBBBBB", data
            )
            depths = {0: {1, 2, 4, 8, 16}, 2: {8, 16}, 3: {1, 2, 4, 8}, 4: {8, 16}, 6: {8, 16}}
            if (
                not 1 <= width <= 8192
                or not 1 <= height <= 8192
                or width * height > 16_000_000
                or bits not in depths.get(color, set())
                or compression
                or filtering
                or interlace not in {0, 1}
            ):
                return False
            header = True
        elif not header or kind in {b"acTL", b"fcTL", b"fdAT"}:
            return False
        elif kind == b"IDAT":
            image = True
        elif kind == b"IEND":
            return image and size == 0 and end == len(content)
        offset = end
    return False
