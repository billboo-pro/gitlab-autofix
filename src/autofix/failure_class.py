"""Classify a failed MR pipeline's cause from bounded, read-only failure evidence.

Admission uses this to distinguish a code-check failure (V1 repair), a review-gate
failure (V1.1 review remediation), an infrastructure failure (never auto-fix), and
an unrecognised or deferred failure (review required). Parent -> child bridge
pipelines (such as Radar 7971) unwrap their resolved child failed jobs while
failing closed on broken or nested bridges.
"""

from dataclasses import dataclass
from fnmatch import fnmatchcase

CODE_FAILURE = "code_failure"
REVIEW_FAILURE = "review_failure"
INFRA_FAILURE = "infra_failure"
UNKNOWN = "unknown"

INFRA_FAILURE_REASONS = frozenset(
    {
        "runner_system_failure",
        "image_pull_failure",
        "stuck_or_timeout_failure",
        "job_execution_timeout",
        "scheduler_failure",
        "api_failure",
        "data_integrity_failure",
        "runner_unsupported",
        "unmet_prerequisites",
        "downstream_pipeline_creation_failed",
        "insufficient_bridge_permissions",
        "unknown_failure",
    }
)

NON_REVIEW_GATES = ("ai-review:size-gate", "ai-review:wiring-selftest")
DEFERRED_CODE_PATTERNS = (
    "radar-lidar:*",
    "radar-mobile:*",
    "radar-otelcol:*",
    "radar-otelcol-rum:build-smoke",
    "radar:test:integration",
)
DEFAULT_REVIEW_PATTERNS = ("ai-code-review", "*-review", "ai-review:*")
DEFAULT_CODE_PATTERNS = (
    "banter:verify",
    "banter:verify:*",
    "banter:test:*",
    "banter:guard-effect",
    "banter:verify:mobile",
    "banter:verify:pwa-pg",
    "radar:build-smoke",
    "radar-frontend:build-smoke",
    "unit-tests",
    "*:test",
    "*:test:*",
    "*:lint",
    "*e2e*",
)


@dataclass(frozen=True)
class FailureAssessment:
    classification: str
    failed_jobs: tuple[str, ...] = ()
    reason: str = ""

    def to_dict(self) -> dict:
        return {
            "classification": self.classification,
            "failed_jobs": list(self.failed_jobs),
            "reason": self.reason,
        }


def _blocking_failures(jobs):
    return [
        job
        for job in jobs
        if isinstance(job, dict)
        and job.get("status") == "failed"
        and not job.get("allow_failure")
    ]


def classify_jobs(
    jobs,
    *,
    review_patterns=DEFAULT_REVIEW_PATTERNS,
    code_patterns=DEFAULT_CODE_PATTERNS,
) -> FailureAssessment:
    """Classify already-fetched pipeline jobs. Pure and side-effect free."""
    blocking = _blocking_failures(jobs or [])
    if not blocking:
        return FailureAssessment(UNKNOWN, (), "no blocking failed job")
    names = tuple(str(job.get("name", "")) for job in blocking)
    if any(str(job.get("failure_reason") or "") in INFRA_FAILURE_REASONS for job in blocking):
        return FailureAssessment(INFRA_FAILURE, names, "runner/infrastructure failure")
    if any(
        any(fnmatchcase(name, pattern) for pattern in DEFERRED_CODE_PATTERNS)
        for name in names
    ):
        return FailureAssessment(UNKNOWN, names, "deferred toolchain capability")
    if any(any(fnmatchcase(name, gate) for gate in NON_REVIEW_GATES) for name in names):
        return FailureAssessment(UNKNOWN, names, "non-code size or CI wiring gate failed")
    code = [name for name in names if any(fnmatchcase(name, p) for p in code_patterns)]
    review = [
        name
        for name in names
        if any(fnmatchcase(name, p) for p in review_patterns)
        and not any(fnmatchcase(name, gate) for gate in NON_REVIEW_GATES)
    ]
    if code:
        return FailureAssessment(CODE_FAILURE, tuple(code), "approved code check failed")
    if review:
        return FailureAssessment(REVIEW_FAILURE, tuple(review), "review gate failed")
    return FailureAssessment(UNKNOWN, names, "unrecognised failed job")


def classify_pipeline(api, project_id, pipeline_id, **patterns) -> FailureAssessment:
    """Fetch bounded failed-job evidence for one pipeline (and child bridges) and classify it."""
    data = api.failed_jobs(project_id, pipeline_id)
    if not isinstance(data, dict):
        return FailureAssessment(UNKNOWN, (), "missing CI failure metadata")
    combined = list(_blocking_failures(data.get("jobs") or []))
    bridges = [
        bridge
        for bridge in (data.get("bridges") or [])
        if isinstance(bridge, dict) and not bridge.get("allow_failure")
    ]
    children = data.get("children") if isinstance(data.get("children"), dict) else {}
    unresolved_bridges: list[str] = []
    for bridge in bridges:
        bridge_name = str(bridge.get("name") or "bridge")
        reason = str(bridge.get("failure_reason") or "")
        if reason and reason not in {
            "script_failure",
            "unknown_failure",
            "downstream_pipeline_failed",
        }:
            return FailureAssessment(INFRA_FAILURE, (bridge_name,), "child pipeline/bridge failed")
        downstream = bridge.get("downstream_pipeline")
        child_id = downstream.get("id") if isinstance(downstream, dict) else None
        child = children.get(str(child_id)) if type(child_id) is int else None
        if not isinstance(child, dict):
            unresolved_bridges.append(bridge_name)
            continue
        nested_bridges = [
            nested
            for nested in (child.get("bridges") or [])
            if isinstance(nested, dict) and not nested.get("allow_failure")
        ]
        if nested_bridges:
            return FailureAssessment(
                INFRA_FAILURE, (bridge_name,), "nested child pipeline/bridge failed"
            )
        child_blocking = _blocking_failures(child.get("jobs") or [])
        if not child_blocking:
            return FailureAssessment(
                INFRA_FAILURE, (bridge_name,), "child pipeline/bridge failed"
            )
        combined.extend(child_blocking)

    if unresolved_bridges:
        parent_assessment = classify_jobs(combined, **patterns)
        if parent_assessment.classification == UNKNOWN:
            return FailureAssessment(
                INFRA_FAILURE,
                parent_assessment.failed_jobs or tuple(unresolved_bridges),
                "child pipeline/bridge failed",
            )
        return parent_assessment
    return classify_jobs(combined, **patterns)
