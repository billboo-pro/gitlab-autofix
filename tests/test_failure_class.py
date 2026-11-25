from autofix.failure_class import (
    CODE_FAILURE,
    INFRA_FAILURE,
    REVIEW_FAILURE,
    UNKNOWN,
    classify_jobs,
    classify_pipeline,
)


def job(name, *, status="failed", allow_failure=False, failure_reason=None):
    return {
        "name": name,
        "status": status,
        "allow_failure": allow_failure,
        "failure_reason": failure_reason,
    }


def test_code_check_failure_is_classified_as_code():
    result = classify_jobs([job("banter:verify")])

    assert result.classification == CODE_FAILURE
    assert result.failed_jobs == ("banter:verify",)


def test_review_gate_failure_is_classified_as_review():
    result = classify_jobs([job("ai-code-review")])

    assert result.classification == REVIEW_FAILURE
    assert result.reason == "review gate failed"


def test_runner_failure_is_classified_as_infrastructure():
    result = classify_jobs([job("build", failure_reason="runner_system_failure")])

    assert result.classification == INFRA_FAILURE


def test_allowed_failures_are_ignored():
    result = classify_jobs(
        [job("trivy-fs-vuln", allow_failure=True, failure_reason="runner_system_failure")]
    )

    assert result.classification == UNKNOWN
    assert result.failed_jobs == ()


def test_code_failure_wins_when_code_and_review_both_fail():
    result = classify_jobs([job("banter:verify"), job("ai-code-review")])

    assert result.classification == CODE_FAILURE


def test_unrecognised_failed_job_requires_review():
    result = classify_jobs([job("some-unknown-check")])

    assert result.classification == UNKNOWN


def test_classify_pipeline_uses_bounded_failed_job_evidence():
    class API:
        def failed_jobs(self, project, pipeline):
            assert (project, pipeline) == (7718, 854253)
            return {"jobs": [job("ai-code-review")], "bridges": []}

    assert classify_pipeline(API(), 7718, 854253).classification == REVIEW_FAILURE


def test_failed_child_pipeline_is_infrastructure():
    class API:
        def failed_jobs(self, *_):
            return {"jobs": [], "bridges": [{"name": "child"}]}

    assert classify_pipeline(API(), 1, 2).classification == INFRA_FAILURE
