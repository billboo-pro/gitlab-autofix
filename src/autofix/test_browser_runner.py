"""Owned native Banter API/SPA browser fixture; no provider, Docker or real accounts."""

import argparse
import json
import os
import re
import secrets
import selectors
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

API_HELPER = r"""
import { writeFileSync, appendFileSync } from "node:fs";
import { createServer } from "node:http";
import { Effect } from "effect";
import { buildServer } from "./src/server.ts";
import { SessionRepositoryLive } from "@banter/persistence";
import { runSeedS0 } from "../../packages/testing/src/seeds/seed-s0.ts";
import { runSeedS2 } from "../../packages/testing/src/seeds/seed-s2.ts";
import { S2_ORDINARY_MEMBER_ID, S2_GROUP_CREATOR_ID, S2_TENANT_B_USER_ID,
         S2_TENANT_B_ID } from "../../packages/testing/src/fixtures/s2-channels.ts";

const recordSecret = (value: unknown) => {
  if (typeof value === "string" && value.length > 0) {
    appendFileSync(process.env.AUTOFIX_BROWSER_SECRET_REGISTRY!,
      JSON.stringify(value) + "\n", { mode: 0o600 });
  }
};
const seed = await runSeedS0();
await runSeedS2();
const app = buildServer({ agents: false });
// Observe credentials only, never message/preview content. The registry is private fixture state.
app.addHook("onSend", async (request, reply, payload) => {
  const header = reply.getHeader("set-cookie");
  for (const item of Array.isArray(header) ? header : [header]) {
    if (typeof item === "string") recordSecret(/banter_refresh=([^;]+)/u.exec(item)?.[1]);
  }
  if (request.url.startsWith("/api/v1/auth/") && typeof payload === "string") {
    try { recordSecret(JSON.parse(payload).access_token); }
    catch { /* not a JSON credential response */ }
  }
  return payload;
});
const users = {
  admin: { tenant_id: seed.tenant_id, user_id: seed.admin_user_id },
  member: { tenant_id: seed.tenant_id, user_id: S2_ORDINARY_MEMBER_ID },
  creator: { tenant_id: seed.tenant_id, user_id: S2_GROUP_CREATOR_ID },
  "tenant-b": { tenant_id: S2_TENANT_B_ID, user_id: S2_TENANT_B_USER_ID },
};
const origin = process.env.WEB_BASE_URL!;
const bootstrap = createServer((request, response) => {
  void (async () => {
    if (request.method !== "GET" || request.headers.authorization !==
      "Bearer " + process.env.AUTOFIX_BROWSER_FIXTURE_TOKEN) {
      response.writeHead(403); response.end(); return;
    }
    const url = new URL(request.url ?? "/", "http://127.0.0.1");
    const name = url.searchParams.get("user") ?? "admin";
    const user = name === "admin" ? users.admin : name === "member" ? users.member :
      name === "creator" ? users.creator : name === "tenant-b" ? users["tenant-b"] : undefined;
    if (user === undefined) { response.writeHead(400); response.end(); return; }
    const expires = Math.floor(Date.now() / 1000) + 3600;
    const result = await Effect.runPromise(app.db.withTransaction((client) =>
      SessionRepositoryLive.insert(client, { ...user, expires_at: expires,
        auth_provider: "local", client_class: "web" })));
    recordSecret(result.refresh_token);
    response.writeHead(200, { "content-type": "application/json", "cache-control": "no-store" });
    response.end(JSON.stringify({ cookies: [{ name: "banter_refresh", value: result.refresh_token,
      domain: "127.0.0.1", path: "/api/v1/auth", expires, httpOnly: true, secure: false,
      sameSite: "Strict" }], origins: [] }));
  })().catch(() => { response.writeHead(500); response.end("Fixture session failed"); });
});
await app.listen({ host: "127.0.0.1", port: Number(process.env.API_PORT) });
await new Promise<void>((resolve) => bootstrap.listen(0, "127.0.0.1", resolve));
const address = bootstrap.address();
if (address === null || typeof address === "string") throw new Error("No owned bootstrap listener");
writeFileSync(process.env.AUTOFIX_BROWSER_METADATA!, JSON.stringify({ base_url: origin,
  bootstrap_url: `http://127.0.0.1:${address.port}/session`, pid: process.pid,
  nonce: process.env.AUTOFIX_BROWSER_NONCE }), { mode: 0o600 });
let closing = false;
const close = () => {
  if (closing) return;
  closing = true;
  bootstrap.close();
  void app.close().then(() => process.exit(0), () => process.exit(1));
};
process.on("SIGTERM", close);
process.on("SIGINT", close);
"""

