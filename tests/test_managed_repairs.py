import hashlib
import json
import sys
import threading
import time
from pathlib import Path

import pytest
from automation_helpers import active_store
from test_worker import API, FakeRunner, queued, repair_profile, worker

from autofix.runner import Runner
from autofix.workspaces import git, safe_environment


@pytest.fixture
def store(store):
    with active_store(store) as active:
        yield active


pytestmark = pytest.mark.skip(
    reason="Legacy managed-repair suite predating the policy-bound worker; superseded by "
    "tests/test_general_automation_* and the manual V1 suites. Retired."
)


class FileRemote(API):
    def current_head(self):
        return git(self.remote, "rev-parse", "refs/heads/fix/example", env=safe_environment())

    def mr(self, *args):
        result = super().mr(*args)
        result["diff_refs"]["head_sha"] = self.current_head()
        return result

    def branch(self, *_):
        return {"commit": {"id": self.current_head()}}

    def project(self, *_):
        return {"ssh_url_to_repo": str(self.remote)}

    def validate_clone_url(self, remote, _project):
        assert remote == str(self.remote)
        return remote


class CandidateRunner(FakeRunner):
    def __init__(self, settings):
        super().__init__("prepared")
        self.settings = settings

    def prompt_for(self, *args, **kwargs):
        return Runner(self.settings).prompt_for(*args, **kwargs)

    def run(self, *args, **kwargs):
        self.prompt = args[3]
        self.managed = kwargs.get("managed_publication", False)
        workspace = args[2]
        self.starting_source = (workspace / "source.txt").read_text()
        env = safe_environment()
        if name := getattr(self, "transient_file", None):
            transient = workspace / name
            transient.write_text("fixture-only prohibited content\n")
            git(workspace, "add", "--", name, env=env)
            git(workspace, "commit", "-m", "test: transient prohibited file", env=env)
            transient.unlink()
            git(workspace, "add", "--", name, env=env)
            git(workspace, "commit", "-m", "test: remove transient file", env=env)
        (workspace / "source.txt").write_text("verified candidate\n")
        (workspace / "checks.test.ts").write_text("fixture test selector\n")
        git(workspace, "add", "source.txt", "checks.test.ts", env=env)
        git(workspace, "commit", "-m", "fix: prepare candidate", env=env)
        return super().run(*args, **kwargs)


@pytest.fixture
def managed(settings, store, identity, tmp_path, monkeypatch):
    api = FileRemote()
    runner = CandidateRunner(settings)
    executor = worker(settings, store, identity, api, runner)
    api.remote = tmp_path / "remote.git"
    git(
        tmp_path,
        "clone",
        "--bare",
        "--",
        str(settings.workspace_dir),
        str(api.remote),
        env=safe_environment(),
    )
    pushes = tmp_path / "pushes.txt"
    hook = api.remote / "hooks/pre-receive"
    hook.write_text(
        f"#!{sys.executable}\nfrom pathlib import Path\n"
        f"with Path({str(pushes)!r}).open('a') as out: out.write('push\\n')\n"
    )
    hook.chmod(0o700)
    profile = repair_profile(settings, api)
    base = api.current_head()
    binary = tmp_path / "bin"
    binary.mkdir()
    observations = tmp_path / "observations.jsonl"
    verdict = tmp_path / "verdict.json"
    verdict.write_text(json.dumps({"status": "passed", "count": 1, "exit": 0}))
    pnpm = binary / "pnpm"
    pnpm.write_text(f"""#!{sys.executable}
import json,sys,subprocess,time
from pathlib import Path
value=json.loads(Path({str(verdict)!r}).read_text())
head=subprocess.check_output(['git','-C',{str(api.remote)!r},'rev-parse','refs/heads/fix/example'],text=True).strip()
with Path({str(observations)!r}).open('a') as out: out.write(json.dumps({{'remote_head':head,'args':sys.argv[1:]}})+'\\n')
report=next(x.split('=',1)[1] for x in sys.argv if x.startswith('--outputFile='))
path=Path.cwd()/('wrong.test.ts' if value.get('wrong_file') else 'checks.test.ts')
status=value['status']; count=value['count']
data={{'success':status=='passed','numTotalTests':count,'numPassedTests':count if status=='passed' else 0,
 'numFailedTests':count if status=='failed' else 0,'numPendingTests':count if status=='pending' else 0,
 'numTodoTests':count if status=='todo' else 0,
 'testResults':[{{'name':str(path),'assertionResults':[{{'fullName':'detects the repair defect','status':status}} for _ in range(count)]}}]}}
if value.get('aggregate_only'): data.pop('testResults')
if value.get('hang'): data['credential_diagnostic']='fixture-token'
Path(report).write_text(json.dumps(data))
if value.get('hang'):
    Path({str(verdict.with_suffix(".ready"))!r}).write_text('report written')
    time.sleep(60)
if value.get('mutate_source'): (Path.cwd()/'source.txt').write_text('changed after check\\n')
sys.exit(value['exit'])
""")
    pnpm.chmod(0o700)
    monkeypatch.setenv("PATH", str(binary) + ":" + safe_environment()["PATH"])
    return executor, api, runner, profile, base, observations, verdict, pushes


