import pytest

from autofix.gitlab import GitLab, GitLabError
from autofix.models import Project


def test_detached_pipeline_does_not_cover_new_source_head(monkeypatch):
    api = GitLab("https://gitlab.example.com", "fixture")
    monkeypatch.setattr(api, "project", lambda _: {"merge_pipelines_enabled": False})
    assert not api.pipeline_covers_head(Project(123, "team/service"), {"sha": "old"}, "new")


def test_merged_results_pipeline_must_include_current_head(monkeypatch):
    api = GitLab("https://gitlab.example.com", "fixture")
    monkeypatch.setattr(api, "project", lambda _: {"merge_pipelines_enabled": True})
    monkeypatch.setattr(api, "get", lambda *_: {"parent_ids": ["target", "source"]})
    project = Project(123, "team/service")
    assert api.pipeline_covers_head(project, {"sha": "synthetic"}, "source")
    assert not api.pipeline_covers_head(project, {"sha": "synthetic"}, "newer-source")


def test_clone_must_match_host_and_project():
    api = GitLab("https://gitlab.example.com", "fixture")
    project = Project(123, "team/service")
    assert api.validate_clone_url("git@gitlab.example.com:team/service.git", project)
    with pytest.raises(GitLabError):
        api.validate_clone_url("git@other.example.com:team/service.git", project)
    with pytest.raises(GitLabError):
        api.validate_clone_url("git@gitlab.example.com:team/unrelated.git", project)
    with pytest.raises(GitLabError):
        api.validate_clone_url("https://secret@gitlab.example.com/team/service.git", project)
