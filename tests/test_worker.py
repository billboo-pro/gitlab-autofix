import base64
import json
import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from automation_helpers import active_store

from autofix.agent_runs import AgentRuns
from autofix.models import AgentResult, Event
from autofix.runner import Runner
from autofix.worker import Worker
from autofix.workspaces import git, safe_environment


@pytest.fixture
def store(store):
    with active_store(store) as active:
        yield active


pytestmark = pytest.mark.skip(
    reason="Legacy worker suite predating the policy-bound worker; superseded by "
    "tests/test_general_automation_* and the manual V1 suites. Retired."
)


class API:
    def __init__(self, status="failed", *, running=False, author=7, current=True):
        self.status, self.running, self.author, self.current = status, running, author, current
        self.head = "source"

    def mr(self, *_):
        return {
            "iid": 45,
            "state": "opened",
            "author": {"id": self.author},
            "source_project_id": 123,
            "source_branch": "fix/example",
            "target_branch": "main",
            "diff_refs": {"head_sha": self.head},
        }

    def pipeline(self, *_):
        return {"id": 900, "source": "merge_request_event", "status": self.status, "sha": "source"}

    def mr_pipelines(self, *_):
        return [{"id": 900 if self.current else 901}]

    def pipeline_covers_head(self, *_):
        return self.current

    def pipeline_has_running_jobs(self, *_):
        return self.running

    def link(self, project, kind, iid):
        return f"https://gitlab.example.com/{project.path}/{kind}/{iid}"

    def branch(self, *_):
        return {"commit": {"id": self.head}}


class FakeRunner:
    def __init__(self, outcome="published"):
        self.outcome = outcome
        self.calls = []

    def prompt_for(self, *_args, **kwargs):
        return "prompt"

    def preflight(self, _project, target, *_args):
        return {
            "verified": True,
            "identity_id": 7,
            "project_id": target.project_id,
            "mr_iid": target.mr_iid,
            "source_sha": target.source_sha,
        }

    def run(self, *_args, **kwargs):
        self.calls.append({"report_only": kwargs["report_only"]})
        if self.outcome == "published":
            workspace = _args[2]
            (workspace / "source.txt").write_text(f"repaired {len(self.calls)}\n")
            env = safe_environment()
            git(workspace, "add", "source.txt", env=env)
            git(workspace, "commit", "-m", "fix: corrected source", env=env)
            self.api.head = git(workspace, "rev-parse", "HEAD", env=env)
        kwargs["on_exit"](None)
        return SimpleNamespace(
            summary=AgentResult(
                self.outcome,
                "cause",
                "review",
                "change",
                "tests",
                attempted_solutions=("tried a fix",),
            ),
            log_path=Path("private.log"),
            peak_mb=50,
        )


def worker(settings, store, identity, api, runner=None):
    settings = replace(settings, dry_run=False)
    path = settings.workspace_dir
    path.mkdir()
    env = safe_environment()
    git(path, "init", "-b", "fix/example", env=env)
    git(path, "config", "user.name", "Test Author", env=env)
    git(path, "config", "user.email", "test@example.invalid", env=env)
    (path / "source.txt").write_text("before\n")
    (path / "checks.test.ts").write_text("fixture selector\n")
    git(path, "add", "source.txt", env=env)
    git(path, "add", "checks.test.ts", env=env)
    git(path, "commit", "-m", "test: baseline", env=env)
    api.head = git(path, "rev-parse", "HEAD", env=env)
    runner = runner or FakeRunner()
    runner.api = api
    workspaces = SimpleNamespace(prepare=lambda *_args, **_kwargs: (path, api.head))
    supervisor = SimpleNamespace(scoped=False, cleanup=lambda *_: None)
    stop = threading.Event()
    runs = AgentRuns(settings, store, runner, workspaces, stop, supervisor=supervisor)
    result = Worker(
        settings,
        store,
        api,
        identity,
        runs,
        stop,
    )
    return result


def queued(store, status="failed"):
    store.enqueue_pipeline(
        Event(
            "mr_success" if status == "success" else "mr_fix",
            123,
            45,
            900,
            "source",
            "fix/example",
            status,
        )
    )
    return store.claim()


def repair_profile(settings, api, **changes):
    directory = settings.state_dir / "repair-profiles"
    directory.mkdir(mode=0o700, exist_ok=True)
    path = directory / "123-45.json"
    data = {
        "version": 1,
        "project_id": 123,
        "mr_iid": 45,
        "branch": "fix/example",
        "target_branch": "main",
        "base_sha": api.head,
        "scope": "Full originating issue scope. No staged delivery is approved.",
        "allowed_changes": ["source.txt", "checks.test.ts"],
        "checks": [{"kind": "unit", "path": "checks.test.ts", "minimum_cases": 1}],
        **changes,
    }
    path.write_text(json.dumps(data))
    path.chmod(0o600)
    return path