def test_worker_checks_prepared_revision_before_its_only_push(managed, store):
    executor, api, runner, _profile, base, observations, _verdict, pushes = managed
    job = queued(store)
    executor.process(job, 1)
    report = store.report(job.id)
    assert report["outcome"] == "published"
    assert report["agent_claim"]["outcome"] == "prepared"
    assert report["worker_verification"]["verified"]
    assert report["worker_verification"]["commit"] == api.current_head()
    assert report["publication"]["verified"]
    assert runner.managed and '"outcome": "prepared"' in runner.prompt
    records = [json.loads(line) for line in observations.read_text().splitlines()]
    assert records[0]["remote_head"] == base
    assert "--maxWorkers=1" in records[0]["args"]
    assert pushes.read_text() == "push\n"
    assert api.current_head() != base


@pytest.mark.parametrize(
    "counterexample",
    [
        {"status": "failed", "exit": 1},
        {"status": "pending"},
        {"status": "todo"},
        {"count": 0},
        {"aggregate_only": True},
        {"wrong_file": True},
    ],
)
def test_failed_worker_check_preserves_candidate_and_agent_claim_without_push(
    managed, store, counterexample
):
    executor, api, _runner, _profile, base, _observations, verdict, pushes = managed
    verdict.write_text(json.dumps({"status": "passed", "count": 1, "exit": 0, **counterexample}))
    job = queued(store)
    executor.process(job, 1)
    report = store.report(job.id)
    assert report["outcome"] == "needs_human"
    assert not report["publication"]["verified"]
    assert not report["worker_verification"]["verified"]
    assert api.current_head() == base and not pushes.exists()
    assert report["agent_claim"]["outcome"] == "prepared"
    assert report["verification"] == "tests"
    workspace = Path(report["workspace"])
    assert (workspace / "source.txt").read_text() == "verified candidate\n"
    assert git(workspace, "rev-parse", "HEAD", env=safe_environment()) != base
    evidence = Path(report["worker_verification"]["artifact_directory"])
    assert (evidence / "vitest-1.json").is_file()


def test_post_check_edit_invalidates_verification_and_never_pushes(managed, store):
    executor, api, _runner, _profile, base, _observations, verdict, pushes = managed
    verdict.write_text(
        json.dumps({"status": "passed", "count": 1, "exit": 0, "mutate_source": True})
    )
    job = queued(store)
    executor.process(job, 1)
    report = store.report(job.id)
    assert report["outcome"] == "needs_human"
    assert not report["worker_verification"]["verified"]
    assert api.current_head() == base and not pushes.exists()
    assert (Path(report["workspace"]) / "source.txt").read_text() == "changed after check\n"


def test_preserved_handoff_is_hash_checked_applied_and_briefed_before_agent(managed, store):
    executor, _api, runner, profile, base, _observations, _verdict, _pushes = managed
    patch = executor.settings.state_dir / "verified-repair.patch"
    patch.write_text(
        "--- a/source.txt\n+++ b/source.txt\n@@ -1 +1 @@\n-before\n+preserved repair\n"
    )
    patch.chmod(0o600)
    digest = hashlib.sha256(patch.read_bytes()).hexdigest()
    data = json.loads(profile.read_text())
    data["handoff"] = {
        "patch": str(patch),
        "sha256": digest,
        "base_sha": base,
        "files": ["source.txt"],
        "summary": "Recorded relevant regression passed; full acceptance remains separate.",
    }
    profile.write_text(json.dumps(data))
    job = queued(store)
    executor.process(job, 1)
    report = store.report(job.id)
    assert report["outcome"] == "published"
    assert runner.starting_source == "preserved repair\n"
    assert digest in runner.prompt and "full acceptance remains separate" in runner.prompt
    assert report["repair_handoff"]["sha256"] == digest
    assert patch.read_text().endswith("+preserved repair\n")
    assert not (Path(report["workspace"]) / "verified-repair.patch").exists()


