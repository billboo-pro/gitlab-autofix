import pytest

from autofix.gitlab import GitLab
from autofix.workspaces import WorkspaceError, Workspaces, git, safe_environment


def test_git_helper_captures_output_and_exits_cleanly(tmp_path):
    assert git(tmp_path, "--version", env=safe_environment()).startswith("git version")


def test_existing_unowned_directory_is_never_overwritten(settings):
    class API(GitLab):
        def project(self, *_):
            return {"ssh_url_to_repo": "git@gitlab.example.com:team/service.git"}

    path = settings.workspace_dir / "123-team-service-1"
    path.mkdir(parents=True)
    personal = path / "personal.txt"
    personal.write_text("keep me")
    workspaces = Workspaces(settings, API(settings.gitlab_url, "fixture"))
    with pytest.raises(WorkspaceError, match="unowned"):
        workspaces.prepare(settings.projects[123], 1, "fix/example", issue=False)
    assert personal.read_text() == "keep me"


def test_fresh_owned_clone_preserves_dirty_and_unpublished_checkout(settings, git_repo):
    source, base = git_repo

    class LocalAPI:
        def project(self, *_):
            return {"ssh_url_to_repo": str(source)}

        def validate_clone_url(self, remote, _project):
            return remote

    workspaces = Workspaces(settings, LocalAPI())
    old, _ = workspaces.prepare(settings.projects[123], 1, "fix/example", issue=False)
    env = safe_environment()
    git(old, "config", "user.name", "Test Author", env=env)
    git(old, "config", "user.email", "test@example.invalid", env=env)
    git(old, "checkout", "-b", "feat/unrelated", env=env)
    (old / "source.txt").write_text("unpublished feature\n")
    git(old, "add", "source.txt", env=env)
    git(old, "commit", "-m", "feat: unrelated work", env=env)
    old_head = git(old, "rev-parse", "HEAD", env=env)
    (old / "notes.txt").write_text("unfinished personal work\n")

    new, new_base = workspaces.prepare(
        settings.projects[123],
        1,
        "fix/example",
        issue=False,
        marker="autofix-" + "b" * 32,
        fresh=True,
    )
    assert new != old and new_base == base
    assert git(new, "branch", "--show-current", env=env) == "fix/example"
    assert git(old, "rev-parse", "HEAD", env=env) == old_head
    assert git(old, "branch", "--show-current", env=env) == "feat/unrelated"
    assert (old / "notes.txt").read_text() == "unfinished personal work\n"
    assert (old / "source.txt").read_text() == "unpublished feature\n"
