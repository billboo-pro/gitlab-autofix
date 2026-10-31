"""The local-only HTTP adapter; never mounted on the webhook application."""

import json
import logging
import sqlite3
import uuid
from urllib.parse import urlsplit

from flask import Flask, g, jsonify, request
from werkzeug.exceptions import HTTPException

from autofix.monitoring_types import APIError

log = logging.getLogger(__name__)
PREFIX = "/api/v1"
COOKIE = "autofix_session"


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
    except (ValueError, UnicodeError):
        raise APIError(400, "invalid_json", "Send a valid JSON object.") from None
    if not isinstance(body, dict):
        raise APIError(422, "invalid_fields", "Send a JSON object.")
    return body


def create_monitoring_app(settings, authentication, queries, controls=None):
    settings.validate_monitoring()
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 16384
    allowed_hosts = {urlsplit(origin).netloc for origin in settings.monitoring_origins}

    @app.before_request
    def guard():
        g.request_id = str(uuid.uuid4())
        host = request.environ.get("HTTP_HOST", "")
        origin = request.headers.get("Origin")
        if host not in allowed_hosts or request.scheme != "http":
            raise APIError(403, "host_not_allowed", "Use an explicitly permitted local host.")
        if (
            origin is not None
            and (origin not in settings.monitoring_origins or origin != f"http://{host}")
        ) or request.headers.get("Sec-Fetch-Site") == "cross-site":
            raise APIError(403, "origin_not_allowed", "Use the same-origin local frontend proxy.")
        if request.endpoint is None:
            raise APIError(404, "route_not_found", "Unknown local monitoring route.")
        cookies = request.cookies.getlist(COOKIE)
        if len(cookies) > 1:
            raise APIError(
                401, "authentication_required", "Bootstrap a single local browser session."
            )
        g.cookie = cookies[0] if cookies else None
        if request.endpoint not in {"get_session", "login"}:
            g.session = authentication.require(g.cookie)
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            if origin is None:
                raise APIError(
                    403,
                    "origin_required",
                    "Changes require the explicitly permitted browser origin.",
                )
            authentication.csrf(g.cookie, request.headers.get("X-CSRF-Token"))

    @app.after_request
    def private_response(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
        return response

    @app.errorhandler(APIError)
    def api_error(error):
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
        response = jsonify(session.dto())
        if session.cookie:
            response.set_cookie(
                COOKIE, session.cookie, httponly=True, samesite="Strict", path=PREFIX, secure=False
            )
        return response

    @app.get(PREFIX + "/auth/session")
    def get_session():
        return session_response(authentication.session(g.cookie))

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
                g.cookie, request.headers["X-CSRF-Token"], body["username"], body["password"]
            )
        )

    @app.post(PREFIX + "/auth/logout")
    def logout():
        authentication.logout(g.cookie, request.headers["X-CSRF-Token"])
        response = app.response_class(status=204)
        response.delete_cookie(COOKIE, path=PREFIX, httponly=True, samesite="Strict")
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

    @app.get(PREFIX + "/projects")
    def list_projects():
        return jsonify(queries.projects())

    @app.get(PREFIX + "/projects/<int:project_id>/merge-requests/<int:mr_iid>/attempt-budget")
    def get_attempt_budget(project_id, mr_iid):
        return jsonify(queries.budget(project_id, mr_iid))

    def control(kind, data):
        if controls is None:
            raise APIError(
                503, "controls_unavailable", "Operator controls are temporarily unavailable."
            )
        operator = g.session.operator
        reply = controls.apply(
            kind,
            data,
            key=request.headers.get("Idempotency-Key"),
            actor={
                "kind": "dashboard_operator",
                "id": operator["id"],
                "label": operator["username"],
            },
        )
        return jsonify(reply.body), reply.status

    def empty_body():
        if json_body():
            raise APIError(422, "invalid_fields", "This control requires an empty JSON object.")

    @app.post(PREFIX + "/jobs")
    def start_job():
        return control("start", json_body())

    @app.post(PREFIX + "/jobs/<int:job_id>/cancel")
    def cancel_job(job_id):
        empty_body()
        return control("cancel", {"job_id": job_id})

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

    return app
