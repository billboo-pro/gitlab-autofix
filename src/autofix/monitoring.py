"""Stable monitoring projections, not raw operational rows or internal reports."""

import base64
import hashlib
import hmac
import json
import math
import re
import time
from datetime import datetime
from urllib.parse import urlsplit

from autofix.candidate_replay import CandidateReplayError, inspect_preserved_candidate
from autofix.config import project_owner_id
from autofix.evidence import EXTENSIONS, MAX_ARTIFACT_BYTES, ArtifactContent, open_owned
from autofix.models import ALLOWED_TARGET_BRANCHES, Event
from autofix.monitoring_types import OUTCOMES, APIError, display_text, object_json, timestamp
from autofix.targets import ExecutionTarget

JOB_SELECT = """
SELECT j.*, o.origin AS observed_origin, o.context AS observed_context, o.execution_mode,
       o.phase, o.phase_observed, o.process_started, o.last_output, o.target_observed,
       o.target_snapshot,
       o.receipt_id, o.action_id, o.acknowledged, o.publication_observed,
       o.publication_method, o.report_expired
FROM jobs j LEFT JOIN job_observations o ON o.job_id=j.id
"""
SAFE_EVENT = "CASE WHEN json_valid(j.event) THEN j.event ELSE '{}' END"
SAFE_REPORT = "CASE WHEN json_valid(j.result) THEN j.result ELSE '{}' END"
LIFECYCLE = (
    "CASE WHEN j.status IN ('queued','running') THEN j.status "
    "WHEN j.finished IS NOT NULL OR j.status IN ('published','reported','needs_human',"
    "'not_a_code_issue','skipped','canceled','dry_run') THEN 'finished' ELSE 'unknown' END"
)
ATTENTION_REQUIRED = f"json_type({SAFE_REPORT},'$.requires_human_review')='true'"
TIME_PATTERN = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z$")


