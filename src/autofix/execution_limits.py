"""Backend-owned shared execution limits stored in operational metadata.

Stored in the existing `meta` key-value table so existing v3 SQLite databases
require no offline migration. Changes take effect for new jobs only; running and
already-claimed jobs keep their observed limits.
"""

import json
import time

from autofix.candidate_replay import RESUME_MAX_STEPS
from autofix.job_reviewer import DEFAULT_JOB_REVIEWER_MODEL
from autofix.model_selection import model_reference
from autofix.monitoring_types import APIError, timestamp

META_KEY = "settings:execution_limits"
DEFAULT_STEP_LIMIT = 150
DEFAULT_RETRY_STEP_LIMIT = RESUME_MAX_STEPS
MIN_STEP_LIMIT = 10
MAX_STEP_LIMIT = 500
MIN_REPAIR_ATTEMPTS = 1
MAX_REPAIR_ATTEMPTS = 20


def _configured_default_steps(settings) -> int:
    if settings is None:
        return DEFAULT_STEP_LIMIT
    config_path = getattr(settings, "opencode_config", None)
    if config_path is not None:
        try:
            data = json.loads(config_path.read_text())
            steps = ((data.get("agents") or {}).get("build") or {}).get("steps")
            if type(steps) is int and MIN_STEP_LIMIT <= steps <= MAX_STEP_LIMIT:
                return steps
        except (OSError, ValueError, TypeError):
            pass
    return DEFAULT_STEP_LIMIT


def _configured_repair_attempts(settings) -> int:
    if settings is None:
        return 5
    value = getattr(settings, "max_mr_attempts", None)
    if type(value) is int and MIN_REPAIR_ATTEMPTS <= value <= MAX_REPAIR_ATTEMPTS:
        return value
    return 5


def validate_limits(
    default_step_limit,
    retry_step_limit,
    repair_attempt_limit,
    auto_recovery_enabled=True,
    job_reviewer_enabled=True,
    job_reviewer_model=DEFAULT_JOB_REVIEWER_MODEL,
) -> None:
    if type(default_step_limit) is not int or not (
        MIN_STEP_LIMIT <= default_step_limit <= MAX_STEP_LIMIT
    ):
        raise APIError(
            422,
            "invalid_fields",
            f"Default step limit must be an integer between {MIN_STEP_LIMIT} and {MAX_STEP_LIMIT}.",
        )
    if type(retry_step_limit) is not int or not (
        MIN_STEP_LIMIT <= retry_step_limit <= MAX_STEP_LIMIT
    ):
        raise APIError(
            422,
            "invalid_fields",
            f"Retry step limit must be an integer between {MIN_STEP_LIMIT} and {MAX_STEP_LIMIT}.",
        )
    if type(repair_attempt_limit) is not int or not (
        MIN_REPAIR_ATTEMPTS <= repair_attempt_limit <= MAX_REPAIR_ATTEMPTS
    ):
        raise APIError(
            422,
            "invalid_fields",
            f"Repair attempt limit must be an integer between {MIN_REPAIR_ATTEMPTS} "
            f"and {MAX_REPAIR_ATTEMPTS}.",
        )
    if type(auto_recovery_enabled) is not bool:
        raise APIError(422, "invalid_fields", "Auto-recovery enabled must be a boolean.")
    if type(job_reviewer_enabled) is not bool:
        raise APIError(422, "invalid_fields", "Job reviewer enabled must be a boolean.")
    model_reference(job_reviewer_model)


