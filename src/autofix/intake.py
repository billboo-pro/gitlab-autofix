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

    def accept(self, payload: dict, delivery_id: str = "", *, receipt_id=None) -> tuple[bool, str]:
        switch = self.store.automation.pipeline_snapshot()
        pipeline_epoch = switch["epoch"] if switch["supported"] else None
        if not self.store.automation.enabled():
            self.store.finish_receipt(
                receipt_id, "ignored", "automation_held", "Automation Hold refuses new work"
            )
            return False, "automation held"
        if not self.store.automation.work_enabled():
            self.store.finish_receipt(
                receipt_id,
                "ignored",
                "pipeline_automation_off",
                "Pipeline automation is Off; no work was admitted",
            )
            return False, "pipeline automation off"
        if "webhook" not in self.store.automation.admitted_sources():
            # Manual-only V1: authenticate and acknowledge, then ignore. No job,
            # claim or launch may result from a webhook delivery in this mode.
            self.store.finish_receipt(
                receipt_id,
                "ignored",
                "manual_only_admission",
                "Manual-only admission: webhook deliveries never enqueue work",
            )
            return False, "manual-only admission"

        def ignored(reason, code, project_id=None):
            self.store.finish_receipt(receipt_id, "ignored", code, reason, project_id=project_id)
            return False, reason

        if payload.get("object_kind") not in {"pipeline", "issue"}:
            return ignored("unsupported event", "unsupported_event")
        project = payload.get("project")
        if not isinstance(project, dict):
            return ignored("missing project", "missing_project")
        project_id = identifier(project.get("id"), "project id")
        configured = self.projects.get(project_id)
        if not configured or project.get("path_with_namespace") != configured.path:
            return ignored("project not allowed", "project_not_allowed", project_id)
        decision = decide(
            payload,
            Identity(configured.automation_owner_id or self.identity.id, self.identity.username),
            project_id,
            configured.issue_label,
        )
        if not decision.event:
            codes = {
                "non-terminal pipeline": "pipeline_nonterminal",
                "not an MR pipeline": "not_mr_pipeline",
                "MR is not open": "mr_not_open",
                "fork MRs are not supported": "fork_not_supported",
            }
            return ignored(decision.reason, codes.get(decision.reason, "event_ignored"), project_id)
        if decision.ready is None:
            queued = self.store.enqueue_pipeline(
                decision.event, receipt_id=receipt_id, expected_pipeline_epoch=pipeline_epoch
            )
            return (
                queued,
                "automation held"
                if not queued and not self.store.automation.enabled()
                else decision.reason,
            )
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
            receipt_id=receipt_id,
        )
        return (
            queued,
            "automation held"
            if not queued and not self.store.automation.enabled()
            else decision.reason,
        )