TEST_FIXTURE = r"""
const { createRequire } = require("node:module");
const load = createRequire(process.env.AUTOFIX_BROWSER_WEB_PACKAGE);
const { test: base, expect } = load("@playwright/test");
const bootstrapSession = async (user = "admin") => {
  const url = new URL(process.env.AUTOFIX_BROWSER_BOOTSTRAP_URL);
  if (url.protocol !== "http:" || url.hostname !== "127.0.0.1")
    throw new Error("Not an owned loopback fixture");
  url.searchParams.set("user", user);
  const response = await fetch(url, { headers: {
    authorization: "Bearer " + process.env.AUTOFIX_BROWSER_FIXTURE_TOKEN } });
  if (!response.ok) throw new Error("Native fixture session unavailable");
  return response.json();
};
const test = base.extend({
  fixtureUser: ["admin", { option: true }],
  storageState: async ({ fixtureUser }, use) => { await use(await bootstrapSession(fixtureUser)); },
});
module.exports = { test, expect, bootstrapSession };
"""


def require_browser_pass(data, *, root, expected_path, minimum_cases=1):
    if (
        not isinstance(data, dict)
        or Path(data.get("config", {}).get("rootDir", "")).resolve() != root.resolve()
    ):
        raise RuntimeError("Browser result does not identify the authorized test root")
    stats = data.get("stats", {})
    total = stats.get("expected", 0)
    if (
        type(total) is not int
        or total < minimum_cases
        or any(stats.get(key, 0) for key in ("unexpected", "skipped", "flaky"))
    ):
        raise RuntimeError(
            "Required browser checks failed, skipped, retried, or executed zero cases"
        )
    observed = 0
    pending = list(data.get("suites", []))
    while pending:
        suite = pending.pop()
        pending.extend(suite.get("suites", []))
        for spec in suite.get("specs", []):
            if (root / spec.get("file", "")).resolve() != expected_path.resolve() or not spec.get(
                "ok"
            ):
                raise RuntimeError(
                    "Required browser result belongs to a different or failing test file"
                )
            for test in spec.get("tests", []):
                results = test.get("results", [])
                if (
                    test.get("expectedStatus") != "passed"
                    or len(results) != 1
                    or results[0].get("status") != "passed"
                    or results[0].get("retry", 0)
                ):
                    raise RuntimeError("Required browser case did not execute once and pass")
                observed += 1
    if observed != total:
        raise RuntimeError("Required browser case identities do not match aggregate counts")
    return total


