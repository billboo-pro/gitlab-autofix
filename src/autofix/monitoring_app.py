"""Loopback monitoring adapter with explicit origin policy; never the webhook app."""

import json
import logging
import sqlite3
import uuid
from urllib.parse import urlsplit

from flask import Flask, g, jsonify, request
from werkzeug.exceptions import HTTPException

from autofix.config import ConfigError
from autofix.monitoring_types import APIError
from autofix.security_audit import (
    AuditError,
    AuditEvent,
    audience_category,
    canonical_uuid,
    safe_reason,
)

log = logging.getLogger(__name__)
PREFIX = "/api/v1"
COOKIE = "autofix_session"
READ_RESOURCES = {
    "get_session": "authentication",
    "list_jobs": "jobs",
    "get_job": "job",
    "get_job_logs": "logs",
    "get_overview": "overview",
    "get_health": "health",
    "list_projects": "projects",
    "list_models": "models",
    "get_settings": "settings",
    "list_owned_merge_requests": "projects",
    "get_attempt_budget": "budget",
    "list_actions": "actions",
    "get_action": "action",
    "list_webhook_receipts": "receipts",
    "list_job_artifacts": "artifacts",
    "get_job_artifact": "artifact",
}


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON field")
        result[key] = value
    return result


def json_body():
    if request.mimetype != "application/json":
        raise APIError(415, "json_required", "Send application/json.")
    try:
        body = json.loads(
            request.get_data(cache=False).decode("utf-8"), object_pairs_hook=_unique_object
        )
        # Python's decoder also accepts non-finite numbers and escaped lone
        # surrogates. Reject them before field validation, hashing or storage.
        json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (ValueError, UnicodeError, RecursionError):
        raise APIError(400, "invalid_json", "Send a valid JSON object.") from None
    if not isinstance(body, dict):
        raise APIError(422, "invalid_fields", "Send a JSON object.")
    return body


def request_audience(settings):
    """Shared authority/Origin policy for API and dashboard adapters; no proxy trust."""
    host = request.environ.get("HTTP_HOST", "")
    private_host = urlsplit(settings.monitoring_private_origin).netloc
    allowed_hosts = {urlsplit(origin).netloc for origin in settings.monitoring_origins}
    if private_host and host == private_host:
        if request.remote_addr != "127.0.0.1" or request.scheme not in {"http", "https"}:
            raise APIError(
                403, "ingress_not_allowed", "Use the explicitly configured private ingress."
            )
        expected_origin = audience = settings.monitoring_private_origin
    elif host in allowed_hosts and request.scheme == "http":
        expected_origin, audience = f"http://{host}", "local"
    else:
        raise APIError(403, "host_not_allowed", "Use an explicitly configured dashboard authority.")
    origin = request.headers.get("Origin")
    if (origin is not None and origin != expected_origin) or request.headers.get(
        "Sec-Fetch-Site"
    ) == "cross-site":
        raise APIError(403, "origin_not_allowed", "Use the configured same-origin dashboard.")
    return audience