def add_repo_file(workspace, name):
    path = workspace / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("fixture selector\n")
    git(workspace, "add", name, env=safe_environment())
    git(workspace, "commit", "-m", f"test: add {name}", env=safe_environment())


def test_author_checked_before_jobs_or_agent(settings, store, identity):
    runner = FakeRunner()
    worker(settings, store, identity, API(author=99), runner).process(queued(store), 1)
    assert store.status()["jobs"][0]["status"] == "skipped"
    assert not runner.calls


def test_running_jobs_skip_without_claim(settings, store, identity):
    worker(settings, store, identity, API(running=True)).process(queued(store), 1)
    assert not store.pipeline_claimed(123, 900)
    assert store.status()["jobs"][0]["status"] == "skipped"


def test_success_creates_reporting_agent_without_repair_budget(settings, store, identity):
    runner = FakeRunner("reported")
    job = queued(store, "success")
    worker(settings, store, identity, API("success"), runner).process(job, 1)
    assert runner.calls == [{"report_only": True}]
    assert store.report(job.id)["outcome"] == "reported"
    assert store.status()["attempts"] == {}
    assert store.pipeline_claimed(123, 900)


@pytest.mark.parametrize("status", ["failed", "canceled"])
def test_failed_and_canceled_allow_repair_and_record_solutions(settings, store, identity, status):
    runner = FakeRunner()
    job = queued(store, status)
    worker(settings, store, identity, API(status), runner).process(job, 1)
    report = store.report(job.id)
    assert report["outcome"] == "published"
    assert report["publication"]["verified"]
    assert report["attempted_solutions"] == ["tried a fix"]
    assert report["repair_attempt"] == 1


def test_managed_repair_does_not_certify_an_agent_owned_unchecked_push(settings, store, identity):
    api = API()
    executor = worker(settings, store, identity, api)
    repair_profile(settings, api)
    job = queued(store)
    executor.process(job, 1)
    report = store.report(job.id)
    assert report["outcome"] == "needs_human"
    assert not report["publication"]["verified"]
    assert "agent-owned publication" in report["reason"]


def test_worker_mcp_failure_stops_before_agent_database_or_attempt_charge(
    settings, store, identity
):
    class UnavailableMCP(FakeRunner):
        def preflight(self, *_):
            raise RuntimeError("Worker GitLab MCP read failed (HTTP 401)")

    api = API()
    runner = UnavailableMCP()
    executor = worker(settings, store, identity, api, runner)
    repair_profile(settings, api)
    job = queued(store)
    executor.process(job, 1)
    report = store.report(job.id)
    assert report["outcome"] == "needs_human" and "HTTP 401" in report["reason"]
    assert not runner.calls and store.status()["attempts"] == {}
    assert not (settings.state_dir / "test-databases").exists()


def test_required_pg_capability_absence_stops_before_agent_or_attempt_charge(
    settings, store, identity
):
    api = API()
    runner = FakeRunner()
    executor = worker(settings, store, identity, api, runner)
    add_repo_file(settings.workspace_dir, "required.pg.test.ts")
    repair_profile(settings, api, checks=[{"kind": "pg", "path": "required.pg.test.ts"}])
    job = queued(store)
    executor.process(job, 1)
    report = store.report(job.id)
    assert report["outcome"] == "needs_human" and "PostgreSQL" in report["reason"]
    assert not runner.calls and store.status()["attempts"] == {}


def test_repair_profile_can_require_rendered_tsx_component_checks(settings, store, identity):
    api = API()
    runner = FakeRunner("needs_human")
    executor = worker(settings, store, identity, api, runner)
    add_repo_file(settings.workspace_dir, "apps/web/control.test.tsx")
    repair_profile(
        settings, api, checks=[{"kind": "web-unit", "path": "apps/web/control.test.tsx"}]
    )
    executor.process(queued(store), 1)
    assert len(runner.calls) == 1


def test_profile_missing_non_deliverable_check_fails_before_agent_and_names_it(
    settings, store, identity
):
    api = API()
    runner = FakeRunner()
    executor = worker(settings, store, identity, api, runner)
    repair_profile(settings, api, checks=[{"kind": "unit", "path": "needed.test.ts"}])
    job = queued(store)
    executor.process(job, 1)
    report = store.report(job.id)
    assert report["outcome"] == "needs_human"
    assert "needed.test.ts" in report["reason"]
    assert not runner.calls and store.status()["attempts"] == {}


