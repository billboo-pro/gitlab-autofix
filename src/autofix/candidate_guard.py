"""Deny-list for candidate files that must never be agent-repaired or published.

The standing policy already uses an allow-list for changed files; this guard is an
independent defence for Docker, CI and environment files even when an allow-list is
broad. It never weakens the allow-list, it only adds refusals.
"""

from fnmatch import fnmatchcase
from pathlib import PurePosixPath

PROHIBITED_PATTERNS = (
    ".env",
    ".env.*",
    "Dockerfile",
    "Dockerfile.*",
    "*.Dockerfile",
    "docker-compose*.yml",
    "docker-compose*.yaml",
    "compose*.yml",
    "compose*.yaml",
    ".dockerignore",
    ".gitlab-ci.yml",
    ".gitlab/**",
)


def prohibited_candidate_path(name: str) -> bool:
    """True when a candidate's repo-relative path must be refused."""
    if not isinstance(name, str) or not name:
        return True
    base = PurePosixPath(name).name
    if base == ".env.example":
        return False
    return any(
        fnmatchcase(base, pattern) or fnmatchcase(name, pattern)
        for pattern in PROHIBITED_PATTERNS
    )
