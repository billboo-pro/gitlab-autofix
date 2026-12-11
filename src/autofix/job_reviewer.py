"""Layer-2 bounded `job_reviewer` judge/dispatcher.

Strictly read-only judge (never edits code, never pushes, never bypasses security
or policy guards):
1. Visual Evidence Gate (`review_evidence_pack`): inspects captured Compose PNG
   screenshots against their claimed captions before uploading to GitLab.
2. `needs_human` Triage-with-Hint (`triage_needs_human`): inspects a failed job's
   summary, workspace diff stat, and redacted log tail, returning a strict JSON
   decision (`replay` | `resume` with a 1-2 sentence hint | `needs_human` summary).
"""

import base64
import json
import logging
import re
from pathlib import Path

import requests

from autofix.evidence_pack import ValidatedEvidencePack
from autofix.text import redact
from autofix.workspaces import WorkspaceError, git, safe_environment

log = logging.getLogger(__name__)

DEFAULT_JOB_REVIEWER_MODEL = "litellm/gpt-6.1-sol"
MAX_REVIEW_IMAGES = 6
MAX_IMAGE_BYTES = 4 * 1024 * 1024
REVIEW_TIMEOUT_SECONDS = 45
MAX_HINT_CHARS = 400
MAX_SUMMARY_CHARS = 240
MAX_LOG_TAIL_LINES = 60
MAX_LOG_TAIL_CHARS = 4000


def _resolve_gateway(settings) -> tuple[str, str] | None:
    """Return (chat_completions_url, api_key) from settings, or None if unavailable."""
    api_key = getattr(settings, "provider_api_key", "") or ""
    if not api_key:
        return None
    config_path = getattr(settings, "opencode_config", None)
    if config_path is None:
        return None
    try:
        data = json.loads(Path(config_path).read_text())
    except (OSError, ValueError):
        return None
    litellm = (data.get("providers") or {}).get("litellm") or {}
    base_url = (
        (litellm.get("settings") or {}).get("baseURL")
        or (litellm.get("options") or {}).get("baseURL")
        or ""
    )
    if not isinstance(base_url, str) or not base_url.startswith(("http://", "https://")):
        return None
    return base_url.rstrip("/") + "/chat/completions", api_key


def _strip_provider(model: str) -> str:
    return model.split("/", 1)[1] if "/" in model else model


def _extract_json_object(text: str) -> dict | None:
    raw = (text or "").strip()
    if not raw:
        return None
    # Strip optional markdown code fences.
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.S)
    if fenced:
        raw = fenced.group(1)
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        pass
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(raw[start : end + 1])
            return parsed if isinstance(parsed, dict) else None
        except ValueError:
            return None
    return None


def _chat_json(
    settings,
    model: str,
    messages: list[dict],
    *,
    session_factory=None,
) -> dict | None:
    gateway = _resolve_gateway(settings)
    if gateway is None:
        log.debug("Job reviewer skipped: LiteLLM gateway URL or API key unavailable")
        return None
    url, api_key = gateway
    payload = {
        "model": _strip_provider(model),
        "messages": messages,
        "temperature": 0.0,
        "max_tokens": 600,
        "response_format": {"type": "json_object"},
    }
    session = (session_factory or requests.Session)()
    try:
        response = session.post(
            url,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=REVIEW_TIMEOUT_SECONDS,
        )
        if response.status_code != 200:
            log.warning(
                "Job reviewer HTTP %s from %s (model=%s)", response.status_code, url, model
            )
            return None
        body = response.json()
        choices = body.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            return None
        content = (choices[0].get("message") or {}).get("content")
        if isinstance(content, list):
            content = "\n".join(
                part.get("text", "") for part in content if isinstance(part, dict)
            )
        if not isinstance(content, str):
            return None
        return _extract_json_object(content)
    except Exception:
        log.warning("Job reviewer request failed (model=%s)", model, exc_info=True)
        return None
    finally:
        try:
            session.close()
        except Exception:
            pass