def test_profile_declared_deliverable_check_is_not_preflight_missing(settings, store, identity):
    api = API()
    runner = FakeRunner()
    executor = worker(settings, store, identity, api, runner)
    add_repo_file(settings.workspace_dir, "source.txt.tmp")
    repair_profile(
        settings,
        api,
        allowed_changes=["source.txt", "checks.test.ts", "new.test.ts"],
        checks=[{"kind": "unit", "path": "new.test.ts", "create": True}],
    )
    job = queued(store)
    executor.process(job, 1)
    report = store.report(job.id)
    assert not report["reason"].startswith("Required test file is missing")
    assert len(runner.calls) == 1


def test_stale_pipeline_reporting_never_changes_newer_code(settings, store, identity):
    runner = FakeRunner("reported")
    job = queued(store)
    worker(settings, store, identity, API(current=False), runner).process(job, 1)
    assert runner.calls == [{"report_only": True}]
    assert store.status()["attempts"] == {}


def test_exhausted_budget_reports_needs_human_without_agent(settings, store, identity):
    for _ in range(3):
        store.reserve_attempt("mr:123:45", 3)
    runner = FakeRunner()
    job = queued(store)
    worker(settings, store, identity, API(), runner).process(job, 1)
    assert store.report(job.id)["outcome"] == "needs_human"
    assert not runner.calls


class IssueAPI(API):
    def issue(self, *_):
        return {"state": "opened", "assignees": [{"id": 7}], "labels": ["ready-for-agent"]}

    def existing_issue_mrs(self, *_):
        return []

    def issue_open_mrs(self, *_):
        return [
            {
                "iid": 45,
                "project_id": 123,
                "source_project_id": 123,
                "state": "opened",
                "author": {"id": self.author},
                "source_branch": "fix/example",
            }
        ]


def test_issue_reuses_one_owned_mr_and_does_not_duplicate_it(settings, store, identity):
    runner = FakeRunner()
    store.enqueue(Event("issue_fix", 123, 10, branch="fix/issue-10"), "one")
    job = store.claim()
    worker(settings, store, identity, IssueAPI(), runner).process(job, 1)
    report = store.report(job.id)
    assert report["reused_mr"] and report["mr_iid"] == 45
    assert report["publication"]["branch"] == "fix/example"
    assert report["outcome"] == "published"


def test_foreign_linked_mr_requires_human(settings, store, identity):
    store.enqueue(Event("issue_fix", 123, 10, branch="fix/issue-10"), "one")
    job = store.claim()
    worker(settings, store, identity, IssueAPI(author=99)).process(job, 1)
    assert store.report(job.id)["outcome"] == "needs_human"


def test_failure_after_resolution_preserves_origin_and_actual_target(settings, store, identity):
    class FailingRunner(FakeRunner):
        def run(self, *_args, **_kwargs):
            raise RuntimeError("Coding failed")

    store.enqueue(Event("issue_fix", 123, 10, branch="fix/issue-10"), "one")
    job = store.claim()
    worker(settings, store, identity, IssueAPI(), FailingRunner()).process(job, 1)
    report = store.report(job.id)
    assert report["outcome"] == "needs_human"
    assert report["event"]["branch"] == "fix/issue-10"
    assert report["execution_target"]["branch"] == "fix/example"
    assert report["branch"] == "fix/example"
    assert report["mr_iid"] == 45


def test_issue_reuse_is_in_subsequent_mr_repair_history(settings, store, identity):
    api = IssueAPI()
    executor = worker(settings, store, identity, api)
    store.enqueue(Event("issue_fix", 123, 10, branch="fix/issue-10"), "one")
    issue_job = store.claim()
    executor.process(issue_job, 1)
    pipeline_job = queued(store)
    executor.process(pipeline_job, 1)
    report = store.report(pipeline_job.id)
    assert report["outcome"] == "published"
    assert report["repair_attempt"] == 2
    assert [item["id"] for item in report["previous_repairs"]] == [issue_job.id]
    assert report["previous_repairs"][0]["result"]["attempted_solutions"] == ["tried a fix"]


