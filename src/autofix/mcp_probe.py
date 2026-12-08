"""Bounded read-only stdio probe of the private worker's GitLab MCP server profile."""

import json
import os
import re
import selectors
import signal
import subprocess
import time
from pathlib import Path

from autofix import __version__
from autofix.models import Identity
from autofix.processes import kill_tagged
from autofix.rules import issue_ready
from autofix.targets import ExecutionTarget
from autofix.text import SecretStream
from autofix.workspaces import safe_environment


class MCPError(RuntimeError):
    pass


def _identifier(value):
    # The pinned MCP normalizes GitLab's numeric IDs to decimal strings.
    if type(value) is int and value > 0:
        return value
    if isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,18}", value):
        return int(value)
    return None


class GitLabMCPProbe:
    def __init__(
        self,
        server: dict,
        workspace: Path,
        marker: str,
        stop,
        log_path: Path,
        secrets: tuple[str, ...],
    ):
        if server.get("type") != "local" or server.get("disabled"):
            raise MCPError("Worker MCP preflight requires its enabled local GitLab server")
        command = server.get("command")
        if (
            not isinstance(command, list)
            or not command
            or any(not isinstance(x, str) for x in command)
        ):
            raise MCPError("Invalid private worker MCP command")
        env = {**safe_environment(), **server.get("environment", {}), "AUTOFIX_JOB_ID": marker}
        self.marker, self.stop = marker, stop
        self.process = None
        self.selector = selectors.DefaultSelector()
        self.pending = {}
        self.stdout = bytearray()
        self.sequence = 0
        self.stream = SecretStream(secrets)
        self.written = 0
        log_path.touch(mode=0o600)
        self.log = log_path.open("w")
        try:
            self.process = subprocess.Popen(
                command,
                cwd=workspace,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
            )
            self.selector.register(self.process.stdout, selectors.EVENT_READ, "stdout")
            self.selector.register(self.process.stderr, selectors.EVENT_READ, "stderr")
        except Exception:
            self.close()
            raise

    def send(self, message: dict):
        self.process.stdin.write((json.dumps({"jsonrpc": "2.0", **message}) + "\n").encode())
        self.process.stdin.flush()

    def request(self, method: str, params: dict | None = None) -> dict:
        self.sequence += 1
        sequence = self.sequence
        self.send(
            {"id": sequence, "method": method, **({"params": params} if params is not None else {})}
        )
        deadline = time.monotonic() + 60
        while sequence not in self.pending:
            if self.stop.is_set():
                raise MCPError("Worker MCP preflight canceled; no agent launched")
            if time.monotonic() >= deadline:
                raise MCPError("Worker MCP read timed out; no agent launched")
            if not self.selector.get_map():
                raise MCPError("Worker MCP exited without completing its read")
            for key, _ in self.selector.select(0.2):
                chunk = os.read(key.fileobj.fileno(), 65536)
                if not chunk:
                    self.selector.unregister(key.fileobj)
                    continue
                if key.data == "stderr":
                    clean = self.stream.feed(chunk.decode(errors="replace"))
                    if self.written < 65536:
                        self.log.write(clean[: 65536 - self.written])
                        self.log.flush()
                        self.written += len(clean)
                    continue
                self.stdout.extend(chunk)
                if len(self.stdout) > 4 * 1024 * 1024:
                    raise MCPError("Worker MCP response exceeded its bounded protocol budget")
                while b"\n" in self.stdout:
                    line, _, remainder = self.stdout.partition(b"\n")
                    self.stdout = bytearray(remainder)
                    try:
                        message = json.loads(line)
                    except ValueError as exc:
                        raise MCPError("Worker MCP emitted non-protocol stdout") from exc
                    if not isinstance(message, dict):
                        raise MCPError("Worker MCP returned an invalid protocol message")
                    if "id" in message and "method" not in message:
                        self.pending[message["id"]] = message
                    elif "id" in message:
                        self.send(
                            {
                                "id": message["id"],
                                "error": {
                                    "code": -32601,
                                    "message": "Read-only preflight supports no client requests",
                                },
                            }
                        )
        message = self.pending.pop(sequence)
        if "error" in message or not isinstance(message.get("result"), dict):
            raise MCPError("Worker MCP protocol read failed")
        return message["result"]

    def tool(self, schema: dict, arguments: dict, projection: str) -> dict:
        if "jmespath" in schema.get("inputSchema", {}).get("properties", {}):
            arguments = {**arguments, "jmespath": projection}
        result = self.request("tools/call", {"name": schema["name"], "arguments": arguments})
        text = "\n".join(
            item.get("text", "") for item in result.get("content", []) if item.get("type") == "text"
        )
        status = re.search(r"\b(401|403|404)\b", text) if result.get("isError") else None
        if result.get("isError"):
            raise MCPError(
                "Worker GitLab MCP read failed" + (f" (HTTP {status[1]})" if status else "")
            )
        data = result.get("structuredContent")
        if not isinstance(data, dict):
            try:
                data = json.loads(text)
            except ValueError as exc:
                raise MCPError("Worker GitLab MCP read returned no structured evidence") from exc
        if not isinstance(data, dict):
            raise MCPError("Worker GitLab MCP read returned invalid evidence")
        return data

    def verify(
        self,
        target: ExecutionTarget,
        owner_id: int | None,
        *,
        issue_iid: int | None = None,
        issue_label: str = "ready-for-agent",
    ) -> dict:
        initialized = self.request(
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "autofix-preflight", "version": __version__},
            },
        )
        self.send({"method": "notifications/initialized"})
        tools = {}
        required = (
            {"whoami", "get_issue", "get_branch"}
            if target.create_mr
            else {"whoami", "get_merge_request"}
        )
        cursor = None
        for _ in range(8):
            page = self.request("tools/list", {"cursor": cursor} if cursor else {})
            tools.update({item["name"]: item for item in page.get("tools", [])})
            if required <= tools.keys():
                break
            cursor = page.get("nextCursor")
            if not cursor:
                break
        if not required <= tools.keys():
            raise MCPError("Worker MCP catalog lacks the required target authority reads")
        identity = self.tool(tools["whoami"], {}, "{id: id}")
        identity_id = _identifier(identity.get("id"))
        if identity_id is None or (owner_id is not None and identity_id != owner_id):
            raise MCPError("Worker MCP identity does not match approved ownership")
        if target.create_mr:
            if (
                _identifier(issue_iid) is None
                or target.mr_iid is not None
                or target.source_sha
                or target.source_branch_exists is not False
                or not isinstance(target.base_branch_sha, str)
                or not re.fullmatch(r"[a-f0-9]{40}", target.base_branch_sha)
            ):
                raise MCPError(
                    "New issue MCP authority requires its originating issue and pinned base"
                )
            issue = self.tool(
                tools["get_issue"],
                {"project_id": str(target.project_id), "issue_iid": str(issue_iid)},
                "{iid: iid, project_id: project_id, state: state, assignees: assignees, "
                "assignee_ids: assignee_ids, labels: labels, issue_type: issue_type}",
            )
            branch = self.tool(
                tools["get_branch"],
                {"project_id": str(target.project_id), "branch_name": target.target_branch},
                "{name: name, sha: commit.id}",
            )
            head = branch.get("sha") or (branch.get("commit") or {}).get("id")
            if (
                _identifier(issue.get("iid")) != issue_iid
                or _identifier(issue.get("project_id")) != target.project_id
                or not issue_ready(
                    issue, Identity(identity_id, "worker-preflight"), issue_label
                )
                or branch.get("name") != target.target_branch
                or not isinstance(head, str)
                or not re.fullmatch(r"[a-f0-9]{40}", head)
            ):
                raise MCPError(
                    "Worker MCP issue eligibility/project or pinned target base did not match"
                )
            return {
                "verified": True,
                "identity_id": identity_id,
                "project_id": target.project_id,
                "issue_iid": issue_iid,
                "mr_iid": None,
                "base_branch_sha": head,
                "server_version": initialized.get("serverInfo", {}).get("version"),
                "branch_absence_owner": "backend target resolver/publisher",
                "provenance": "private worker GitLab stdio server profile; not interactive MCP",
            }
        mr = self.tool(
            tools["get_merge_request"],
            {"project_id": str(target.project_id), "merge_request_iid": str(target.mr_iid)},
            "{iid: iid, state: state, author_id: author.id, project_id: project_id, "
            "source_project_id: source_project_id, source_branch: source_branch, "
            "target_branch: target_branch, sha: sha, head_sha: diff_refs.head_sha}",
        )
        author = _identifier(mr.get("author_id") or (mr.get("author") or {}).get("id"))
        head = mr.get("head_sha") or (mr.get("diff_refs") or {}).get("head_sha") or mr.get("sha")
        source_project = mr.get("source_project_id")
        if (
            identity_id is None
            or identity_id != author
            or (owner_id is not None and identity_id != owner_id)
            or _identifier(mr.get("iid")) != target.mr_iid
            or mr.get("state") != "opened"
            or _identifier(mr.get("project_id")) != target.project_id
            or (source_project is not None and _identifier(source_project) != target.project_id)
            or mr.get("source_branch") != target.branch
            or mr.get("target_branch") != target.target_branch
            or head != target.source_sha
        ):
            raise MCPError("Worker MCP identity/MR authority or pinned revision did not match")
        return {
            "verified": True,
            "identity_id": identity_id,
            "project_id": target.project_id,
            "mr_iid": target.mr_iid,
            "source_sha": head,
            "server_version": initialized.get("serverInfo", {}).get("version"),
            "source_project_id_available": source_project is not None,
            "fork_eligibility_owner": "backend target resolver/publisher",
            "provenance": "private worker GitLab stdio server profile; not interactive MCP",
        }

    def close(self):
        if self.process:
            try:
                os.killpg(self.process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            kill_tagged(self.marker)
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
            for pipe in (self.process.stdin, self.process.stdout, self.process.stderr):
                if pipe:
                    pipe.close()
        self.selector.close()
        clean = self.stream.feed("", final=True)
        if self.written < 65536:
            self.log.write(clean[: 65536 - self.written])
        self.log.close()