class _Cursors:
    def __init__(self, key):
        self.key = key

    def encode(self, kind, filters, position):
        body = json.dumps(
            {"v": 1, "kind": kind, "filters": filters, "position": position},
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        return (
            base64.urlsafe_b64encode(body).rstrip(b"=").decode()
            + "."
            + hmac.new(self.key, body, hashlib.sha256).hexdigest()
        )

    def decode(self, token, kind, filters):
        try:
            if not isinstance(token, str) or not 1 <= len(token) <= 2048:
                raise ValueError
            encoded, signature = token.split(".")
            body = base64.b64decode(
                encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True
            )
            if not hmac.compare_digest(
                hmac.new(self.key, body, hashlib.sha256).hexdigest(), signature
            ):
                raise ValueError
            data = json.loads(body)
            if data["v"] != 1 or data["kind"] != kind or data["filters"] != filters:
                raise ValueError
            return data["position"]
        except (ValueError, TypeError, KeyError, UnicodeError):
            raise APIError(
                400,
                "invalid_cursor",
                "Use an unmodified cursor with its original list and filters.",
            ) from None


def integer_id(value):
    return value if type(value) is int and 1 <= value < 2**63 else None


class MonitoringQueries:
    def __init__(self, settings, store, runtime=None):
        self.settings = settings
        self.store = store
        self.runtime = runtime
        self.cursors = _Cursors(store.monitoring_key())

    def _text(self, value, limit=8192):
        return display_text(value, self.settings, limit)

    def models(self):
        catalog = self.store.model_selection.catalog()
        for entry in catalog["items"]:
            entry["name"] = self._text(entry["name"], 256) or entry["model"]
        return catalog

    def model_settings(self):
        with self.store.snapshot() as connection:
            result = self.store.model_selection.get_settings(
                bootstrap=self.settings.model, connection=connection
            )
            limits = self.store.execution_limits.get_limits(
                self.settings, connection=connection
            )
        if result["updated_by"]:
            actor = result["updated_by"]
            result["updated_by"] = {
                "kind": actor.get("kind", "unknown"),
                "id": actor.get("id"),
                "label": self._text(actor.get("label") or actor.get("id"), 256),
            }
        if limits["updated_by"]:
            actor = limits["updated_by"]
            limits["updated_by"] = {
                "kind": actor.get("kind", "unknown"),
                "id": actor.get("id"),
                "label": self._text(actor.get("label") or actor.get("id"), 256),
            }
        result["execution_limits"] = limits
        return result

    def _texts(self, value, maximum=100):
        return (
            [self._text(item) for item in value[:maximum] if isinstance(item, str)]
            if isinstance(value, list)
            else []
        )

    def _url(self, value):
        if not isinstance(value, str) or len(value) > 4096:
            return None
        try:
            url = urlsplit(value)
            allowed = urlsplit(self.settings.gitlab_url)
            return (
                value
                if url.scheme == "https"
                and url.netloc == allowed.netloc
                and not url.username
                and not url.password
                else None
            )
        except ValueError:
            return None

    def _parameters(self, values, allowed, *, enums=None, date_prefix=None):
        values = dict(values or {})
        if values.keys() - (set(allowed) | {"limit", "cursor"}):
            raise APIError(422, "invalid_fields", "Unsupported query parameters.")
        result = {}
        for name, value in values.items():
            if name in {"project_id", "resource_iid", "limit", "limit_bytes"}:
                try:
                    if type(value) not in {str, int} or not re.fullmatch(r"[0-9]+", str(value)):
                        raise ValueError
                    number = int(value)
                    maximum = (
                        100 if name == "limit" else 65536 if name == "limit_bytes" else 2**63 - 1
                    )
                    if not 1 <= number <= maximum:
                        raise ValueError
                    result[name] = number
                except ValueError:
                    raise APIError(
                        422,
                        "invalid_fields",
                        "A numeric query parameter is outside its permitted range.",
                    ) from None
            elif date_prefix and name in {date_prefix + "_from", date_prefix + "_before"}:
                try:
                    if not isinstance(value, str) or not TIME_PATTERN.fullmatch(value):
                        raise ValueError
                    result[name] = datetime.fromisoformat(value).timestamp()
                except (ValueError, OverflowError):
                    raise APIError(
                        422, "invalid_fields", "Use RFC 3339 UTC date boundaries ending in Z."
                    ) from None
            elif enums and name in enums:
                if value not in enums[name]:
                    raise APIError(422, "invalid_fields", "Unsupported filter value.")
                result[name] = value
            elif name == "cursor":
                if not isinstance(value, str) or not 1 <= len(value) <= 2048:
                    raise APIError(400, "invalid_cursor", "Invalid continuation cursor.")
                result[name] = value
        if date_prefix and result.get(date_prefix + "_from", -float("inf")) >= result.get(
            date_prefix + "_before", float("inf")
        ):
            raise APIError(
                422, "invalid_fields", "Inclusive date start must precede the exclusive end."
            )
        result.setdefault("limit", 50)
        return result

    def _page(
        self, connection, select, kind, parameters, clauses, arguments, time_column, id_column
    ):
        filters = {
            key: value for key, value in parameters.items() if key not in {"limit", "cursor"}
        }
        if parameters.get("cursor"):
            position = self.cursors.decode(parameters["cursor"], kind, filters)
            if (
                not isinstance(position, list)
                or len(position) != 2
                or type(position[0]) not in {int, float}
                or type(position[1]) not in {str, int}
            ):
                raise APIError(400, "invalid_cursor", "Invalid list continuation.")
            clauses.append(f"({time_column}<? OR ({time_column}=? AND {id_column}<?))")
            arguments += [position[0], position[0], position[1]]
        where = " AND ".join(f"({clause})" for clause in clauses) or "1"
        limit = parameters["limit"]
        rows = connection.execute(
            f"{select} WHERE {where} ORDER BY {time_column} DESC,{id_column} DESC LIMIT ?",
            (*arguments, limit + 1),
        ).fetchall()
        next_cursor = None
        if len(rows) > limit:
            last = rows[limit - 1]
            # Page selects alias the timestamp as page_time to avoid storage leakage.
            next_cursor = self.cursors.encode(kind, filters, [last["page_time"], last["id"]])
        return rows[:limit], next_cursor

    def jobs(self, values=None):
        parameters = self._parameters(
            values,
            {
                "project_id",
                "resource_type",
                "resource_iid",
                "lifecycle",
                "outcome",
                "attention",
                "created_from",
                "created_before",
            },
            enums={
                "resource_type": {"issue", "merge_request"},
                "lifecycle": {"queued", "running", "finished", "unknown"},
                "outcome": OUTCOMES | {"unknown"},
                "attention": {"any", "unacknowledged", "acknowledged", "not_required"},
            },
            date_prefix="created",
        )
        parameters.setdefault("attention", "any")
        if (
            "resource_iid" in parameters
            and not {"project_id", "resource_type"} <= parameters.keys()
        ):
            raise APIError(
                422, "invalid_fields", "Resource IID requires project and resource type."
            )
        clauses, arguments = [], []
        if "project_id" in parameters:
            clauses.append(f"json_extract({SAFE_EVENT},'$.project_id')=?")
            arguments.append(parameters["project_id"])
        if "resource_type" in parameters:
            prefix = "issue" if parameters["resource_type"] == "issue" else "mr"
            if "resource_iid" in parameters:
                resource = f"{prefix}:{parameters['project_id']}:{parameters['resource_iid']}"
                clause = "j.resource=? OR j.target_resource=?"
                arguments += [resource, resource]
                if prefix == "mr":
                    clause += f" OR json_extract({SAFE_REPORT},'$.publication.merge_request.iid')=?"
                    arguments.append(parameters["resource_iid"])
                clauses.append(clause)
            else:
                clause = "j.resource LIKE ? OR j.target_resource LIKE ?"
                arguments += [prefix + ":%", prefix + ":%"]
                if prefix == "mr":
                    clause += (
                        f" OR json_type({SAFE_REPORT},'$.publication.merge_request.iid')='integer'"
                    )
                clauses.append(clause)
        if "lifecycle" in parameters:
            clauses.append(f"{LIFECYCLE}=?")
            arguments.append(parameters["lifecycle"])
        if "outcome" in parameters:
            clauses.append(
                f"{LIFECYCLE} NOT IN ('queued','running') AND CASE WHEN j.status IN "
                "('published','reported','needs_human','not_a_code_issue','skipped',"
                "'canceled','dry_run') THEN j.status ELSE 'unknown' END=?"
            )
            arguments.append(parameters["outcome"])
        attention = parameters["attention"]
        if attention in {"acknowledged", "unacknowledged"}:
            clauses += [
                ATTENTION_REQUIRED,
                "o.acknowledged IS " + ("NOT NULL" if attention == "acknowledged" else "NULL"),
            ]
        elif attention == "not_required":
            clauses.append(f"json_type({SAFE_REPORT},'$.requires_human_review')='false'")
        for name, comparison in (("created_from", ">="), ("created_before", "<")):
            if name in parameters:
                clauses.append(f"j.created{comparison}?")
                arguments.append(parameters[name])
        with self.store.snapshot() as connection:
            select = JOB_SELECT.replace(
                "SELECT j.*", "SELECT j.*, COALESCE(j.created,-1e30) AS page_time"
            )
            rows, cursor = self._page(
                connection,
                select,
                "jobs",
                parameters,
                clauses,
                arguments,
                "COALESCE(j.created,-1e30)",
                "j.id",
            )
            return {
                "items": [self._summary(row, connection) for row in rows],
                "next_cursor": cursor,
                "observed_at": timestamp(now=True),
            }

    def projects(self):
        return {
            "items": [
                {
                    "id": project.id,
                    "path": project.path,
                    "web_url": f"{self.settings.gitlab_url}/{project.path}",
                }
                for project in sorted(self.settings.projects.values(), key=lambda item: item.id)
            ],
            "observed_at": timestamp(now=True),
        }

    def owned_merge_requests(self, project_id, values=None):
        if project_id not in self.settings.projects or not integer_id(project_id):
            raise APIError(404, "project_not_found", "Choose a configured project.")
        values = dict(values or {})
        if set(values) - {"page"}:
            raise APIError(422, "invalid_fields", "Owned MR lists accept only a page number.")
        page = values.get("page", "1")
        if not re.fullmatch(r"[0-9]+", str(page)) or not 1 <= int(page) <= 100:
            raise APIError(422, "invalid_fields", "Choose an owned MR page from 1 to 100.")
        empty = {
            "items": [],
            "page": int(page),
            "page_size": 10,
            "next_page": None,
            "owner_id": project_owner_id(self.settings, project_id),
            "availability": "unavailable",
            "stale": True,
            "reason": "Automation is held; no GitLab inventory has been observed.",
            "gitlab_observed_at": None,
            "observed_at": timestamp(now=True),
        }
        inventory = getattr(self.runtime, "owned_merge_requests", None)
        result = inventory.snapshot(project_id, int(page)) if inventory else empty
        for item in result["items"]:
            jobs = self.jobs(
                {
                    "project_id": project_id,
                    "resource_type": "merge_request",
                    "resource_iid": item["mr_iid"],
                    "limit": 1,
                }
            )["items"]
            item["job"] = jobs[0] if jobs else None
            budget = self.budget(project_id, item["mr_iid"])
            held = not self.runtime or not self.runtime.automation.enabled()
            reason = (
                "Automation is held."
                if held
                else "Pipeline automation is Off."
                if not self.runtime.automation.work_enabled()
                else "MR metadata is stale."
                if result["stale"]
                else "Latest observed CI is not a current failed pipeline."
                if item["pipeline_status"] != "failed"
                or item["pipeline_current"] is not True
                or item["pipeline_id"] is None
                else "Fork or default/target branch delivery is not permitted."
                if not item["same_project"]
                or not item["source_branch"]
                or not item["target_branch"]
                or item["source_branch"]
                in {self.settings.projects[project_id].default_branch, item["target_branch"]}
                else "This MR already has active work."
                if budget["blocking_job_ids"]
                else "The attempt budget is exhausted."
                if budget["remaining_attempts"] == 0
                else None
            )
            if reason is None and item.get("failure_classification") is not None:
                failure_class = item["failure_classification"]
                if failure_class == "review_failure":
                    if not getattr(self.settings, "review_remediation", False):
                        reason = (
                            "Latest pipeline failed the review gate; "
                            "review remediation is disabled."
                        )
                    elif not self.settings.projects[project_id].reviewer_user_ids:
                        reason = "Review remediation requires configured reviewer user IDs."
                elif failure_class != "code_failure":
                    reason = (
                        "Latest pipeline failure is infrastructure or unrecognized; "
                        "human review required."
                    )
            if reason is None:
                event = Event(
                    "mr_fix",
                    project_id,
                    item["mr_iid"],
                    item["pipeline_id"],
                    item["pipeline_sha"] or "",
                    item["source_branch"],
                    "failed",
                )
                target = ExecutionTarget(
                    project_id,
                    item["source_branch"],
                    item["target_branch"],
                    "pipeline_repair",
                    item["source_sha"] or "",
                    item["mr_iid"],
                    "failed",
                    True,
                )
                if not self.runtime.automation.covers_target(event, target):
                    reason = "No qualified standing rule covers this MR."
            item["can_run"] = reason is None
            item["run_block_reason"] = reason
            item.pop("same_project")
        return result

    def ready_issues(self, project_id, values=None):
        if project_id not in self.settings.projects or not integer_id(project_id):
            raise APIError(404, "project_not_found", "Choose a configured project.")
        values = dict(values or {})
        if set(values) - {"page"}:
            raise APIError(422, "invalid_fields", "Ready-issue lists accept only a page number.")
        page = values.get("page", "1")
        if not re.fullmatch(r"[0-9]+", str(page)) or not 1 <= int(page) <= 100:
            raise APIError(422, "invalid_fields", "Choose a ready-issue page from 1 to 100.")
        empty = {
            "items": [],
            "page": int(page),
            "page_size": 10,
            "next_page": None,
            "owner_id": project_owner_id(self.settings, project_id),
            "availability": "unavailable",
            "stale": True,
            "reason": "Automation is held; no GitLab inventory has been observed.",
            "gitlab_observed_at": None,
            "observed_at": timestamp(now=True),
        }
        inventory = getattr(self.runtime, "ready_issues", None)
        result = inventory.snapshot(project_id, int(page)) if inventory else empty
        for item in result["items"]:
            jobs = self.jobs(
                {
                    "project_id": project_id,
                    "resource_type": "issue",
                    "resource_iid": item["issue_iid"],
                    "limit": 1,
                }
            )["items"]
            item["job"] = jobs[0] if jobs else None
            issue_budget = self.issue_budget(project_id, item["issue_iid"])
            held = not self.runtime or not self.runtime.automation.enabled()
            reason = (
                "Automation is held."
                if held
                else "Pipeline automation is Off."
                if not self.runtime.automation.work_enabled()
                else "Issue metadata is stale."
                if result["stale"]
                else "Issue is blocked by open prerequisites."
                if item.get("blocker_status") == "blocked"
                else "This issue already has active work."
                if issue_budget["blocking_job_ids"]
                else "The attempt budget is exhausted."
                if issue_budget["remaining_attempts"] == 0
                else None
            )
            if reason is None:
                event = Event(
                    "issue_fix",
                    project_id,
                    item["issue_iid"],
                    branch=f"fix/issue-{item['issue_iid']}",
                )
                target = ExecutionTarget(
                    project_id,
                    f"fix/issue-{item['issue_iid']}",
                    self.settings.projects[project_id].default_branch,
                    "issue_new",
                    issue_iid=item["issue_iid"],
                )
                if not self.runtime.automation.covers_target(event, target):
                    reason = "No qualified manual rule covers this issue."
            item["can_run"] = reason is None
            item["run_block_reason"] = reason
        return result

    def _health(self, connection):
        counts = dict(
            connection.execute(
                "SELECT status,count(*) FROM jobs WHERE status IN ('queued','running') "
                "GROUP BY status"
            ).fetchall()
        )
        oldest = connection.execute(
            "SELECT min(created) FROM jobs WHERE status='queued'"
        ).fetchone()[0]
        observed = self.runtime.health_snapshot() if self.runtime else {}
        automation = self.store.automation.snapshot(connection)
        pipeline = self.store.automation.pipeline_snapshot(connection)
        if not self.runtime or not getattr(
            getattr(self.runtime, "automation", None), "runtime_id", None
        ):
            automation["state"] = "unknown"
            pipeline.update(state="unknown", enabled=False, can_turn_on=False, can_turn_off=False)
        return {
            "status": observed.get("status", "unknown"),
            "receiver_alive": observed.get("receiver_alive"),
            "worker_threads_alive": observed.get("worker_threads_alive", 0),
            "worker_threads_expected": observed.get(
                "worker_threads_expected", self.settings.max_agents
            ),
            "housekeeping_heartbeat_at": timestamp(observed.get("housekeeping_heartbeat")),
            "queued_jobs": counts.get("queued", 0),
            "running_jobs": counts.get("running", 0),
            "oldest_queued_at": timestamp(oldest),
            "available_slots": observed.get("available_slots"),
            "available_memory_mb": observed.get("available_memory_mb"),
            "capacity_observed_at": timestamp(observed.get("capacity_observed")),
            "automation": automation,
            "pipeline_automation": pipeline,
            "limitations": [
                "Liveness and last output do not certify useful agent progress, "
                "dependency connectivity or repair correctness."
            ],
            "observed_at": timestamp(now=True),
        }

    def health(self):
        with self.store.snapshot() as connection:
            return self._health(connection)

    def overview(self):
        with self.store.snapshot() as connection:
            health = self._health(connection)
            active = connection.execute(
                JOB_SELECT + " WHERE j.status IN ('queued','running') "
                "ORDER BY j.created DESC,j.id DESC LIMIT 101"
            ).fetchall()
            recent = connection.execute(
                JOB_SELECT + " ORDER BY j.created DESC,j.id DESC LIMIT 10"
            ).fetchall()
            attention = connection.execute(
                "SELECT count(*),sum(o.acknowledged IS NULL) FROM jobs j "
                "LEFT JOIN job_observations o ON o.job_id=j.id "
                f"WHERE {LIFECYCLE}='finished' AND {ATTENTION_REQUIRED}"
            ).fetchone()
            return {
                "health": health,
                "dry_run": self.settings.dry_run,
                "total_attention_count": attention[0],
                "unacknowledged_attention_count": attention[1] or 0,
                "active_jobs": [self._summary(row, connection) for row in active[:100]],
                "active_jobs_truncated": len(active) > 100,
                "recent_jobs": [self._summary(row, connection) for row in recent],
                "observed_at": timestamp(now=True),
            }

    def issue_budget(self, project_id, issue_iid):
        if project_id not in self.settings.projects or not integer_id(issue_iid):
            raise APIError(
                404, "project_not_found", "Choose a configured project and positive issue IID."
            )
        resource = f"issue:{project_id}:{issue_iid}"
        with self.store.snapshot() as connection:
            attempt_limit = self.store.execution_limits.get_limits(
                self.settings, connection=connection
            )["repair_attempt_limit"]
            row = connection.execute(
                "SELECT count FROM attempts WHERE resource=?", (resource,)
            ).fetchone()
            count = row[0] if row else 0
            blocking = self.store.active_for_resource(connection, resource)
            return {
                "project_id": project_id,
                "issue_iid": issue_iid,
                "attempts_used": count,
                "attempt_limit": attempt_limit,
                "remaining_attempts": max(0, attempt_limit - count),
                "can_reset": not blocking,
                "blocking_job_ids": blocking[:100],
                "blocking_jobs_truncated": len(blocking) > 100,
                "observed_at": timestamp(now=True),
            }

    def budget(self, project_id, mr_iid):
        if project_id not in self.settings.projects or not integer_id(mr_iid):
            raise APIError(
                404, "project_not_found", "Choose a configured project and positive MR IID."
            )
        resource = f"mr:{project_id}:{mr_iid}"
        with self.store.snapshot() as connection:
            attempt_limit = self.store.execution_limits.get_limits(
                self.settings, connection=connection
            )["repair_attempt_limit"]
            row = connection.execute(
                "SELECT count FROM attempts WHERE resource=?", (resource,)
            ).fetchone()
            count = row[0] if row else 0
            blocking = self.store.active_for_resource(connection, resource)
            return {
                "project_id": project_id,
                "mr_iid": mr_iid,
                "attempts_used": count,
                "attempt_limit": attempt_limit,
                "remaining_attempts": max(0, attempt_limit - count),
                "can_reset": not blocking,
                "blocking_job_ids": blocking[:100],
                "blocking_jobs_truncated": len(blocking) > 100,
                "observed_at": timestamp(now=True),
            }

    def _action(self, row):
        actor = object_json(row["actor"])
        return {
            "id": row["id"],
            "kind": row["kind"],
            "state": row["state"],
            "actor": {
                "kind": actor.get("kind", "unknown"),
                "id": actor.get("id"),
                "label": self._text(actor.get("label") or "Unavailable actor", 256),
            },
            "requested_resource": object_json(row["requested_resource"]) or None,
            "job_id": row["job_id"],
            "requested_at": timestamp(row["requested"]),
            "finished_at": timestamp(row["finished"]),
            "result": object_json(row["result"]),
            "replay_count": row["replay_count"],
        }

    def actions(self, values=None):
        parameters = self._parameters(
            values,
            {"project_id", "kind", "state", "requested_from", "requested_before"},
            enums={
                "kind": {
                    "start",
                    "cancel",
                    "replay_candidate",
                    "reset_budget",
                    "acknowledge",
                    "hold",
                    "pipeline_switch",
                    "set_default_model",
                    "set_execution_limits",
                    "unknown",
                },
                "state": {"pending", "applied", "no_op", "rejected", "interrupted", "unknown"},
            },
            date_prefix="requested",
        )
        clauses, arguments = [], []
        for key in ("project_id", "kind", "state"):
            if key in parameters:
                clauses.append(f"a.{key}=?")
                arguments.append(parameters[key])
        for key, comparison in (("requested_from", ">="), ("requested_before", "<")):
            if key in parameters:
                clauses.append(f"a.requested{comparison}?")
                arguments.append(parameters[key])
        with self.store.snapshot() as connection:
            rows, cursor = self._page(
                connection,
                "SELECT a.*,a.requested AS page_time FROM operator_actions a",
                "actions",
                parameters,
                clauses,
                arguments,
                "a.requested",
                "a.id",
            )
            return {
                "items": [self._action(row) for row in rows],
                "next_cursor": cursor,
                "observed_at": timestamp(now=True),
            }

    def action(self, action_id):
        with self.store.snapshot() as connection:
            row = connection.execute(
                "SELECT * FROM operator_actions WHERE id=?", (action_id,)
            ).fetchone()
            if row is None:
                raise APIError(404, "action_not_found", "Unknown retained operator action.")
            return {"action": self._action(row), "observed_at": timestamp(now=True)}

    def _report(self, row, summary):
        data = object_json(row["result"])
        claim = data.get("agent_claim")
        limitations = self._texts(data.get("limitations"))
        auto_rec = data.get("auto_recovery")
        if isinstance(auto_rec, dict) and auto_rec.get("followup_job_id"):
            limitations.append(
                self._text(
                    f"Auto-recovery queued {auto_rec.get('action')} job "
                    f"#{auto_rec['followup_job_id']} ({auto_rec.get('trigger') or 'auto'})"
                )
            )
        reviewer = data.get("job_reviewer")
        if isinstance(reviewer, dict) and reviewer.get("summary"):
            limitations.append(
                self._text(
                    f"Job reviewer ({reviewer.get('model') or 'reviewer'}, "
                    f"action={reviewer.get('action')}): {reviewer['summary']}"
                )
            )
        ev_review = data.get("evidence_review")
        if isinstance(ev_review, dict) and ev_review.get("verdict") == "reject":
            limitations.append(
                self._text(
                    f"Evidence withheld by job reviewer ({ev_review.get('model') or 'reviewer'}): "
                    f"{ev_review.get('reason') or 'screenshots rejected'}"
                )
            )
        return {
            "availability": "expired"
            if row["report_expired"]
            else "available"
            if data
            else "pending"
            if summary["lifecycle"] in {"queued", "running"}
            else "not_recorded",
            "diagnosis": self._text(data.get("root_cause") or data.get("reason")),
            "discussion_summary": self._text(data.get("discussions")),
            "attempted_solutions": self._texts(data.get("attempted_solutions"), 10),
            "changes": self._texts(data.get("changes"))
            or (
                [self._text(data["fix_applied"])]
                if isinstance(data.get("fix_applied"), str) and data["fix_applied"]
                else []
            ),
            "limitations": limitations[:100],
            "agent_claim": {
                "outcome": self._text(claim.get("outcome"), 64),
                "verification_summary": self._text(data.get("verification")),
            }
            if isinstance(claim, dict)
            else None,
        }

    def _verification(self, connection, row, summary):
        raw = object_json(row["result"]).get("worker_verification")
        evidence = raw if isinstance(raw, dict) and raw.get("owner") == "worker" else {}
        availability = (
            "available"
            if evidence
            else "pending"
            if summary["lifecycle"] in {"queued", "running"}
            else "not_recorded"
        )
        original = evidence.get("checks") if isinstance(evidence.get("checks"), list) else []
        checks = []
        for index, item in enumerate(original[:100]):
            if not isinstance(item, dict):
                continue
            if item.get("status") in {"passed", "failed", "skipped", "unavailable"}:
                status = item["status"]
            elif item.get("skipped") is True:
                status = "skipped"
            elif item.get("passed") is True and item.get("exit") == 0:
                status = "passed"
            elif type(item.get("exit")) is int and item["exit"] != 0:
                status = "failed"
            elif item.get("passed") is False and item.get("exit") is None:
                status = "unavailable"
            else:
                status = "unknown"
            artifacts = connection.execute(
                "SELECT id FROM artifacts WHERE job_id=? AND check_index=? "
                "ORDER BY created,id LIMIT 100",
                (row["id"], index),
            ).fetchall()
            checks.append(
                {
                    "name": self._text(
                        item.get("name")
                        or item.get("path")
                        or item.get("kind")
                        or "Unnamed observed check",
                        256,
                    ),
                    "kind": self._text(item.get("kind") or "unknown", 64),
                    "required": item.get("required") is not False,
                    "status": status,
                    "revision": self._text(item.get("revision") or evidence.get("commit"), 128)
                    or None,
                    "exit_code": item.get("exit") if type(item.get("exit")) is int else None,
                    "artifact_ids": [artifact["id"] for artifact in artifacts],
                }
            )
        if not evidence:
            status = "pending" if availability == "pending" else "unknown"
        elif any(item["status"] == "failed" for item in checks):
            status = "failed"
        elif (
            checks
            and len(checks) == len(original)
            and all(item["status"] == "passed" for item in checks if item["required"])
            and (evidence.get("verified") is True or evidence.get("local_checks_passed") is True)
        ):
            status = "passed"
        else:
            status = "incomplete"
        limitations = self._texts(evidence.get("acceptance_blockers"))
        if evidence.get("reason"):
            limitations += (
                [self._text(evidence["reason"])] if isinstance(evidence["reason"], str) else []
            )
        if evidence:
            limitations.append(
                "Worker checks do not establish complete originating-issue acceptance."
            )
        return {
            "availability": availability,
            "status": status,
            "candidate_revision": self._text(evidence.get("commit"), 128) or None,
            "checks": checks,
            "total_checks": len(original),
            "checks_truncated": len(original) > 100,
            "limitations": limitations[:100],
        }

    def _publication(self, row, summary):
        value = object_json(row["result"]).get("publication")
        raw = value if isinstance(value, dict) else {}
        push = raw.get("push") if isinstance(raw.get("push"), dict) else {}
        mr = raw.get("merge_request") if isinstance(raw.get("merge_request"), dict) else {}
        project_id = summary["project_id"]
        iid = integer_id(mr.get("iid"))
        commit = self._text(raw.get("commit") or push.get("local_commit"), 128) or None
        branch = self._text(raw.get("branch"), 2048) or None
        observed = bool(
            commit
            or iid
            or push.get("remote_commit")
            or push.get("verified") is True
            or mr.get("verified") is True
        )
        verified = bool(
            project_id
            and iid
            and commit
            and branch
            and raw.get("verified") is True
            and push.get("verified") is True
            and mr.get("verified") is True
        )
        return {
            "availability": "available"
            if observed
            else "pending"
            if summary["lifecycle"] in {"queued", "running"}
            else "not_recorded",
            "status": "verified" if verified else "unverified" if observed else "unknown",
            "method": row["publication_method"]
            if row["publication_method"] in {"worker_managed", "agent_legacy"}
            else "unknown",
            "push_verified": push.get("verified")
            if observed and type(push.get("verified")) is bool
            else None,
            "merge_request_verified": mr.get("verified")
            if observed and type(mr.get("verified")) is bool
            else None,
            "commit_sha": commit,
            "branch": branch,
            "merge_request": {
                "project_id": project_id,
                "resource_type": "merge_request",
                "resource_iid": iid,
            }
            if project_id and iid
            else None,
            "web_url": self._url(mr.get("url")),
            "observed_at": timestamp(row["publication_observed"]),
            "external_review_pending": bool(
                verified and object_json(row["result"]).get("external_review_pending") is True
            ),
        }

    def _usage(self, report):
        raw = report.get("usage")
        if not isinstance(raw, dict):
            return None
        int_fields = (
            "steps_used",
            "tokens_input",
            "tokens_output",
            "tokens_reasoning",
            "tokens_cache_read",
            "tokens_cache_write",
            "peak_step_input_tokens",
        )
        counts = {}
        for field in int_fields:
            value = raw.get(field)
            if type(value) is not int or value < 0:
                if field == "peak_step_input_tokens" and value is None:
                    counts[field] = 0
                    continue
                return None
            counts[field] = value
        status = raw.get("cost_status")
        if status not in {"observed", "missing"}:
            return None
        raw_cost = raw.get("estimated_cost_usd")
        if (
            status == "observed"
            and type(raw_cost) in {int, float}
            and math.isfinite(raw_cost)
            and raw_cost > 0
        ):
            cost = round(float(raw_cost), 6)
        else:
            status = "missing"
            cost = None
        raw_duration = raw.get("duration_seconds")
        duration = (
            round(float(raw_duration), 3)
            if type(raw_duration) in {int, float}
            and math.isfinite(raw_duration)
            and raw_duration >= 0
            else None
        )
        raw_limit = raw.get("step_limit")
        step_limit = raw_limit if type(raw_limit) is int and raw_limit > 0 else None
        return {
            **counts,
            "step_limit": step_limit,
            "estimated_cost_usd": cost,
            "cost_status": status,
            "model": self._text(raw.get("model"), 256) or None,
            "duration_seconds": duration,
        }

    def _model_selection(self, job_id, connection):
        selected = self.store.model_selection.for_job(job_id, connection=connection)
        if selected is None:
            return None
        return {
            "model": selected.model,
            "name": self._text(selected.name, 256),
            "source": selected.source,
            "source_job_id": selected.source_job_id,
            "selected_at": timestamp(selected.selected_at),
        }

    def _summary(self, row, connection=None):
        event = object_json(row["event"])
        report = object_json(row["result"])
        project_id = integer_id(event.get("project_id"))
        iid = integer_id(event.get("iid"))
        kind = event.get("kind")
        resource_type = (
            "issue"
            if kind == "issue_fix"
            else "merge_request"
            if kind in {"mr_fix", "mr_success"}
            else None
        )
        resource = (
            {"project_id": project_id, "resource_type": resource_type, "resource_iid": iid}
            if project_id and iid and resource_type
            else None
        )
        status = row["status"]
        lifecycle = (
            status
            if status in {"queued", "running"}
            else "finished"
            if status in OUTCOMES or row["finished"] is not None
            else "unknown"
        )
        context = object_json(row["observed_context"]) or None
        if context:
            context = {
                "observed_at": context["observed_at"],
                "project_path": self._text(context.get("project_path"), 2048),
                "title": self._text(context.get("title"), 4096),
                "web_url": self._url(context.get("web_url")),
            }
        requires_human = report.get("requires_human_review")
        return {
            "id": row["id"],
            "project_id": project_id,
            "resource": resource,
            "trigger": {
                "origin": row["observed_origin"]
                if row["observed_origin"] in {"manual", "webhook"}
                else "unknown",
                "kind": "issue"
                if resource_type == "issue"
                else "pipeline"
                if resource_type
                else "unknown",
                "pipeline_id": integer_id(event.get("pipeline_id")),
                "pipeline_status": self._text(event.get("pipeline_status"), 64) or None,
                "pipeline_sha": self._text(event.get("sha"), 128) or None,
                "branch": self._text(event.get("branch"), 2048) or None,
                "target_branch": event.get("target_branch")
                if event.get("target_branch") in ALLOWED_TARGET_BRANCHES
                else None,
                "receipt_id": row["receipt_id"],
                "action_id": row["action_id"],
            },
            "lifecycle": lifecycle,
            "outcome": None
            if lifecycle in {"queued", "running"}
            else status
            if status in OUTCOMES
            else "unknown",
            "execution_mode": row["execution_mode"] or "unknown",
            "created_at": timestamp(row["created"]),
            "started_at": timestamp(row["started"]),
            "finished_at": timestamp(row["finished"]),
            "context": context,
            "progress": {
                "phase": row["phase"],
                "phase_observed_at": timestamp(row["phase_observed"]),
                "process_started_at": timestamp(row["process_started"]),
                "last_output_at": timestamp(row["last_output"]),
            },
            "attention": {
                "requires_human_review": requires_human if type(requires_human) is bool else None,
                "acknowledged": row["acknowledged"] is not None,
                "acknowledged_at": timestamp(row["acknowledged"]),
            },
            "cancel_requested": bool(row["cancel_requested"]),
            "can_cancel": lifecycle in {"queued", "running"} and not row["cancel_requested"],
            "can_replay": self._can_replay(row, lifecycle),
            "external_review_pending": bool(
                status == "published" and report.get("external_review_pending") is True
            ),
            "usage": self._usage(report),
            "model_selection": self._model_selection(row["id"], connection),
        }

    def _can_replay(self, row, lifecycle: str) -> bool:
        if lifecycle != "finished" or row["status"] not in {"needs_human", "canceled"}:
            return False
        try:
            inspect_preserved_candidate(self.settings, dict(row), require_clean=True)
            return True
        except CandidateReplayError:
            return False

    def job(self, job_id):
        if not integer_id(job_id):
            raise APIError(404, "job_not_found", "Unknown automation job.")
        with self.store.snapshot() as connection:
            row = connection.execute(JOB_SELECT + " WHERE j.id=?", (job_id,)).fetchone()
            if row is None:
                raise APIError(404, "job_not_found", "Unknown automation job.")
            target = object_json(row["target_snapshot"] or row["target"]) or None
            if target and integer_id(target.get("project_id")):
                target = {
                    "project_id": integer_id(target.get("project_id")),
                    "merge_request_iid": integer_id(target.get("mr_iid")),
                    "source_branch": self._text(target.get("branch"), 2048),
                    "target_branch": self._text(target.get("target_branch"), 2048),
                    "source_revision": self._text(target.get("source_sha"), 128) or None,
                    "work_kind": "reporting"
                    if target.get("kind") == "pipeline_report"
                    else "coding"
                    if target.get("kind") in {"pipeline_repair", "issue_new", "issue_existing"}
                    else "unknown",
                    "observed_at": timestamp(row["target_observed"]),
                }
            else:
                target = None
            summary = self._summary(row, connection)
            resources = {row["resource"], row["target_resource"]} - {None}
            publication = self._publication(row, summary)
            if publication["merge_request"]:
                resource = publication["merge_request"]
                resources.add(f"mr:{resource['project_id']}:{resource['resource_iid']}")
            marks = ",".join("?" for _ in resources)
            related = connection.execute(
                f"SELECT id FROM jobs WHERE id<>? AND (resource IN ({marks}) "
                f"OR target_resource IN ({marks})) ORDER BY created DESC,id DESC LIMIT 101",
                (job_id, *resources, *resources),
            ).fetchall()
            return {
                "job": summary,
                "execution_target": target,
                "report": self._report(row, summary),
                "verification": self._verification(connection, row, summary),
                "publication": publication,
                "related_job_ids": [item["id"] for item in related[:100]],
                "related_jobs_truncated": len(related) > 100,
                "observed_at": timestamp(now=True),
            }

    def receipts(self, values=None):
        parameters = self._parameters(
            values,
            {"project_id", "decision", "received_from", "received_before"},
            enums={
                "decision": {
                    "pending",
                    "accepted",
                    "duplicate",
                    "ignored",
                    "invalid",
                    "interrupted",
                    "unknown",
                }
            },
            date_prefix="received",
        )
        clauses, arguments = [], []
        for key in ("project_id", "decision"):
            if key in parameters:
                clauses.append(f"r.{key}=?")
                arguments.append(parameters[key])
        for key, comparison in (("received_from", ">="), ("received_before", "<")):
            if key in parameters:
                clauses.append(f"r.received{comparison}?")
                arguments.append(parameters[key])
        with self.store.snapshot() as connection:
            rows, cursor = self._page(
                connection,
                "SELECT r.*,r.received AS page_time FROM webhook_receipts r",
                "receipts",
                parameters,
                clauses,
                arguments,
                "r.received",
                "r.id",
            )
            items = [
                {
                    "id": row["id"],
                    "received_at": timestamp(row["received"]),
                    "event_type": row["event_type"],
                    "project_id": row["project_id"],
                    "resource": object_json(row["resource"]) or None,
                    "pipeline_id": row["pipeline_id"],
                    "decision": row["decision"],
                    "reason_code": row["reason_code"],
                    "reason": display_text(row["reason"], self.settings),
                    "job_id": row["job_id"],
                }
                for row in rows
            ]
        return {"items": items, "next_cursor": cursor, "observed_at": timestamp(now=True)}

    def _artifact_availability(self, row):
        expires = (
            row["job_finished"] + self.settings.log_retention_days * 86400
            if row["job_status"] not in {"queued", "running"}
            and type(row["job_finished"]) in {int, float}
            else None
        )
        availability = row["availability"]
        if availability == "available" and expires is not None and expires <= time.time():
            availability = "expired"
        if availability == "available":
            try:
                with open_owned(
                    self.settings.state_dir / "monitoring-files",
                    row["relative_path"],
                    row["job_id"],
                ):
                    pass
            except FileNotFoundError:
                availability = "unknown"
            except (OSError, TypeError):
                availability = "withheld"
        return availability, expires

    def artifacts(self, job_id, values=None):
        if not integer_id(job_id):
            raise APIError(404, "job_not_found", "Unknown automation job.")
        parameters = self._parameters(values, set())
        with self.store.snapshot() as connection:
            if not connection.execute("SELECT 1 FROM jobs WHERE id=?", (job_id,)).fetchone():
                raise APIError(404, "job_not_found", "Unknown automation job.")
            rows, cursor = self._page(
                connection,
                "SELECT a.*,a.created AS page_time,j.finished AS job_finished,"
                "j.status AS job_status "
                "FROM artifacts a JOIN jobs j ON j.id=a.job_id",
                f"artifacts:{job_id}",
                parameters,
                ["a.job_id=?"],
                [job_id],
                "a.created",
                "a.id",
            )
            items = []
            for row in rows:
                availability, expires = self._artifact_availability(row)
                items.append(
                    {
                        "id": row["id"],
                        "job_id": job_id,
                        "role": row["role"],
                        "display_name": row["display_name"],
                        "media_type": row["media_type"],
                        "size_bytes": row["size_bytes"],
                        "availability": availability,
                        "created_at": timestamp(row["created"]),
                        "expires_at": timestamp(expires),
                        "confidential": True,
                        "content_url": f"/api/v1/jobs/{job_id}/artifacts/{row['id']}"
                        if availability == "available"
                        else None,
                    }
                )
        return {"items": items, "next_cursor": cursor, "observed_at": timestamp(now=True)}

    def artifact(self, job_id, artifact_id):
        if not integer_id(job_id):
            raise APIError(404, "artifact_not_found", "Unknown registered artifact.")
        with self.store.snapshot() as connection:
            row = connection.execute(
                "SELECT a.*,j.finished AS job_finished,j.status AS job_status FROM artifacts a "
                "JOIN jobs j ON j.id=a.job_id WHERE a.id=? AND a.job_id=?",
                (artifact_id, job_id),
            ).fetchone()
            if row is None:
                raise APIError(404, "artifact_not_found", "Unknown registered artifact.")
            availability, _ = self._artifact_availability(row)
        if availability == "expired":
            raise APIError(410, "artifact_expired", "Registered artifact content has expired.")
        if availability != "available":
            raise APIError(
                409, "artifact_unavailable", "Registered artifact content is unavailable."
            )
        try:
            with open_owned(
                self.settings.state_dir / "monitoring-files", row["relative_path"], job_id
            ) as file:
                bound = (
                    max(MAX_ARTIFACT_BYTES, self.settings.log_max_bytes)
                    if row["role"] == "execution_log"
                    else MAX_ARTIFACT_BYTES
                )
                if file.seek(0, 2) > bound:
                    raise OSError("Artifact content exceeds the allowed bound")
                file.seek(0)
                content = file.read(bound + 1)
                if (
                    len(content) != row["size_bytes"]
                    or hashlib.sha256(content).hexdigest() != row["content_sha"]
                ):
                    raise OSError("Registered content changed")
        except (OSError, TypeError):
            raise APIError(
                409, "artifact_unavailable", "Registered artifact content is unavailable."
            ) from None
        return ArtifactContent(
            content,
            row["media_type"],
            f"{row['role']}-{artifact_id}.{EXTENSIONS[row['media_type']]}",
        )

    def logs(self, job_id, values=None):
        if not integer_id(job_id):
            raise APIError(404, "job_not_found", "Unknown automation job.")
        values = dict(values or {})
        if values.keys() - {"cursor", "position", "limit_bytes"} or (
            "cursor" in values and "position" in values
        ):
            raise APIError(
                422, "invalid_fields", "Use a cursor or an initial position, never both."
            )
        parameters = self._parameters(
            values, {"position", "limit_bytes"}, enums={"position": {"tail", "beginning"}}
        )
        limit = parameters.get("limit_bytes", 65536)
        with self.store.snapshot() as connection:
            job = connection.execute(
                "SELECT status,finished FROM jobs WHERE id=?", (job_id,)
            ).fetchone()
            if job is None:
                raise APIError(404, "job_not_found", "Unknown automation job.")
            row = connection.execute(
                "SELECT l.*,a.relative_path,a.availability FROM job_logs l "
                "JOIN artifacts a ON a.id=l.artifact_id WHERE l.job_id=?",
                (job_id,),
            ).fetchone()
        expires = (
            job["finished"] + self.settings.log_retention_days * 86400
            if job["status"] not in {"queued", "running"} and type(job["finished"]) in {int, float}
            else None
        )
        result = {
            "availability": "pending" if job["status"] in {"queued", "running"} else "not_recorded",
            "capture_state": "waiting" if job["status"] in {"queued", "running"} else "unknown",
            "text": "",
            "next_cursor": None,
            "generation": None,
            "truncated_before": False,
            "last_output_at": None,
            "expires_at": timestamp(expires),
            "observed_at": timestamp(now=True),
        }
        if row is None:
            if parameters.get("cursor"):
                raise APIError(
                    409, "log_generation_changed", "Log generation is no longer available."
                )
            return result
        if expires is not None and expires <= time.time():
            raise APIError(410, "log_expired", "Job display-log content has expired.")
        if row["availability"] != "available":
            result.update(availability=row["availability"], generation=row["generation"])
            return result
        size = row["known_size"]
        position = None
        if parameters.get("cursor"):
            position = self.cursors.decode(parameters["cursor"], "logs", {"job_id": job_id})
            if (
                not isinstance(position, dict)
                or type(position.get("offset")) is not int
                or position["offset"] < 0
            ):
                raise APIError(400, "invalid_cursor", "Invalid log continuation.")
            if position.get("generation") != row["generation"] or position["offset"] > size:
                raise APIError(
                    409,
                    "log_generation_changed",
                    "Log generation changed; choose tail or beginning again.",
                )
        offset = (
            position["offset"]
            if position
            else 0
            if parameters.get("position") == "beginning"
            else max(0, size - limit)
        )
        try:
            with open_owned(
                self.settings.state_dir / "monitoring-files", row["relative_path"], job_id
            ) as file:
                checksum = hashlib.sha256()
                remaining = size
                if size > self.settings.log_max_bytes:
                    raise OSError("Invalid captured log size")
                while remaining:
                    block = file.read(min(65536, remaining))
                    if not block:
                        raise OSError("Log was truncated")
                    checksum.update(block)
                    remaining -= len(block)
                if checksum.hexdigest() != row["content_sha"]:
                    raise OSError("Log was rewritten")
                file.seek(offset)
                if not position and offset:
                    # A byte-bounded tail may begin in the middle of a UTF-8 character.
                    for _ in range(3):
                        byte = file.read(1)
                        if not byte or byte[0] & 0xC0 != 0x80:
                            file.seek(-len(byte), 1)
                            break
                        offset += 1
                content = file.read(min(limit, size - offset))
                try:
                    text = content.decode("utf-8")
                except UnicodeDecodeError as error:
                    if error.end != len(content) or error.reason != "unexpected end of data":
                        raise OSError("Log content changed") from error
                    text = content[: error.start].decode("utf-8")
                consumed = len(text.encode())
                if content and not consumed:
                    raise APIError(
                        422,
                        "log_limit_too_small",
                        "Increase the byte limit to fit one UTF-8 character.",
                    )
        except OSError:
            raise APIError(
                409,
                "log_generation_changed",
                "Log content changed or is unavailable; choose a new initial position.",
            ) from None
        next_offset = offset + consumed
        state = row["capture_state"]
        if job["finished"] is not None and state == "capturing":
            state = "finished"
        result.update(
            availability="available",
            capture_state=state,
            text=text,
            generation=row["generation"],
            truncated_before=not position and offset > 0,
            last_output_at=timestamp(row["last_output"]),
        )
        if next_offset < size or state == "capturing":
            result["next_cursor"] = self.cursors.encode(
                "logs", {"job_id": job_id}, {"generation": row["generation"], "offset": next_offset}
            )
        return result
