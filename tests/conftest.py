import json
from pathlib import Path

import pytest
from model_selection_helpers import fixture_provider, seed_model_catalog

from autofix.config import Settings
from autofix.models import Identity, Project
from autofix.store import Store
from autofix.workspaces import git, safe_environment


@pytest.fixture
def settings(tmp_path):
    settings = Settings(
        root=Path(__file__).resolve().parents[1],
        state_dir=tmp_path / "state",
        workspace_dir=tmp_path / "workspaces",
        projects={123: Project(123, "team/service")},
        webhook_secret="fixture-secret-" + "a" * 32,
        gitlab_token="fixture-token",
        systemd_scope="off",
        opencode_config=tmp_path / "worker-opencode.json",
    )
    worker_config = json.loads((settings.root / "config/opencode.json").read_text())
    worker_config["providers"] = {"litellm": fixture_provider()}
    settings.opencode_config.write_text(json.dumps(worker_config))
    settings.prepare_state()
    return settings


@pytest.fixture
def store(settings):
    store = Store.upgrade(settings.db_path)
    seed_model_catalog(store)
    return store


@pytest.fixture
def identity():
    return Identity(7, "owner")


@pytest.fixture
def git_repo(tmp_path):
    path = tmp_path / "repo"
    path.mkdir()
    env = safe_environment()
    git(path, "init", "-b", "fix/example", env=env)
    git(path, "config", "user.name", "Test Author", env=env)
    git(path, "config", "user.email", "test@example.invalid", env=env)
    (path / "source.txt").write_text("before\n")
    git(path, "add", "source.txt", env=env)
    git(path, "commit", "-m", "test: baseline", env=env)
    return path, git(path, "rev-parse", "HEAD", env=env)


@pytest.fixture
def pipeline_payload():
    return json.loads((Path(__file__).parent / "fixtures/pipeline.json").read_text())


@pytest.fixture
def issue_payload():
    return json.loads((Path(__file__).parent / "fixtures/issue.json").read_text())
