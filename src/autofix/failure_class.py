"""Classify a failed MR pipeline's cause from bounded, read-only failure evidence.

Admission uses this to distinguish a code-check failure (V1 repair), a review-gate
failure (V1.1 review remediation), an infrastructure failure (never auto-fix), and
an unrecognised failure (review required).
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
        "stuck_or_timeout_failure",
        "scheduler_failure",
        "data_integrity_failure",
        "unknown_failure",
    }
)

DEFAULT_REVIEW_PATTERNS = ("ai-code-review", "*-review", "ai-review:*")
DEFAULT_CODE_PATTERNS = (
    "banter:verify",
    "banter:verify:*",
    "banter:test:*",
    "banter:guard-effect",
    "banter:verify:mobile",
    "banter:verify:pwa-pg",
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
    code = [name for name in names if any(fnmatchcase(name, p) for p in code_patterns)]
    review = [name for name in names if any(fnmatchcase(name, p) for p in review_patterns)]
    if code:
        return FailureAssessment(CODE_FAILURE, tuple(code), "approved code check failed")
    if review:
        return FailureAssessment(REVIEW_FAILURE, tuple(review), "review gate failed")
    if all(str(job.get("failure_reason") or "") in INFRA_FAILURE_REASONS for job in blocking):
        return FailureAssessment(INFRA_FAILURE, names, "runner/infrastructure failure")
    return FailureAssessment(UNKNOWN, names, "unrecognised failed job")


def classify_pipeline(api, project_id, pipeline_id, **patterns) -> FailureAssessment:
    """Fetch bounded failed-job evidence for one pipeline and classify it."""
    data = api.failed_jobs(project_id, pipeline_id)
    jobs = data.get("jobs") if isinstance(data, dict) else None
    bridges = data.get("bridges") if isinstance(data, dict) else None
    assessment = classify_jobs(jobs or [], **patterns)
    if assessment.classification == UNKNOWN and bridges:
        return FailureAssessment(
            INFRA_FAILURE, assessment.failed_jobs, "child pipeline/bridge failed"
        )
    return assessment