def checked_environment(env):
    marker = env.get("AUTOFIX_TEST_PG_LEASE", "")
    suffix = marker[8:]
    url = urlsplit(env.get("DATABASE_URL", ""))
    if (
        not re.fullmatch(r"autofix-[a-f0-9]{32}", marker)
        or env.get("PGHOST") != "127.0.0.1"
        or url.hostname != "127.0.0.1"
        or env.get("PGUSER") != "af_" + suffix
        or url.username != env["PGUSER"]
        or env.get("PGDATABASE") != "af_db_" + suffix
        or url.path != "/" + env["PGDATABASE"]
        or len(env.get("PGPASSWORD", "")) < 32
        or url.password != env["PGPASSWORD"]
        or str(url.port) != env.get("PGPORT")
        or url.query
        or url.fragment
    ):
        raise RuntimeError(
            "Native browser lane requires the explicitly supplied disposable PG lease"
        )
    allowed = {
        "PATH",
        "HOME",
        "USER",
        "LANG",
        "LC_ALL",
        "XDG_RUNTIME_DIR",
        "DBUS_SESSION_BUS_ADDRESS",
        "NODE_EXTRA_CA_CERTS",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "GIT_TERMINAL_PROMPT",
        "GIT_SSH_COMMAND",
        "AUTOFIX_JOB_ID",
        "DATABASE_URL",
        "PGHOST",
        "PGPORT",
        "PGUSER",
        "PGPASSWORD",
        "PGDATABASE",
        "AUTOFIX_TEST_PG_LEASE",
    }
    result = {key: value for key, value in env.items() if key in allowed}
    result.update(
        {
            "CI": "1",
            "NODE_ENV": "test",
            "LOG_LEVEL": "error",
            "MAILER_MODE": "log",
            "OIDC_MODE": "stub",
            "AGENT_BACKEND": "fake",
            "OTEL_SDK_DISABLED": "true",
            "NODE_OPTIONS": "--max-old-space-size=1024",
            "UV_THREADPOOL_SIZE": "1",
            "PLAYWRIGHT_LOCAL_WORKERS": "1",
            "PLAYWRIGHT_SKIP_BROWSER_GC": "1",
            "S3_ENDPOINT": "http://127.0.0.1:1",
        }
    )
    return result


