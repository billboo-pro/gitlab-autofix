"""Display-safe values and errors shared by the monitoring modules."""

import json
import math
import re
import time
from datetime import UTC, datetime

from autofix.text import redact

OUTCOMES = {
    "published",
    "reported",
    "needs_human",
    "not_a_code_issue",
    "skipped",
    "canceled",
    "dry_run",
}


class APIError(RuntimeError):
    def __init__(
        self,
        status,
        code,
        message,
        *,
        fields=None,
        related_job_ids=None,
        action_id=None,
        retry_after=None,
    ):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.fields = fields or []
        self.related_job_ids = (related_job_ids or [])[:100]
        self.action_id = action_id
        self.retry_after = retry_after

    def body(self, request_id):
        return {
            "error": {
                "code": self.code,
                "message": self.message,
                "fields": self.fields,
                "related_job_ids": self.related_job_ids,
            },
            "action_id": self.action_id,
            "request_id": request_id,
        }


def timestamp(value=None, *, now=False):
    if now:
        value = time.time()
    if type(value) not in {int, float} or not math.isfinite(value):
        return None
    try:
        return (
            datetime.fromtimestamp(value, UTC)
            .isoformat(timespec="microseconds")
            .replace("+00:00", "Z")
        )
    except (ValueError, OverflowError, OSError):
        return None


def object_json(value):
    try:
        result = json.loads(value) if value else {}
        return result if isinstance(result, dict) else {}
    except (ValueError, TypeError):
        return {}


def display_text(value, settings, limit=8192, secrets=()):
    if not isinstance(value, str):
        return None
    value = redact(value, settings.secrets + secrets)
    for path in sorted(
        {str(settings.state_dir), str(settings.workspace_dir), str(settings.root)},
        key=len,
        reverse=True,
    ):
        value = value.replace(path, "[private path]")
    value = re.sub(
        r"(?<![:/\w])/(?:home|tmp|etc|var|run|mnt|root)/[^\s\"'<>]+", "[private path]", value
    )
    value = re.sub(r"(?i)\bauthorization\s*[:=][^\r\n]*", "authorization=[redacted]", value)
    value = re.sub(
        r"""(?i)\b(password|secret|access_token|api_key|cookie)["']?\s*[:=]\s*(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s,;]+)""",
        r"\1=[redacted]",
        value,
    )
    value = re.sub(r"(?i)([a-z][a-z0-9+.-]*://)[^/\s@]+@", r"\1[redacted]@", value)
    value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", value)
    return value[:limit]
