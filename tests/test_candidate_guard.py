import pytest

from autofix.candidate_guard import prohibited_candidate_path


@pytest.mark.parametrize(
    "name",
    [
        "Dockerfile",
        "Dockerfile.prod",
        "docker/Dockerfile.api",
        "docker-compose.yml",
        "docker-compose.override.yaml",
        "compose.yml",
        ".dockerignore",
        ".gitlab-ci.yml",
        ".gitlab/ci/radar.yml",
        ".env",
        ".env.local",
        "apps/web/.env",
    ],
)
def test_docker_ci_and_environment_paths_are_prohibited(name):
    assert prohibited_candidate_path(name) is True


@pytest.mark.parametrize(
    "name",
    [
        "src/app.ts",
        "apps/web/src/shell/halus2/shell.tsx",
        "packages/persistence/src/repositories/webhook-repository.ts",
        "docs/design/webhooks/api-contract.md",
        ".env.example",
        "apps/web/.env.example",
    ],
)
def test_normal_code_and_examples_are_allowed(name):
    assert prohibited_candidate_path(name) is False
