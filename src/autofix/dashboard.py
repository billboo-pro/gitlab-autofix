"""Identified dashboard bundle adapter; no listener or automation ownership here."""

import hashlib
import json
import os
import re
import stat
import uuid
from contextlib import contextmanager
from html.parser import HTMLParser
from pathlib import Path

from flask import Flask, jsonify, request
from werkzeug.exceptions import HTTPException

from autofix.config import ConfigError
from autofix.monitoring_app import request_audience
from autofix.monitoring_types import APIError

MEDIA = {
    ".html": "text/html",
    ".js": "text/javascript",
    ".css": "text/css",
    ".json": "application/json",
}
MAX_MANIFEST_BYTES = 256 * 1024
MAX_ASSET_BYTES = 8 * 1024 * 1024
MAX_BUNDLE_BYTES = 32 * 1024 * 1024
PAGE_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self' blob:; font-src 'self'; base-uri 'none'; object-src 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)
IDENTITY_FIELDS = (
    "format_version",
    "app",
    "adapter",
    "package_version",
    "build_mode",
    "source_sha256",
    "contract_sha256",
    "node_version",
    "allowed_browser_origins",
)


def _owned(info):
    return info.st_uid == os.getuid() and not info.st_mode & 0o022


@contextmanager
def _directory(folder):
    if not folder.is_absolute() or ".." in folder.parts:
        raise ConfigError("Dashboard bundle directory must be absolute without parent traversal")
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in folder.parts[1:]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        if not _owned(os.fstat(fd)):
            raise ConfigError(
                "Dashboard bundle directory must be locally owned and not shared-writable"
            )
        yield fd
    finally:
        os.close(fd)


def _read_file(root_fd, relative, limit):
    fd = os.dup(root_fd)
    try:
        parts = relative.split("/")
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
            if not _owned(os.fstat(fd)):
                raise ConfigError(
                    "Dashboard bundle directories must be locally owned and not shared-writable"
                )
        target = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(target, "rb") as file:
            info = os.fstat(file.fileno())
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or not _owned(info)
                or info.st_size > limit
            ):
                raise ConfigError(
                    "Dashboard bundle files must be bounded, owned, single-linked regular files"
                )
            content = file.read(limit + 1)
            if len(content) > limit:
                raise ConfigError("Dashboard bundle file exceeded its size limit while reading")
            return content
    finally:
        os.close(fd)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate manifest field")
        result[key] = value
    return result


def _validate_identity(manifest):
    if not isinstance(manifest, dict) or set(manifest) != set(IDENTITY_FIELDS) | {
        "build_id",
        "files",
    }:
        raise ConfigError("Dashboard bundle metadata fields are invalid")
    if (
        type(manifest["format_version"]) is not int
        or manifest["format_version"] != 1
        or manifest["app"] != "gitlab-autofix-monitoring"
        or manifest["adapter"] != "backend"
        or manifest["build_mode"] == "fixtures"
    ):
        raise ConfigError("Dashboard bundle must be an identified format-1 backend build")
    patterns = {
        "package_version": r"[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?",
        "build_mode": r"[A-Za-z0-9][A-Za-z0-9_-]*",
        "node_version": r"v[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?",
        "source_sha256": r"[a-f0-9]{64}",
        "contract_sha256": r"[a-f0-9]{64}",
    }
    for name, pattern in patterns.items():
        value = manifest[name]
        if (
            not isinstance(value, str)
            or not 1 <= len(value) <= 128
            or not re.fullmatch(pattern, value)
        ):
            raise ConfigError("Dashboard bundle identity fields are invalid")
    contract = Path(__file__).with_name("monitoring-openapi.json")
    if not contract.is_file():
        # Editable source uses the same bytes packaged into the release wheel.
        contract = Path(__file__).resolve().parents[2] / "docs" / "v2-monitoring-openapi.json"
    if manifest["contract_sha256"] != hashlib.sha256(contract.read_bytes()).hexdigest():
        raise ConfigError("Dashboard bundle contract does not match this backend release")
    identity = {name: manifest[name] for name in IDENTITY_FIELDS}
    serialized = json.dumps(identity, ensure_ascii=False, separators=(",", ":")).encode()
    if manifest["build_id"] != "sha256-" + hashlib.sha256(serialized).hexdigest():
        raise ConfigError("Dashboard bundle build identity does not match its metadata")


def _validate_origins(settings, manifest):
    origins = manifest["allowed_browser_origins"]
    if (
        not isinstance(origins, list)
        or not 1 <= len(origins) <= 3
        or any(not isinstance(origin, str) or not 1 <= len(origin) <= 512 for origin in origins)
        or len(set(origins)) != len(origins)
        or "http://localhost:5173" not in origins
    ):
        raise ConfigError("Dashboard bundle browser origin policy is invalid")
    approved = set(settings.monitoring_origins)
    if settings.monitoring_private_origin:
        approved.add(settings.monitoring_private_origin)
    if not set(origins) <= approved:
        raise ConfigError("Dashboard bundle includes an unapproved browser origin")
    if settings.monitoring_private_origin and settings.monitoring_private_origin not in origins:
        raise ConfigError("Dashboard bundle does not include the configured private origin")


