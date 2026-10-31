from autofix.intake import Intake
from autofix.rules import decide, issue_ready


def test_pipeline_triggerer_is_not_treated_as_mr_author(pipeline_payload, identity):
    decision = decide(pipeline_payload, identity, 123)
    assert decision.event.iid == 45
    assert decision.event.kind == "mr_fix"


def test_branch_pipeline_is_ignored(pipeline_payload, identity):
    pipeline_payload["object_attributes"]["source"] = "push"
    assert decide(pipeline_payload, identity, 123).event is None


def test_canceled_mr_pipeline_is_eligible(pipeline_payload, identity):
    pipeline_payload["object_attributes"]["status"] = "canceled"
    event = decide(pipeline_payload, identity, 123).event
    assert event.kind == "mr_fix"
    assert event.pipeline_status == "canceled"


def test_multi_assignee_ready_transition(issue_payload, identity):
    decision = decide(issue_payload, identity, 123)
    assert decision.ready and decision.transition


def test_ordinary_issue_edit_does_not_retrigger(issue_payload, identity):
    issue_payload["changes"] = {"title": {"previous": "before", "current": "after"}}
    decision = decide(issue_payload, identity, 123)
    assert decision.ready and not decision.transition


def test_assignment_added_after_bot_creates_issue(issue_payload, identity):
    issue_payload["changes"] = {"assignee_ids": {"previous": [], "current": [7]}}
    assert decide(issue_payload, identity, 123).transition


def test_closed_issue_is_not_ready(identity):
    assert not issue_ready(
        {"state": "closed", "assignee_ids": [7], "labels": ["ready-for-agent"]}, identity
    )


def test_webhook_dedupe_survives_changed_delivery_header(store, identity, settings, issue_payload):
    intake = Intake(store, settings.projects, identity)
    assert intake.accept(issue_payload, "delivery-a")[0]
    assert not intake.accept(issue_payload, "delivery-b")[0]
    assert len(store.status()["jobs"]) == 1
