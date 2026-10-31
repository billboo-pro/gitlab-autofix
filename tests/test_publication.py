import pytest

from autofix.gitlab import GitLabError
from autofix.models import AgentResult, Event, Job
from autofix.publication import PublicationVerifier
from autofix.targets import ExecutionTarget
from autofix.workspaces import git, safe_environment


class RemoteEvidence:
    def __init__(self, head):
        self.head = head
        self.mr_data = {
            "iid": 45,
            "project_id": 123,
            "source_project_id": 123,
            "state": "opened",
            "author": {"id": 7},
            "source_branch": "fix/example",
            "target_branch": "main",
            "diff_refs": {"head_sha": head},
        }
        self.issue_ready = True
        self.matches = [dict(self.mr_data)]

    def branch(self, *_):
        return {"commit": {"id": self.head}}

    def mr(self, *_):
        return self.mr_data

    def issue(self, *_):
        return {
            "state": "opened",
            "assignee_ids": [7],
            "labels": ["ready-for-agent"] if self.issue_ready else [],
        }

    def existing_issue_mrs(self, *_):
        return self.matches

    def link(self, project, _kind, iid):
        return f"https://gitlab.example.com/{project.path}/-/merge_requests/{iid}"


@pytest.fixture
def published_repo(git_repo):
    path, base = git_repo
    (path / "source.txt").write_text("after\n")
    env = safe_environment()
    git(path, "add", "source.txt", env=env)
    git(path, "commit", "-m", "fix: local change", env=env)
    return path, base, git(path, "rev-parse", "HEAD", env=env)


def conclude(settings, identity, published_repo, *, remote=None, kind="pipeline_repair"):
    path, base, head = published_repo
    remote = remote or RemoteEvidence(head)
    issue = kind in {"issue_new", "issue_existing"}
    job = Job(
        1,
        "one",
        Event("issue_fix" if issue else "mr_fix", 123, 10 if issue else 45, branch="fix/example"),
    )
    target = ExecutionTarget(
        123, "fix/example", "main", kind, base, None if kind == "issue_new" else 45
    )
    claim = AgentResult(
        "published",
        "cause",
        "review",
        "change",
        "checks",
        branch="agent-guessed-branch",
        commit="agent-guessed-commit",
    )
    return PublicationVerifier(remote, identity).conclude(
        job, target, settings.projects[123], path, base, claim
    )


def test_publication_combines_real_git_and_remote_mr_evidence(settings, identity, published_repo):
    result = conclude(settings, identity, published_repo)
    assert result.outcome == "published"
    assert result.evidence["verified"]
    assert result.evidence["push"]["verified"]
    assert result.evidence["merge_request"]["verified"]
    assert result.evidence["commit"] == published_repo[2]


@pytest.mark.parametrize("count", [0, 2])
def test_successful_push_without_unique_new_mr_is_not_publication(
    settings, identity, published_repo, count
):
    remote = RemoteEvidence(published_repo[2])
    remote.matches *= count
    result = conclude(settings, identity, published_repo, remote=remote, kind="issue_new")
    assert result.outcome == "needs_human"
    assert result.evidence["push"]["verified"]
    assert not result.evidence["verified"]
    assert not result.evidence["merge_request"]["verified"]


@pytest.mark.parametrize(
    "change",
    [
        {"state": "closed"},
        {"author": {"id": 99}},
        {"source_project_id": 999},
        {"project_id": 999},
        {"source_branch": "different"},
        {"target_branch": "different"},
        {"diff_refs": {"head_sha": "older"}},
    ],
)
def test_existing_mr_is_independently_rechecked_after_push(
    settings, identity, published_repo, change
):
    remote = RemoteEvidence(published_repo[2])
    remote.mr_data.update(change)
    result = conclude(settings, identity, published_repo, remote=remote)
    assert result.outcome == "needs_human"
    assert not result.evidence["verified"]


def test_reused_issue_mr_requires_issue_still_ready(settings, identity, published_repo):
    remote = RemoteEvidence(published_repo[2])
    remote.issue_ready = False
    result = conclude(settings, identity, published_repo, remote=remote, kind="issue_existing")
    assert result.outcome == "needs_human"
    assert not result.evidence["verified"]


@pytest.mark.parametrize("problem", ["dirty", "wrong_branch", "remote_mismatch", "no_commit"])
def test_local_git_counterexamples_are_not_verified(settings, identity, published_repo, problem):
    path, base, head = published_repo
    remote = RemoteEvidence(head)
    if problem == "dirty":
        (path / "source.txt").write_text("uncommitted\n")
    elif problem == "wrong_branch":
        git(path, "checkout", "-b", "other", env=safe_environment())
    elif problem == "remote_mismatch":
        remote.head = base
    else:
        published_repo = (path, head, head)
    result = conclude(settings, identity, published_repo, remote=remote)
    assert result.outcome == "needs_human"
    assert not result.evidence["push"]["verified"]
    assert not result.evidence["verified"]


def test_remote_failure_retains_partial_evidence_without_certifying(
    settings, identity, published_repo
):
    class Unavailable(RemoteEvidence):
        def mr(self, *_):
            raise GitLabError("GitLab unavailable", 503)

    result = conclude(settings, identity, published_repo, remote=Unavailable(published_repo[2]))
    assert result.outcome == "needs_human"
    assert result.evidence["push"]["verified"]
    assert not result.evidence["verified"]


def test_report_only_cannot_claim_publication(settings, identity, published_repo):
    result = conclude(settings, identity, published_repo, kind="pipeline_report")
    assert result.outcome == "needs_human"
    assert not result.evidence["verified"]


def test_mr_head_propagation_lag_is_retried_then_certified(
    settings, identity, published_repo, monkeypatch
):
    """GitLab refreshes the MR head asynchronously after a push (job 75).

    A read taken immediately after `git push` can still report the previous
    head. That is a propagation lag, not contradictory evidence, so it must not
    turn a successful publication into `needs_human`.
    """
    monkeypatch.setattr("autofix.publication.time.sleep", lambda _s: None)
    path, base, head = published_repo
    remote = RemoteEvidence(base)  # stale MR head, matching branch is `head`
    remote.head = head
    calls = {"n": 0}
    original = remote.mr

    def lagging_mr(*args):
        calls["n"] += 1
        stale = original(*args)
        if calls["n"] <= 2:  # first reads still show the OLD head
            stale["diff_refs"] = {"head_sha": base}
            stale["sha"] = base
        else:  # GitLab's background refresh lands: report the real head
            stale["diff_refs"] = {"head_sha": head}
            stale["sha"] = head
        return stale

    remote.mr = lagging_mr
    result = conclude(settings, identity, published_repo, remote=remote)
    assert result.outcome == "published"
    assert result.evidence["verified"]
    assert calls["n"] >= 3


def test_mr_head_that_never_catches_up_still_fails_closed(
    settings, identity, published_repo, monkeypatch
):
    monkeypatch.setattr("autofix.publication.time.sleep", lambda _s: None)
    path, base, head = published_repo
    remote = RemoteEvidence(head)
    remote.mr_data["diff_refs"] = {"head_sha": "older"}
    remote.mr_data["sha"] = "older"
    result = conclude(settings, identity, published_repo, remote=remote)
    assert result.outcome == "needs_human"
    assert not result.evidence["verified"]
    assert "does not match the published commit" in result.reason
