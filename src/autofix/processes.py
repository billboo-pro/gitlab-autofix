"""Lifecycle control for private OpenCode runs, including detached MCP processes."""

import codecs
import logging
import os
import selectors
import shutil
import signal
import subprocess
import threading
import time
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path

from autofix.text import SecretStream

log = logging.getLogger(__name__)


def available_memory_mb() -> int:
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    except (OSError, ValueError):
        pass
    return 0  # Fail closed on an unsupported platform.


def tagged_pids(marker: str) -> list[int]:
    wanted = f"AUTOFIX_JOB_ID={marker}".encode()
    result = []
    for path in Path("/proc").iterdir():
        if not path.name.isdigit() or int(path.name) == os.getpid():
            continue
        try:
            if wanted in (path / "environ").read_bytes().split(b"\0"):
                result.append(int(path.name))
        except OSError:
            continue
    return result


def _signal_tagged(pid: int, marker: str, sig: signal.Signals) -> None:
    fd = None
    try:
        # A pidfd protects against signalling an unrelated process if a PID gets reused.
        if hasattr(os, "pidfd_open"):
            fd = os.pidfd_open(pid)
        if f"AUTOFIX_JOB_ID={marker}".encode() not in Path(
            f"/proc/{pid}/environ"
        ).read_bytes().split(b"\0"):
            return
        if fd is not None:
            signal.pidfd_send_signal(fd, sig)
        else:
            os.kill(pid, sig)
    except (OSError, ProcessLookupError):
        pass
    finally:
        if fd is not None:
            os.close(fd)


def kill_tagged(marker: str) -> None:
    if not marker.startswith("autofix-"):
        return
    for pid in tagged_pids(marker):
        _signal_tagged(pid, marker, signal.SIGTERM)
    # Repeat the sweep: a process could have spawned another child during termination.
    for _ in range(3):
        time.sleep(0.1)
        pids = tagged_pids(marker)
        if not pids:
            break
        for pid in pids:
            _signal_tagged(pid, marker, signal.SIGKILL)