def review_evidence_pack(
    settings,
    store,
    evidence_pack: ValidatedEvidencePack,
    *,
    job_id: int,
    commit_sha: str,
    session_factory=None,
) -> dict | None:
    """Visually inspect captured PNG screenshots before uploading to GitLab.

    Returns ``{"verdict": "approve" | "reject", "model": ..., "reason": ...,
    "rejected_files": [...]}``, or ``None`` if disabled / unavailable (fail-open
    so transient gateway outages never block verified code delivery).
    """
    limits = store.execution_limits.get_limits(settings)
    if not limits.get("job_reviewer_enabled", True):
        return None
    model = str(limits.get("job_reviewer_model") or DEFAULT_JOB_REVIEWER_MODEL)

    png_items = [
        (fname, fpath)
        for fname, fpath in evidence_pack.files.items()
        if fname.endswith(".png") and fpath.is_file()
    ][:MAX_REVIEW_IMAGES]
    if not png_items:
        return None

    claims_text = "\n".join(
        f"- Claim: {c.claim} | Result: {c.result} | Level: {c.level} | "
        f"Record: {c.record} | Files: {', '.join(c.files)}"
        for c in evidence_pack.claims[:16]
    )
    user_parts: list[dict] = [
        {
            "type": "text",
            "text": (
                f"Review Compose Level-5 UI evidence screenshots for job #{job_id} "
                f"(candidate commit {commit_sha[:12]}).\n\n"
                f"Claims:\n{claims_text}\n\n"
                "Reject if ANY screenshot is blank/solid background, shows only a loading spinner "
                "or unhydrated shell, shows a crash/404/500 error page, or clearly contradicts its "
                "claim (e.g., shows a login screen when an authenticated view is claimed).\n"
                "Approve if every screenshot genuinely renders the claimed UI.\n\n"
                'Respond ONLY with JSON: {"verdict": "approve" | "reject", '
                '"reason": "<1 sentence>", "rejected_files": ["<filename>"]}'
            ),
        }
    ]
    attached_names: list[str] = []
    for fname, fpath in png_items:
        raw = fpath.read_bytes()
        if len(raw) > MAX_IMAGE_BYTES:
            continue
        encoded = base64.b64encode(raw).decode("ascii")
        user_parts.append({"type": "text", "text": f"Screenshot file: {fname}"})
        user_parts.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/png;base64,{encoded}"},
            }
        )
        attached_names.append(fname)

    if not attached_names:
        return None

    parsed = _chat_json(
        settings,
        model,
        [
            {
                "role": "system",
                "content": (
                    "You are a strict visual QA reviewer for CI evidence screenshots. "
                    "Output strictly valid JSON with keys: verdict, reason, rejected_files."
                ),
            },
            {"role": "user", "content": user_parts},
        ],
        session_factory=session_factory,
    )
    if parsed is None:
        return None
    verdict = str(parsed.get("verdict") or "").strip().lower()
    if verdict not in {"approve", "reject"}:
        return None
    reason = redact(str(parsed.get("reason") or ""), settings.secrets).strip()[:MAX_SUMMARY_CHARS]
    rejected_raw = parsed.get("rejected_files")
    rejected_files = (
        [
            str(name)
            for name in rejected_raw
            if isinstance(name, str) and name in attached_names
        ]
        if isinstance(rejected_raw, list)
        else []
    )
    default_reason = "Evidence screenshots verified" if verdict == "approve" else "Rejected"
    return {
        "verdict": verdict,
        "model": model,
        "reason": reason or default_reason,
        "rejected_files": rejected_files if verdict == "reject" else [],
    }


def _read_workspace_summary(workspace: str | None) -> str:
    if not workspace:
        return "workspace: not recorded"
    path = Path(workspace)
    if not path.is_dir() or path.is_symlink():
        return "workspace: unavailable on disk"
    env = safe_environment()
    try:
        status = git(path, "status", "--short", env=env, quiet=True)
        diff_stat = git(path, "diff", "--stat", env=env, quiet=True)
        head = git(path, "log", "-n", "2", "--oneline", env=env, quiet=True)
    except WorkspaceError:
        return "workspace: git inspection failed"
    parts = [
        f"git log -n 2:\n{head[:400]}",
        f"git status --short:\n{status[:800] or '(clean)'}",
        f"git diff --stat:\n{diff_stat[:800] or '(none)'}",
    ]
    return "\n".join(parts)


