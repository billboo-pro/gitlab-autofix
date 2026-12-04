"""Standalone owned PG check helper copied into an authorized clone's .git directory."""

import argparse
import json
import os
import re
import selectors
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit


def checked_environment(env):
    marker = env.get("AUTOFIX_TEST_PG_LEASE", "")
    if not re.fullmatch(r"autofix-[a-f0-9]{32}", marker):
        raise RuntimeError("No approved PostgreSQL fixture lease was supplied")
    suffix = marker[8:]
    url = urlsplit(env.get("DATABASE_URL", ""))
    password = env.get("PGPASSWORD", "")
    if (
        env.get("PGHOST") != "127.0.0.1"
        or env.get("PGUSER") != "af_" + suffix
        or env.get("PGDATABASE") != "af_db_" + suffix
        or len(password) < 32
        or url.hostname != "127.0.0.1"
        or url.username != env["PGUSER"]
        or url.path != "/" + env["PGDATABASE"]
        or unquote(url.password or "") != password
        or str(url.port) != env.get("PGPORT")
        or url.query
        or url.fragment
    ):
        raise RuntimeError("PostgreSQL fixture credentials/target do not match the supplied lease")
    result = {
        key: value
        for key, value in env.items()
        if not key.startswith(("OPENCODE_", "TEST_PG_"))
        and key not in {"GITLAB_TOKEN", "WEBHOOK_SECRET"}
    }
    result["NODE_ENV"] = "test"
    result["MIGRATE_LOCK_TIMEOUT_MS"] = "5000"
    return result


def require_pass(summary, *, expected_path=None, minimum_cases=1):
    if not isinstance(summary, dict):
        raise RuntimeError("Required PostgreSQL check returned invalid structured evidence")
    total = summary.get("numTotalTests", 0)
    if (
        type(total) is not int
        or total < minimum_cases
        or summary.get("success") is not True
        or summary.get("numPassedTests") != total
        or summary.get("numFailedTests", 0)
        or summary.get("numPendingTests", 0)
        or summary.get("numTodoTests", 0)
    ):
        raise RuntimeError(
            "Required PostgreSQL check failed, skipped, was todo, or executed zero tests"
        )
    suites = summary.get("testResults", [])
    if expected_path is not None and (not isinstance(suites, list) or not suites):
        raise RuntimeError(
            "Required check has no file/case identity; aggregate counts are not proof"
        )
    observed = 0
    for suite in suites:
        if expected_path is not None:
            name = suite.get("name") if isinstance(suite, dict) else None
            if not isinstance(name, str) or Path(name).resolve() != Path(expected_path).resolve():
                raise RuntimeError("Required check result belongs to a different test file")
        for test in suite.get("assertionResults", []):
            if test.get("status") != "passed":
                raise RuntimeError("Required PostgreSQL case did not execute and pass")
            if expected_path is not None and (
                not isinstance(test.get("fullName"), str) or not test["fullName"].strip()
            ):
                raise RuntimeError("Required check case has no identity")
            observed += 1
    if expected_path is not None and observed != total:
        raise RuntimeError("Required check case coverage does not match the reported counts")
    return total


def command(argv, cwd, env, timeout, *, quiet_on_success=False):
    process = subprocess.Popen(
        argv,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    selector = selectors.DefaultSelector()
    selector.register(process.stdout, selectors.EVENT_READ)
    output = bytearray()
    truncated = False
    deadline = time.monotonic() + timeout
    try:
        while selector.get_map():
            if time.monotonic() >= deadline:
                raise RuntimeError("Individual PostgreSQL check timed out; this is not a pass")
            for key, _ in selector.select(0.2):
                value = os.read(key.fileobj.fileno(), 65536)
                if not value:
                    selector.unregister(key.fileobj)
                    continue
                output.extend(value)
                if len(output) > 65536:
                    del output[: len(output) - 65536]
                    truncated = True
        process.wait(timeout=5)
        if not quiet_on_success or process.returncode != 0:
            text = output.decode(errors="replace")
            if truncated:
                # Discard a clipped line, including possible partial secrets.
                text = text.partition("\n")[2]
            for secret in (env["PGPASSWORD"], env["DATABASE_URL"]):
                text = text.replace(secret, "<REDACTED>")
            if text:
                print(text, end="" if text.endswith("\n") else "\n", flush=True)
        return process.returncode
    finally:
        selector.close()
        if process.stdout:
            process.stdout.close()
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=2)