def test_next_mr_prompt_receives_redacted_prior_evidence_not_scope_approval(
    settings, store, identity
):
    store.enqueue_pipeline(Event("mr_fix", 123, 45, 899, branch="fix/example"))
    previous = store.claim()
    store.finish(
        previous,
        "needs_human",
        {
            "root_cause": "PG regression unavailable",
            "discussions": "Recurring review finding: Browser profile control is still missing",
            "verification": "SQL skipped; fixture-token",
            "attempted_solutions": ["Longer timeout did not reach the gate"],
            "publication": {"verified": False},
        },
    )

    class PromptRunner(FakeRunner):
        def prompt_for(self, *args, **kwargs):
            return Runner(settings).prompt_for(*args, **kwargs)

        def run(self, *args, **kwargs):
            self.prompt = args[3]
            return super().run(*args, **kwargs)

    runner = PromptRunner("needs_human")
    worker(settings, store, identity, API(), runner).process(queued(store), 1)
    assert "PG regression unavailable" in runner.prompt
    assert "Longer timeout did not reach the gate" in runner.prompt
    assert "Browser profile control is still missing" in runner.prompt
    assert "fixture-token" not in runner.prompt
    assert "not scope approval" in runner.prompt
    assert '"publication_verified": false' in runner.prompt


@pytest.mark.parametrize("escaping_heavy", [False, True])
def test_worker_collects_current_review_once_and_hands_it_to_the_agent(
    settings, store, identity, escaping_heavy
):
    settings = replace(
        settings, projects={123: replace(settings.projects[123], reviewer_user_ids=(38,))}
    )

    class ReviewAPI(API):
        def __init__(self):
            super().__init__()
            self.note_reads = 0

        def pipeline(self, *_):
            return {
                "id": 900,
                "source": "merge_request_event",
                "status": "failed",
                "sha": self.head,
            }

        def get(self, path, **params):
            assert path == "projects/123/merge_requests/45/notes"
            assert store.pipeline_claimed(123, 900)
            self.note_reads += 1
            memory = {
                "schema": "ai-review-memory/v1",
                "pipeline_id": "900",
                "commit": self.head[:8],
                "review_role": "skeptic-summary",
                "findings": [
                    {"severity": "HIGH", "title": "Current source defect"},
                    {"severity": "MEDIUM", "title": "Deferred formatting warning"},
                ],
            }
            sections = ""
            if escaping_heavy:
                for title in ("Second source defect", "Third source defect"):
                    memory["findings"].append({"severity": "HIGH", "title": title})
                for item in memory["findings"]:
                    if item["severity"] == "HIGH":
                        sections += f"### [HIGH] {item['title']}\n" + "<" * 1000 + "\n"
            marker = base64.b64encode(json.dumps(memory).encode()).decode()
            return [
                {
                    "id": 10,
                    "author": {"id": 38},
                    "system": False,
                    "body": sections + f"<!-- ai-review-memory:v1:{marker} -->",
                }
            ]

    class PromptRunner(FakeRunner):
        def prompt_for(self, *args, **kwargs):
            return Runner(settings).prompt_for(*args, **kwargs)

        def run(self, *args, **kwargs):
            self.prompt = args[3]
            return super().run(*args, **kwargs)

    api = ReviewAPI()
    runner = PromptRunner("needs_human")
    executor = worker(settings, store, identity, api, runner)
    store.enqueue_pipeline(Event("mr_fix", 123, 45, 900, api.head, "fix/example", "failed"))
    job = store.claim()
    executor.process(job, 1)
    report = store.report(job.id)
    assert api.note_reads == 1
    assert report["current_review"]["source_sha"] == api.head
    consumed = json.loads(
        runner.prompt.split("<current_review_data>")[1].split("</current_review_data>")[0]
    )
    assert report["current_review"] == consumed
    assert consumed["note_id"] == 10 and consumed["author_id"] == 38
    assert consumed["reference"].endswith("#note_10")
    if escaping_heavy:
        assert consumed["status"] == "unavailable" and consumed["findings"] == []
        assert consumed["finding_counts"] == {"CRITICAL": 0, "HIGH": 3}
        assert "briefing limit" in consumed["reason"]
    else:
        assert consumed["status"] == "available"
        assert "Current source defect" in runner.prompt
    assert "Deferred formatting warning" not in runner.prompt
    assert '"MEDIUM": 1' in runner.prompt
    assert report["repair_attempt"] == 1 and len(runner.calls) == 1


def test_failing_agent_observes_early_claim_and_does_not_unclaim(settings, store, identity):
    class FailingRunner(FakeRunner):
        def run(self, *_args, **_kwargs):
            assert store.pipeline_claimed(123, 900)
            raise RuntimeError("Agent failed after claim")

    job = queued(store)
    worker(settings, store, identity, API(), FailingRunner()).process(job, 1)
    assert store.report(job.id)["outcome"] == "needs_human"
    assert store.pipeline_claimed(123, 900)
    assert not store.enqueue_pipeline(job.event)