def create_monitoring_app(settings, authentication, queries, controls=None):
    settings.validate_monitoring()
    if authentication.audit.retention_days != settings.audit_retention_days or (
        controls is not None and controls.audit.retention_days != settings.audit_retention_days
    ):
        raise ConfigError("Monitoring audit adapters must match the configured retention policy")
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 16384

    @app.before_request
    def guard():
        g.request_id = str(uuid.uuid4())
        g.audit_audience = "unknown"
        g.audience = request_audience(settings)
        g.audit_audience = audience_category(g.audience)
        g.private_origin = g.audience != "local"
        origin = request.headers.get("Origin")
        if request.endpoint is None:
            raise APIError(404, "route_not_found", "Unknown local monitoring route.")
        cookies = request.cookies.getlist(COOKIE)
        if len(cookies) > 1:
            raise APIError(
                401, "authentication_required", "Bootstrap a single local browser session."
            )
        g.cookie = cookies[0] if cookies else None
        if request.endpoint not in {"get_session", "login"}:
            g.session = authentication.require(g.cookie, audience=g.audience)
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            if origin is None:
                raise APIError(
                    403,
                    "origin_required",
                    "Changes require the explicitly permitted browser origin.",
                )
            authentication.csrf(g.cookie, request.headers.get("X-CSRF-Token"), audience=g.audience)

    @app.after_request
    def private_response(response):
        response = release_response(response)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
        return response

    @app.errorhandler(APIError)
    def api_error(error):
        g.audit_reason = safe_reason(error.code)
        g.audit_recorded = getattr(g, "audit_recorded", False) or getattr(
            error, "audit_recorded", False
        )
        response = jsonify(error.body(getattr(g, "request_id", str(uuid.uuid4()))))
        response.status_code = error.status
        if error.retry_after:
            response.headers["Retry-After"] = str(error.retry_after)
        return response

    @app.errorhandler(HTTPException)
    def http_error(error):
        codes = {
            400: "invalid_request",
            404: "route_not_found",
            405: "method_not_allowed",
            413: "request_too_large",
            415: "json_required",
        }
        return api_error(
            APIError(
                error.code or 400,
                codes.get(error.code, "invalid_request"),
                "Request could not be accepted.",
            )
        )

    @app.errorhandler(sqlite3.Error)
    def store_error(_error):
        return api_error(
            APIError(
                503, "store_unavailable", "Local state is temporarily unavailable.", retry_after=1
            )
        )

    @app.errorhandler(AuditError)
    def audit_error(_error):
        g.audit_failed = True
        return api_error(
            APIError(503, "audit_unavailable", "Security audit is unavailable.", retry_after=1)
        )

    @app.errorhandler(Exception)
    def unexpected_error(error):
        log.error("Local monitoring request failed: %s", type(error).__name__)
        return api_error(
            APIError(
                503,
                "temporarily_unavailable",
                "Local monitoring is temporarily unavailable.",
                retry_after=1,
            )
        )

    def session_response(session):
        g.reply_session = session
        g.audit_recorded = True
        response = jsonify(session.dto())
        if session.cookie:
            response.set_cookie(
                COOKIE,
                session.cookie,
                httponly=True,
                samesite="Strict",
                path=PREFIX,
                secure=g.private_origin,
            )
        return response

    @app.get(PREFIX + "/auth/session")
    def get_session():
        return session_response(authentication.session(g.cookie, audience=g.audience))

    @app.post(PREFIX + "/auth/login")
    def login():
        body = json_body()
        if (
            set(body) != {"username", "password"}
            or not isinstance(body.get("username"), str)
            or not 1 <= len(body["username"]) <= 128
            or not isinstance(body.get("password"), str)
            or not 1 <= len(body["password"]) <= 1024
        ):
            raise APIError(
                422, "invalid_fields", "Supply only bounded username and password strings."
            )
        return session_response(
            authentication.login(
                g.cookie,
                request.headers["X-CSRF-Token"],
                body["username"],
                body["password"],
                audience=g.audience,
            )
        )

    @app.post(PREFIX + "/auth/logout")
    def logout():
        authentication.logout(g.cookie, request.headers["X-CSRF-Token"], audience=g.audience)
        g.audit_recorded = True
        response = app.response_class(status=204)
        response.delete_cookie(
            COOKIE, path=PREFIX, httponly=True, samesite="Strict", secure=g.private_origin
        )
        return response

    def parameters():
        if any(len(request.args.getlist(key)) != 1 for key in request.args):
            raise APIError(422, "invalid_fields", "Query parameters must occur exactly once.")
        return request.args.to_dict()

    @app.get(PREFIX + "/jobs")
    def list_jobs():
        return jsonify(queries.jobs(parameters()))

    @app.get(PREFIX + "/jobs/<int:job_id>")
    def get_job(job_id):
        return jsonify(queries.job(job_id))

    @app.get(PREFIX + "/jobs/<int:job_id>/logs")
    def get_job_logs(job_id):
        return jsonify(queries.logs(job_id, parameters()))

    @app.get(PREFIX + "/overview")
    def get_overview():
        return jsonify(queries.overview())

    @app.get(PREFIX + "/health")
    def get_health():
        return jsonify(queries.health())

    @app.get(PREFIX + "/models")
    def list_models():
        return jsonify(queries.models())

    @app.get(PREFIX + "/settings")
    def get_settings():
        return jsonify(queries.model_settings())

    @app.get(PREFIX + "/projects")
    def list_projects():
        return jsonify(queries.projects())

    @app.get(PREFIX + "/projects/<int:project_id>/merge-requests")
    def list_owned_merge_requests(project_id):
        return jsonify(queries.owned_merge_requests(project_id, parameters()))

    @app.get(PREFIX + "/projects/<int:project_id>/ready-issues")
    def list_ready_issues(project_id):
        return jsonify(queries.ready_issues(project_id, parameters()))

    @app.get(PREFIX + "/projects/<int:project_id>/merge-requests/<int:mr_iid>/attempt-budget")
    def get_attempt_budget(project_id, mr_iid):
        return jsonify(queries.budget(project_id, mr_iid))

    def control(kind, data):
        if controls is None:
            raise APIError(
                503, "controls_unavailable", "Operator controls are temporarily unavailable."
            )
        reply = controls.apply(
            kind,
            data,
            key=request.headers.get("Idempotency-Key"),
            actor=g.session,
        )
        g.audit_recorded = True
        return jsonify(reply.body), reply.status

    def empty_body():
        if json_body():
            raise APIError(422, "invalid_fields", "This control requires an empty JSON object.")

    @app.post(PREFIX + "/jobs")
    def start_job():
        return control("start", json_body())

    @app.put(PREFIX + "/settings/default-model")
    def set_default_model():
        return control("set_default_model", json_body())

    @app.put(PREFIX + "/settings/execution-limits")
    def set_execution_limits():
        return control("set_execution_limits", json_body())

    @app.post(PREFIX + "/automation/hold")
    def hold_automation():
        return control("hold", json_body())

    @app.post(PREFIX + "/automation/pipeline-switch")
    def set_pipeline_switch():
        return control("pipeline_switch", json_body())

    @app.post(PREFIX + "/jobs/<int:job_id>/cancel")
    def cancel_job(job_id):
        empty_body()
        return control("cancel", {"job_id": job_id})

    @app.post(PREFIX + "/jobs/<int:job_id>/replay-candidate")
    def replay_candidate(job_id):
        empty_body()
        return control("replay_candidate", {"job_id": job_id})

    @app.put(PREFIX + "/jobs/<int:job_id>/acknowledgment")
    def acknowledge_job(job_id):
        empty_body()
        return control("acknowledge", {"job_id": job_id})

    @app.post(
        PREFIX + "/projects/<int:project_id>/merge-requests/<int:mr_iid>/attempt-budget/reset"
    )
    def reset_attempt_budget(project_id, mr_iid):
        empty_body()
        return control("reset_budget", {"project_id": project_id, "mr_iid": mr_iid})

    @app.get(PREFIX + "/actions")
    def list_actions():
        return jsonify(queries.actions(parameters()))

    @app.get(PREFIX + "/actions/<action_id>")
    def get_action(action_id):
        return jsonify(queries.action(action_id))

    @app.get(PREFIX + "/webhook-receipts")
    def list_webhook_receipts():
        return jsonify(queries.receipts(parameters()))

    @app.get(PREFIX + "/jobs/<int:job_id>/artifacts")
    def list_job_artifacts(job_id):
        return jsonify(queries.artifacts(job_id, parameters()))

    @app.get(PREFIX + "/jobs/<int:job_id>/artifacts/<artifact_id>")
    def get_job_artifact(job_id, artifact_id):
        content = queries.artifact(job_id, artifact_id)
        response = app.response_class(content.content, content_type=content.media_type)
        response.headers["Content-Disposition"] = f'attachment; filename="{content.filename}"'
        return response

    def audit_resource():
        kind = READ_RESOURCES.get(
            request.endpoint,
            "control"
            if request.endpoint
            in {
                "start_job",
                "hold_automation",
                "set_pipeline_switch",
                "set_default_model",
                "set_execution_limits",
                "cancel_job",
                "replay_candidate",
                "acknowledge_job",
                "reset_attempt_budget",
            }
            else "unknown",
        )
        values = request.view_args or {}
        resource_id = None
        if request.endpoint == "set_pipeline_switch":
            kind = "automation"
        if kind == "artifact":
            value = values.get("artifact_id")
            resource_id = value if canonical_uuid(value) else None
        elif kind == "action":
            value = values.get("action_id")
            resource_id = value if canonical_uuid(value) else None
        elif kind == "budget":
            if all(
                type(values.get(key)) is int and 0 < values[key] < 2**63
                for key in ("project_id", "mr_iid")
            ):
                resource_id = f"{values['project_id']}:{values['mr_iid']}"
        elif request.endpoint == "list_owned_merge_requests":
            value = values.get("project_id")
            resource_id = value if type(value) is int and 0 < value < 2**63 else None
        elif "job_id" in values:
            value = values["job_id"]
            resource_id = value if type(value) is int and 0 < value < 2**63 else None
        return kind, resource_id

    def release_response(response):
        if getattr(g, "audit_failed", False):
            return response
        read = request.endpoint in READ_RESOURCES and request.method in {"GET", "HEAD", "OPTIONS"}
        reply_session = getattr(g, "reply_session", None)
        recorded = getattr(g, "audit_recorded", False)
        if recorded and reply_session is None:
            return response
        if not read and reply_session is None and response.status_code < 400:
            return response
        kind, resource_id = audit_resource()
        event_kind = (
            "artifact_download"
            if kind == "artifact"
            else "access_poll"
            if read
            else "request_refusal"
        )
        try:
            with authentication.store.transaction() as connection:
                current = None
                proof = reply_session or getattr(g, "session", None)
                if proof is not None:
                    try:
                        current = authentication.authorize(
                            connection, proof, authenticated=reply_session is None
                        )
                    except APIError:
                        if response.status_code < 400:
                            raise
                if not recorded:
                    authentication.audit.record(
                        AuditEvent(
                            event_kind,
                            principal_kind=(
                                "dashboard_operator"
                                if current and current.operator
                                else "anonymous"
                            ),
                            principal_id=(
                                current.operator["id"] if current and current.operator else None
                            ),
                            audience=getattr(g, "audit_audience", "unknown"),
                            resource_kind=kind,
                            resource_id=resource_id,
                            outcome="refused" if response.status_code >= 400 else "allowed",
                            reason_code=(
                                getattr(g, "audit_reason", "request_refused")
                                if response.status_code >= 400
                                else None
                            ),
                            request_id=getattr(g, "request_id", None),
                        ),
                        connection=connection,
                    )
            return response
        except APIError as error:
            # Revocation won while content was being read; release no confidential bytes.
            try:
                authentication.audit.record(
                    AuditEvent(
                        event_kind,
                        audience=getattr(g, "audit_audience", "unknown"),
                        resource_kind=kind,
                        resource_id=resource_id,
                        outcome="refused",
                        reason_code=safe_reason(error.code),
                        request_id=getattr(g, "request_id", None),
                    )
                )
            except (AuditError, sqlite3.Error, ValueError):
                return audit_error(None)
            error.audit_recorded = True
            return api_error(error)
        except (AuditError, sqlite3.Error, ValueError):
            return audit_error(None)

    return app