def test_integration_handoff_may_touch_scope_outside_repaired_files(managed, store):
    executor, api, runner, profile, base, _observations, _verdict, _pushes = managed
    env = safe_environment()
    workspace = Path(api.remote).parent / "integration-work"
    git(workspace.parent, "clone", "--quiet", "--", str(api.remote), str(workspace), env=env)
    git(workspace, "config", "user.name", "Upstream", env=env)
    git(workspace, "config", "user.email", "upstream@example.invalid", env=env)
    git(workspace, "checkout", "--quiet", "-b", "main", base, env=env)
    (workspace / "upstream.txt").write_text("reviewed upstream change\n")
    git(workspace, "add", "upstream.txt", env=env)
    git(workspace, "commit", "--quiet", "-m", "feat: upstream", env=env)
    merge_sha = git(workspace, "rev-parse", "HEAD", env=env)
    git(workspace, "push", "--quiet", "origin", "main", env=env)
    git(executor.settings.workspace_dir, "remote", "add", "origin", str(api.remote), env=env)
    git(executor.settings.workspace_dir, "fetch", "--quiet", "origin", "main", env=env)
    expected_tree = git(
        executor.settings.workspace_dir,
        "merge-tree",
        "--write-tree",
        base,
        "FETCH_HEAD",
        env=env,
        strip=False,
    ).splitlines()[0]
    data = json.loads(profile.read_text())
    data["handoff"] = {
        "integration": True,
        "merge_sha": merge_sha,
        "expected_tree": expected_tree,
        "base_sha": base,
        "files": ["upstream.txt"],
        "summary": "Reviewed upstream integration only; no acceptance claim.",
    }
    profile.write_text(json.dumps(data))
    job = queued(store)
    executor.process(job, 1)
    report = store.report(job.id)
    assert report["repair_handoff"]["applied"] and report["repair_handoff"]["integration"]
    clone = Path(report["workspace"])
    assert git(clone, "show", "HEAD:upstream.txt", env=env) == "reviewed upstream change"
    assert (
        report["worker_verification"]["integration_commit"] == (report["repair_handoff"]["commit"])
    )
    assert git(clone, "rev-parse", "HEAD^{tree}", env=env) != expected_tree


def test_integration_rejects_a_moved_target_branch_without_merging(managed, store):
    executor, api, _runner, profile, base, _observations, _verdict, pushes = managed
    env = safe_environment()
    git(executor.settings.workspace_dir, "remote", "add", "origin", str(api.remote), env=env)
    git(api.remote, "update-ref", "refs/heads/main", base, env=env)
    data = json.loads(profile.read_text())
    data["handoff"] = {
        "integration": True,
        "merge_sha": "b" * 40,
        "expected_tree": "c" * 40,
        "base_sha": base,
        "files": ["source.txt"],
        "summary": "Verified integration fixture.",
    }
    profile.write_text(json.dumps(data))
    job = queued(store)
    executor.process(job, 1)
    report = store.report(job.id)
    assert report["outcome"] == "needs_human"
    assert "Target branch moved" in report["reason"]
    assert api.current_head() == base and not pushes.exists()


def test_pending_human_acceptance_blocks_push_even_after_local_checks_pass(managed, store):
    executor, api, runner, profile, base, _observations, _verdict, pushes = managed
    data = json.loads(profile.read_text())
    data["human_gates"] = ["Real device/provider acceptance evidence has not been supplied"]
    profile.write_text(json.dumps(data))
    job = queued(store)
    executor.process(job, 1)
    report = store.report(job.id)
    assert report["outcome"] == "needs_human"
    assert report["worker_verification"]["checks"][-1]["passed"]
    assert report["worker_verification"]["acceptance_blockers"] == data["human_gates"]
    assert "Real device/provider acceptance" in runner.prompt
    assert api.current_head() == base and not pushes.exists()


@pytest.mark.parametrize("name", [".env", "unrelated-private.txt"])
def test_intermediate_commit_cannot_hide_prohibited_history_from_publication(managed, store, name):
    executor, api, runner, _profile, base, _observations, _verdict, pushes = managed
    runner.transient_file = name
    job = queued(store)
    executor.process(job, 1)
    report = store.report(job.id)
    assert report["outcome"] == "needs_human"
    assert "history" in report["reason"]
    assert api.current_head() == base and not pushes.exists()


def test_canceled_check_keeps_only_redacted_diagnostics_and_never_pushes(managed, store):
    executor, api, _runner, _profile, base, _observations, verdict, pushes = managed
    verdict.write_text(json.dumps({"status": "passed", "count": 1, "exit": 0, "hang": True}))
    job = queued(store)
    thread = threading.Thread(target=executor.process, args=(job, 1))
    thread.start()
    deadline = time.monotonic() + 5
    while not verdict.with_suffix(".ready").exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    try:
        assert verdict.with_suffix(".ready").exists()
        store.request_cancel(job.id)
        thread.join(timeout=10)
        assert not thread.is_alive()
        report = store.report(job.id)
        assert report["outcome"] == "canceled"
        assert api.current_head() == base and not pushes.exists()
        evidence = Path(report["worker_verification"]["artifact_directory"])
        assert "fixture-token" not in (evidence / "vitest-1.json").read_text()
        assert "redacted" in (evidence / "vitest-1.json").read_text().lower()
    finally:
        store.request_cancel(job.id)
        thread.join(timeout=10)
