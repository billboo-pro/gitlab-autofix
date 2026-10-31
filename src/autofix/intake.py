import hashlib
import json
from datetime import UTC, datetime

from autofix.models import Identity
from autofix.rules import decide, identifier
from autofix.store import Store


def canonical_timestamp(value: str) -> str:
    if not value:
        return ""
    try:
        date = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if date.tzinfo is None:
            return ""
        return date.astimezone(UTC).isoformat(timespec="microseconds")
    except (TypeError, ValueError):
        return ""


class Intake:
    def __init__(self, store: Store, projects: dict, identity: Identity):
        self.store = store
        self.projects = projects
        self.identity = identity

    def accept(self, payload: dict, delivery_id: str = "") -> tuple[bool, str]:
        if payload.get("object_kind") not in {"pipeline", "issue"}:
            return False, "unsupported event"
        project = payload.get("project")
        if not isinstance(project, dict):
            return False, "missing project"
        project_id = identifier(project.get("id"), "project id")
        configured = self.projects.get(project_id)
        if not configured or project.get("path_with_namespace") != configured.path:
            return False, "project not allowed"
        decision = decide(payload, self.identity, project_id)
        if not decision.event:
            return False, decision.reason
        if decision.ready is None:
            return self.store.enqueue_pipeline(decision.event), decision.reason
        # Content hash also dedupes identical payloads resent with a different delivery header.
        semantic_hash = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        key = f"issue-delivery:{project_id}:{semantic_hash}"
        queued = self.store.observe_issue(
            decision.event,
            ready=decision.ready,
            transition=decision.transition,
            updated_at=canonical_timestamp(decision.updated_at),
            delivery_key=key,
        )
        return queued, decision.reason
