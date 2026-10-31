import base64
import json

import pytest

from autofix.config import ConfigError, load_projects
from autofix.gitlab import GitLab, GitLabError
from autofix.models import Project
from autofix.review_comments import collect_current_review, prepare_review_briefing

HEAD = "a" * 40
OLD = "b" * 40
BOT = 38


def finding(severity, title):
    return {
        "severity": severity,
        "title": title,
        "file_path": "src/messages.ts",
        "line_start": 20,
        "line_end": 21,
    }


def note(note_id, *, author=BOT, pipeline=900, commit=HEAD[:8], findings=None, **changes):
    memory = {
        "schema": "ai-review-memory/v1",
        "pipeline_id": str(pipeline),
        "commit": commit,
        "review_role": "skeptic-summary",
        "verdict": "NEEDS_CHANGES",
        "findings": findings if findings is not None else [finding("HIGH", "Current defect")],
        "reviewer_roles": [{"findings": [finding("HIGH", "Individual role opinion")]}],
    }
    encoded = base64.b64encode(json.dumps(memory).encode()).decode()
    return {
        "id": note_id,
        "author": {"id": author},
        "system": False,
        "body": (
            "## AI Code Review\n"
            "### [HIGH] Current defect\n"
            "Check the live source before delivery.\n\n"
            f"<!-- ai-review-memory:v1:{encoded} -->"
        ),
        "position": {"head_sha": HEAD},
        **changes,
    }


class ReviewAPI(GitLab):
    def __init__(self, pages):
        super().__init__("https://gitlab.example.com", "fixture")
        self.note_pages = pages
        self.calls = []
        self.pipeline_data = {"id": 900, "sha": HEAD, "status": "failed"}

    def pipeline(self, project_id, pipeline_id):
        self.calls.append(("pipeline", project_id, pipeline_id))
        return self.pipeline_data

    def get(self, path, **params):
        self.calls.append((path, params))
        assert path == "projects/123/merge_requests/45/notes"
        return self.note_pages[params["page"] - 1]


def collect(api):
    project = Project(123, "team/service", reviewer_user_ids=(BOT,))
    return collect_current_review(api, project, 45, 900, HEAD).evidence


def test_only_current_pipeline_aggregate_critical_and_high_findings_are_selected():
    api = ReviewAPI(
        [
            [
                # Delayed old review, misleading position SHA.
                note(13, pipeline=899, commit=OLD[:8]),
                note(12, author=7),  # A copied format does not establish the CI Reviewer.
                note(
                    11,
                    findings=[
                        finding("MEDIUM", "Formatting warning"),
                        finding("HIGH", "Current defect"),
                        finding("CRITICAL", "Critical defect"),
                    ],
                ),
            ]
        ]
    )

    review = collect(api)

    assert review["status"] == "available"
    assert review["note_id"] == 11
    assert review["pipeline_id"] == 900 and review["source_sha"] == HEAD
    assert [(item["severity"], item["title"]) for item in review["findings"]] == [
        ("CRITICAL", "Critical defect"),
        ("HIGH", "Current defect"),
    ]
    assert review["warning_counts"] == {"MEDIUM": 1, "LOW": 0}
    assert "Individual role opinion" not in json.dumps(review)
    assert "ai-review-memory" not in json.dumps(review)
    assert api.calls[-1] == (
        "projects/123/merge_requests/45/notes",
        {"sort": "desc", "order_by": "updated_at", "per_page": 100, "page": 1},
    )


def test_valid_warning_only_review_is_available_not_missing():
    api = ReviewAPI(
        [[note(10, findings=[finding("MEDIUM", "Warning"), finding("LOW", "Follow-up")])]]
    )
    review = collect(api)
    assert review["status"] == "available" and review["findings"] == []
    assert review["warning_counts"] == {"MEDIUM": 1, "LOW": 1}


def test_second_page_is_only_read_if_needed():
    old = [note(index, pipeline=899, commit=OLD[:8]) for index in range(100)]
    api = ReviewAPI([old, [note(200)]])
    assert collect(api)["note_id"] == 200
    assert [call[1]["page"] for call in api.calls if isinstance(call[1], dict)] == [1, 2]


def test_scan_never_exceeds_200_notes_or_falls_back_to_old_review():
    old = [note(index, pipeline=899, commit=OLD[:8]) for index in range(100)]
    api = ReviewAPI([old, old, [note(300)]])
    review = collect(api)
    assert review["status"] == "unavailable" and review["findings"] == []
    assert "200-note limit" in review["reason"] and review["pages_read"] == 2


def test_pipeline_covering_an_old_head_is_rejected_before_fetching_notes():
    api = ReviewAPI([[note(10)]])
    api.pipeline_data["sha"] = OLD
    api.project = lambda _: {"merge_pipelines_enabled": False}
    review = collect(api)
    assert review["status"] == "unavailable" and "cover" in review["reason"]
    assert api.calls == [("pipeline", 123, 900)]


def test_synthetic_pipeline_binding_reuses_existing_head_coverage_check():
    api = ReviewAPI([[note(10, commit="c" * 8)]])
    api.pipeline_data["sha"] = "c" * 40
    api.project = lambda _: {"merge_pipelines_enabled": True}
    notes_get = api.get
    api.get = lambda path, **params: (
        {"parent_ids": [OLD, HEAD]} if "/repository/commits/" in path else notes_get(path, **params)
    )
    assert collect(api)["status"] == "available"


