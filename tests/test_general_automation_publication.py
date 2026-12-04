import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
from general_automation_helpers import AfterCheck, claim_manual, policy_worker
from test_general_automation_worker import Candidate, FixtureGitLab

from autofix.gitlab import GitLab, GitLabError
from autofix.models import Identity, Project
from autofix.publication import PublicationVerifier
from autofix.targets import TargetResolver
from autofix.workspaces import WorkspaceError, git


def local_git(cwd, *arguments):
    return subprocess.run(
        ["git", *arguments], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def test_guard_rejects_an_advertised_advanced_head_without_force(tmp_path):
    from autofix.publication_guard import publication_hook

    repository = tmp_path / "work"
    repository.mkdir()
    local_git(repository, "init", "-b", "fix/example")
    local_git(repository, "config", "user.name", "Fixture")
    local_git(repository, "config", "user.email", "fixture@example.invalid")
    (repository / "source.txt").write_text("base\n")
    local_git(repository, "add", "source.txt")
    local_git(repository, "commit", "-m", "test: fixture base")
    base = local_git(repository, "rev-parse", "HEAD")
    remote = tmp_path / "remote.git"
    local_git(tmp_path, "clone", "--bare", str(repository), str(remote))
    (repository / "source.txt").write_text("intermediate\n")
    local_git(repository, "commit", "-am", "test: fixture intermediate")
    intermediate = local_git(repository, "rev-parse", "HEAD")
    (repository / "source.txt").write_text("candidate\n")
    local_git(repository, "commit", "-am", "fix: fixture candidate")
    candidate = local_git(repository, "rev-parse", "HEAD")
    local_git(remote, "fetch", str(repository), "fix/example")
    # This update would still permit an ordinary fast-forward. The worker guard
    # must reject it because it is not the exact independently authorized base.
    local_git(remote, "update-ref", "refs/heads/fix/example", intermediate)
    hook = publication_hook(
        tmp_path / "guard",
        remote=str(remote),
        branch="fix/example",
        candidate=candidate,
        expected=base,
    )
    rejected = subprocess.run(
        [
            "git",
            "-c",
            f"core.hooksPath={hook}",
            "push",
            "--",
            str(remote),
            f"{candidate}:refs/heads/fix/example",
        ],
        cwd=repository,
        capture_output=True,
        text=True,
    )
    assert rejected.returncode != 0
    assert local_git(remote, "rev-parse", "refs/heads/fix/example") == intermediate


def test_guard_requires_absent_branch_and_accepts_one_exact_new_ref(tmp_path):
    from autofix.publication_guard import publication_hook

    work = tmp_path / "work"
    work.mkdir()
    local_git(work, "init", "-b", "main")
    local_git(work, "config", "user.name", "Fixture")
    local_git(work, "config", "user.email", "fixture@example.invalid")
    (work / "source.txt").write_text("base\n")
    local_git(work, "add", ".")
    local_git(work, "commit", "-m", "test: base")
    remote = tmp_path / "remote.git"
    local_git(tmp_path, "clone", "--bare", str(work), str(remote))
    (work / "source.txt").write_text("candidate\n")
    local_git(work, "commit", "-am", "fix: candidate")
    candidate = local_git(work, "rev-parse", "HEAD")
    hook = publication_hook(
        tmp_path / "guard",
        remote=str(remote),
        branch="fix/issue-10",
        candidate=candidate,
        expected=None,
    )
    local_git(
        work,
        "-c",
        f"core.hooksPath={hook}",
        "push",
        "--",
        str(remote),
        f"{candidate}:refs/heads/fix/issue-10",
    )
    assert local_git(remote, "rev-parse", "refs/heads/fix/issue-10") == candidate
    # A second creation admission cannot reinterpret an existing branch as absent.
    again = subprocess.run(
        [
            "git",
            "-c",
            f"core.hooksPath={hook}",
            "push",
            "--",
            str(remote),
            f"{candidate}:refs/heads/fix/issue-10",
        ],
        cwd=work,
        capture_output=True,
        text=True,
    )
    assert again.returncode != 0
    assert local_git(remote, "rev-parse", "refs/heads/fix/issue-10") == candidate


def test_competing_issue_mr_after_checks_refuses_reused_delivery_without_retargeting(
    settings, store, tmp_path
):
    class CompetingMR(FixtureGitLab):
        competing = False

        def issue_open_mrs(self, project, iid):
            selected = self.mr(project, 45)
            return [selected, self.mr(project, 46)] if self.competing else [selected]

    reporter = AfterCheck(lambda _cwd: setattr(fixture.api, "competing", True))
    with policy_worker(
        settings,
        store,
        tmp_path,
        kind="issue_existing",
        api_factory=CompetingMR,
        check_supervisor=reporter,
    ) as fixture:
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["worker_verification"]["verified"] is True
        assert report["outcome"] == "needs_human"
        assert report["publication"]["verified"] is False
        assert report["event"]["iid"] == 10 and report["mr_iid"] == 45
        assert fixture.api.branch(123, "fix/example")["commit"]["id"] == fixture.api.initial
        assert not fixture.api.created
        assert store.status()["attempts"] == {"mr:123:45": 1}
        workspace = Path(report["workspace"])
        assert local_git(workspace, "rev-parse", "HEAD") != fixture.api.initial


@pytest.mark.parametrize("kind", ["issue_new", "issue_existing"])
def test_competing_issue_mr_after_push_preserves_partial_delivery_for_reconciliation(
    settings, store, tmp_path, kind
):
    class LateCompetingMR(FixtureGitLab):
        competing = False

        def branch(self, project, branch):
            observed = super().branch(project, branch)
            if branch != "main" and observed["commit"]["id"] != self.initial:
                self.competing = True
            return observed

        def issue_open_mrs(self, project, iid):
            related = super().issue_open_mrs(project, iid)
            return [*related, self.mr(project, 46)] if self.competing else related

    with policy_worker(
        settings, store, tmp_path, kind=kind, api_factory=LateCompetingMR
    ) as fixture:
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["outcome"] == "needs_human"
        assert report["publication"]["verified"] is False
        assert report["publication"]["push"]["verified"] is True
        assert report["publication"]["commit"] == report["worker_verification"]["commit"]
        branch = report["execution_target"]["branch"]
        assert (
            fixture.api.branch(123, branch)["commit"]["id"]
            == report["worker_verification"]["commit"]
        )
        assert not fixture.api.created
        assert store.automation.enabled() is False
        assert store.automation.snapshot()["reconciliation_required"] is True
        assert store.status()["attempts"] == ({"issue:123:10": 1} if kind == "issue_new" else {"mr:123:45": 1})


def test_owner_identity_changed_after_checks_cannot_publish_under_old_authority(
    settings, store, tmp_path
):
    class ChangedOwner(FixtureGitLab):
        changed = False

        def identity(self):
            return Identity(8 if self.changed else 7, "fixture-owner")

    reporter = AfterCheck(lambda _cwd: setattr(fixture.api, "changed", True))
    with policy_worker(
        settings, store, tmp_path, api_factory=ChangedOwner, check_supervisor=reporter
    ) as fixture:
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["worker_verification"]["verified"] is True
        assert report["outcome"] == "needs_human"
        assert report["publication"]["verified"] is False
        assert fixture.api.branch(123, "fix/example")["commit"]["id"] == fixture.api.initial
        assert store.status()["attempts"] == {"mr:123:45": 1}
        assert store.pipeline_claimed(123, 900)


def test_new_branch_appearing_after_absence_read_cannot_be_reused_by_push(
    settings, store, tmp_path
):
    class BranchAppears(FixtureGitLab):
        armed = False

        def validate_clone_url(self, value, project):
            if self.armed:
                self.armed = False
                local_git(self.remote, "update-ref", "refs/heads/fix/issue-10", self.initial)
            return super().validate_clone_url(value, project)

    reporter = AfterCheck(lambda _cwd: setattr(fixture.api, "armed", True))
    with policy_worker(
        settings,
        store,
        tmp_path,
        kind="issue_new",
        api_factory=BranchAppears,
        check_supervisor=reporter,
    ) as fixture:
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["worker_verification"]["verified"] is True
        assert report["outcome"] == "needs_human"
        assert report["publication"]["push"]["verified"] is False
        assert fixture.api.branch(123, "fix/issue-10")["commit"]["id"] == fixture.api.initial
        assert not fixture.api.created
        assert store.status()["attempts"] == {"issue:123:10": 1}
        assert store.automation.snapshot()["reconciliation_required"] is True


@pytest.mark.parametrize("kind", ["pipeline_repair", "issue_existing"])
def test_fast_forward_advance_after_fresh_head_read_is_not_silently_repinned(
    settings, store, tmp_path, kind
):
    class TwoCommits(Candidate):
        def run(self, job, project, path, *args, **kwargs):
            (path / "src/example.ts").write_text("owned intermediate fixture\n")
            local_git(path, "config", "user.name", "Fixture")
            local_git(path, "config", "user.email", "fixture@example.invalid")
            local_git(path, "add", "src/example.ts")
            local_git(path, "commit", "-m", "test: fixture intermediate")
            return super().run(job, project, path, *args, **kwargs)

    class AdvancedHead(FixtureGitLab):
        race_workspace = None
        advanced = None

        def validate_clone_url(self, value, project):
            if self.race_workspace is not None:
                path, self.race_workspace = self.race_workspace, None
                self.advanced = local_git(path, "rev-parse", "HEAD^")
                local_git(self.remote, "fetch", str(path), "fix/example")
                local_git(self.remote, "update-ref", "refs/heads/fix/example", self.advanced)
            return super().validate_clone_url(value, project)

    reporter = AfterCheck(lambda cwd: setattr(fixture.api, "race_workspace", cwd))
    with policy_worker(
        settings,
        store,
        tmp_path,
        kind=kind,
        runner=TwoCommits(settings),
        api_factory=AdvancedHead,
        check_supervisor=reporter,
    ) as fixture:
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["worker_verification"]["verified"] is True
        assert report["outcome"] == "needs_human"
        assert report["publication"]["push"]["verified"] is False
        assert fixture.api.advanced != fixture.api.initial
        assert fixture.api.branch(123, "fix/example")["commit"]["id"] == fixture.api.advanced
        assert report["worker_verification"]["base"] == fixture.api.initial
        assert report["worker_verification"]["commit"] != fixture.api.advanced
        assert not fixture.api.created
        assert store.status()["attempts"] == {"mr:123:45": 1}
        assert store.automation.snapshot()["reconciliation_required"] is True


def test_new_mr_creation_response_cannot_be_replaced_by_a_different_observed_mr(
    settings, store, tmp_path
):
    class DifferentMR(FixtureGitLab):
        def create_worker_mr(self, project, **values):
            super().create_worker_mr(project, **values)
            return self.mr(project.id, 46)

    with policy_worker(
        settings, store, tmp_path, kind="issue_new", api_factory=DifferentMR
    ) as fixture:
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["outcome"] == "needs_human"
        assert report["publication"]["verified"] is False
        assert report["publication"]["push"]["verified"] is True
        assert len(fixture.api.created) == 1
        assert (
            fixture.api.branch(123, "fix/issue-10")["commit"]["id"]
            == report["worker_verification"]["commit"]
        )
        assert store.automation.snapshot()["reconciliation_required"] is True


@pytest.mark.parametrize("collection", ["branch", "issue"])
def test_new_mr_observation_cannot_hide_foreign_or_competing_issue_mrs(
    settings, store, tmp_path, collection
):
    class AmbiguousMR(FixtureGitLab):
        def competitor(self, project):
            return {**self.mr(project, 46), "author": {"id": 8}}

        def existing_issue_mrs(self, project, branch):
            related = super().existing_issue_mrs(project, branch)
            return (
                [*related, self.competitor(project)]
                if self.created and collection == "branch"
                else related
            )

        def issue_open_mrs(self, project, iid):
            related = super().issue_open_mrs(project, iid)
            return (
                [*related, self.competitor(project)]
                if self.created and collection == "issue"
                else related
            )

    with policy_worker(
        settings, store, tmp_path, kind="issue_new", api_factory=AmbiguousMR
    ) as fixture:
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["outcome"] == "needs_human"
        assert report["publication"]["verified"] is False
        assert report["publication"]["push"]["verified"] is True
        assert len(fixture.api.created) == 1
        assert store.automation.enabled() is False
        assert store.automation.snapshot()["reconciliation_required"] is True


@pytest.mark.parametrize("accepted", [False, True])
def test_unknown_mr_creation_preserves_branch_and_never_retries_the_write(
    settings, store, tmp_path, accepted
):
    class LostCreationResponse(FixtureGitLab):
        create_attempts = 0

        def create_worker_mr(self, project, **values):
            self.create_attempts += 1
            if accepted:
                super().create_worker_mr(project, **values)
            raise GitLabError("Owned fixture MR creation outcome is unknown")

    with policy_worker(
        settings, store, tmp_path, kind="issue_new", api_factory=LostCreationResponse
    ) as fixture:
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["outcome"] == "needs_human"
        assert report["publication"]["verified"] is False
        assert report["publication"]["push"]["verified"] is True
        assert (
            fixture.api.branch(123, "fix/issue-10")["commit"]["id"]
            == report["worker_verification"]["commit"]
        )
        assert fixture.api.create_attempts == 1
        assert len(fixture.api.created) == int(accepted)
        assert store.status()["attempts"] == {"issue:123:10": 1}
        assert store.automation.enabled() is False
        assert store.automation.snapshot()["reconciliation_required"] is True
        fixture.worker.process(job, 1)
        assert store.report(job.id) == report
        assert fixture.api.create_attempts == 1
        assert store.claim() is None


def test_failed_mr_observation_preserves_acknowledged_branch_and_creation_without_retry(
    settings, store, tmp_path
):
    class LostObservation(FixtureGitLab):
        def existing_issue_mrs(self, project, branch):
            if self.created:
                raise GitLabError("Owned fixture MR observation unavailable after creation")
            return []

    with policy_worker(
        settings, store, tmp_path, kind="issue_new", api_factory=LostObservation
    ) as fixture:
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["outcome"] == "needs_human"
        assert report["publication"]["verified"] is False
        assert report["publication"]["push"]["verified"] is True
        assert len(fixture.api.created) == 1
        assert (
            fixture.api.branch(123, "fix/issue-10")["commit"]["id"]
            == report["worker_verification"]["commit"]
        )
        assert store.automation.snapshot()["reconciliation_required"] is True


@pytest.mark.parametrize("observation", [True, None])
def test_new_branch_protection_or_missing_authority_refuses_delivery(
    settings, store, tmp_path, observation
):
    class NewProtection(FixtureGitLab):
        changed = False

        def branch_protected(self, _project, _branch):
            return observation if self.changed else False

    reporter = AfterCheck(lambda _cwd: setattr(fixture.api, "changed", True))
    with policy_worker(
        settings,
        store,
        tmp_path,
        kind="issue_new",
        api_factory=NewProtection,
        check_supervisor=reporter,
    ) as fixture:
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["worker_verification"]["verified"] is True
        assert report["outcome"] == "needs_human"
        assert report["publication"]["verified"] is False
        assert not fixture.api.branch_exists(123, "fix/issue-10")
        assert not fixture.api.created


def test_target_base_advance_after_branch_delivery_prevents_new_mr_creation(
    settings, store, tmp_path
):
    class TargetAdvances(FixtureGitLab):
        def branch(self, project, branch):
            observed = super().branch(project, branch)
            if branch == "fix/issue-10" and observed["commit"]["id"] != self.initial:
                local_git(self.remote, "update-ref", "refs/heads/main", observed["commit"]["id"])
            return observed

    with policy_worker(
        settings, store, tmp_path, kind="issue_new", api_factory=TargetAdvances
    ) as fixture:
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["outcome"] == "needs_human"
        assert report["publication"]["push"]["verified"] is True
        assert not fixture.api.created
        assert (
            fixture.api.branch(123, "fix/issue-10")["commit"]["id"]
            == report["worker_verification"]["commit"]
        )
        assert report["worker_verification"]["base"] == fixture.api.initial
        assert store.automation.snapshot()["reconciliation_required"] is True


@pytest.mark.parametrize("authority", ["owner", "default_branch", "protection"])
def test_authority_changed_after_branch_delivery_prevents_new_mr_write(
    settings, store, tmp_path, authority
):
    class ChangedAfterPush(FixtureGitLab):
        changed = False

        def branch(self, project, branch):
            observed = super().branch(project, branch)
            if branch == "fix/issue-10" and observed["commit"]["id"] != self.initial:
                self.changed = True
            return observed

        def identity(self):
            return Identity(8 if self.changed and authority == "owner" else 7, "fixture-owner")

        def project(self, project):
            observed = super().project(project)
            if self.changed and authority == "default_branch":
                observed["default_branch"] = "develop"
            return observed

        def branch_protected(self, _project, _branch):
            return self.changed and authority == "protection"

    with policy_worker(
        settings, store, tmp_path, kind="issue_new", api_factory=ChangedAfterPush
    ) as fixture:
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["outcome"] == "needs_human"
        assert report["publication"]["push"]["verified"] is True
        assert not fixture.api.created
        assert (
            fixture.api.branch(123, "fix/issue-10")["commit"]["id"]
            == report["worker_verification"]["commit"]
        )
        assert store.automation.snapshot()["reconciliation_required"] is True


@pytest.mark.parametrize("kind", ["pipeline_repair", "issue_new", "issue_existing"])
def test_lost_push_response_preserves_real_delivery_and_blocks_retry(
    settings, store, tmp_path, kind
):
    class LostPushResponse:
        push_attempts = 0

        def __call__(self, path, *args, **kwargs):
            result = git(path, *args, **kwargs)
            if "push" in args:
                self.push_attempts += 1
                raise WorkspaceError("Owned fixture push response is unknown after delivery")
            return result

    transport = LostPushResponse()
    with policy_worker(settings, store, tmp_path, kind=kind) as fixture:
        job = claim_manual(fixture)
        target = (
            TargetResolver(fixture.api, fixture.api.identity())
            .resolve(job, fixture.settings.projects[123])
            .target
        )
        assert store.bind_target(job, target)
        if job.event.pipeline_id:
            assert store.claim_pipeline(job)
        publisher = PublicationVerifier(
            fixture.api, fixture.api.identity(), automation=store.automation, git_command=transport
        )
        completed = fixture.runs.execute(job, target, 1, publish=publisher.deliver)
        store.finish(job, completed.publication.outcome, completed.details)
        report = store.report(job.id)
        assert report["outcome"] == "needs_human"
        assert report["publication"]["verified"] is False
        assert (
            report["publication"]["push"]["verified"] is False
        )  # No acknowledged delivery observation.
        assert (
            fixture.api.branch(123, target.branch)["commit"]["id"]
            == report["worker_verification"]["commit"]
        )
        assert transport.push_attempts == 1
        assert not fixture.api.created
        assert store.status()["attempts"] == ({"issue:123:10": 1} if kind == "issue_new" else {"mr:123:45": 1})
        assert store.automation.enabled() is False
        assert store.automation.snapshot()["reconciliation_required"] is True
        fixture.worker.process(job, 1)
        assert store.report(job.id) == report
        assert transport.push_attempts == 1


@pytest.mark.parametrize("kind", ["pipeline_repair", "issue_existing"])
@pytest.mark.parametrize("changed_field", ["head", "iid"])
def test_changed_mr_revision_or_identity_before_push_is_not_certified(
    settings, store, tmp_path, kind, changed_field
):
    class ChangedMR(FixtureGitLab):
        changed = False

        def mr(self, project, iid):
            observed = super().mr(project, iid)
            if self.changed:
                if changed_field == "iid":
                    observed["iid"] = 46
                elif observed["diff_refs"]["head_sha"] == self.initial:
                    observed["diff_refs"]["head_sha"] = "a" * 40
            return observed

    reporter = AfterCheck(lambda _cwd: setattr(fixture.api, "changed", True))
    with policy_worker(
        settings, store, tmp_path, kind=kind, api_factory=ChangedMR, check_supervisor=reporter
    ) as fixture:
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["outcome"] == "needs_human"
        assert report["publication"]["verified"] is False
        assert fixture.api.branch(123, "fix/example")["commit"]["id"] == fixture.api.initial
        assert store.status()["attempts"] == {"mr:123:45": 1}


def test_candidate_changed_during_delivery_cannot_replace_the_checked_revision(
    settings, store, tmp_path
):
    class ReplacedCandidate(FixtureGitLab):
        pending_workspace = None
        replacement = None

        def branch(self, project, branch):
            observed = super().branch(project, branch)
            if (
                branch == "fix/example"
                and observed["commit"]["id"] != self.initial
                and self.pending_workspace is not None
            ):
                path, self.pending_workspace = self.pending_workspace, None
                (path / "src/example.ts").write_text("owned unverified replacement fixture\n")
                local_git(path, "commit", "-am", "test: unverified replacement")
                self.replacement = local_git(path, "rev-parse", "HEAD")
                local_git(self.remote, "fetch", str(path), "fix/example")
                local_git(self.remote, "update-ref", "refs/heads/fix/example", self.replacement)
            return observed

    reporter = AfterCheck(lambda cwd: setattr(fixture.api, "pending_workspace", cwd))
    with policy_worker(
        settings, store, tmp_path, api_factory=ReplacedCandidate, check_supervisor=reporter
    ) as fixture:
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["outcome"] == "needs_human"
        assert report["publication"]["verified"] is False
        assert report["publication"]["commit"] == report["worker_verification"]["commit"]
        assert fixture.api.replacement != report["worker_verification"]["commit"]
        assert fixture.api.branch(123, "fix/example")["commit"]["id"] == fixture.api.replacement
        assert store.automation.snapshot()["reconciliation_required"] is True


@pytest.mark.parametrize("reply", ["created", "read_timeout", "conflict", "invalid_json"])
def test_worker_mr_http_write_has_no_retry_policy_or_agent_controlled_metadata(monkeypatch, reply):
    observed = []

    def post(session, url, **options):
        observed.append((url, options))
        assert session.adapters["https://"].max_retries.total == 0
        assert options["allow_redirects"] is False
        assert options["timeout"] == (5, 30)
        if reply == "read_timeout":
            raise requests.ReadTimeout("Owned fixture write response lost")

        def response_json():
            if reply == "invalid_json":
                raise ValueError("Owned fixture invalid response")
            return {"iid": 45}

        return SimpleNamespace(status_code=409 if reply == "conflict" else 201, json=response_json)

    monkeypatch.setattr(requests.Session, "post", post)
    api = GitLab("https://gitlab.example.invalid", "fixture-token")
    arguments = {
        "source_branch": "fix/issue-10",
        "target_branch": "main",
        "issue_iid": 10,
        "candidate": "a" * 40,
    }
    if reply == "created":
        assert api.create_worker_mr(Project(123, "team/service"), **arguments) == {"iid": 45}
    else:
        with pytest.raises(GitLabError):
            api.create_worker_mr(Project(123, "team/service"), **arguments)
    assert len(observed) == 1
    assert observed[0][0] == "https://gitlab.example.invalid/api/v4/projects/123/merge_requests"
    payload = observed[0][1]["json"]
    assert payload["source_branch"] == "fix/issue-10" and payload["target_branch"] == "main"
    assert payload["title"] == "fix: resolve issue (#10)"
    assert payload["description"].startswith("Closes #10\n\n## Summary\n")
    assert "## Verification" in payload["description"]
    assert "Related to #10" not in payload["description"]
    assert payload["remove_source_branch"] is False


def test_worker_mr_title_and_description_match_conventional_commit_and_closes_conventions():
    from autofix.models import AgentResult
    from autofix.publication import format_mr_description, format_mr_title

    # 1. Preserves existing Conventional Commit issue title (#2694)
    assert (
        format_mr_title(
            issue_iid=2694,
            issue={
                "title": "feat(webhooks): resolve exact email mentions and render suffix",
                "labels": ["ready-for-agent"],
            },
            commit_subject="feat(webhooks): resolve exact email mentions",
        )
        == "feat(webhooks): resolve exact email mentions and render suffix (#2694)"
    )

    # 2. Converts area prefix "Web: ..." (#2677)
    assert (
        format_mr_title(
            issue_iid=2677,
            issue={
                "title": "Web: remove Service Desk menu from Admin page",
                "labels": ["ready-for-agent"],
            },
            commit_subject="fix(web): remove Service Desk from Admin registry",
        )
        == "fix(web): remove Service Desk menu from Admin page (#2677)"
    )

    # 3. Infers feat + scope from labels (#2373)
    assert (
        format_mr_title(
            issue_iid=2373,
            issue={
                "title": "Revamp the Search page for desktop and PWA",
                "labels": ["design", "enhancement", "halus2", "pwa", "ready-for-agent", "web"],
            },
        )
        == "feat(web): revamp the Search page for desktop and PWA (#2373)"
    )

    # 4. Infers fix + scope from bug label and changed files, without duplicating (#2803)
    assert (
        format_mr_title(
            issue_iid=2803,
            issue={
                "title": "Unknown link bypasses guarded routes (#2803)",
                "labels": ["bug", "ready-for-agent"],
            },
            changed_files=["apps/mobile/app/+not-found.tsx"],
        )
        == "fix(mobile): unknown link bypasses guarded routes (#2803)"
    )

    # 5. Bounds overly long titles to <= 255 chars while keeping (#iid)
    long_title = format_mr_title(
        issue_iid=9999,
        issue={"title": "Add " + ("very-detailed-clause " * 20), "labels": ["enhancement", "api"]},
    )
    assert len(long_title) <= 255
    assert long_title.startswith("feat(api): add ")
    assert long_title.endswith(" (#9999)")

    # 6. Formats Closes #<iid>, Summary, Verification, redacts secrets/paths, neutralizes @mentions
    desc = format_mr_description(
        issue_iid=2694,
        candidate="a" * 40,
        claim=AgentResult(
            outcome="prepared",
            root_cause="Missing mention resolver for @all in /home/hrywi/work with secret-tok.",
            discussions="",
            fix_applied="Added exact-email roster resolution and suffix cap.",
            verification="173 unit cases and 50 PostgreSQL cases passed.",
        ),
        checks=(
            {
                "kind": "migration",
                "exit": 0,
            },
            {
                "kind": "unit",
                "path": "apps/api/src/authenticated-actor.test.ts",
                "executed_cases": 11,
                "exit": 0,
            },
            {
                "kind": "pg",
                "path": "packages/application/src/auth/agent-auth-exclusions.pg.test.ts",
                "executed_cases": 6,
                "exit": 0,
            },
        ),
        secrets=("secret-tok",),
    )
    assert desc.startswith("Closes #2694\n\n## Summary\n")
    assert "Related to #2694" not in desc
    assert "`@all`" in desc
    assert "[private path]" in desc
    assert "secret-tok" not in desc
    assert "## Verification" in desc
    assert f"- Worker-verified candidate: `{'a' * 40}`" in desc
    assert "- `migration` `pnpm migrate`: passed (exit 0)" in desc
    assert "- `unit` `apps/api/src/authenticated-actor.test.ts`: passed (11 cases, exit 0)" in desc
    assert "- Agent verification summary: 173 unit cases and 50 PostgreSQL cases passed." in desc


def test_malformed_post_write_observation_keeps_known_partial_delivery(settings, store, tmp_path):
    class MalformedObservation(FixtureGitLab):
        def existing_issue_mrs(self, project, branch):
            return [None] if self.created else []

    with policy_worker(
        settings, store, tmp_path, kind="issue_new", api_factory=MalformedObservation
    ) as fixture:
        job = claim_manual(fixture)
        fixture.worker.process(job, 1)
        report = store.report(job.id)
        assert report["outcome"] == "needs_human"
        assert report["publication"]["verified"] is False
        assert report["publication"]["push"]["verified"] is True
        assert report["publication"]["commit"] == report["worker_verification"]["commit"]
        assert len(fixture.api.created) == 1
        assert store.automation.snapshot()["reconciliation_required"] is True
