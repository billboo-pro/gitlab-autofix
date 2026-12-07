import hashlib
import json
import os
from dataclasses import replace
from pathlib import Path

import pytest
from monitoring_helpers import assert_contract, sign_in

from autofix.browser_auth import BrowserAuthentication
from autofix.config import ConfigError, Settings
from autofix.controls import OperatorControls
from autofix.dashboard import create_dashboard_app
from autofix.monitoring import MonitoringQueries
from autofix.monitoring_app import create_monitoring_app
from autofix.runtime import Runtime
from autofix.serving import HTTPServing

LOCAL = "http://localhost:5173"
ORIGINS = (LOCAL, "http://127.0.0.1:5173")
PASSWORD = "dashboard-hosting-fixture-password"
PRIVATE = "https://dashboard.example-tailnet.ts.net"
FILES = {
    "assets/app.js": b"document.querySelector('#root').textContent = 'Autofix';\n",
    "assets/app.css": b"body { color: black; }\n",
    "index.html": (
        b'<!doctype html><html><head><script type="module" src="/assets/app.js"></script>'
        b'<link rel="stylesheet" href="/assets/app.css"></head><body>'
        b'<div id="root"></div></body></html>\n'
    ),
}

IDENTITY_KEYS = (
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


def update_manifest(configuration, **changes):
    path = configuration.monitoring_frontend_dir / "build-info.json"
    manifest = json.loads(path.read_text())
    manifest.update(changes)
    if "build_id" not in changes:
        identity = {key: manifest[key] for key in IDENTITY_KEYS}
        serialized = json.dumps(identity, ensure_ascii=False, separators=(",", ":")).encode()
        manifest["build_id"] = "sha256-" + hashlib.sha256(serialized).hexdigest()
    path.write_text(json.dumps(manifest))


@pytest.fixture
def configuration(settings, tmp_path):
    folder = tmp_path / "dashboard-bundle"
    folder.mkdir()
    for name, content in FILES.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    manifest = Path(__file__).parent / "fixtures" / "dashboard-build-info-v1.json"
    (folder / "build-info.json").write_bytes(manifest.read_bytes())
    return replace(
        settings,
        monitoring_enabled=True,
        monitoring_origins=ORIGINS,
        monitoring_frontend_dir=folder,
    )


@pytest.fixture
def monitoring(configuration, store):
    authentication = BrowserAuthentication(store)
    authentication.provision("owner", PASSWORD)
    return create_monitoring_app(
        configuration,
        authentication,
        MonitoringQueries(configuration, store),
        OperatorControls(configuration, store),
    )


def test_dashboard_serves_the_identified_bundle_without_starting_a_listener(
    configuration, monitoring
):
    client = create_dashboard_app(configuration, monitoring).test_client()
    for name, content in FILES.items():
        response = client.get("/" if name == "index.html" else "/" + name, base_url=LOCAL)
        assert response.status_code == 200 and response.data == content
    head = client.head("/", base_url=LOCAL)
    assert head.status_code == 200 and head.data == b""
    assert int(head.headers["Content-Length"]) == len(FILES["index.html"])


def test_dashboard_dispatches_api_unchanged_to_the_existing_authenticated_application(
    configuration, monitoring, store
):
    client = create_dashboard_app(configuration, monitoring).test_client()
    csrf = sign_in(client, username="owner", password=PASSWORD)
    projects = client.get("/api/v1/projects", base_url=LOCAL)
    assert projects.status_code == 200
    assert_contract("ProjectList", projects.json)
    models = client.get("/api/v1/models", base_url=LOCAL)
    preferences = client.get("/api/v1/settings", base_url=LOCAL)
    assert models.status_code == preferences.status_code == 200
    assert_contract("ModelCatalog", models.json)
    assert_contract("ModelSettings", preferences.json)
    assert (
        projects.headers["Content-Security-Policy"] == "default-src 'none'; frame-ancestors 'none'"
    )
    cookie = client.get_cookie("autofix_session", domain="localhost", path="/api/v1")
    direct = monitoring.test_client()
    direct.set_cookie("autofix_session", cookie.value, domain="localhost", path="/api/v1")
    shared = direct.get("/api/v1/projects", base_url=LOCAL)
    assert shared.status_code == 200 and shared.json["items"] == projects.json["items"]
    refused = client.post(
        "/api/v1/jobs",
        base_url=LOCAL,
        json={"project_id": 123, "resource_type": "issue", "resource_iid": 10},
        headers={"Origin": LOCAL, "X-CSRF-Token": csrf, "Idempotency-Key": "dashboard-intent"},
    )
    # Hosting delegates the current Hold refusal; it cannot enable automation.
    assert refused.status_code == 409
    assert_contract("ErrorResponse", refused.json)
    assert refused.json["error"]["code"] == "automation_held"
    assert store.status()["jobs"] == []
    missing = client.get("/api/v1/missing", base_url=LOCAL)
    assert missing.status_code == 404
    assert_contract("ErrorResponse", missing.json)
    assert FILES["index.html"] not in missing.data


@pytest.mark.parametrize(
    "field,value",
    [
        ("format_version", 2),
        ("format_version", True),
        ("app", "another-application"),
        ("adapter", "fixtures"),
        ("build_mode", "fixtures"),
        ("contract_sha256", "b" * 64),
        ("build_id", "sha256-" + "0" * 64),
        ("source_sha256", "not-a-checksum"),
        ("node_version", "not-node"),
        ("package_version", []),
        ("credential", "never-public-fixture-value"),
    ],
)
def test_dashboard_refuses_incompatible_or_unidentified_build_metadata(
    configuration, monitoring, field, value
):
    update_manifest(configuration, **{field: value})
    with pytest.raises(ConfigError, match="Dashboard bundle"):
        create_dashboard_app(configuration, monitoring)


@pytest.mark.parametrize(
    "origins",
    [
        [LOCAL, "http://evil.invalid"],
        [LOCAL, "https://unapproved.invalid"],
        [LOCAL, LOCAL],
        [],
        [ORIGINS[1]],
        [LOCAL, 123],
        "not-an-origin-list",
    ],
)
def test_dashboard_refuses_unapproved_or_invalid_bundle_origin_policy(
    configuration, monitoring, origins
):
    update_manifest(configuration, allowed_browser_origins=origins)
    with pytest.raises(ConfigError, match="Dashboard bundle.*origin"):
        create_dashboard_app(configuration, monitoring)


def test_private_dashboard_requires_its_exact_origin_in_the_bundle(configuration, monitoring):
    private = replace(configuration, monitoring_private_origin=PRIVATE)
    with pytest.raises(ConfigError, match="Dashboard bundle.*origin"):
        create_dashboard_app(private, monitoring)


def test_dashboard_refuses_changed_asset_bytes_before_serving(configuration, monitoring):
    (configuration.monitoring_frontend_dir / "assets" / "app.js").write_bytes(
        b"changed bundle bytes"
    )
    with pytest.raises(ConfigError, match="Dashboard bundle.*checksum"):
        create_dashboard_app(configuration, monitoring)


@pytest.mark.parametrize(
    "name",
    [
        "../private.env",
        "assets/../../outside.js",
        "/absolute.js",
        "assets//app.js",
        "assets/.hidden.js",
        ".env",
        "config.json",
        "source.ts",
        "assets/app.js.map",
        "assets/icon.svg",
        "assets/app.js?query",
        "assets/nested/app.js",
    ],
)
def test_dashboard_refuses_declared_traversal_source_maps_and_non_assets(
    configuration, monitoring, name
):
    manifest = json.loads((configuration.monitoring_frontend_dir / "build-info.json").read_text())
    update_manifest(configuration, files={**manifest["files"], name: "a" * 64})
    with pytest.raises(ConfigError, match="Dashboard bundle asset names"):
        create_dashboard_app(configuration, monitoring)


@pytest.mark.parametrize("files", [None, [], {}, {"assets/app.js": "a" * 64}, {"index.html": None}])
def test_dashboard_refuses_incomplete_or_malformed_asset_inventory(
    configuration, monitoring, files
):
    update_manifest(configuration, files=files)
    with pytest.raises(ConfigError, match="Dashboard bundle asset inventory"):
        create_dashboard_app(configuration, monitoring)


@pytest.mark.parametrize(
    "kind",
    [
        "symlink_file",
        "hardlink_file",
        "symlink_directory",
        "symlink_root",
        "writable_file",
        "writable_directory",
        "fifo",
        "oversized_asset",
        "oversized_manifest",
        "missing",
    ],
)
def test_dashboard_refuses_unsafe_unbounded_or_missing_bundle_files(
    configuration, monitoring, kind
):
    folder = configuration.monitoring_frontend_dir
    asset = folder / "assets" / "app.js"
    if kind == "symlink_file":
        outside = folder.parent / "outside.js"
        asset.rename(outside)
        asset.symlink_to(outside)
    elif kind == "hardlink_file":
        os.link(asset, folder.parent / "second-link.js")
    elif kind == "symlink_directory":
        outside = folder.parent / "outside-assets"
        (folder / "assets").rename(outside)
        (folder / "assets").symlink_to(outside, target_is_directory=True)
    elif kind == "symlink_root":
        alias = folder.parent / "bundle-alias"
        alias.symlink_to(folder, target_is_directory=True)
        configuration = replace(configuration, monitoring_frontend_dir=alias)
    elif kind == "writable_file":
        asset.chmod(0o666)
    elif kind == "writable_directory":
        (folder / "assets").chmod(0o777)
    elif kind == "fifo":
        asset.unlink()
        os.mkfifo(asset)
    elif kind == "oversized_asset":
        with asset.open("r+b") as file:
            file.truncate(8 * 1024 * 1024 + 1)
        manifest = json.loads((folder / "build-info.json").read_text())
        update_manifest(
            configuration,
            files={
                **manifest["files"],
                "assets/app.js": hashlib.sha256(asset.read_bytes()).hexdigest(),
            },
        )
    elif kind == "oversized_manifest":
        path = folder / "build-info.json"
        content = path.read_bytes()
        path.write_bytes(content + b" " * (256 * 1024 + 1 - len(content)))
    else:
        asset.unlink()
    with pytest.raises(ConfigError, match="Dashboard bundle"):
        create_dashboard_app(configuration, monitoring)


def test_dashboard_bounds_the_entire_verified_bundle_not_only_each_file(configuration, monitoring):
    folder = configuration.monitoring_frontend_dir
    manifest = json.loads((folder / "build-info.json").read_text())
    files = dict(manifest["files"])
    checksum = hashlib.sha256(b"\0" * (8 * 1024 * 1024)).hexdigest()
    for index in range(4):
        name = f"assets/large-{index}.js"
        with (folder / name).open("wb") as file:
            file.truncate(8 * 1024 * 1024)
        files[name] = checksum
    update_manifest(configuration, files=files)
    with pytest.raises(ConfigError, match="Dashboard bundle"):
        create_dashboard_app(configuration, monitoring)


@pytest.mark.parametrize(
    "headers,base",
    [
        ({"Host": "evil.invalid", "X-Forwarded-Host": "localhost:5173"}, LOCAL),
        ({"Origin": "https://evil.invalid"}, LOCAL),
        ({"Sec-Fetch-Site": "cross-site"}, LOCAL),
        ({}, "https://localhost:5173"),
    ],
)
def test_dashboard_pages_and_assets_use_the_same_strict_request_origin_policy(
    configuration, monitoring, headers, base
):
    client = create_dashboard_app(configuration, monitoring).test_client()
    for path in ("/", "/assets/app.js"):
        response = client.get(path, base_url=base, headers=headers)
        assert response.status_code == 403
        assert_contract("ErrorResponse", response.json)


def test_dashboard_page_csp_permits_the_compiled_app_without_weakening_api_csp(
    configuration, monitoring
):
    client = create_dashboard_app(configuration, monitoring).test_client()
    page = client.get("/", base_url=LOCAL)
    assert page.headers["Cache-Control"] == "no-store"
    assert page.headers["X-Content-Type-Options"] == "nosniff"
    csp = page.headers["Content-Security-Policy"]
    for directive in (
        "script-src 'self'",
        "style-src 'self'",
        "connect-src 'self'",
        "frame-ancestors 'none'",
    ):
        assert directive in csp
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert client.get("/api/v1/auth/session", base_url=LOCAL).headers[
        "Content-Security-Policy"
    ] == ("default-src 'none'; frame-ancestors 'none'")


@pytest.mark.parametrize(
    "path",
    [
        "/issues",
        "/settings",
        "/settings/",
        "/issues/",
        "/issues?project_id=123&page=1",
        "/merge-requests",
        "/merge-requests/",
        "/merge-requests?project_id=123&page=1",
        "/jobs",
        "/jobs/42",
        "/jobs/42/",
        "/budgets",
        "/receipts",
        "/actions",
        "/actions/00000000-0000-4000-8000-000000000010",
    ],
)
def test_only_known_spa_routes_reload_the_identified_index(configuration, monitoring, path):
    response = (
        create_dashboard_app(configuration, monitoring).test_client().get(path, base_url=LOCAL)
    )
    assert response.status_code == 200 and response.data == FILES["index.html"]


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
def test_dashboard_static_routes_accept_only_get_and_head(configuration, monitoring, method):
    response = (
        create_dashboard_app(configuration, monitoring)
        .test_client()
        .open(
            "/",
            base_url=LOCAL,
            method=method,
        )
    )
    assert response.status_code == 405
    assert response.headers["Allow"] == "GET, HEAD"
    assert_contract("ErrorResponse", response.json)


@pytest.mark.parametrize(
    "path",
    [
        "/missing",
        "/assets/",
        "/assets/app.js.map",
        "/.env",
        "/../.env",
        "/%2e%2e/.env",
        "/assets%2f..%2f.env",
        "/gitlab-webhook",
        "/merge-requests/1372",
        "/jobs/0",
        "/jobs/../state",
        "/actions/not-a-uuid",
        "/index.html/anything",
    ],
)
def test_unknown_paths_and_private_files_never_fall_back_to_spa_html(
    configuration, monitoring, path
):
    response = (
        create_dashboard_app(configuration, monitoring).test_client().get(path, base_url=LOCAL)
    )
    assert response.status_code == 404
    assert_contract("ErrorResponse", response.json)
    assert FILES["index.html"] not in response.data


def test_dashboard_exposes_only_validated_public_build_identity_and_serves_frozen_bytes(
    configuration, monitoring
):
    client = create_dashboard_app(configuration, monitoring).test_client()
    metadata = client.get("/build-info.json", base_url=LOCAL)
    assert metadata.status_code == 200 and metadata.is_json
    expected = "sha256-e10eb7b164f208add92afb74673900d121307b8f914880eddcad9190c58ac118"
    assert metadata.json["build_id"] == expected
    assert metadata.json["adapter"] == "backend"
    assert client.get("/", base_url=LOCAL).headers["X-Autofix-Build-ID"] == expected
    (configuration.monitoring_frontend_dir / "assets" / "app.js").write_bytes(
        b"unapproved later bytes"
    )
    assert client.get("/assets/app.js", base_url=LOCAL).data == FILES["assets/app.js"]


def test_dashboard_configuration_loads_explicit_opt_in_without_creating_state(tmp_path):
    root = tmp_path / "configuration"
    (root / "config").mkdir(parents=True)
    (root / "config" / "projects.toml").write_text("[[projects]]\nid=123\npath='team/service'\n")
    (root / ".env").write_text(
        "STATE_DIR=state\nWORKSPACE_DIR=workspaces\nMONITORING_ENABLED=true\n"
        f"MONITORING_ORIGINS={','.join(ORIGINS)}\n"
        "MONITORING_FRONTEND_DIR=releases/dashboard\nMONITORING_DASHBOARD_PORT=5173\n"
    )
    loaded = Settings.load(root, environ={})
    assert loaded.monitoring_frontend_dir == root / "releases" / "dashboard"
    assert loaded.monitoring_dashboard_port == 5173
    assert not loaded.state_dir.exists()


@pytest.mark.parametrize(
    "changes",
    [
        {"monitoring_dashboard_port": True},
        {"monitoring_dashboard_port": 0},
        {"monitoring_dashboard_port": 65536},
        {"monitoring_dashboard_port": 5000},
        {"monitoring_dashboard_port": 5001},
        {"monitoring_enabled": False},
        {"monitoring_frontend_dir": Path("relative-bundle")},
    ],
)
def test_dashboard_configuration_refuses_insecure_or_colliding_listener_choices(
    configuration, changes
):
    with pytest.raises(ConfigError):
        replace(configuration, **changes).validate_monitoring()


def test_dashboard_preflight_wires_three_isolated_applications_to_one_unstarted_runtime(
    configuration, store
):
    BrowserAuthentication(store).provision("owner", PASSWORD)
    # Offline constructor only: never call either Runtime.start or HTTPServing.start.
    runtime = Runtime(configuration, offline=True)
    try:
        serving = HTTPServing.for_runtime(runtime)
        assert serving.runtime is runtime and serving.addresses == {}
        assert serving.requested == {
            "webhook": ("127.0.0.1", 5000),
            "monitoring": ("127.0.0.1", 5001),
            "dashboard": ("127.0.0.1", 5173),
        }
        assert not runtime.threads
        client = serving.applications["dashboard"].test_client()
        sign_in(client, username="owner", password=PASSWORD)
        assert client.get("/api/v1/projects", base_url=LOCAL).status_code == 200
        public = serving.applications["webhook"].test_client()
        for path in ("/", "/assets/app.js", "/build-info.json", "/api/v1/auth/session"):
            assert public.get(path, base_url=LOCAL).status_code == 404
        api_only = serving.applications["monitoring"].test_client()
        assert api_only.get("/", base_url=LOCAL).status_code == 404
        assert api_only.get("/assets/app.js", base_url=LOCAL).status_code == 404
    finally:
        runtime.stop()


@pytest.mark.parametrize(
    "html",
    [
        b'<script type="module" src="/assets/unlisted.js"></script>',
        b'<script type="module" src="https://evil.invalid/code.js"></script>',
        b"<script>unapprovedInlineCode()</script>",
        b'<base href="https://evil.invalid"><script src="/assets/app.js"></script>',
        b'<style>body { color: red; }</style><script src="/assets/app.js"></script>',
        b'<html><body><div id="root"></div></body></html>',
    ],
)
def test_dashboard_refuses_html_that_cannot_load_only_the_verified_assets(
    configuration, monitoring, html
):
    folder = configuration.monitoring_frontend_dir
    (folder / "index.html").write_bytes(html)
    manifest = json.loads((folder / "build-info.json").read_text())
    update_manifest(
        configuration, files={**manifest["files"], "index.html": hashlib.sha256(html).hexdigest()}
    )
    with pytest.raises(ConfigError, match="Dashboard bundle.*HTML"):
        create_dashboard_app(configuration, monitoring)


@pytest.mark.parametrize("body", [b"{", b"\xff", b"[]", b"[" * 1200 + b"0" + b"]" * 1200])
def test_malformed_bundle_metadata_is_a_safe_preflight_refusal(configuration, monitoring, body):
    (configuration.monitoring_frontend_dir / "build-info.json").write_bytes(body)
    with pytest.raises(ConfigError, match="Dashboard bundle"):
        create_dashboard_app(configuration, monitoring)


def test_duplicate_bundle_metadata_fields_are_refused_even_when_the_last_value_is_valid(
    configuration, monitoring
):
    path = configuration.monitoring_frontend_dir / "build-info.json"
    path.write_bytes(path.read_bytes().rstrip()[:-1] + b', "adapter":"backend"}')
    with pytest.raises(ConfigError, match="Dashboard bundle"):
        create_dashboard_app(configuration, monitoring)


def test_unlisted_public_directory_files_are_preserved_but_never_served(configuration, monitoring):
    private = configuration.monitoring_frontend_dir / "assets" / "unlisted.js"
    private.write_bytes(b"unlisted private fixture content")
    response = (
        create_dashboard_app(configuration, monitoring)
        .test_client()
        .get(
            "/assets/unlisted.js",
            base_url=LOCAL,
        )
    )
    assert response.status_code == 404 and b"unlisted private fixture content" not in response.data
    assert private.read_bytes() == b"unlisted private fixture content"


def test_private_dashboard_uses_https_policy_over_loopback_upstream_without_identity_header_auth(
    configuration, store
):
    private = replace(configuration, monitoring_private_origin=PRIVATE)
    update_manifest(private, allowed_browser_origins=[*ORIGINS, PRIVATE])
    authentication = BrowserAuthentication(store)
    authentication.provision("owner", PASSWORD)
    api = create_monitoring_app(private, authentication, MonitoringQueries(private, store))
    client = create_dashboard_app(private, api).test_client()
    upstream = PRIVATE.replace("https://", "http://")
    assert client.get("/", base_url=upstream, headers={"Origin": PRIVATE}).status_code == 200
    bootstrap = client.get("/api/v1/auth/session", base_url=upstream)
    assert bootstrap.status_code == 200 and "Secure" in bootstrap.headers["Set-Cookie"]
    impersonated = client.get(
        "/api/v1/projects",
        base_url=upstream,
        headers={"Tailscale-User-Login": "owner"},
    )
    assert impersonated.status_code == 401
    denied = client.get("/", base_url=upstream, environ_overrides={"REMOTE_ADDR": "192.0.2.10"})
    assert denied.status_code == 403 and denied.json["error"]["code"] == "ingress_not_allowed"


@pytest.mark.parametrize("mode", ["api_only", "bad_bundle", "non_loopback", "disabled_with_bundle"])
def test_serving_preflight_is_opt_in_and_fail_closed_without_starting_runtime(
    configuration, store, mode
):
    BrowserAuthentication(store).provision("owner", PASSWORD)
    if mode == "api_only":
        configuration = replace(configuration, monitoring_frontend_dir=None)
    elif mode == "bad_bundle":
        (configuration.monitoring_frontend_dir / "assets" / "app.js").write_bytes(b"bad bundle")
    elif mode == "disabled_with_bundle":
        configuration = replace(configuration, monitoring_enabled=False)
    runtime = Runtime(configuration, offline=True)
    try:
        if mode == "api_only":
            serving = HTTPServing.for_runtime(runtime)
            assert (
                set(serving.applications) == {"webhook", "monitoring"} and serving.addresses == {}
            )
        elif mode == "non_loopback":
            with pytest.raises(ValueError, match="loopback"):
                HTTPServing.for_runtime(runtime, dashboard_address=("0.0.0.0", 5173))
        else:
            with pytest.raises(ConfigError):
                HTTPServing.for_runtime(runtime)
        assert not runtime.threads
        assert runtime.store.status()["jobs"] == []
    finally:
        runtime.stop()