def test_revision_conflict_does_not_fall_back_to_an_older_matching_summary():
    api = ReviewAPI([[note(11, commit=OLD[:8]), note(10)]])
    review = collect(api)
    assert review["status"] == "unavailable" and "conflicts" in review["reason"]


@pytest.mark.parametrize(
    "change",
    [
        {"body": "<!-- ai-review-memory:v1:bm90LWpzb24= -->"},
        {"findings": [finding("UNKNOWN", "Invalid severity")]},
    ],
)
def test_malformed_current_review_is_not_an_empty_clean_review(change):
    api = ReviewAPI([[note(11, **change), note(10)]])
    assert collect(api)["status"] == "unavailable"


def test_system_and_individual_role_notes_are_not_final_summaries():
    role = note(12)
    marker = role["body"].split("ai-review-memory:v1:")[1].split(" -->")[0]
    memory = json.loads(base64.b64decode(marker))
    memory["review_role"] = "security"
    role["body"] = (
        f"<!-- ai-review-memory:v1:{base64.b64encode(json.dumps(memory).encode()).decode()} -->"
    )
    api = ReviewAPI([[note(13, system=True), role, note(11)]])
    assert collect(api)["note_id"] == 11


def test_reused_summary_is_selected_by_pipeline_not_original_creation_time():
    api = ReviewAPI([[note(10, created_at="2020-01-01", updated_at="2026-10-31")]])
    assert collect(api)["note_id"] == 10


def test_unconfigured_reviewer_performs_no_network_reads():
    api = ReviewAPI([[note(10)]])
    review = collect_current_review(api, Project(123, "team/service"), 45, 900, HEAD).evidence
    assert review["status"] == "unavailable" and api.calls == []


def test_read_failure_reports_a_gap_without_forwarding_exception_secrets():
    api = ReviewAPI([])

    def failed(*_args, **_kwargs):
        raise GitLabError("fixture-secret request failed")

    api.pipeline = failed
    review = collect(api)
    assert review["status"] == "unavailable" and review["findings"] == []
    assert "fixture-secret" not in json.dumps(review)


def test_duplicate_aggregate_findings_are_not_repeated():
    api = ReviewAPI([[note(10, findings=[finding("HIGH", "Current defect")] * 2)]])
    assert len(collect(api)["findings"]) == 1


def test_details_are_redacted_and_encoded_memory_is_not_forwarded():
    current = note(10)
    current["body"] = current["body"].replace(
        "Check the live source", "fixture-token Check the live source"
    )
    api = ReviewAPI([[current]])
    briefing = collect_current_review(
        api,
        Project(123, "team/service", reviewer_user_ids=(BOT,)),
        45,
        900,
        HEAD,
        secrets=("fixture-token",),
    )
    review = briefing.evidence
    assert "fixture-token" not in briefing.text
    assert "[redacted] Check the live source" in review["findings"][0]["detail"]


def test_briefing_report_evidence_is_a_snapshot_of_the_consumed_payload():
    briefing = prepare_review_briefing({"status": "available", "findings": []})
    changed = briefing.evidence
    changed["status"] = "unavailable"
    assert briefing.evidence["status"] == "available"
    assert json.loads(briefing.payload) == briefing.evidence


def test_oversized_collected_briefing_keeps_all_known_provenance_and_counts():
    findings = [finding("HIGH", f"Defect {index}") for index in range(20)]
    current = note(10, findings=findings + [finding("LOW", "Follow-up")])
    sections = "".join(f"### [HIGH] {item['title']}\n" + "x" * 1000 + "\n" for item in findings)
    current["body"] = sections + current["body"]
    api = ReviewAPI([[current]])
    briefing = collect_current_review(
        api,
        Project(123, "team/service", reviewer_user_ids=(BOT,)),
        45,
        900,
        HEAD,
    )
    evidence = briefing.evidence
    assert evidence["status"] == "unavailable" and evidence["findings"] == []
    assert evidence["project_id"] == 123 and evidence["mr_iid"] == 45
    assert evidence["pipeline_id"] == 900 and evidence["source_sha"] == HEAD
    assert evidence["pages_read"] == 1 and evidence["note_id"] == 10
    assert evidence["author_id"] == BOT and evidence["reference"].endswith("#note_10")
    assert evidence["finding_counts"] == {"CRITICAL": 0, "HIGH": 20}
    assert evidence["warning_counts"] == {"MEDIUM": 0, "LOW": 1}
    assert json.loads(briefing.payload) == evidence and len(briefing.payload) <= 16_000


def test_malformed_selected_summary_retains_note_reference_but_not_guessed_counts():
    review = collect(ReviewAPI([[note(10, findings=[finding("UNKNOWN", "Invalid")])]]))
    assert review["status"] == "unavailable" and review["note_id"] == 10
    assert review["reference"].endswith("#note_10")
    assert "finding_counts" not in review and "warning_counts" not in review


def test_project_configuration_pins_numeric_ci_reviewer_ids(tmp_path):
    path = tmp_path / "projects.toml"
    path.write_text('[[projects]]\nid=123\npath="team/service"\nreviewer_user_ids=[38,39]\n')
    assert load_projects(path)[123].reviewer_user_ids == (38, 39)


@pytest.mark.parametrize("ids", ['"38"', "[true]", "[0]", "[-1]", '["38"]', "[38.5]"])
def test_invalid_reviewer_identity_configuration_is_rejected(tmp_path, ids):
    path = tmp_path / "projects.toml"
    path.write_text(f'[[projects]]\nid=123\npath="team/service"\nreviewer_user_ids={ids}\n')
    with pytest.raises(ConfigError, match="reviewer_user_ids"):
        load_projects(path)