def _read_log_tail(settings, store, job_id: int, report: dict) -> str:
    # Prefer the display-safe execution_log artifact (already redacted & compact).
    try:
        with store.snapshot() as connection:
            row = connection.execute(
                "SELECT relative_path FROM artifacts WHERE job_id=? AND role='execution_log' "
                "AND availability='available' ORDER BY created DESC LIMIT 1",
                (job_id,),
            ).fetchone()
        if row and row["relative_path"]:
            candidate = settings.state_dir / "monitoring-files" / row["relative_path"]
            if candidate.is_file() and not candidate.is_symlink():
                lines = candidate.read_text(errors="replace").splitlines()
                tail = "\n".join(lines[-MAX_LOG_TAIL_LINES:])
                return redact(tail[-MAX_LOG_TAIL_CHARS:], settings.secrets)
    except OSError:
        pass
    return ""


def triage_needs_human(
    settings,
    store,
    job,
    report: dict,
    reason: str,
    *,
    can_replay: bool,
    can_resume: bool,
    session_factory=None,
) -> dict | None:
    """Ask the configured reviewer model to triage a `needs_human` job.

    Returns ``{"action": "replay" | "resume" | "needs_human", "hint": str,
    "summary": str, "model": str}`` or ``None`` if disabled / unavailable.
    """
    limits = store.execution_limits.get_limits(settings)
    if not limits.get("job_reviewer_enabled", True):
        return None
    model = str(limits.get("job_reviewer_model") or DEFAULT_JOB_REVIEWER_MODEL)

    usage = report.get("usage") if isinstance(report.get("usage"), dict) else {}
    verification = (
        report.get("worker_verification")
        if isinstance(report.get("worker_verification"), dict)
        else {}
    )
    ws_summary = _read_workspace_summary(report.get("workspace"))
    log_tail = _read_log_tail(settings, store, job.id, report)

    prompt = (
        f"Triage finished autofix job #{job.id} ({job.event.kind} on {job.event.resource}) "
        f"which ended as needs_human.\n"
        f"Failure reason: {redact(reason or '(none)', settings.secrets)[:600]}\n"
        f"Usage: steps_used={usage.get('steps_used')} / step_limit={usage.get('step_limit')}, "
        f"model={usage.get('model')}\n"
        f"Worker verification: verified={verification.get('verified')}, "
        f"reason={verification.get('reason')}\n"
        f"Allowed automated actions right now: "
        f"can_replay={can_replay}, can_resume={can_resume}\n\n"
        f"Workspace state:\n{ws_summary}\n\n"
        f"Execution log tail:\n{log_tail or '(no execution log)'}\n\n"
        "Decide ONE action:\n"
        "- 'replay': ONLY if can_replay=True and the committed work is ready for $0 "
        "worker verification.\n"
        "- 'resume': ONLY if can_resume=True and a small, concrete fix or final "
        "verification/commit in the preserved workspace is very likely to succeed in "
        "one bounded resume pass. Provide a sharp 1-2 sentence 'hint' telling the "
        "resumed agent the exact remaining step.\n"
        "- 'needs_human': if human input, spec clarification, external "
        "infra/credentials, or policy changes are needed, or if resuming would likely "
        "fail again.\n\n"
        'Respond ONLY with JSON: {"action": "replay" | "resume" | "needs_human", '
        '"hint": "<concise instruction if resume, else empty>", '
        '"summary": "<1-sentence operator diagnosis>"}'
    )

    parsed = _chat_json(
        settings,
        model,
        [
            {
                "role": "system",
                "content": (
                    "You are a conservative CI job triage reviewer. Never recommend retrying "
                    "security/policy refusals or external outages. Output strictly valid JSON."
                ),
            },
            {"role": "user", "content": prompt},
        ],
        session_factory=session_factory,
    )
    if parsed is None:
        return None
    action = str(parsed.get("action") or "").strip().lower()
    if action not in {"replay", "resume", "needs_human"}:
        return None
    hint = redact(str(parsed.get("hint") or ""), settings.secrets).strip()[:MAX_HINT_CHARS]
    summary = redact(str(parsed.get("summary") or ""), settings.secrets).strip()[:MAX_SUMMARY_CHARS]
    return {
        "action": action,
        "hint": hint if action == "resume" else "",
        "summary": summary or f"Reviewer recommended {action}",
        "model": model,
    }