def main():
    parser = argparse.ArgumentParser(description="Run selected real-PG checks using an owned lease")
    parser.add_argument("--workers", type=int, required=True)
    parser.add_argument(
        "--timeout", type=int, default=600, help="Per-command timeout, not an agent watchdog"
    )
    parser.add_argument("paths", nargs="+")
    args = parser.parse_args()
    if not 1 <= args.workers <= 2 or not 1 <= args.timeout <= 1800:
        raise RuntimeError("Invalid bounded PostgreSQL check budget")
    root = Path(__file__).resolve().parent.parent
    if Path.cwd().resolve() != root:
        raise RuntimeError("Run the owned helper from its authorized clone")
    env = checked_environment(os.environ)
    for key in ("VITEST_MAX_FORKS", "VITEST_MAX_THREADS"):
        env[key] = str(args.workers)
    for key in ("VITEST_MIN_FORKS", "VITEST_MIN_THREADS"):
        env[key] = "1"
    paths = []
    for raw in args.paths:
        path = (root / raw).resolve()
        if (
            not path.is_relative_to(root)
            or not path.is_file()
            or not path.name.endswith((".pg.test.ts", ".uat.test.ts"))
        ):
            raise RuntimeError(
                "Select explicit existing PG/UAT test paths inside the authorized clone"
            )
        paths.append("./" + str(path.relative_to(root)))
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    parent = env.get("AUTOFIX_TEST_PG_EVIDENCE_DIR")
    if parent:
        parent = Path(parent)
        if parent.is_symlink():
            raise RuntimeError("Refusing a symlinked verification evidence directory")
        parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    elif Path("/tmp/opencode").is_dir():
        parent = Path("/tmp/opencode")
    evidence = Path(tempfile.mkdtemp(prefix="autofix-pg-evidence-", dir=parent))
    records = []
    try:
        if command(["pnpm", "migrate"], root, env, args.timeout, quiet_on_success=True):
            raise RuntimeError("Migration failed; required PostgreSQL checks were not run")
        print("PASS: pnpm migrate", flush=True)
        total = 0
        for index, path in enumerate(paths, 1):
            report = evidence / f"vitest-{index}.json"
            record = {"path": path, "exit": None, "passed": False}
            records.append(record)
            record["exit"] = command(
                [
                    "pnpm",
                    "exec",
                    "vitest",
                    "run",
                    path,
                    "--pool=forks",
                    "--no-file-parallelism",
                    f"--maxWorkers={args.workers}",
                    "--minWorkers=1",
                    "--reporter=json",
                    f"--outputFile={report}",
                ],
                root,
                env,
                args.timeout,
                quiet_on_success=True,
            )
            if not report.is_file() or report.stat().st_size > 4 * 1024 * 1024:
                raise RuntimeError("Required PostgreSQL check has no bounded structured result")
            content = report.read_text()
            for secret in (env["PGPASSWORD"], env["DATABASE_URL"]):
                content = content.replace(secret, "<REDACTED>")
            report.write_text(content)
            report.chmod(0o600)
            summary = json.loads(content)
            for suite in summary.get("testResults", []):
                for case in suite.get("assertionResults", []):
                    if case.get("status") == "failed":
                        for message in case.get("failureMessages", [])[:2]:
                            if isinstance(message, str):
                                print(message[:1200], flush=True)
            if record["exit"]:
                raise RuntimeError("Individual PostgreSQL check exited unsuccessfully")
            count = require_pass(summary, expected_path=root / path)
            record.update({"passed": True, "executed_cases": count})
            total += count
            print(f"PASS: {path}: {count} executed, zero skipped/todo", flush=True)
    finally:
        for retained in evidence.glob("vitest-*.json"):
            if retained.is_symlink() or not retained.is_file():
                continue
            if retained.stat().st_size > 4 * 1024 * 1024:
                retained.write_text('{"error":"oversized raw reporter rejected"}')
            else:
                content = retained.read_text()
                for secret in (env["PGPASSWORD"], env["DATABASE_URL"]):
                    content = content.replace(secret, "<REDACTED>")
                retained.write_text(content)
            retained.chmod(0o600)
        receipt = evidence / "summary.json"
        receipt.touch(mode=0o600)
        receipt.write_text(json.dumps({"checks": records}, indent=2))
        print(f"PostgreSQL evidence: {evidence}", flush=True)
    print(
        f"PostgreSQL verification complete: {total} executed cases; "
        "fixture cleanup is owned by autofix."
    )


if __name__ == "__main__":
    try:
        main()
    except (
        RuntimeError,
        OSError,
        ValueError,
        subprocess.SubprocessError,
        KeyboardInterrupt,
    ) as exc:
        reason = str(exc)
        for key in ("PGPASSWORD", "DATABASE_URL"):
            secret = os.environ.get(key, "")
            if secret:
                reason = reason.replace(secret, "<REDACTED>")
        print(reason[:1500], file=sys.stderr)
        print(
            "PostgreSQL verification incomplete; report needs_human, not a pass.", file=sys.stderr
        )
        sys.exit(1)