def main():
    parser = argparse.ArgumentParser(
        description="One native seeded API/SPA fixture and pinned browser"
    )
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--minimum-cases", type=int, default=1)
    parser.add_argument("path")
    args = parser.parse_args()
    root = Path.cwd().resolve()
    path = (root / args.path).resolve()
    out = args.report.resolve().parent
    if (
        not (root / ".git").is_dir()
        or not path.is_relative_to(root)
        or not path.is_file()
        or out.is_relative_to(root)
        or args.minimum_cases < 1
    ):
        raise RuntimeError(
            "Select one in-clone browser spec and private evidence outside the clone"
        )
    out.mkdir(parents=True, mode=0o700, exist_ok=True)
    out.chmod(0o700)
    if any(
        (out / name).exists() or (out / name).is_symlink()
        for name in (
            args.report.name,
            "browser-summary.json",
            "browser-metadata.json",
            "browser-api.log",
        )
    ):
        raise RuntimeError(
            "Choose new private browser evidence paths; existing artifacts are preserved"
        )
    package = root / "apps/web/package.json"
    pin = json.loads(package.read_text()).get("devDependencies", {}).get("@playwright/test")
    if pin != "1.52.0":
        raise RuntimeError(
            "Native browser pilot requires the approved project Playwright 1.52.0 pin"
        )
    env = checked_environment(os.environ)
    registry = out / "browser-secrets.jsonl"
    registry.touch(mode=0o600)
    secret_values = [env["PGPASSWORD"], env["DATABASE_URL"]]
    for name in (
        "ACCESS_TOKEN_SECRET",
        "SEED_ADMIN_PASSWORD",
        "SEED_S2_USER_PASSWORD",
        "AUTOFIX_BROWSER_FIXTURE_TOKEN",
    ):
        env[name] = secrets.token_urlsafe(48)
        secret_values.append(env[name])
    registry.write_text("".join(json.dumps(value) + "\n" for value in secret_values))

    def mask(text):
        values = list(secret_values)
        for line in registry.read_text().splitlines():
            try:
                value = json.loads(line)
                if isinstance(value, str):
                    values.append(value)
            except ValueError:
                continue
        for value in sorted(values, key=len, reverse=True):
            text = text.replace(value, "<REDACTED>")
        return re.sub(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b", "<REDACTED>", text)

    def command(argv, *, allow_failure=False):
        process = subprocess.Popen(
            argv,
            cwd=root,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        selector = selectors.DefaultSelector()
        selector.register(process.stdout, selectors.EVENT_READ)
        data = bytearray()
        deadline = time.monotonic() + 600
        record = {"argv": argv, "exit": None}
        summary["commands"].append(record)
        try:
            while selector.get_map():
                if time.monotonic() >= deadline:
                    raise RuntimeError("Native browser prerequisite/test timed out")
                for key, _ in selector.select(0.2):
                    chunk = os.read(key.fileobj.fileno(), 65536)
                    if not chunk:
                        selector.unregister(key.fileobj)
                        continue
                    data.extend(chunk)
                    if len(data) > 65536:
                        del data[: len(data) - 65536]
            process.wait(timeout=5)
            record["exit"] = process.returncode
            if process.returncode and not allow_failure:
                print(mask(data.decode(errors="replace")), flush=True)
                raise RuntimeError("Native browser prerequisite/test exited unsuccessfully")
            return process.returncode
        finally:
            selector.close()
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            if process.poll() is None:
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=2)
            process.stdout.close()

    summary = {
        "verified": False,
        "api_teardown": "not started",
        "commands": [],
        "fixture_auth": "PG session bootstrap + real refresh; not login/MFA evidence",
        "provider_delivery": "not authorized or exercised",
    }
    api = None
    api_log_thread = None
    helpers = []
    nonce = uuid.uuid4().hex
    env["AUTOFIX_BROWSER_NONCE"] = nonce
    env["AUTOFIX_BROWSER_METADATA"] = str(out / "browser-metadata.json")
    env["AUTOFIX_BROWSER_SECRET_REGISTRY"] = str(registry)
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    try:
        command(["pnpm", "migrate"])
        command(["pnpm", "exec", "tsc", "--build", "apps/api"])
        command(["pnpm", "exec", "tsc", "--build", "packages/client-core"])
        command(["pnpm", "--filter", "@banter/web", "build"])
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        env.update(
            {
                "API_HOST": "127.0.0.1",
                "API_PORT": str(port),
                "WEB_BASE_URL": f"http://127.0.0.1:{port}",
                "STATIC_WEB_ROOT": str(root / "apps/web/dist"),
            }
        )
        for name, body in (("api.mts", API_HELPER), ("fixture.cjs", TEST_FIXTURE)):
            directory = root / "apps/api" if name == "api.mts" else root / ".git"
            helper = directory / f"{nonce}-browser-{name}"
            with helper.open("x") as file:
                file.write(body)
            helper.chmod(0o500)
            helpers.append(helper)
        api_log_path = out / "browser-api.log"
        api_log_path.touch(mode=0o600)
        api = subprocess.Popen(
            ["pnpm", "exec", "tsx", str(helpers[0])],
            cwd=root,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )

        def drain_api_log():
            written = 0
            pending = ""
            with api_log_path.open("w") as file:
                while chunk := os.read(api.stdout.fileno(), 65536):
                    pending = mask(pending + chunk.decode(errors="replace"))
                    # Keep partial credentials/JWTs until the next pipe read; never persist raw.
                    cut = max(0, len(pending) - 8192)
                    clean, pending = pending[:cut], pending[cut:]
                    if written < 1024 * 1024:
                        file.write(clean[: 1024 * 1024 - written])
                        file.flush()
                        written += len(clean)
                if written < 1024 * 1024:
                    file.write(mask(pending)[: 1024 * 1024 - written])

        api_log_thread = threading.Thread(target=drain_api_log, daemon=True)
        api_log_thread.start()
        summary["api_teardown"] = "pending"
        metadata = Path(env["AUTOFIX_BROWSER_METADATA"])
        deadline = time.monotonic() + 60
        while not metadata.is_file():
            if api.poll() is not None or time.monotonic() >= deadline:
                raise RuntimeError("Owned native API fixture did not reach its listening witness")
            time.sleep(0.1)
        issued = json.loads(metadata.read_text())
        bootstrap = urlsplit(issued["bootstrap_url"])
        if (
            issued.get("nonce") != nonce
            or issued.get("base_url") != env["WEB_BASE_URL"]
            or bootstrap.scheme != "http"
            or bootstrap.hostname != "127.0.0.1"
            or os.getpgid(issued["pid"]) != api.pid
        ):
            raise RuntimeError("Native API fixture ownership/loopback target did not match")
        env.update(
            {
                "AUTOFIX_BROWSER_BOOTSTRAP_URL": issued["bootstrap_url"],
                "AUTOFIX_BROWSER_WEB_PACKAGE": str(package),
                "AUTOFIX_BROWSER_TEST_FIXTURE": str(helpers[1]),
                "PLAYWRIGHT_JSON_OUTPUT_NAME": str(args.report.resolve()),
            }
        )
        config = out / "browser.config.cjs"
        config.touch(mode=0o600)
        config.write_text(
            "const {createRequire}=require('node:module');\n"
            f"const load=createRequire({json.dumps(str(package))});\n"
            "const {defineConfig}=load('@playwright/test');\nmodule.exports=defineConfig("
            + json.dumps(
                {
                    "testDir": str(root),
                    "fullyParallel": False,
                    "forbidOnly": True,
                    "workers": 1,
                    "retries": 0,
                    "timeout": 30000,
                    "outputDir": str(out / "browser-artifacts"),
                    "use": {
                        "baseURL": env["WEB_BASE_URL"],
                        "headless": True,
                        "channel": "chromium-headless-shell",
                        "launchOptions": {"args": ["--disable-gpu"]},
                        "trace": "off",
                        "video": "off",
                        "screenshot": "only-on-failure",
                    },
                }
            )
            + ");\n"
        )
        code = command(
            [
                "pnpm",
                "--filter",
                "@banter/web",
                "exec",
                "playwright",
                "test",
                str(path),
                "--config=" + str(config),
                "--workers=1",
                "--retries=0",
                "--reporter=json",
            ],
            allow_failure=True,
        )
        if (
            args.report.is_symlink()
            or not args.report.is_file()
            or args.report.stat().st_size > 4 * 1024 * 1024
        ):
            raise RuntimeError("Required browser check has no bounded structured evidence")
        content = mask(args.report.read_text())
        args.report.write_text(content)
        args.report.chmod(0o600)
        if code:
            raise RuntimeError(
                "Required browser check exited unsuccessfully; redacted diagnostics retained"
            )
        count = require_browser_pass(
            json.loads(content), root=root, expected_path=path, minimum_cases=args.minimum_cases
        )
        summary.update({"verified": True, "executed_cases": count})
    except BaseException as exc:
        summary["reason"] = mask(str(exc))[:1500]
        raise
    finally:
        if api:
            try:
                os.killpg(api.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                api.wait(timeout=3)
            except subprocess.TimeoutExpired:
                os.killpg(api.pid, signal.SIGKILL)
                api.wait(timeout=3)
            # A wrapper can exit before its Node child; stop the owned group, not other servers.
            try:
                os.killpg(api.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            if api_log_thread:
                api_log_thread.join(timeout=3)
                if api_log_thread.is_alive():
                    summary.update(
                        {
                            "verified": False,
                            "api_teardown": "not verified",
                            "reason": "Owned API output did not close",
                        }
                    )
                else:
                    api.stdout.close()
                    summary["api_teardown"] = "verified"
        if api:
            api_log_path.write_text(mask(api_log_path.read_text()[-65536:]))
        if args.report.is_file() and not args.report.is_symlink():
            if args.report.stat().st_size > 4 * 1024 * 1024:
                args.report.write_text('{"error":"oversized raw browser reporter rejected"}')
            else:
                args.report.write_text(mask(args.report.read_text()))
            args.report.chmod(0o600)
        for helper in helpers:
            helper.unlink(missing_ok=True)
        receipt = out / "browser-summary.json"
        receipt.touch(mode=0o600)
        receipt.write_text(json.dumps(summary, indent=2))
        registry.unlink(missing_ok=True)  # Ephemeral credentials are not evidence artifacts.
    if not summary["verified"] or summary["api_teardown"] != "verified":
        raise RuntimeError("Browser fixture teardown did not establish a verified check")
    print(
        f"PASS: native browser: {summary['executed_cases']} cases; "
        "owned API stopped; no provider delivery"
    )


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError, KeyboardInterrupt):
        print("Native browser verification incomplete; needs_human, not a pass.", file=sys.stderr)
        sys.exit(1)
