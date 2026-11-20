import hmac
import logging

from flask import Flask, g, jsonify, request
from werkzeug.exceptions import BadRequest, RequestEntityTooLarge

from autofix.config import Settings
from autofix.intake import Intake
from autofix.rules import InvalidEvent

log = logging.getLogger(__name__)


def create_app(settings: Settings, intake: Intake, healthy=None) -> Flask:
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = settings.max_body_bytes

    @app.post("/gitlab-webhook")
    def webhook():
        received = request.headers.get("X-Gitlab-Token", "")
        if not settings.webhook_secret or not hmac.compare_digest(
            received.encode(), settings.webhook_secret.encode()
        ):
            log.warning("Webhook authentication rejected")
            return jsonify(error="invalid token"), 403
        g.receipt_id = intake.store.begin_receipt()
        if not request.is_json:
            intake.store.finish_receipt(g.receipt_id, "invalid", "json_required", "JSON required")
            return jsonify(error="JSON required"), 415
        payload = request.get_json()
        if not isinstance(payload, dict):
            intake.store.finish_receipt(
                g.receipt_id, "invalid", "object_required", "JSON object required"
            )
            return jsonify(error="JSON object required"), 400
        intake.store.receipt_metadata(g.receipt_id, payload)
        try:
            queued, reason = intake.accept(
                payload, request.headers.get("Idempotency-Key", ""), receipt_id=g.receipt_id
            )
        except (InvalidEvent, TypeError, AttributeError) as exc:
            intake.store.finish_receipt(
                g.receipt_id, "invalid", "invalid_payload", "Invalid event payload"
            )
            log.warning("Invalid webhook payload: %s", type(exc).__name__)
            return jsonify(error="invalid event payload"), 400
        # No GitLab requests or agent execution happen inside this request.
        if reason == "automation held":
            return jsonify(status="refused", reason_code="automation_held"), 409
        if reason == "pipeline automation off":
            return jsonify(status="ignored", reason_code="pipeline_automation_off"), 200
        log.info("Webhook %s: %s", "queued" if queued else "ignored", reason)
        return jsonify(status="queued" if queued else "ignored"), 200

    @app.get("/healthz")
    def health():
        ok = healthy() if healthy else True
        # Deliberately do not expose projects, paths, secrets or job content publicly.
        return jsonify(status="ok" if ok else "degraded"), 200 if ok else 503

    @app.errorhandler(BadRequest)
    def invalid_json(_error):
        if getattr(g, "receipt_id", None):
            intake.store.finish_receipt(g.receipt_id, "invalid", "invalid_json", "Invalid JSON")
        return jsonify(error="invalid JSON"), 400

    @app.errorhandler(RequestEntityTooLarge)
    def too_large(_error):
        if getattr(g, "receipt_id", None):
            intake.store.finish_receipt(
                g.receipt_id, "invalid", "payload_too_large", "Payload too large"
            )
        return jsonify(error="payload too large"), 413

    return app
