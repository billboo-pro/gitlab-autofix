"""Pure webhook decisions. Ownership and freshness are checked again via the API."""

from dataclasses import dataclass

from autofix.models import Event, Identity


class InvalidEvent(ValueError):
    pass


def identifier(value, name: str) -> int:
    if type(value) not in {int, str}:
        raise InvalidEvent(f"Invalid {name}")
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise InvalidEvent(f"Missing or invalid {name}") from exc
    if not 1 <= result < 2**63:
        raise InvalidEvent(f"Invalid {name}")
    return result


def label_names(labels: list) -> set[str]:
    if not isinstance(labels, list):
        return set()
    return {
        label if isinstance(label, str) else str(label.get("title", label.get("name", "")))
        for label in labels
        if isinstance(label, (str, dict))
    }


def assigned_to(attrs: dict, identity: Identity) -> bool:
    ids = attrs.get("assignee_ids")
    if ids is None:
        ids = [item.get("id") for item in (attrs.get("assignees") or []) if isinstance(item, dict)]
    if not isinstance(ids, list):
        return False
    return str(identity.id) in {str(value) for value in ids}


def issue_ready(issue: dict, identity: Identity, label: str = "ready-for-agent") -> bool:
    return (
        issue.get("state") in {"opened", "open"}
        and assigned_to(issue, identity)
        and label in label_names(issue.get("labels", []))
        and str(issue.get("issue_type", issue.get("type", "Issue"))).lower() == "issue"
    )


@dataclass(frozen=True)
class Decision:
    event: Event | None = None
    reason: str = "ignored"
    ready: bool | None = None
    transition: bool = False
    updated_at: str = ""


def decide(
    payload: dict, identity: Identity, project_id: int, label: str = "ready-for-agent"
) -> Decision:
    kind = payload.get("object_kind")
    attrs = payload.get("object_attributes")
    if kind not in {"pipeline", "issue"}:
        return Decision(reason="unsupported event")
    if not isinstance(attrs, dict):
        raise InvalidEvent("Missing object_attributes")
    if kind == "pipeline":
        status = attrs.get("status")
        mr = payload.get("merge_request")
        if status not in {"success", "failed", "canceled"}:
            return Decision(reason="non-terminal pipeline")
        if attrs.get("source") != "merge_request_event" or not isinstance(mr, dict):
            return Decision(reason="not an MR pipeline")
        if mr.get("state") not in {"opened", "open"}:
            return Decision(reason="MR is not open")
        if mr.get("source_project_id") and str(mr["source_project_id"]) != str(project_id):
            return Decision(reason="fork MRs are not supported")
        if not isinstance(mr.get("source_branch"), str) or not mr["source_branch"]:
            raise InvalidEvent("Missing MR source branch")
        event = Event(
            kind="mr_success" if status == "success" else "mr_fix",
            project_id=project_id,
            iid=identifier(mr.get("iid"), "MR iid"),
            pipeline_id=identifier(attrs.get("id"), "pipeline id"),
            sha=str(attrs.get("sha", "")),
            branch=str(mr.get("source_branch", "")),
            pipeline_status=status,
        )
        return Decision(event=event, reason="MR pipeline")

    iid = identifier(attrs.get("iid"), "issue iid")
    snapshot = dict(attrs)
    snapshot["labels"] = attrs.get("labels", payload.get("labels", []))
    snapshot["assignees"] = payload.get("assignees", [])
    ready = issue_ready(snapshot, identity, label)
    changes = payload.get("changes") or {}
    labels_change = changes.get("labels", {})
    assignee_change = changes.get("assignee_ids", changes.get("assignees", {}))
    if isinstance(assignee_change, dict):
        previous = assignee_change.get("previous", []) or []
        previous_ids = [item.get("id") if isinstance(item, dict) else item for item in previous]
    else:
        previous_ids = [identity.id]
    label_added = (
        isinstance(labels_change, dict)
        and "previous" in labels_change
        and label not in label_names(labels_change["previous"] or [])
    )
    assigned = bool(assignee_change) and str(identity.id) not in {
        str(value) for value in previous_ids
    }
    action = attrs.get("action")
    transition = ready and (action == "open" or (action == "update" and (label_added or assigned)))
    return Decision(
        event=Event("issue_fix", project_id, iid, branch=f"fix/issue-{iid}"),
        reason="issue became ready" if transition else "issue state recorded",
        ready=ready,
        transition=transition,
        updated_at=str(attrs.get("updated_at", "")),
    )
