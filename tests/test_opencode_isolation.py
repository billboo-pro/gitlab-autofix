"""Optional offline check against an installed OpenCode V2, never the shared service."""

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace

import pytest
import requests

from autofix.models import Event, Job
from autofix.processes import ProcessResult, Supervisor, kill_tagged
from autofix.runner import Runner


@contextmanager
def private_server(binary, workspace, env, tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    marker = "autofix-" + uuid.uuid4().hex
    base = f"http://127.0.0.1:{port}"
    client = requests.Session()
    client.trust_env = False
    client.auth = ("opencode", "offline-test-password")
    supervisor = Supervisor("off", 0)
    with (tmp_path / f"{marker}.log").open("w") as logfile:
        process = subprocess.Popen(
            [binary, "serve", "--hostname", "127.0.0.1", "--port", str(port)],
            cwd=workspace,
            env={
                **env,
                "AUTOFIX_JOB_ID": marker,
                "OPENCODE_PASSWORD": "offline-test-password",
            },
            stdin=subprocess.DEVNULL,
            stdout=logfile,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                assert process.poll() is None, "Private OpenCode probe exited during startup"
                try:
                    if client.get(f"{base}/api/info", timeout=0.5).status_code == 200:
                        break
                except requests.RequestException:
                    pass
                time.sleep(0.05)
            else:
                pytest.fail("Private OpenCode probe did not become ready")
            yield client, base, process
        finally:
            if process.poll() is None:
                supervisor.cleanup(marker, process)
            else:
                kill_tagged(marker)
            process.wait(timeout=5)
            client.close()


@pytest.mark.parametrize("storage", ["owned", "persistent-control"])
def test_real_opencode_restart_cannot_recover_owned_session(
    settings, tmp_path, monkeypatch, storage
):
    binary = shutil.which("opencode")
    if not binary:
        pytest.skip("OpenCode is not installed; fake-process regression tests still run")
    version = subprocess.run(
        [binary, "--version"], capture_output=True, text=True, timeout=10, check=True
    )
    if "v2." not in version.stdout:
        pytest.skip("This optional probe requires OpenCode V2")

    home = tmp_path / "home"
    workspace = tmp_path / "workspace"
    home.mkdir()
    workspace.mkdir()
    monkeypatch.setenv("HOME", str(home))
    # No real provider, plugin, MCP server, credentials or model request is permitted.
    config = tmp_path / "opencode.json"
    config.write_text(
        json.dumps(
            {
                "snapshots": False,
                "warming": False,
                "mcp": {
                    "servers": {
                        "gitlab": {
                            "type": "local",
                            "command": [sys.executable, "-c", "raise SystemExit(1)"],
                        }
                    }
                },
                "policies": [
                    {"action": "provider.use", "resource": "*", "effect": "deny"},
                    {"action": "integration.use", "resource": "*", "effect": "deny"},
                ],
            }
        )
    )
    settings = replace(settings, opencode_config=config, opencode_bin=binary)
    captured = {}
    private_config = tmp_path / "private-profile.json"

    def capture(command, **kwargs):
        assert "--standalone" in command
        captured.update(kwargs["env"])
        private_config.write_text(
            settings.state_dir.joinpath("runtime", "autofix-probe.json").read_text()
        )
        return ProcessResult(0, '<autofix_result>{"outcome":"reported"}</autofix_result>', 0)

    Runner(settings).run(
        Job(1, "probe", Event("mr_success", 123, 45, branch="fix/example")),
        settings.projects[123],
        workspace,
        "Offline storage probe",
        "autofix-probe",
        threading.Event(),
        report_only=True,
        supervisor=SimpleNamespace(run=capture),
    )
    captured["OPENCODE_CONFIG"] = str(private_config)
    if storage == "persistent-control":
        # Safely demonstrate the pre-fix behavior in a throwaway HOME, not personal history.
        captured.pop("OPENCODE_DB", None)
    with private_server(binary, workspace, captured, tmp_path) as (client, base, process):
        response = client.post(
            f"{base}/api/session",
            json={"title": "autofix restart probe", "location": {"directory": str(workspace)}},
            timeout=5,
        )
        response.raise_for_status()
        session_id = response.json()["data"]["id"]
        response = client.post(
            f"{base}/api/session/{session_id}/prompt",
            json={"text": "Offline pending input; do not execute", "resume": False},
            timeout=5,
        )
        response.raise_for_status()
        # Simulate a hard crash: no graceful session abort or application cleanup can run.
        os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=5)
    with private_server(binary, workspace, captured, tmp_path) as (client, base, _process):
        response = client.get(f"{base}/api/session/{session_id}", timeout=5)
        assert response.status_code == (200 if storage == "persistent-control" else 404)