def stop_scope(marker: str) -> None:
    if not marker.startswith("autofix-") or not shutil.which("systemctl"):
        return
    for operation in (["kill", "--signal=KILL", "--kill-whom=all"], ["stop"]):
        try:
            subprocess.run(
                ["systemctl", "--user", *operation, f"{marker}.scope"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass


def _tagged_rss_mb(marker: str) -> int:
    total = 0
    for pid in tagged_pids(marker):
        try:
            for line in Path(f"/proc/{pid}/status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    total += int(line.split()[1])
        except (OSError, ValueError):
            continue
    return total // 1024


def _scope_memory(marker: str) -> Path | None:
    try:
        result = subprocess.run(
            [
                "systemctl",
                "--user",
                "show",
                f"{marker}.scope",
                "--property=ControlGroup",
                "--value",
            ],
            capture_output=True,
            text=True,
            timeout=2,
        )
        group = result.stdout.strip()
        if result.returncode == 0 and group.startswith("/"):
            return Path("/sys/fs/cgroup") / group.lstrip("/") / "memory.peak"
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


@dataclass(frozen=True)
class ProcessResult:
    returncode: int
    output: str
    peak_mb: int
    cancelled: bool = False
    timed_out: bool = False


class Supervisor:
    def __init__(self, scope: str = "auto", memory_mb: int = 4096):
        self.memory_mb = memory_mb
        self.scoped = False
        if scope != "off" and shutil.which("systemd-run"):
            try:
                probe = subprocess.run(
                    ["systemctl", "--user", "show-environment"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=3,
                )
                self.scoped = probe.returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                pass
        if scope == "on" and not self.scoped:
            raise RuntimeError("SYSTEMD_SCOPE=on needs a reachable systemd user manager")
        if not self.scoped:
            log.warning(
                "No per-job cgroup; using process groups and job-tag sweeps (not a sandbox)"
            )

    def run(
        self,
        command: list[str],
        *,
        cwd: Path,
        env: dict[str, str],
        marker: str,
        stop: threading.Event,
        log_path: Path,
        log_limit: int,
        secrets: tuple[str, ...] = (),
        on_start=None,
        on_exit=None,
        on_output=None,
        launch_admission=None,
        max_seconds: float | None = None,
    ) -> ProcessResult:
        admission = launch_admission() if launch_admission else nullcontext()
        with admission as permit:
            result = self._run(
                command,
                cwd=cwd,
                env=env,
                marker=marker,
                stop=stop,
                log_path=log_path,
                log_limit=log_limit,
                secrets=secrets,
                on_start=on_start,
                on_exit=on_exit,
                on_output=on_output,
                max_seconds=max_seconds,
            )
            if permit is not None:
                permit.complete()
            return result

    def _run(
        self,
        command: list[str],
        *,
        cwd: Path,
        env: dict[str, str],
        marker: str,
        stop: threading.Event,
        log_path: Path,
        log_limit: int,
        secrets: tuple[str, ...] = (),
        on_start=None,
        on_exit=None,
        on_output=None,
        max_seconds: float | None = None,
    ) -> ProcessResult:
        if self.scoped:
            properties = ["--property=MemoryAccounting=yes"]
            if self.memory_mb:
                properties.append(f"--property=MemoryMax={self.memory_mb}M")
            command = [
                "systemd-run",
                "--user",
                "--scope",
                "--quiet",
                "--collect",
                "--expand-environment=no",
                f"--unit={marker}",
                *properties,
                "--",
                *command,
            ]
        env = {**env, "AUTOFIX_JOB_ID": marker}
        log_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        log_path.touch(mode=0o600)
        if stop.is_set():
            return ProcessResult(-signal.SIGTERM, "", 0, cancelled=True)
        process = subprocess.Popen(
            command,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        output = bytearray()
        peak_mb = 0
        peak_file = None
        cancelled = False
        timed_out = False
        sample_at = 0.0
        deadline = time.monotonic() + max_seconds if max_seconds is not None else None
        selector = selectors.DefaultSelector()
        selector.register(process.stdout, selectors.EVENT_READ)
        written = 0
        finalized = False
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        stream = SecretStream(secrets)

        def finalize() -> None:
            nonlocal finalized
            if not finalized:
                finalized = True
                if on_exit:
                    on_exit(process)
                else:
                    self.cleanup(marker, process)

        try:
            if on_start:
                on_start(process)
            with log_path.open("w") as logfile:

                def read_available(wait: float) -> None:
                    nonlocal written
                    for key, _ in selector.select(wait):
                        data = os.read(key.fileobj.fileno(), 65536)
                        if not data:
                            selector.unregister(key.fileobj)
                            continue
                        if on_output:
                            on_output(data)
                        output.extend(data)
                        if len(output) > 4 * 1024 * 1024:
                            del output[: len(output) - 4 * 1024 * 1024]
                        if written < log_limit:
                            clean = stream.feed(decoder.decode(data))
                            logfile.write(clean[: log_limit - written])
                            logfile.flush()
                            written += len(clean)

                while process.poll() is None:
                    read_available(0.2)
                    now = time.monotonic()
                    if now >= sample_at:
                        if self.scoped and peak_file is None:
                            peak_file = _scope_memory(marker)
                        try:
                            measured = (
                                int(peak_file.read_text()) // 1024**2
                                if peak_file
                                else _tagged_rss_mb(marker)
                            )
                            peak_mb = max(peak_mb, measured)
                        except (OSError, ValueError):
                            pass
                        sample_at = now + 2
                    if stop.is_set():
                        cancelled = True
                        break
                    if deadline is not None and now >= deadline:
                        # A wall-clock cap cannot distinguish productive work from a hang;
                        # it is a queue-blocking safety net, reported for human review.
                        timed_out = True
                        cancelled = True
                        break
                # Cleanup runs on normal completion too, before waiting for inherited pipes.
                finalize()
                process.wait(timeout=5)
                drain_deadline = time.monotonic() + 1
                while selector.get_map() and time.monotonic() < drain_deadline:
                    read_available(0.1)
                clean = stream.feed(decoder.decode(b"", final=True), final=True)
                if written < log_limit:
                    logfile.write(clean[: log_limit - written])
                    written += len(clean)
                if written >= log_limit:
                    logfile.write("\n[log size limit reached]\n")
        finally:
            finalize()
            selector.close()
            if process.stdout:
                process.stdout.close()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        return ProcessResult(
            process.returncode,
            output.decode(errors="replace"),
            peak_mb,
            cancelled,
            timed_out,
        )

    def cleanup(self, marker: str, process=None) -> None:
        if process:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        if self.scoped:
            stop_scope(marker)
        kill_tagged(marker)
        if process and process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        if process:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError("Owned job process teardown was not verified") from exc
        if tagged_pids(marker):
            raise RuntimeError("Owned job children remain; teardown was not verified")