class ExecutionLimitsStore:
    def __init__(self, store):
        self.store = store

    def _defaults(self, settings) -> dict:
        return {
            "default_step_limit": _configured_default_steps(settings),
            "retry_step_limit": DEFAULT_RETRY_STEP_LIMIT,
            "repair_attempt_limit": _configured_repair_attempts(settings),
            "auto_recovery_enabled": True,
            "job_reviewer_enabled": True,
            "job_reviewer_model": DEFAULT_JOB_REVIEWER_MODEL,
            "revision": 0,
            "updated_at": None,
            "updated_by": None,
        }

    def _read(self, connection, settings) -> dict:
        defaults = self._defaults(settings)
        row = connection.execute("SELECT value FROM meta WHERE key=?", (META_KEY,)).fetchone()
        if not row:
            return defaults
        try:
            saved = json.loads(row[0])
        except (ValueError, TypeError):
            return defaults
        if not isinstance(saved, dict):
            return defaults
        default_steps = saved.get("default_step_limit")
        retry_steps = saved.get("retry_step_limit")
        repair_attempts = saved.get("repair_attempt_limit")
        auto_recovery = saved.get("auto_recovery_enabled", True)
        reviewer_enabled = saved.get("job_reviewer_enabled", True)
        reviewer_model = saved.get("job_reviewer_model", DEFAULT_JOB_REVIEWER_MODEL)
        revision = saved.get("revision")
        try:
            model_reference(reviewer_model)
        except APIError:
            reviewer_model = DEFAULT_JOB_REVIEWER_MODEL
        if (
            type(default_steps) is not int
            or not MIN_STEP_LIMIT <= default_steps <= MAX_STEP_LIMIT
            or type(retry_steps) is not int
            or not MIN_STEP_LIMIT <= retry_steps <= MAX_STEP_LIMIT
            or type(repair_attempts) is not int
            or not MIN_REPAIR_ATTEMPTS <= repair_attempts <= MAX_REPAIR_ATTEMPTS
            or type(auto_recovery) is not bool
            or type(reviewer_enabled) is not bool
            or type(revision) is not int
            or revision < 0
        ):
            return defaults
        updated = saved.get("updated")
        updated_by = saved.get("updated_by")
        return {
            "default_step_limit": default_steps,
            "retry_step_limit": retry_steps,
            "repair_attempt_limit": repair_attempts,
            "auto_recovery_enabled": auto_recovery,
            "job_reviewer_enabled": reviewer_enabled,
            "job_reviewer_model": reviewer_model,
            "revision": revision,
            "updated_at": timestamp(updated) if isinstance(updated, (int, float)) else None,
            "updated_by": updated_by if isinstance(updated_by, dict) else None,
        }

    def get_limits(self, settings=None, *, connection=None) -> dict:
        if connection is not None:
            return self._read(connection, settings)
        with self.store.snapshot() as conn:
            return self._read(conn, settings)

    def set_limits(
        self,
        default_step_limit: int,
        retry_step_limit: int,
        repair_attempt_limit: int,
        expected_revision: int,
        actor: dict,
        *,
        auto_recovery_enabled: bool | None = None,
        job_reviewer_enabled: bool | None = None,
        job_reviewer_model: str | None = None,
        settings=None,
        connection=None,
    ) -> dict:
        if auto_recovery_enabled is not None and type(auto_recovery_enabled) is not bool:
            raise APIError(422, "invalid_fields", "Auto-recovery enabled must be a boolean.")
        if job_reviewer_enabled is not None and type(job_reviewer_enabled) is not bool:
            raise APIError(422, "invalid_fields", "Job reviewer enabled must be a boolean.")
        validate_limits(
            default_step_limit,
            retry_step_limit,
            repair_attempt_limit,
            True if auto_recovery_enabled is None else auto_recovery_enabled,
            True if job_reviewer_enabled is None else job_reviewer_enabled,
            DEFAULT_JOB_REVIEWER_MODEL if job_reviewer_model is None else job_reviewer_model,
        )
        if type(expected_revision) is not int or not 0 <= expected_revision < 2**53:
            raise APIError(422, "invalid_fields", "Supply the observed execution limits revision.")

        def _apply(conn):
            current = self._read(conn, settings)
            if current["revision"] != expected_revision:
                raise APIError(
                    409,
                    "settings_revision_conflict",
                    "Shared execution limits changed while you were editing. "
                    "Reload saved limits before applying a new value.",
                )
            effective_auto = (
                current["auto_recovery_enabled"]
                if auto_recovery_enabled is None
                else auto_recovery_enabled
            )
            effective_reviewer = (
                current["job_reviewer_enabled"]
                if job_reviewer_enabled is None
                else job_reviewer_enabled
            )
            effective_reviewer_model = (
                current["job_reviewer_model"]
                if job_reviewer_model is None
                else job_reviewer_model
            )
            if (
                current["default_step_limit"] == default_step_limit
                and current["retry_step_limit"] == retry_step_limit
                and current["repair_attempt_limit"] == repair_attempt_limit
                and current["auto_recovery_enabled"] == effective_auto
                and current["job_reviewer_enabled"] == effective_reviewer
                and current["job_reviewer_model"] == effective_reviewer_model
            ):
                return current
            now = time.time()
            next_revision = current["revision"] + 1
            stored = {
                "default_step_limit": default_step_limit,
                "retry_step_limit": retry_step_limit,
                "repair_attempt_limit": repair_attempt_limit,
                "auto_recovery_enabled": effective_auto,
                "job_reviewer_enabled": effective_reviewer,
                "job_reviewer_model": effective_reviewer_model,
                "revision": next_revision,
                "updated": now,
                "updated_by": {
                    "kind": actor.get("kind", "unknown"),
                    "id": actor.get("id"),
                    "label": actor.get("label") or actor.get("id") or "Operator",
                },
            }
            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                (META_KEY, json.dumps(stored)),
            )
            return {
                "default_step_limit": default_step_limit,
                "retry_step_limit": retry_step_limit,
                "repair_attempt_limit": repair_attempt_limit,
                "auto_recovery_enabled": effective_auto,
                "job_reviewer_enabled": effective_reviewer,
                "job_reviewer_model": effective_reviewer_model,
                "revision": next_revision,
                "updated_at": timestamp(now),
                "updated_by": stored["updated_by"],
            }

        if connection is not None:
            return _apply(connection)
        with self.store.transaction() as conn:
            return _apply(conn)