def _validate_files(manifest):
    files = manifest["files"]
    if (
        not isinstance(files, dict)
        or not 1 <= len(files) <= 512
        or "index.html" not in files
        or any(
            not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{64}", value)
            for value in files.values()
        )
    ):
        raise ConfigError("Dashboard bundle asset inventory is invalid or incomplete")
    if any(
        name != "index.html"
        and not re.fullmatch(r"assets/[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\.(?:js|css)", name)
        for name in files
    ):
        raise ConfigError("Dashboard bundle asset names must identify only known HTML/JS/CSS files")


class _IndexReferences(HTMLParser):
    def __init__(self, contents):
        super().__init__()
        self.contents = contents
        self.scripts = 0

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if len(attributes) != len(attrs) or tag in {"base", "style"}:
            raise ConfigError("Dashboard bundle HTML contains unsupported inline/base markup")
        if any(name.startswith("on") for name in attributes):
            raise ConfigError("Dashboard bundle HTML must not contain inline event handlers")
        reference, extension = None, None
        if tag == "script":
            reference, extension = attributes.get("src"), ".js"
            self.scripts += 1
        elif tag == "link":
            relations = (attributes.get("rel") or "").split()
            if "stylesheet" in relations or "modulepreload" in relations:
                reference = attributes.get("href")
                extension = ".css" if "stylesheet" in relations else ".js"
        if extension and (
            not isinstance(reference, str)
            or not reference.startswith("/assets/")
            or reference[1:] not in self.contents
            or not reference.endswith(extension)
        ):
            raise ConfigError("Dashboard bundle HTML must reference only verified local assets")


def _load_bundle(settings):
    try:
        with _directory(settings.monitoring_frontend_dir) as fd:
            raw = _read_file(fd, "build-info.json", MAX_MANIFEST_BYTES)
            manifest = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
            _validate_identity(manifest)
            _validate_origins(settings, manifest)
            _validate_files(manifest)
            contents = {}
            total = 0
            for name, checksum in manifest["files"].items():
                content = _read_file(fd, name, min(MAX_ASSET_BYTES, MAX_BUNDLE_BYTES - total))
                if hashlib.sha256(content).hexdigest() != checksum:
                    raise ConfigError("Dashboard bundle asset checksum does not match its manifest")
                contents[name] = content
                total += len(content)
            index = _IndexReferences(contents)
            index.feed(contents["index.html"].decode("utf-8"))
            index.close()
            if not index.scripts:
                raise ConfigError("Dashboard bundle HTML has no compiled application script")
            return manifest, contents
    except ConfigError:
        raise
    except (OSError, ValueError, TypeError, RecursionError):
        raise ConfigError(
            "Dashboard bundle metadata or files could not be safely validated"
        ) from None


def _spa_route(filename):
    route = filename[:-1] if filename.endswith("/") else filename
    if route in {"issues", "merge-requests", "jobs", "budgets", "receipts", "actions", "settings"}:
        return True
    job = re.fullmatch(r"jobs/([1-9][0-9]{0,18})", route)
    if job:
        return int(job[1]) < 2**63
    return bool(
        re.fullmatch(r"actions/[a-fA-F0-9]{8}-(?:[a-fA-F0-9]{4}-){3}[a-fA-F0-9]{12}", route)
    )


def create_dashboard_app(settings, monitoring_app):
    settings.validate_monitoring()
    folder = settings.monitoring_frontend_dir
    if folder is None:
        raise ConfigError("Dashboard serving requires MONITORING_FRONTEND_DIR")
    manifest, contents = _load_bundle(settings)
    contents["build-info.json"] = json.dumps(
        manifest, ensure_ascii=False, separators=(",", ":")
    ).encode()
    app = Flask(__name__, static_folder=None)

    @app.before_request
    def guard():
        request_audience(settings)
        if request.method not in {"GET", "HEAD"}:
            raise APIError(
                405, "method_not_allowed", "Dashboard pages and assets use GET or HEAD only."
            )

    @app.after_request
    def private_response(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = PAGE_CSP
        response.headers["X-Autofix-Build-ID"] = manifest["build_id"]
        return response

    @app.errorhandler(APIError)
    def policy_error(error):
        response = jsonify(error.body(str(uuid.uuid4())))
        response.status_code = error.status
        if error.status == 405:
            response.headers["Allow"] = "GET, HEAD"
        return response

    @app.errorhandler(HTTPException)
    def http_error(error):
        return policy_error(
            APIError(
                error.code or 400,
                "route_not_found" if error.code == 404 else "invalid_request",
                "Dashboard request could not be accepted.",
            )
        )

    @app.get("/")
    @app.get("/<path:filename>")
    def frontend(filename="index.html"):
        if _spa_route(filename):
            filename = "index.html"
        if filename not in contents:
            raise APIError(404, "route_not_found", "Unknown dashboard route or asset.")
        return app.response_class(contents[filename], mimetype=MEDIA.get(Path(filename).suffix))

    frontend_application = app.wsgi_app

    def dispatch(environ, start_response):
        path = environ.get("PATH_INFO", "")
        if path == "/api" or path.startswith("/api/"):
            # Preserve /api/v1, original authority, cookies, CSRF and query strings.
            return monitoring_app(environ, start_response)
        return frontend_application(environ, start_response)

    app.wsgi_app = dispatch
    return app
