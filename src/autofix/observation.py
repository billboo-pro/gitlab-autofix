"""Record directly observed execution milestones and display-safe, job-owned evidence."""

import codecs
import hashlib
import json
import re
import time
import uuid
from pathlib import Path

from autofix.evidence import (
    EXTENSIONS,
    MAX_ARTIFACT_BYTES,
    MEDIA,
    allowed_source,
    append_owned,
    ensure_directory,
    read_source,
    sanitize,
    write_owned,
)
from autofix.monitoring_types import APIError, display_text, timestamp

PHASES = {
    "resolving_target",
    "preparing",
    "agent",
    "worker_checks",
    "publishing",
    "verifying_publication",
    "finalizing",
}


class ExecutionObservation:
    def __init__(self, settings, store):
        self.settings = settings
        self.store = store

    def phase(self, job, phase):
        if phase not in PHASES:
            raise ValueError("Unknown observed execution phase")
        self.store.record_observation(job.id, phase=phase, phase_observed=time.time())

    def mode(self, job):
        self.store.record_observation(
            job.id, execution_mode="dry_run" if self.settings.dry_run else "live"
        )

    def context(self, job, project, observed):
        category = "issues" if job.event.kind == "issue_fix" else "merge_requests"
        context = {
            "observed_at": timestamp(now=True),
            "project_path": project.path,
            "title": display_text(observed.get("title"), self.settings, 4096),
            "web_url": f"{self.settings.gitlab_url}/{project.path}/-/{category}/{job.event.iid}",
        }
        self.store.record_observation(job.id, context=json.dumps(context))

    def register_artifact(
        self,
        job_id,
        role,
        content,
        *,
        media_type,
        display_name,
        secrets=(),
        check_index=None,
        availability=None,
    ):
        if MEDIA.get(role) != media_type:
            raise APIError(
                422,
                "artifact_role_invalid",
                "Only explicitly allowed evidence roles and media types may be registered.",
            )
        artifact_id = str(uuid.uuid4())
        clean = (
            sanitize(content, media_type, self.settings, secrets)
            if isinstance(content, bytes)
            else None
        )
        if clean is not None and len(clean) > MAX_ARTIFACT_BYTES:
            clean = None
        relative = (
            f"job-{job_id}/{artifact_id}.{EXTENSIONS[media_type]}" if clean is not None else None
        )
        with self.store.transaction() as connection:
            if not connection.execute("SELECT 1 FROM jobs WHERE id=?", (job_id,)).fetchone():
                raise APIError(404, "job_not_found", "Unknown automation job.")
            if clean is not None:
                root = ensure_directory(self.settings.state_dir, "monitoring-files")
                write_owned(root, relative, clean)
            connection.execute(
                "INSERT INTO artifacts(id,job_id,role,display_name,media_type,relative_path,"
                "size_bytes,content_sha,availability,created,check_index) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    artifact_id,
                    job_id,
                    role,
                    display_text(display_name, self.settings, 256),
                    media_type,
                    relative,
                    len(clean) if clean is not None else None,
                    hashlib.sha256(clean).hexdigest() if clean is not None else None,
                    "available" if clean is not None else availability or "withheld",
                    time.time(),
                    check_index,
                ),
            )
        return artifact_id

    def register_private_file(self, job_id, path):
        try:
            relative = str(Path(path).relative_to(self.settings.state_dir))
        except ValueError:
            raise APIError(
                422,
                "artifact_source_not_allowed",
                "Evidence must belong to an explicitly allowed job producer.",
            ) from None
        if not allowed_source(job_id, relative):
            raise APIError(
                422,
                "artifact_source_not_allowed",
                "Internal configuration and arbitrary files cannot be registered.",
            )
        with self.store.transaction() as connection:
            if relative.startswith("logs/autofix-"):
                row = connection.execute(
                    "SELECT run_marker FROM jobs WHERE id=?", (job_id,)
                ).fetchone()
                if not row or relative != f"logs/{row['run_marker']}-mcp-preflight.log":
                    raise APIError(
                        422,
                        "artifact_source_not_allowed",
                        "This private log is not owned by the selected job.",
                    )
            connection.execute(
                "INSERT OR IGNORE INTO private_job_files VALUES (?,?)", (relative, job_id)
            )
        return relative

    def register_file(self, job_id, role, path, *, display_name, check_index=None, secrets=()):
        relative = self.register_private_file(job_id, path)
        if not allowed_source(job_id, relative, role):
            raise APIError(
                422,
                "artifact_source_not_allowed",
                "This file is not an allowed producer for the selected evidence role.",
            )
        availability = None
        try:
            content = read_source(self.settings.state_dir, relative)
        except FileNotFoundError:
            content, availability = None, "not_recorded"
        except OSError:
            content, availability = None, "withheld"
        return self.register_artifact(
            job_id,
            role,
            content,
            media_type=MEDIA[role],
            display_name=display_name,
            check_index=check_index,
            secrets=secrets,
            availability=availability,
        )

    def process_started(self, job_id, phase):
        self.store.record_observation(
            job_id, phase=phase, phase_observed=time.time(), process_started=time.time()
        )

    def process_output(self, job_id):
        self.store.record_observation(job_id, last_output=time.time())

    def start_log(self, job_id, *, output_format="opencode", secrets=()):
        return _LogCapture(self, job_id, output_format, secrets)


