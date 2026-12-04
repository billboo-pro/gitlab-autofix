"""Standalone per-job Banter Docker Compose evidence wrapper installed in .git/."""

import argparse
import fcntl
import json
import os
import re
import signal
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

BOOTSTRAP_TOKEN = "dev-bootstrap-token"
ADMIN_EMAIL = "admin@xls.local"
ADMIN_PASSWORD = "".join(("123456789", "!@#"))
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
WEBM_MAGIC = b"\x1a\x45\xdf\xa3"
SAFE_FILE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,120}\.(?:png|webm|mp4)$")
DIST_PACKAGES = (
    "contracts",
    "domain",
    "platform",
    "persistence",
    "application",
    "telemetry",
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _write_status(status_file: Path, payload: dict) -> None:
    tmp = status_file.with_name(status_file.name + f".{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        json.dump(payload, handle, indent=2)
        handle.write("\n")
    os.replace(tmp, status_file)


def _acquire_lock(lock_path: Path, status_file: Path, marker: str, timeout: int = 2700):
    lock_path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    handle = os.fdopen(fd, "r+")
    deadline = time.monotonic() + timeout
    announced = False
    while True:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            _write_status(
                status_file,
                {
                    "status": "occupied",
                    "marker": marker,
                    "pid": os.getpid(),
                    "acquired_at": time.time(),
                },
            )
            return handle
        except BlockingIOError:
            if time.monotonic() >= deadline:
                handle.close()
                raise RuntimeError("Timed out waiting for the shared evidence stack lock") from None
            if not announced:
                print(
                    "[evidence] Evidence stack is occupied; waiting for open slot...",
                    flush=True,
                )
                announced = True
            time.sleep(1.0)


def _release_lock(handle, status_file: Path) -> None:
    try:
        _write_status(status_file, {"status": "open", "released_at": time.time()})
    except OSError:
        pass
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


def _assert_compose_files_clean(workspace: Path) -> None:
    result = subprocess.run(
        ["git", "status", "--porcelain", "--", "docker-compose.yml", "docker-compose.prod.yml"],
        cwd=workspace,
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    if result.stdout.strip():
        raise RuntimeError(
            "docker-compose.yml / docker-compose.prod.yml must remain unmodified in git"
        )


def _write_override(
    override_path: Path,
    *,
    api_port: int,
    minio_image: str,
    mailpit_image: str,
    host_dist_workspace: Path | None = None,
) -> None:
    web_origin = f"http://127.0.0.1:{api_port}"
    if host_dist_workspace is None:
        content = f"""services:
  postgres:
    ports: !override ["127.0.0.1::5432"]
  minio:
    image: {json.dumps(minio_image)}
    ports: !override []
  create-bucket:
    image: {json.dumps(minio_image)}
  mailpit:
    image: {json.dumps(mailpit_image)}
    ports: !override ["127.0.0.1::8025"]
  api:
    ports: !override ["127.0.0.1:{api_port}:3000"]
    environment:
      WEB_BASE_URL: {json.dumps(web_origin)}
"""
    else:
        ws = str(host_dist_workspace.resolve())
        mounts = [
            f"{ws}/apps/api/dist:/app/apps/api/dist:ro",
            f"{ws}/apps/web/dist:/app/apps/web/dist:ro",
            f"{ws}/apps/worker/dist:/app/apps/worker/dist:ro",
            f"{ws}/packages/persistence/migrations:/app/packages/persistence/migrations:ro",
            *(f"{ws}/packages/{pkg}/dist:/app/packages/{pkg}/dist:ro" for pkg in DIST_PACKAGES),
        ]
        mount_lines = "\n".join(f"      - {json.dumps(m)}" for m in mounts)
        content = f"""services:
  postgres:
    ports: !override ["127.0.0.1::5432"]
  migrate:
    image: "banter-api:latest"
    build: !reset null
    volumes:
{mount_lines}
  minio:
    image: {json.dumps(minio_image)}
    ports: !override []
  create-bucket:
    image: {json.dumps(minio_image)}
  mailpit:
    image: {json.dumps(mailpit_image)}
    ports: !override ["127.0.0.1::8025"]
  api:
    image: "banter-api:latest"
    build: !reset null
    ports: !override ["127.0.0.1:{api_port}:3000"]
    environment:
      WEB_BASE_URL: {json.dumps(web_origin)}
    volumes:
{mount_lines}
"""
    fd = os.open(override_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(content)


def _compose_cmd(project_name: str, workspace: Path, override_path: Path) -> list[str]:
    return [
        "docker",
        "compose",
        "-p",
        project_name,
        "-f",
        str(workspace / "docker-compose.yml"),
        "-f",
        str(override_path),
    ]


def _host_port(base_cmd: list[str], workspace: Path, service: str, container_port: int) -> int:
    result = subprocess.run(
        [*base_cmd, "port", service, str(container_port)],
        cwd=workspace,
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    for line in result.stdout.splitlines():
        if ":" in line:
            port_text = line.rsplit(":", 1)[-1].strip()
            if port_text.isdecimal():
                return int(port_text)
    raise RuntimeError(f"Could not determine published host port for {service}:{container_port}")


def _wait_api_healthy(api_port: int, timeout: int = 90) -> None:
    url = f"http://127.0.0.1:{api_port}/api/v1/health"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=3) as resp:
                if resp.status == 200:
                    return
        except (OSError, urllib.error.URLError):
            pass
        time.sleep(1.0)
    raise RuntimeError(
        f"Banter API did not report healthy on 127.0.0.1:{api_port} within {timeout}s"
    )


def _bootstrap_admin(api_port: int) -> None:
    url = f"http://127.0.0.1:{api_port}/api/v1/admin/setup"
    payload = json.dumps(
        {
            "tenant_name": "XLS IT",
            "app_name": "XLSapa",
            "primary_colour": "#0f4c81",
            "admin_email": ADMIN_EMAIL,
            "admin_display_name": "Initial Admin",
            "seat_limit": 10,
            "admin_password": ADMIN_PASSWORD,
        }
    ).encode()
    req = urllib.request.Request(
        url,
        data=payload,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "x-bootstrap-token": BOOTSTRAP_TOKEN,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            if not 200 <= resp.status < 300:
                raise RuntimeError(f"Admin setup bootstrap returned HTTP {resp.status}")
    except urllib.error.HTTPError as exc:
        if exc.code == 409:
            return
        raise RuntimeError(f"Admin setup bootstrap failed with HTTP {exc.code}") from exc


def _validate_manifest(artifacts_dir: Path) -> None:
    manifest_path = artifacts_dir / "manifest.json"
    if not manifest_path.is_file() or manifest_path.is_symlink():
        raise RuntimeError(
            f"Capture script did not write {manifest_path}; write manifest.json with claims[]"
        )
    data = json.loads(manifest_path.read_text())
    claims = data.get("claims") if isinstance(data, dict) else None
    if not isinstance(claims, list) or not 1 <= len(claims) <= 32:
        raise RuntimeError("manifest.json must contain a non-empty claims[] list (max 32)")
    seen_files = set()
    for entry in claims:
        if not isinstance(entry, dict) or not str(entry.get("claim") or "").strip():
            raise RuntimeError("Each manifest claim requires a non-empty 'claim' description")
        files = entry.get("files") or []
        if not isinstance(files, list):
            raise RuntimeError(
                "Claim 'files' must be a list of filenames inside AUTOFIX_EVIDENCE_DIR"
            )
        for fname in files:
            if not isinstance(fname, str) or not SAFE_FILE.fullmatch(fname):
                raise RuntimeError(
                    f"Invalid evidence filename {fname!r}; use simple .png/.webm/.mp4"
                )
            fpath = artifacts_dir / fname
            if fpath.is_symlink() or not fpath.is_file():
                raise RuntimeError(f"Declared evidence file does not exist: {fname}")
            size = fpath.stat().st_size
            if not 1 <= size <= 10 * 1024 * 1024:
                raise RuntimeError(f"Evidence file {fname} must be between 1 byte and 10 MiB")
            head = fpath.read_bytes()[:12]
            if fname.endswith(".png") and not head.startswith(PNG_MAGIC):
                raise RuntimeError(f"Evidence file {fname} is not a valid PNG")
            if fname.endswith(".webm") and not head.startswith(WEBM_MAGIC):
                raise RuntimeError(f"Evidence file {fname} is not a valid WebM")
            if fname.endswith(".mp4") and head[4:8] != b"ftyp":
                raise RuntimeError(f"Evidence file {fname} is not a valid MP4")
            seen_files.add(fname)
    if len(seen_files) > 16:
        raise RuntimeError("Evidence pack exceeds maximum of 16 media files")


def _redact_evidence_text(text: str) -> str:
    return text.replace(ADMIN_PASSWORD, "<REDACTED>").replace(BOOTSTRAP_TOKEN, "<REDACTED>")


def _tail_log(log_path: Path, max_lines: int = 80, max_chars: int = 12000) -> str:
    try:
        content = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    lines = content.splitlines()
    tail = "\n".join(lines[-max_lines:])
    if len(tail) > max_chars:
        tail = tail[-max_chars:]
    return _redact_evidence_text(tail)


def _run_quiet(
    argv: list[str],
    *,
    cwd: Path,
    log_path: Path,
    label: str,
    timeout: int,
    env: dict[str, str] | None = None,
    check: bool = True,
    tail_lines: int = 80,
) -> subprocess.CompletedProcess:
    """Run a noisy build/compose command, logging output to a file with a concise summary."""
    log_path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        result = subprocess.run(
            argv,
            cwd=cwd,
            env=env,
            stdout=handle,
            stderr=subprocess.STDOUT,
            timeout=timeout,
            check=False,
        )
    if result.returncode == 0:
        print(f"[evidence] {label} ok (log: {log_path.name})", flush=True)
        return result
    tail = _tail_log(log_path, max_lines=tail_lines)
    print(
        f"[evidence] {label} failed (exit {result.returncode}); last {tail_lines} lines "
        f"(full log: {log_path}):",
        flush=True,
    )
    if tail:
        print(tail, flush=True)
    if check:
        raise subprocess.CalledProcessError(result.returncode, argv)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Owned Banter Compose Level-5 evidence runner")
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--no-bootstrap", action="store_true")
    parser.add_argument(
        "--seed",
        help="Optional Banter seed to run after boot (e.g. reset-and-seed, seed:s8, seed:s0)",
    )
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()

    cmd = list(args.command)
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        raise SystemExit("Supply a Playwright/Node capture command to execute against the stack")

    cfg = json.loads(args.config.read_text())
    workspace = Path(cfg["workspace"]).resolve()
    marker = str(cfg["marker"])
    evidence_root = Path(cfg["evidence_root"]).resolve()
    artifacts_dir = evidence_root / "artifacts"
    artifacts_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
    lock_path = Path(cfg["lock_path"])
    status_file = Path(cfg["status_path"])
    minio_image = str(cfg["minio_image"])
    mailpit_image = str(cfg["mailpit_image"])
    project_name = str(cfg["compose_project"])
    override_path = evidence_root / "override.yml"

    _assert_compose_files_clean(workspace)
    lock_handle = _acquire_lock(lock_path, status_file, marker)

    def _handle_sig(_signum, _frame):
        raise KeyboardInterrupt("Evidence runner interrupted")

    signal.signal(signal.SIGTERM, _handle_sig)
    compose_started = False
    try:
        api_port = _free_port()
        _write_override(
            override_path,
            api_port=api_port,
            minio_image=minio_image,
            mailpit_image=mailpit_image,
        )
        base_cmd = _compose_cmd(project_name, workspace, override_path)
        compose_started = True
        print(f"[evidence] Booting isolated Compose stack {project_name}...", flush=True)
        up = _run_quiet(
            [*base_cmd, "up", "-d", "--build", "api"],
            cwd=workspace,
            log_path=evidence_root / "compose-up.log",
            label="docker compose up --build",
            timeout=900,
            check=False,
        )
        if up.returncode != 0:
            has_cached = (
                subprocess.run(
                    ["docker", "image", "inspect", "banter-api:latest"],
                    cwd=workspace,
                    capture_output=True,
                    check=False,
                ).returncode
                == 0
            )
            if not has_cached:
                raise RuntimeError(
                    "docker compose up --build failed and no cached banter-api:latest"
                )
            print(
                "[evidence] docker build failed; building dist/ on host and mounting "
                "onto cached banter-api:latest...",
                flush=True,
            )
            subprocess.run(
                [*base_cmd, "down", "-v", "--rmi", "local"],
                cwd=workspace,
                capture_output=True,
                check=False,
            )
            build_env = {
                **os.environ,
                "NODE_OPTIONS": "--max-old-space-size=3072",
                "npm_config_verify_deps_before_run": "false",
            }
            _run_quiet(
                ["pnpm", "exec", "tsc", "--build"],
                cwd=workspace,
                env=build_env,
                log_path=evidence_root / "host-tsc.log",
                label="host tsc --build",
                timeout=600,
            )
            _run_quiet(
                ["pnpm", "--filter", "@banter/web", "exec", "vite", "build"],
                cwd=workspace,
                env=build_env,
                log_path=evidence_root / "host-vite-build.log",
                label="host vite build",
                timeout=600,
            )
            _write_override(
                override_path,
                api_port=api_port,
                minio_image=minio_image,
                mailpit_image=mailpit_image,
                host_dist_workspace=workspace,
            )
            _run_quiet(
                [*base_cmd, "up", "-d", "api"],
                cwd=workspace,
                log_path=evidence_root / "compose-up-fallback.log",
                label="docker compose up (cached image)",
                timeout=300,
            )

        _wait_api_healthy(api_port)
        pg_port = _host_port(base_cmd, workspace, "postgres", 5432)
        mailpit_port = _host_port(base_cmd, workspace, "mailpit", 8025)
        db_url = f"postgresql://banter:banter@127.0.0.1:{pg_port}/banter"

        if args.seed:
            seed_cmd = (
                ["pnpm", f"seed:{args.seed}"]
                if args.seed in {"s0", "agent"}
                else [
                    "pnpm",
                    "--filter",
                    "@banter/testing",
                    args.seed
                    if ":" in args.seed or args.seed == "reset-and-seed"
                    else f"seed:{args.seed}",
                ]
            )
            _run_quiet(
                seed_cmd,
                cwd=workspace,
                env={
                    **os.environ,
                    "DATABASE_URL": db_url,
                    "SEED_ADMIN_PASSWORD": ADMIN_PASSWORD,
                    "SEED_S2_USER_PASSWORD": ADMIN_PASSWORD,
                    "npm_config_verify_deps_before_run": "false",
                },
                log_path=evidence_root / "seed.log",
                label=f"seed ({args.seed})",
                timeout=300,
            )
        elif not args.no_bootstrap:
            _bootstrap_admin(api_port)

        child_env = {
            **os.environ,
            "AUTOFIX_EVIDENCE_BASE_URL": f"http://127.0.0.1:{api_port}",
            "AUTOFIX_EVIDENCE_DATABASE_URL": db_url,
            "AUTOFIX_EVIDENCE_MAILPIT_URL": f"http://127.0.0.1:{mailpit_port}",
            "AUTOFIX_EVIDENCE_ADMIN_EMAIL": ADMIN_EMAIL,
            "AUTOFIX_EVIDENCE_ADMIN_PASSWORD": ADMIN_PASSWORD,
            "AUTOFIX_EVIDENCE_DIR": str(artifacts_dir),
            **(
                {"AUTOFIX_EVIDENCE_HELPERS": str(cfg["js_helper_path"])}
                if cfg.get("js_helper_path")
                else {}
            ),
            "PLAYWRIGHT_LOCAL_WORKERS": "1",
            "PLAYWRIGHT_SKIP_BROWSER_GC": "1",
            "npm_config_verify_deps_before_run": "false",
        }
        print(
            f"[evidence] Stack ready at http://127.0.0.1:{api_port}; running capture...", flush=True
        )
        subprocess.run(cmd, cwd=workspace, env=child_env, check=True, timeout=900)
        _validate_manifest(artifacts_dir)
        _assert_compose_files_clean(workspace)
        print("[evidence] Evidence pack validated; tearing down Compose stack...", flush=True)
        return 0
    finally:
        if compose_started and override_path.is_file():
            subprocess.run(
                [
                    *_compose_cmd(project_name, workspace, override_path),
                    "down",
                    "-v",
                    "--rmi",
                    "local",
                ],
                cwd=workspace,
                capture_output=True,
                timeout=300,
                check=False,
            )
        _release_lock(lock_handle, status_file)


if __name__ == "__main__":
    raise SystemExit(main())
