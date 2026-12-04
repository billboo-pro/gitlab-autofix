from dataclasses import replace

import pytest

from autofix.models import Event, Job
from autofix.runner import Runner
from autofix.targets import ExecutionTarget


def render(settings, kind, *, report_only=False):
    job = Job(1, "fixture", Event(kind, 123, 10, 900, branch="fix/example"))
    return Runner(settings).prompt(
        job,
        settings.projects[123],
        settings.workspace_dir,
        base="a" * 40,
        report_only=report_only,
    )


@pytest.mark.parametrize("kind", ["mr_fix", "issue_fix"])
def test_coding_prompts_require_real_verification_before_publication(settings, kind):
    prompt = render(settings, kind)
    assert "Verification gate" in prompt
    assert "same failure path" in prompt
    assert "A skip is not a pass" in prompt
    assert "needs_human before any commit or push" in prompt
    assert "operator-provisioned" in prompt
    assert "one heavyweight check at a time" in prompt
    assert "wrapper scripts" in prompt
    assert "--maxWorkers=1 --minWorkers=1" in prompt
    assert prompt.count("<autofix_result>") == 1
    assert prompt.count("</autofix_result>") == 1


def test_issue_prompt_cannot_claim_unapproved_partial_delivery_closes_issue(settings):
    prompt = render(settings, "issue_fix")
    assert "must-have acceptance criteria" in prompt
    assert "Closes #10" not in prompt
    assert "closure" in prompt
    assert "Preserve incomplete mandatory work" in prompt
    assert "approved scope" in prompt


def test_mr_prompt_triages_recurring_findings_instead_of_timeout_only_repairs(settings):
    prompt = render(settings, "mr_fix")
    assert "previous repair" in prompt
    assert "confirmed defect" in prompt
    assert "false positive" in prompt
    assert "timeout" in prompt
    assert "needs_human" in prompt


def test_shared_verification_policy_uses_runtime_worker_budget(settings, tmp_path):
    root = tmp_path / "alternate-root"
    prompts = root / "prompts"
    prompts.mkdir(parents=True)
    for name in ("mr_fix.md", "issue_fix.md", "pipeline_report.md"):
        (prompts / name).write_text((settings.root / "prompts" / name).read_text())
    (prompts / "verification.md").write_text("fixture shared policy: $vitest_workers workers")
    alternate = replace(settings, root=root, vitest_workers=1)
    for kind in ("mr_fix", "issue_fix"):
        prompt = render(alternate, kind)
        assert prompt.startswith("fixture shared policy: 1 workers\n\n")
        assert "$vitest_workers" not in prompt
    assert "fixture shared policy" not in render(alternate, "mr_success", report_only=True)


@pytest.mark.parametrize("kind", ["mr_fix", "issue_fix", "mr_success"])
def test_prompt_policy_supports_packaged_resource_fallback(settings, tmp_path, monkeypatch, kind):
    resource_root = settings.root
    monkeypatch.setattr("autofix.runner.files", lambda _package: resource_root)
    alternate = replace(settings, root=tmp_path / "missing-root")
    report_only = kind == "mr_success"
    prompt = render(alternate, kind, report_only=report_only)
    assert ("Verification gate" in prompt) is not report_only
    assert "$project" not in prompt
    assert prompt.count("<autofix_result>") == 1


def test_read_only_report_separates_ci_review_and_acceptance(settings):
    prompt = render(settings, "mr_success", report_only=True)
    assert "all pages" in prompt
    assert "issue acceptance" in prompt
    assert "publication" in prompt
    assert "Verification gate" not in prompt
    assert "Shell, edits and write tools are denied" in prompt


def test_managed_prompt_allows_local_candidate_preservation_but_never_push(settings):
    job = Job(1, "fixture", Event("mr_fix", 123, 45, 900, branch="fix/example"))
    target = ExecutionTarget(123, "fix/example", "main", "pipeline_repair", "a" * 40, 45)
    prompt = Runner(settings).prompt_for(
        job, target, settings.workspace_dir, base="a" * 40, managed_publication=True
    )
    assert "local candidate commit is not Publication" in prompt
    assert "do not publish" in prompt
    assert '"outcome": "prepared"' in prompt
    assert "needs_human before any commit or push" not in prompt
    assert "finding -> approved invariant -> regression/evidence -> disposition" in prompt
    assert "zero required approvers" in prompt


@pytest.mark.parametrize("kind", ["mr_fix", "issue_fix"])
def test_coding_prompts_include_batching_and_concise_reporter_guidance(settings, kind):
    prompt = render(settings, kind)
    assert "Execution efficiency" in prompt
    assert "Batch independent" in prompt
    assert "--reporter=dot" in prompt
    assert "Never drop red-before-green" in prompt


def test_example_projects_toml_provides_banter_and_radar_repo_maps(settings):
    from autofix.config import load_projects

    projects = load_projects(settings.root / "config/projects.example.toml")
    assert {7718, 7971} <= set(projects)
    assert "apps/web/src/shell/halus2" in projects[7718].instructions
    assert "packages/persistence/src" in projects[7718].instructions
    assert "pgx/v5" in projects[7971].instructions

    job = Job(1, "fixture", Event("issue_fix", 7718, 10, branch="fix/issue-10"))
    rendered = Runner(settings).prompt(job, projects[7718], settings.workspace_dir, base="a" * 40)
    assert "apps/web/src/shell/halus2" in rendered
    assert "optimistic locking / CAS" in rendered