class _LogCapture:
    """Incremental public-display capture, separate from private OpenCode JSON logs.

    Keep complete, bounded lines before redaction. Raw tool and reasoning events never
    enter the display file. Its validated byte prefix/checksum is authoritative; a
    reader cannot accidentally return bytes appended by another file writer.
    """

    def __init__(self, observation, job_id, output_format, secrets):
        if output_format not in {"opencode", "text"}:
            raise ValueError("Unsupported display-log format")
        self.observation = observation
        self.job_id = job_id
        self.output_format = output_format
        self.secrets = secrets
        self.display_pending = ""
        self.display_secrets = tuple(
            sorted(set(observation.settings.secrets + secrets), key=len, reverse=True)
        )
        self.keep = max([64, *(len(value) for value in self.display_secrets)])
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.pending = ""
        self.dropping = False
        self.written = 0
        self.hash = hashlib.sha256()
        self.last_output = None
        self.finished = False
        self.capped = False
        self.generation = str(uuid.uuid4())
        self.artifact_id = observation.register_artifact(
            job_id,
            "execution_log",
            b"",
            media_type="text/plain",
            display_name="Display-safe execution log",
        )
        self.relative = f"job-{job_id}/{self.artifact_id}.txt"
        with observation.store.transaction() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO job_logs(job_id,artifact_id,generation,capture_state,"
                "last_output,known_size,content_sha) VALUES (?,?,?,'capturing',NULL,0,?)",
                (job_id, self.artifact_id, self.generation, self.hash.hexdigest()),
            )

    def started(self):
        self.observation.store.record_observation(
            self.job_id, phase="agent", phase_observed=time.time(), process_started=time.time()
        )

    def _line(self, line):
        if self.output_format == "text":
            return line + "\n"
        try:
            data = json.loads(line)
        except ValueError:
            return ""  # Non-display agent output is not a thought-stream fallback.
        if not isinstance(data, dict):
            return ""
        if data.get("type") == "text":
            part = data.get("part", {})
            if (
                isinstance(part, dict)
                and part.get("type") in {None, "text"}
                and isinstance(part.get("text"), str)
            ):
                return part["text"]
        if (
            data.get("type") == "message"
            and data.get("role") == "assistant"
            and isinstance(data.get("text"), str)
        ):
            return data["text"]
        return ""

    def _save(self, text):
        self.display_pending += text
        for secret in self.display_secrets:
            self.display_pending = self.display_pending.replace(secret, "[redacted]")
        complete_line = self.display_pending.endswith("\n") and all(
            "\n" not in secret for secret in self.display_secrets
        )
        cut = (
            len(self.display_pending)
            if self.finished or complete_line
            else max(0, len(self.display_pending) - self.keep)
        )
        # Never split an unknown recognizable credential into a redacted prefix
        # and an exposed suffix. Keep its whole token until a safe boundary.
        for match in re.finditer(r"\b(?:glpat-|sk-)[A-Za-z0-9_-]*", self.display_pending):
            if match.start() < cut < match.end():
                cut = match.start()
        output, self.display_pending = self.display_pending[:cut], self.display_pending[cut:]
        if len(self.display_pending) > 256 * 1024:
            self.display_pending = "[oversized display fragment withheld]\n"
        clean = display_text(output, self.observation.settings, 512 * 1024, self.secrets).encode()
        remaining = max(0, self.observation.settings.log_max_bytes - self.written)
        content = clean[:remaining].decode("utf-8", "ignore").encode()
        if content:
            append_owned(
                self.observation.settings.state_dir / "monitoring-files",
                self.relative,
                self.job_id,
                content,
            )
            self.hash.update(content)
            self.written += len(content)
        self.capped |= (
            len(clean) > len(content) or self.written >= self.observation.settings.log_max_bytes
        )
        with self.observation.store.transaction() as connection:
            connection.execute(
                "UPDATE job_logs SET known_size=?,content_sha=?,last_output=?,capture_state=? "
                "WHERE job_id=? AND generation=?",
                (
                    self.written,
                    self.hash.hexdigest(),
                    self.last_output,
                    "capped" if self.capped else "finished" if self.finished else "capturing",
                    self.job_id,
                    self.generation,
                ),
            )
            connection.execute(
                "UPDATE artifacts SET size_bytes=?,content_sha=? WHERE id=?",
                (self.written, self.hash.hexdigest(), self.artifact_id),
            )
            if self.last_output is not None:
                connection.execute(
                    "UPDATE job_observations SET last_output=? WHERE job_id=?",
                    (self.last_output, self.job_id),
                )

    def feed(self, data):
        if self.finished:
            return
        self.last_output = time.time()
        self.pending += self.decoder.decode(data)
        parts = self.pending.split("\n")
        self.pending = parts.pop()
        text = []
        for line in parts:
            if self.dropping:
                self.dropping = False
            elif len(line) <= 256 * 1024:
                text.append(self._line(line.rstrip("\r")))
            else:
                text.append("[oversized process output withheld]\n")
        if len(self.pending) > 256 * 1024:
            self.pending = ""
            self.dropping = True
            text.append("[oversized process output withheld]\n")
        self._save("".join(text))

    def finish(self):
        if self.finished:
            return
        self.pending += self.decoder.decode(b"", final=True)
        self.finished = True
        self._save(self._line(self.pending) if self.pending and not self.dropping else "")
        self.pending = ""
