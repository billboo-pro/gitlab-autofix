"""Operator-scoped MR repair checks, independent of an agent's verification claim."""

import hashlib
import json
import logging
import re
import sys
import tempfile
import threading
import uuid
from dataclasses import asdict, dataclass
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath

from autofix.candidate_guard import prohibited_candidate_path
from autofix.config import Settings
from autofix.models import Job
from autofix.processes import Supervisor
from autofix.targets import ExecutionTarget
from autofix.test_browser_runner import require_browser_pass
from autofix.test_pg_runner import checked_environment, require_pass
from autofix.text import redact, summary_text
from autofix.workspaces import git, safe_environment

log = logging.getLogger(__name__)


class RepairError(RuntimeError):
    def __init__(self, message: str, evidence: dict | None = None):
        super().__init__(message)
        self.evidence = evidence or {}


# Approved executable check kinds. Python/uv/pytest, Expo/tsc and buildah remain
# deliberately unsupported; a policy that selects them fails closed instead of
# silently substituting another runner.
UNIT_KINDS = frozenset({"unit", "web-unit"})
GO_KINDS = frozenset({"go-vet", "go-build", "go-test"})
CHECK_KINDS = UNIT_KINDS | GO_KINDS | frozenset({"pg", "browser", "e2e", "jest", "playwright"})
TEST_EXTENSIONS = (".test.ts", ".spec.ts", ".test.tsx", ".spec.tsx")
JEST_EXTENSIONS = (*TEST_EXTENSIONS, ".test.js", ".spec.js", ".test.jsx", ".spec.jsx")
PLAYWRIGHT_EXTENSIONS = (".spec.ts", ".spec.tsx")


def check_path_supported(kind: str, path: str) -> bool:
    if kind in GO_KINDS:
        return not any(char in path for char in "*?[]{}") and not path.endswith("/")
    if kind == "browser":
        return path.endswith(".spec.cjs")
    if kind == "e2e":
        return path.startswith("apps/web/e2e/") and path.endswith(".spec.ts")
    if kind == "playwright":
        return path.endswith(PLAYWRIGHT_EXTENSIONS)
    if kind == "jest":
        return path.endswith(JEST_EXTENSIONS)
    if kind == "pg":
        return path.endswith((".pg.test.ts", ".uat.test.ts"))
    if kind == "web-unit":
        return path.startswith("apps/web/") and path.endswith(TEST_EXTENSIONS)
    return path.endswith(TEST_EXTENSIONS)



def relative_path(value: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value.startswith(("/", "-"))
        or "\\" in value
        or any(ord(char) < 32 for char in value)
        or ".." in PurePosixPath(value).parts
    ):
        raise RepairError("Repair profile paths must remain inside the authorized clone")
    return value


@dataclass(frozen=True)
class RequiredCheck:
    kind: str
    path: str
    minimum_cases: int = 1
    create: bool = False
    required_if_changed: tuple[str, ...] = ()


def check_required(check: RequiredCheck, changed_names) -> bool:
    """A conditionally-required check runs only when the candidate changes match."""
    if not check.required_if_changed:
        return True
    return any(
        fnmatchcase(name, pattern)
        for name in changed_names
        for pattern in check.required_if_changed
    )


def _last_line(output: object) -> str | None:
    if not isinstance(output, str) or len(output) > 16384:
        return None
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    return lines[-1] if lines else None


@dataclass(frozen=True)
class RepairHandoff:
    patch: Path
    sha256: str
    base_sha: str
    files: tuple[str, ...]
    summary: str
    integration: bool = False
    merge_sha: str = ""
    expected_tree: str = ""
    resolutions: tuple[tuple[str, Path, str], ...] = ()
    deletions: tuple[str, ...] = ()
    # A second reviewed patch applied AFTER the integration merge (e.g. the
    # implementation that builds on the integrated tree).
    implementation: Path | None = None
    implementation_sha256: str = ""
    implementation_files: tuple[str, ...] = ()
    implementation_tree: str = ""


@dataclass(frozen=True)
class RepairProfile:
    path: Path
    digest: str
    project_id: int
    mr_iid: int
    branch: str
    target_branch: str
    base_sha: str
    scope: str
    allowed_changes: tuple[str, ...]
    checks: tuple[RequiredCheck, ...]
    handoff: RepairHandoff | None = None
    human_gates: tuple[str, ...] = ()

    @classmethod
    def load(cls, settings: Settings, target: ExecutionTarget):
        if not target.mr_iid or target.report_only:
            return None
        directory = settings.state_dir / "repair-profiles"
        path = directory / f"{target.project_id}-{target.mr_iid}.json"
        if directory.is_symlink() or path.is_symlink():
            raise RepairError("Refusing a symlinked repair profile")
        if not path.exists():
            return None
        if not path.is_file() or path.stat().st_size > 65536 or path.stat().st_mode & 0o077:
            raise RepairError("Repair profile must be a bounded private file (mode 600)")
        body = path.read_bytes()
        try:
            data = json.loads(body)
            if data["version"] != 1 or (
                data["project_id"],
                data["mr_iid"],
                data["branch"],
                data["target_branch"],
            ) != (target.project_id, target.mr_iid, target.branch, target.target_branch):
                raise RepairError("Repair profile does not authorize this MR/branch")
            base = data["base_sha"]
            if not isinstance(base, str) or not re.fullmatch(r"[a-f0-9]{40}", base):
                raise RepairError("Repair profile must pin the authorized base revision")
            if base != target.source_sha:
                raise RepairError("Repair profile is stale; review the advanced MR before retrying")
            scope = data["scope"]
            if not isinstance(scope, str) or not scope.strip() or len(scope) > 8000:
                raise RepairError("Repair profile needs an explicit bounded approved scope")
            allowed = tuple(relative_path(value) for value in data["allowed_changes"])
            if not allowed or len(allowed) > 64:
                raise RepairError("Repair profile needs an explicit changed-file scope")
            checks = []
            for check in data["checks"]:
                kind, name = check["kind"], relative_path(check["path"])
                minimum = check.get("minimum_cases", 1)
                if kind not in CHECK_KINDS or (type(minimum) is not int or minimum < 1):
                    raise RepairError("Invalid required repair check")
                if kind == "e2e" and (
                    not name.startswith("apps/web/e2e/") or not name.endswith(".spec.ts")
                ):
                    raise RepairError("E2E requirements must select apps/web/e2e/*.spec.ts files")
                if not check_path_supported(kind, name):
                    raise RepairError("Select explicit required test files, not a suite glob")
                create = check.get("create", False)
                if type(create) is not bool:
                    raise RepairError("A required check's create flag must be a boolean")
                if create and kind in GO_KINDS:
                    raise RepairError("Go package checks cannot create a directory deliverable")
                raw_when = check.get("required_if_changed", [])
                if (
                    not isinstance(raw_when, list)
                    or len(raw_when) > 32
                    or len(set(raw_when)) != len(raw_when)
                    or any(
                        not isinstance(item, str)
                        or not item.strip()
                        or len(item) > 255
                        or item.startswith(("/", "-"))
                        or "\\" in item
                        or any(ord(char) < 32 for char in item)
                        or ".." in PurePosixPath(item).parts
                        for item in raw_when
                    )
                ):
                    raise RepairError("Supplemental required_if_changed selector is invalid")
                checks.append(RequiredCheck(kind, name, minimum, create, tuple(raw_when)))
            if not 1 <= len(checks) <= 32:
                raise RepairError("Select between one and 32 required checks")
            gates = data.get("human_gates", [])
            if (
                not isinstance(gates, list)
                or len(gates) > 16
                or any(
                    not isinstance(value, str) or not value.strip() or len(value) > 800
                    for value in gates
                )
            ):
                raise RepairError(
                    "Human acceptance gates must be explicit bounded pending criteria"
                )
            handoff = None
            if item := data.get("handoff"):
                names = tuple(relative_path(name) for name in item["files"])
                summary = item["summary"]
                integration = item.get("integration", False)
                if type(integration) is not bool:
                    raise RepairError("Handoff integration flag must be boolean")
                if not isinstance(summary, str) or len(summary) > 4000:
                    raise RepairError("Invalid preserved repair handoff summary")
                if any(prohibited_candidate_path(name) for name in names):
                    raise RepairError(
                        "Preserved handoff cannot contain Docker/CI/environment files"
                    )
                if integration:
                    merge_sha = str(item.get("merge_sha", ""))
                    expected = str(item.get("expected_tree", ""))
                    if (
                        not re.fullmatch(r"[a-f0-9]{40}", merge_sha)
                        or not re.fullmatch(r"[a-f0-9]{40}", expected)
                        or item["base_sha"] != base
                    ):
                        raise RepairError("Invalid verified-upstream integration handoff")
                    resolutions = []
                    for entry in item.get("resolutions", []):
                        recorded = Path(entry["file"])
                        name = relative_path(entry["path"])
                        if (
                            not recorded.is_absolute()
                            or recorded.is_symlink()
                            or not re.fullmatch(r"[a-f0-9]{64}", entry["sha256"])
                        ):
                            raise RepairError("Invalid recorded integration resolution")
                        resolutions.append((name, recorded, entry["sha256"]))
                    deletions = tuple(relative_path(value) for value in item.get("deletions", []))
                    candidate = None
                    candidate_digest = ""
                    candidate_files: tuple[str, ...] = ()
                    if item.get("patch"):
                        candidate = Path(item["patch"])
                        candidate_digest = item["sha256"]
                        candidate_files = tuple(
                            relative_path(name) for name in item["candidate_files"]
                        )
                        if (
                            not candidate.is_absolute()
                            or candidate.is_symlink()
                            or not re.fullmatch(r"[a-f0-9]{64}", candidate_digest)
                            or not candidate_files
                            or any(
                                not any(fnmatchcase(name, pattern) for pattern in allowed)
                                for name in candidate_files
                            )
                        ):
                            raise RepairError("Invalid integration candidate handoff")
                    handoff = RepairHandoff(
                        candidate,
                        candidate_digest,
                        base,
                        candidate_files or names,
                        summary,
                        True,
                        merge_sha,
                        expected,
                        tuple(resolutions),
                        deletions,
                        *(
                            (
                                Path(item["implementation"]),
                                item["implementation_sha256"],
                                tuple(relative_path(n) for n in item["implementation_files"]),
                                item["implementation_tree"],
                            )
                            if item.get("implementation")
                            else ()
                        ),
                    )
                else:
                    patch = Path(item["patch"])
                    digest = item["sha256"]
                    if (
                        not patch.is_absolute()
                        or patch.is_symlink()
                        or not re.fullmatch(r"[a-f0-9]{64}", digest)
                        or item["base_sha"] != base
                        or not names
                        or any(
                            not any(fnmatchcase(name, pattern) for pattern in allowed)
                            for name in names
                        )
                    ):
                        raise RepairError("Invalid or out-of-scope preserved repair handoff")
                    handoff = RepairHandoff(patch, digest, base, names, summary)
            return cls(
                path,
                hashlib.sha256(body).hexdigest(),
                target.project_id,
                target.mr_iid,
                target.branch,
                target.target_branch,
                base,
                scope,
                allowed,
                tuple(checks),
                handoff,
                tuple(gates),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise RepairError("Invalid operator repair profile") from exc

    @property
    def needs_postgres(self) -> bool:
        return any(check.kind in {"pg", "browser"} for check in self.checks)

    @property
    def has_browser(self) -> bool:
        return any(check.kind == "browser" for check in self.checks)

    @property
    def has_e2e(self) -> bool:
        return any(check.kind == "e2e" for check in self.checks)

    @property
    def briefing(self) -> str:
        context = (
            "Operator-approved MR repair scope and Required Checks:\n"
            + self.scope
            + "\n"
            + json.dumps([asdict(check) for check in self.checks])
            + (
                "\nDeliverable check files that do not exist yet and MUST be authored by "
                "this repair: " + ", ".join(check.path for check in self.checks if check.create)
                if any(check.create for check in self.checks)
                else "\nEvery listed check file must already exist; do not invent a replacement."
            )
            + "\nNo staged-delivery approval can be inferred from prior reports or an "
            "MR approval flag. Local checks, publication, new CI and issue acceptance "
            "remain separate. When UI, web/PWA, or level-5 runtime evidence is required "
            "and the Compose evidence helper is supplied, capture the evidence pack and "
            "report prepared; report needs_human only if code or a required local check "
            "fails or needs an unprovided capability."
        )
        if self.has_e2e:
            specs = ", ".join(
                "./" + str(Path(check.path).relative_to("apps/web"))
                for check in self.checks
                if check.kind == "e2e"
            )
            context += (
                "\nPlaywright web e2e test capability is explicitly operator-provisioned and "
                "authorized for this job only (Playwright 1.52.0 Chromium headless-shell is "
                "installed, and Playwright's configured loopback Vite webServer in "
                "e2e/playwright.config.ts is authorized for sequential single-worker runs). "
                "Run PLAYWRIGHT_LOCAL_WORKERS=1 PLAYWRIGHT_SKIP_BROWSER_GC=1 "
                "pnpm --filter @banter/web exec playwright test "
                "--config=e2e/playwright.config.ts --reporter=list "
                f"{specs} (and any targeted ./e2e/<name>.spec.ts regression you add or "
                "update) one at a time in the foreground. Do not use the HTML reporter, "
                "stop any child processes before exiting, leave git status clean, and "
                "report outcome prepared once your candidate commit and automated checks "
                "pass so the worker can independently re-run Required Checks and publish "
                "the MR. Post-MR human screenshots explicitly deferred in the issue are "
                "not agent blockers."
            )
        if self.handoff:
            context += (
                f"\nPreserved candidate handoff applied at base {self.handoff.base_sha}; "
                f"patch SHA-256 {self.handoff.sha256}; files {', '.join(self.handoff.files)}. "
                "Its original artifacts remain private and unchanged. Historical passes are "
                "not verification of your final candidate or full issue acceptance.\n"
                + self.handoff.summary
            )
        if self.human_gates:
            context += "\nOperator human acceptance gates still pending: " + json.dumps(
                self.human_gates
            )
        return context

    def prepare(self, workspace: Path, base: str) -> dict | None:
        if base != self.base_sha:
            raise RepairError("Repair checkout does not match the approved base")
        git(
            workspace,
            "config",
            "remote.origin.pushurl",
            "disabled://worker-managed",
            env=safe_environment(),
        )
        if not self.handoff:
            return None
        handoff = self.handoff
        applied = self._apply_candidate(workspace, handoff)
        if handoff.integration:
            merged = self._merge_upstream(workspace, handoff)
            implemented = self._apply_implementation(workspace, handoff)
            return {**applied, **merged, **implemented}
        return applied

    def _apply_implementation(self, workspace: Path, handoff: RepairHandoff) -> dict:
        """Apply the reviewed implementation that builds on the integrated tree."""
        if handoff.implementation is None:
            return {}
        patch = handoff.implementation
        if patch.is_symlink() or patch.stat().st_size > 8 * 1024 * 1024:
            raise RepairError("Implementation handoff is not a bounded regular patch")
        body = patch.read_bytes()
        if hashlib.sha256(body).hexdigest() != handoff.implementation_sha256:
            raise RepairError("Implementation handoff hash changed; no agent launched")
        env = safe_environment()
        if git(workspace, "status", "--porcelain", env=env):
            raise RepairError("Implementation handoff requires a clean tree after integration")
        runtime = self.path.parent.parent / "runtime"
        with tempfile.TemporaryDirectory(prefix="impl-", dir=runtime) as directory:
            staged = Path(directory) / "implementation.patch"
            staged.touch(mode=0o600)
            staged.write_bytes(body)
            git(workspace, "apply", "--check", "--", str(staged), env=env)
            git(workspace, "apply", "--", str(staged), env=env)
        # Include newly-created (still untracked) files: an implementation that
        # adds a deliverable is the common case, and `git diff` alone misses it.
        changed = set(
            filter(
                None,
                git(
                    workspace,
                    "diff",
                    "--name-only",
                    "--no-renames",
                    "-z",
                    env=env,
                    strip=False,
                ).split("\0"),
            )
        )
        changed.update(
            filter(
                None,
                git(
                    workspace,
                    "ls-files",
                    "--others",
                    "--exclude-standard",
                    "-z",
                    env=env,
                    strip=False,
                ).split("\0"),
            )
        )
        if changed != set(handoff.implementation_files):
            raise RepairError(
                "Applied implementation does not match its declared changed-file manifest"
            )
        git(workspace, "add", "--all", env=env)
        git(
            workspace,
            "-c",
            "commit.gpgsign=false",
            "commit",
            "--no-verify",
            "-m",
            "chore: apply approved reviewed implementation",
            env=env,
        )
        commit = git(workspace, "rev-parse", "HEAD", env=env)
        if git(workspace, "rev-parse", "HEAD^{tree}", env=env) != handoff.implementation_tree:
            raise RepairError("Implementation tree does not match the reviewed tree")
        return {
            "implementation_applied": True,
            "implementation_commit": commit,
            "implementation_sha256": handoff.implementation_sha256,
        }

    def _apply_candidate(self, workspace: Path, handoff: RepairHandoff) -> dict:
        """Apply the reviewed candidate patch, if one is recorded, as its own commit."""
        if handoff.patch is None:
            return {}
        if handoff.patch.is_symlink() or handoff.patch.stat().st_size > 2 * 1024 * 1024:
            raise RepairError("Preserved handoff is not a bounded regular patch")
        body = handoff.patch.read_bytes()
        if hashlib.sha256(body).hexdigest() != handoff.sha256:
            raise RepairError("Preserved handoff patch hash changed; no agent launched")
        env = safe_environment()
        if git(workspace, "status", "--porcelain", env=env):
            raise RepairError("Preserved handoff requires a clean isolated checkout")
        # A handoff may CREATE files (a new deliverable spec, a new repository
        # method). Only require that any pre-existing path is tracked, and that
        # nothing outside the declared manifest appears afterwards.
        for name in handoff.files:
            if (workspace / name).exists():
                git(workspace, "ls-files", "--error-unmatch", "--", name, env=env)
        runtime = self.path.parent.parent / "runtime"
        with tempfile.TemporaryDirectory(prefix="handoff-", dir=runtime) as directory:
            patch = Path(directory) / "candidate.patch"
            patch.touch(mode=0o600)
            patch.write_bytes(body)
            git(workspace, "apply", "--check", "--", str(patch), env=env)
            git(workspace, "apply", "--", str(patch), env=env)
        changed = set(
            filter(
                None,
                git(
                    workspace,
                    "diff",
                    "--name-only",
                    "--no-renames",
                    "-z",
                    env=env,
                    strip=False,
                ).split("\0"),
            )
        )
        if changed != set(handoff.files) or git(
            workspace, "ls-files", "--others", "--exclude-standard", env=env
        ):
            raise RepairError("Applied handoff does not match its authorized changed-file manifest")
        # Record operator-approved reuse as its own commit so agent scope checks apply
        # to agent work only, not to the reviewed candidate.
        git(workspace, "add", "--all", env=env)
        git(
            workspace,
            "-c",
            "commit.gpgsign=false",
            "commit",
            "--no-verify",
            "-m",
            "chore: apply approved repair handoff",
            env=env,
        )
        commit = git(workspace, "rev-parse", "HEAD", env=env)
        return {
            "applied": True,
            "sha256": handoff.sha256,
            "base_sha": handoff.base_sha,
            "commit": commit,
            "files": list(handoff.files),
            "integration": handoff.integration,
        }

    def _merge_upstream(self, workspace: Path, handoff: RepairHandoff) -> dict:
        """Recreate the verified integration merge exactly, preserving real history."""
        env = safe_environment()
        if git(workspace, "status", "--porcelain", env=env):
            raise RepairError("Verified integration requires a clean isolated checkout")
        git(workspace, "fetch", "--no-tags", "origin", "main", env=env, timeout=900)
        fetched = git(workspace, "rev-parse", "FETCH_HEAD", env=env)
        if fetched != handoff.merge_sha:
            raise RepairError(
                "Target branch moved since integration was verified; review and re-record it"
            )
        try:
            git(
                workspace,
                "merge",
                "--no-commit",
                "--no-ff",
                handoff.merge_sha,
                env=env,
                quiet=True,
            )
        except Exception:
            # Conflicts are EXPECTED here and resolved from the recorded manifest
            # below, so this failure is handled, not an error to log. Say so
            # plainly: an operator who sees only "merge failed" reasonably stops
            # the run.
            log.info(
                "Integration merge reported conflicts (expected); applying the "
                "recorded resolution manifest"
            )
        unmerged = set(
            filter(
                None,
                git(
                    workspace,
                    "diff",
                    "--name-only",
                    "--diff-filter=U",
                    "-z",
                    env=env,
                    strip=False,
                ).split("\0"),
            )
        )
        recorded = {name for name, _path, _digest in handoff.resolutions}
        if unmerged - recorded:
            raise RepairError(
                "Integration has unexpected conflicts: " + ", ".join(sorted(unmerged))
            )
        for name, source, digest in handoff.resolutions:
            if source.is_symlink() or hashlib.sha256(source.read_bytes()).hexdigest() != digest:
                raise RepairError("Recorded integration resolution changed; no merge performed")
            target = workspace / name
            if target.is_symlink():
                raise RepairError("Refusing to write through a symlink during integration")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read_bytes())
            git(workspace, "add", "--", name, env=env)
        for name in handoff.deletions:
            target = workspace / name
            if target.is_symlink():
                raise RepairError("Refusing to delete through a symlink during integration")
            if target.exists():
                git(workspace, "rm", "--quiet", "--", name, env=env)
        if git(workspace, "diff", "--name-only", "--diff-filter=U", env=env):
            raise RepairError("Integration conflicts remain unresolved")
        if not git(workspace, "rev-parse", "-q", "--verify", "MERGE_HEAD", env=env):
            raise RepairError("Integration did not produce a merge commit")
        git(
            workspace,
            "-c",
            "commit.gpgsign=false",
            "commit",
            "--no-verify",
            "-m",
            f"merge: integrate verified upstream {handoff.merge_sha[:12]}",
            env=env,
        )
        if git(workspace, "rev-parse", "HEAD^{tree}", env=env) != handoff.expected_tree:
            raise RepairError("Integrated tree does not match the verified integration tree")
        return {
            "applied": True,
            "integration": True,
            "base_sha": handoff.base_sha,
            "merge_sha": handoff.merge_sha,
            "expected_tree": handoff.expected_tree,
            "commit": git(workspace, "rev-parse", "HEAD", env=env),
            "files": list(handoff.files),
        }

    def preflight_files(self, workspace: Path) -> None:
        """Fail before launching an agent when a required input is absent by mistake."""
        missing = []
        for check in self.checks:
            path = (workspace / check.path).resolve()
            if not path.is_relative_to(workspace.resolve()):
                raise RepairError("A required check path escapes the authorized clone")
            present = path.is_dir() if check.kind in GO_KINDS else path.is_file()
            if present:
                continue
            if not check.create:
                missing.append(check.path)
        if missing:
            raise RepairError(
                "Required test file is missing or outside the authorized clone: "
                + ", ".join(missing)
                + ". Add it to the repair profile's allowed changes and author it, or mark "
                "the check as a deliverable the worker must create."
            )


@dataclass(frozen=True)
class CandidateRevision:
    project_id: int
    mr_iid: int | None
    branch: str
    base: str
    commit: str
    tree: str
    diff_sha256: str

    @classmethod
    def observe(cls, target: ExecutionTarget, workspace: Path, base: str):
        env = safe_environment()
        branch = git(workspace, "branch", "--show-current", env=env)
        if branch != target.branch:
            raise RepairError("Candidate branch changed from the authorized execution target")
        if git(workspace, "status", "--porcelain", env=env):
            raise RepairError("Candidate tree has uncommitted changes; verification is stale")
        head = git(workspace, "rev-parse", "HEAD", env=env)
        if head == base:
            raise RepairError("Prepared repair has no new local commit")
        git(workspace, "merge-base", "--is-ancestor", base, head, env=env)
        diff = git(
            workspace,
            "diff",
            "--binary",
            "--full-index",
            "--no-ext-diff",
            "--no-textconv",
            base,
            head,
            env=env,
            strip=False,
        )
        return cls(
            target.project_id,
            target.mr_iid,
            branch,
            base,
            head,
            git(workspace, "rev-parse", "HEAD^{tree}", env=env),
            hashlib.sha256(diff.encode()).hexdigest(),
        )


@dataclass(frozen=True)
class CheckedCandidate:
    job_id: int
    revision: CandidateRevision
    profile_path: Path
    profile_sha256: str
    checks: tuple[dict, ...]
    fixture_teardown: str
    integration_commit: str = ""
    authorization: object | None = None
    process_teardown: str = "not verified"

    @property
    def evidence(self) -> dict:
        return {
            "verified": True,
            "owner": "worker",
            "job_id": self.job_id,
            **asdict(self.revision),
            "repair_profile_sha256": self.profile_sha256,
            "checks": list(self.checks),
            "fixture_teardown": self.fixture_teardown,
            "process_teardown": self.process_teardown,
            **(
                {
                    "standing_policy_id": self.authorization.policy_id,
                    "standing_rule_id": self.authorization.rule_id,
                    "standing_policy_sha256": self.authorization.policy_digest,
                    "standing_policy_set_sha256": self.authorization.policy_set_digest,
                }
                if self.authorization is not None
                else {}
            ),
            **({"integration_commit": self.integration_commit} if self.integration_commit else {}),
        }

    def assert_current(self, job: Job, target: ExecutionTarget, workspace: Path, base: str):
        if self.authorization is not None:
            self.authorization.assert_current()
            if self.authorization.job_id != job.id or self.authorization.target != target:
                raise RepairError("Standing authorization does not bind this candidate/job/target")
        if (
            self.job_id != job.id
            or not self.checks
            or any(item.get("passed") is not True or item.get("exit") != 0 for item in self.checks)
        ):
            raise RepairError("Missing or invalid worker-owned verification evidence")
        if self.fixture_teardown not in {"verified", "not required"}:
            raise RepairError("Required fixture teardown was not verified")
        if self.process_teardown != "verified":
            raise RepairError("Required check process teardown was not verified")
        if (
            self.profile_path.is_symlink()
            or hashlib.sha256(self.profile_path.read_bytes()).hexdigest() != self.profile_sha256
        ):
            raise RepairError("Approved repair profile changed after verification")
        if CandidateRevision.observe(target, workspace, base) != self.revision:
            raise RepairError("Candidate revision changed after worker verification")


class _CheckStop:
    def __init__(self, external):
        self.external = external
        self.expired = threading.Event()

    def is_set(self):
        return self.external.is_set() or self.expired.is_set()


def _single_line(value, limit=1024):
    if not isinstance(value, str) or len(value) > limit:
        return ""
    return value.strip()


def require_go_version(output):
    match = re.fullmatch(r"go version go(1\.(?:25|26)\.\d+) [^\s]+", _single_line(output))
    if match is None:
        raise RepairError(
            "Required Go runner version is missing or unsupported; approved lines are 1.25.x/1.26.x"
        )
    return match.group(1)


def require_jest_version(output):
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", _single_line(output))
    if match is None or int(match.group(1)) != 29:
        raise RepairError(
            "Required Jest runner version is missing or unsupported; approved line is 29.x"
        )
    return ".".join(match.groups())


def require_playwright_version(output):
    match = re.fullmatch(r"Version (1\.56\.(\d+))", _single_line(output))
    if match is None:
        raise RepairError(
            "Required Playwright runner version is missing or unsupported; "
            "approved line is 1.56.x"
        )
    return match.group(1)


def go_test_cases(output):
    """Count named Go test passes from `go test -json`; failures/skips are not proof."""
    if not isinstance(output, str):
        raise RepairError("Required Go test run returned no structured output")
    passed = 0
    for line in output.splitlines()[-100000:]:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if not isinstance(item, dict):
            continue
        action, name = item.get("Action"), item.get("Test")
        if action in {"fail", "skip"} and isinstance(name, str) and name:
            raise RepairError("Required Go check failed, skipped or was canceled")
        if action == "pass" and isinstance(name, str) and name:
            passed += 1
    if passed == 0:
        raise RepairError("Required Go check executed zero named test cases")
    return passed


def _playwright_files(value, found, depth=0):
    if depth > 32:
        raise RepairError("Required Playwright report exceeded its suite nesting bound")
    if isinstance(value, dict):
        name = value.get("file")
        if isinstance(name, str) and name:
            found.add(name)
        for key in ("suites", "specs"):
            if key in value:
                _playwright_files(value[key], found, depth + 1)
    elif isinstance(value, list):
        for item in value[:10000]:
            _playwright_files(item, found, depth + 1)


def require_playwright_pass(summary, *, root, expected_path, minimum_cases):
    if not isinstance(summary, dict) or not isinstance(summary.get("stats"), dict):
        raise RepairError("Required Playwright check returned invalid structured evidence")
    stats = summary["stats"]
    expected = stats.get("expected")
    if (
        type(expected) is not int
        or expected < minimum_cases
        or stats.get("unexpected", 0)
        or stats.get("skipped", 0)
        or stats.get("flaky", 0)
    ):
        raise RepairError(
            "Required Playwright check failed, skipped, flaked or executed too few cases"
        )
    found = set()
    _playwright_files(summary.get("suites", []), found)
    if not any(
        (Path(root) / name).resolve() == Path(expected_path).resolve()
        for name in found
        if isinstance(name, str)
    ):
        raise RepairError("Required Playwright result belongs to a different test file")
    return expected



class RepairChecks:
    """Run explicitly authorized checks after the agent stops, then bind their evidence."""

    def __init__(self, settings: Settings, *, observation=None, supervisor=None):
        self.settings = settings
        self.observation = observation
        check_mb = getattr(settings, "check_memory_mb", 4096)
        ceiling = settings.agent_memory_mb or check_mb
        self.supervisor = supervisor or Supervisor(
            settings.systemd_scope, min(ceiling, check_mb) if check_mb else 0
        )

    def run(
        self,
        job: Job,
        target: ExecutionTarget,
        profile: RepairProfile,
        workspace: Path,
        base: str,
        marker: str,
        stop,
        *,
        scope_base: str | None = None,
        database=None,
        on_start=None,
        authorization=None,
        execution_runtime=None,
    ) -> CheckedCandidate:
        parent = self.settings.state_dir / "check-evidence"
        if parent.is_symlink():
            raise RepairError("Refusing a symlinked worker verification directory")
        parent.mkdir(mode=0o700, exist_ok=True)
        out = parent / f"job-{job.id}-{uuid.uuid4().hex}"
        out.mkdir(mode=0o700)
        evidence = {
            "verified": False,
            "owner": "worker",
            "checks": [],
            "fixture_teardown": "pending" if database else "not required",
            "process_teardown": "pending",
            "artifact_directory": str(out),
        }
        secrets = self.settings.secrets + (database.secrets if database else ())
        records = evidence["checks"]
        registered_sources = []
        command_count = 0
        runner_versions = {}
        env = safe_environment()
        check_heap = max(1024, (getattr(self.settings, "check_memory_mb", 4096) or 4096) - 1024)
        env.update(
            {
                "CI": "1",
                "NODE_ENV": "test",
                "NODE_OPTIONS": f"--max-old-space-size={check_heap}",
                "npm_config_verify_deps_before_run": "false",
                "VITEST_MAX_FORKS": "1",
                "VITEST_MIN_FORKS": "1",
                "VITEST_MAX_THREADS": "1",
                "VITEST_MIN_THREADS": "1",
            }
        )
        if database:
            env = checked_environment({**env, **database.environment})
        if execution_runtime is not None:
            env.update(execution_runtime.check_environment(heap_mb=check_heap))

        def run_command(argv, record, *, capture=False, extra_env=None, cwd=None):
            nonlocal command_count
            if stop.is_set():
                raise RepairError("Worker verification canceled before its required check")
            signal = _CheckStop(stop)
            timer = threading.Timer(600, signal.expired.set)
            timer.start()
            command_count += 1
            logfile = out / f"command-{command_count}.log"
            registered_sources.append(("check_log", logfile, len(records) - 1))
            process = None
            command_env = {**env, **extra_env} if extra_env else env

            def started(child):
                nonlocal process
                process = child
                if on_start:
                    on_start(child)
                if self.observation:
                    self.observation.process_started(job.id, "worker_checks")

            try:
                result = self.supervisor.run(
                    argv,
                    cwd=cwd or workspace,
                    env=command_env,
                    marker=marker,
                    stop=signal,
                    log_path=logfile,
                    log_limit=self.settings.log_max_bytes,
                    secrets=secrets,
                    on_start=started,
                    on_output=(lambda _data: self.observation.process_output(job.id))
                    if self.observation
                    else None,
                )
                record.update(
                    {
                        "exit": result.returncode,
                        "peak_memory_mb": result.peak_mb,
                        "canceled": result.cancelled,
                    }
                )
                log.info(
                    "Worker check job=%s exit=%s peak_memory_mb=%s canceled=%s",
                    job.id,
                    result.returncode,
                    result.peak_mb,
                    result.cancelled,
                )
                if execution_runtime is not None:
                    execution_runtime.verify()
                if signal.expired.is_set() or result.cancelled:
                    raise RepairError("Required worker check timed out or was canceled")
                return result if capture else result.returncode
            finally:
                timer.cancel()
                try:
                    self.supervisor.cleanup(marker, process)
                    record["process_teardown"] = "verified"
                    evidence["process_teardown"] = "verified"
                except Exception as exc:
                    evidence["process_teardown"] = "not verified"
                    raise RepairError(
                        "Worker check process teardown could not be verified"
                    ) from exc
                finally:
                    if on_start:
                        on_start(None)

        try:
            if authorization is not None:
                authorization.assert_current()
                if authorization.job_id != job.id or authorization.target != target:
                    raise RepairError("Standing verification authorization differs from job/target")
            revision = CandidateRevision.observe(target, workspace, base)
            evidence.update(asdict(revision))
            scope_from = scope_base or base
            if (
                authorization is not None
                and authorization.supplemental is not None
                and scope_from != base
            ):
                handoff = authorization.supplemental.handoff
                if (
                    handoff is None
                    or not handoff.integration
                    or git(workspace, "rev-parse", f"{scope_from}^{{tree}}", env=env)
                    != handoff.expected_tree
                ):
                    raise RepairError("Supplemental scope base has no bound reviewed integration")
            # Pushing publishes reachable history, not only the final net tree diff.
            # Commits before scope_from are the reviewed candidate/verified integration and are
            # bound by hash/tree above; everything reachable from a published target branch is
            # already deployed, so it is not re-litigated here.
            commits = git(
                workspace,
                "rev-list",
                "--reverse",
                f"{scope_from}..{revision.commit}",
                env=safe_environment(),
            ).splitlines()
            scoped_commits = set(commits)
            if authorization is not None and scope_from != base:
                # A supplemental handoff can narrow the agent-work range, never the
                # standing authority for all newly reachable published history.
                commits = git(
                    workspace,
                    "rev-list",
                    "--reverse",
                    f"{base}..{revision.commit}",
                    env=safe_environment(),
                ).splitlines()
            evidence["checked_history_commits"] = commits
            for commit in commits:
                names = git(
                    workspace,
                    "diff-tree",
                    "--root",
                    "--no-commit-id",
                    "--name-only",
                    "--no-renames",
                    "-r",
                    "-m",
                    "-z",
                    commit,
                    env=safe_environment(),
                    strip=False,
                ).split("\0")
                for name in filter(None, names):
                    relative_path(name)
                    if not any(fnmatchcase(name, value) for value in profile.allowed_changes):
                        raise RepairError(
                            "Candidate history exceeds the approved changed-file scope"
                        )
                    if (
                        authorization is not None
                        and authorization.supplemental is not None
                        and commit in scoped_commits
                        and not any(
                            fnmatchcase(name, value)
                            for value in authorization.supplemental.allowed_changes
                        )
                    ):
                        raise RepairError("Candidate history exceeds supplemental approved scope")
                    if prohibited_candidate_path(name):
                        raise RepairError(
                            "Candidate history contains a prohibited Docker/CI/environment file"
                        )
            if scope_from != base:
                evidence["integration_commit"] = scope_from
            changed = git(
                workspace,
                "diff",
                "--name-only",
                "--no-renames",
                "-z",
                scope_from,
                revision.commit,
                env=safe_environment(),
                strip=False,
            ).split("\0")
            for name in filter(None, changed):
                relative_path(name)
                if not any(fnmatchcase(name, pattern) for pattern in profile.allowed_changes):
                    raise RepairError("Candidate changes exceed the operator-approved repair scope")
                if (
                    authorization is not None
                    and authorization.supplemental is not None
                    and not any(
                        fnmatchcase(name, value)
                        for value in authorization.supplemental.allowed_changes
                    )
                ):
                    raise RepairError("Candidate changes exceed supplemental approved scope")
                if prohibited_candidate_path(name):
                    raise RepairError("Docker/CI/environment files cannot be repair publication")
            if profile.needs_postgres and database is None:
                raise RepairError("Required PostgreSQL test capability is unavailable")
            if database:
                record = {"kind": "migration", "passed": False, "exit": None}
                records.append(record)
                if run_command(["pnpm", "migrate"], record):
                    raise RepairError("Required migration failed; no tests certified")
                record["passed"] = True
            not_required = []
            changed_names = {name for name in changed if name}
            for index, check in enumerate(profile.checks, 1):
                if not check_required(check, changed_names):
                    not_required.append(
                        {
                            "kind": check.kind,
                            "path": check.path,
                            "reason": "not required by changed files",
                        }
                    )
                    continue
                path = (workspace / check.path).resolve()
                present = path.is_dir() if check.kind in GO_KINDS else path.is_file()
                if not path.is_relative_to(workspace.resolve()) or not present:
                    raise RepairError(
                        "Required test file is missing or outside the authorized clone"
                    )
                report = out / f"vitest-{index}.json"
                record = {**asdict(check), "passed": False, "exit": None}
                records.append(record)
                result_path = (
                    out / f"browser-{index}" / "playwright.json"
                    if check.kind == "browser"
                    else out / f"e2e-{index}" / "playwright.json"
                    if check.kind == "e2e"
                    else out / f"{check.kind}-{index}.json"
                    if check.kind in GO_KINDS | {"jest", "playwright"}
                    else report
                )
                registered_sources.append(("check_result", result_path, len(records) - 1))
                if check.kind == "e2e":
                    config_path = (workspace / "apps/web/e2e/playwright.config.ts").resolve()
                    if (
                        not config_path.is_relative_to(workspace.resolve())
                        or not config_path.is_file()
                    ):
                        raise RepairError(
                            "Required Playwright e2e config "
                            "apps/web/e2e/playwright.config.ts is missing"
                        )
                    version_command = (
                        "pnpm",
                        "--filter",
                        "@banter/web",
                        "exec",
                        "playwright",
                        "--version",
                    )
                    if version_command not in runner_versions:
                        probe = run_command(list(version_command), record, capture=True)
                        output = getattr(probe, "output", "")
                        if probe.returncode or _last_line(output) != "Version 1.52.0":
                            raise RepairError(
                                "Required Playwright runner version is missing or unsupported; "
                                "approved helper pin is 1.52.0"
                            )
                        runner_versions[version_command] = "1.52.0"
                    record["runner_version"] = runner_versions[version_command]
                    e2e_report = out / f"e2e-{index}" / "playwright.json"
                    e2e_results = out / f"e2e-{index}" / "results"
                    e2e_results.mkdir(parents=True, mode=0o700, exist_ok=True)
                    spec_rel = path.relative_to(workspace.resolve() / "apps/web")
                    code = run_command(
                        [
                            "pnpm",
                            "--filter",
                            "@banter/web",
                            "exec",
                            "playwright",
                            "test",
                            "--config=e2e/playwright.config.ts",
                            "--reporter=json",
                            f"--output={e2e_results}",
                            "./" + str(spec_rel),
                        ],
                        record,
                        extra_env={
                            "PLAYWRIGHT_JSON_OUTPUT_NAME": str(e2e_report),
                            "PLAYWRIGHT_LOCAL_WORKERS": "1",
                            "PLAYWRIGHT_SKIP_BROWSER_GC": "1",
                        },
                    )
                    if (
                        code
                        or e2e_report.is_symlink()
                        or not e2e_report.is_file()
                        or e2e_report.stat().st_size > 4 * 1024 * 1024
                    ):
                        raise RepairError(
                            "Required Playwright e2e check failed; private diagnostics retained"
                        )
                    content = redact(e2e_report.read_text(), secrets)
                    e2e_report.write_text(content)
                    e2e_report.chmod(0o600)
                    count = require_browser_pass(
                        json.loads(content),
                        root=(workspace / "apps/web/e2e").resolve(),
                        expected_path=path,
                        minimum_cases=check.minimum_cases,
                    )
                    record.update({"passed": True, "executed_cases": count})
                    continue
                if check.kind in GO_KINDS:
                    base_command = (
                        execution_runtime.toolchain_command(check)
                        if execution_runtime is not None
                        else ["go"]
                    )
                    version_command = (*base_command, "version")
                    if version_command not in runner_versions:
                        probe = run_command(list(version_command), record, capture=True)
                        if probe.returncode:
                            raise RepairError("Required Go runner is unavailable")
                        runner_versions[version_command] = require_go_version(
                            getattr(probe, "output", "")
                        )
                    record["runner_version"] = runner_versions[version_command]
                    selected = ["./..."]
                    check_cwd = workspace / check.path if check.path != "." else workspace
                    if check.kind == "go-test":
                        probe = run_command(
                            [*base_command, "test", "-json", *selected],
                            record,
                            capture=True,
                            cwd=check_cwd,
                        )
                        output = getattr(probe, "output", "")
                        result_path.touch(mode=0o600)
                        result_path.write_text(redact(str(output), secrets))
                        if probe.returncode:
                            raise RepairError(
                                "Required Go test check failed; diagnostics retained"
                            )
                        count = go_test_cases(output)
                        if count < check.minimum_cases:
                            raise RepairError(
                                "Required Go test check executed too few named cases"
                            )
                        record.update({"passed": True, "executed_cases": count})
                    else:
                        command = "vet" if check.kind == "go-vet" else "build"
                        build_argv = [*base_command, command]
                        if command == "build":
                            build_dir = out / f"go-build-{index}"
                            build_dir.mkdir(mode=0o700, exist_ok=True)
                            build_argv.extend(["-o", str(build_dir) + "/"])
                        probe = run_command(
                            [*build_argv, *selected],
                            record,
                            capture=command == "build",
                            cwd=check_cwd,
                        )
                        code = probe.returncode if command == "build" else probe
                        if (
                            code
                            and command == "build"
                            and "no main packages to build" in getattr(probe, "output", "")
                        ):
                            # A library-only module cannot use -o; building without it
                            # writes no executable when no main package exists.
                            code = run_command(
                                [*base_command, command, *selected],
                                record,
                                cwd=check_cwd,
                            )
                        result_path.touch(mode=0o600)
                        result_path.write_text(f'{{"go": "{command}", "exit": {code}}}\n')
                        if code:
                            raise RepairError(
                                f"Required Go {command} check failed; diagnostics retained"
                            )
                        record.update({"passed": True, "executed_cases": 1})
                    continue
                node_cwd, cli_path = workspace, "./" + check.path
                if execution_runtime is not None and check.kind in {"jest", "playwright"}:
                    directory = execution_runtime.toolchain_directory("node")
                    if directory:
                        node_cwd = workspace / directory
                        try:
                            cli_path = (
                                "./"
                                + PurePosixPath(check.path).relative_to(directory).as_posix()
                            )
                        except ValueError:
                            raise RepairError(
                                "Required Node check is outside the prepared project directory"
                            ) from None
                if check.kind == "jest":
                    base_command = (
                        execution_runtime.toolchain_command(check)
                        if execution_runtime is not None
                        else ["npm", "exec", "--no", "--", "jest"]
                    )
                    version_command = (*base_command, "--version")
                    if version_command not in runner_versions:
                        probe = run_command(list(version_command), record, capture=True)
                        if probe.returncode:
                            raise RepairError("Required Jest runner is unavailable")
                        runner_versions[version_command] = require_jest_version(
                            getattr(probe, "output", "")
                        )
                    record["runner_version"] = runner_versions[version_command]
                    code = run_command(
                        [
                            *base_command,
                            "--ci",
                            "--runTestsByPath",
                            cli_path,
                            "--json",
                            "--outputFile",
                            str(result_path),
                        ],
                        record,
                        cwd=node_cwd,
                    )
                    if (
                        code
                        or not result_path.is_file()
                        or result_path.stat().st_size > 4 * 1024 * 1024
                    ):
                        raise RepairError("Required Jest check has no bounded structured result")
                    content = redact(result_path.read_text(), secrets)
                    result_path.write_text(content)
                    data = json.loads(content)
                    count = require_pass(
                        data, expected_path=path, minimum_cases=check.minimum_cases
                    )
                    record.update({"passed": True, "executed_cases": count})
                    continue
                if check.kind == "playwright":
                    base_command = (
                        execution_runtime.toolchain_command(check)
                        if execution_runtime is not None
                        else ["npx", "playwright"]
                    )
                    version_command = (*base_command, "--version")
                    if version_command not in runner_versions:
                        probe = run_command(list(version_command), record, capture=True)
                        if probe.returncode:
                            raise RepairError("Required Playwright runner is unavailable")
                        runner_versions[version_command] = require_playwright_version(
                            getattr(probe, "output", "")
                        )
                    record["runner_version"] = runner_versions[version_command]
                    probe = run_command(
                        [
                            *base_command,
                            "test",
                            cli_path,
                            "--workers=1",
                            "--reporter=json",
                        ],
                        record,
                        capture=True,
                        cwd=node_cwd,
                    )
                    output = getattr(probe, "output", "")
                    result_path.touch(mode=0o600)
                    result_path.write_text(redact(str(output), secrets))
                    if probe.returncode:
                        raise RepairError(
                            "Required Playwright check failed; diagnostics retained"
                        )
                    count = require_playwright_pass(
                        json.loads(result_path.read_text()),
                        root=node_cwd,
                        expected_path=path,
                        minimum_cases=check.minimum_cases,
                    )
                    record.update({"passed": True, "executed_cases": count})
                    continue
                if check.kind == "browser":
                    version_command = (
                        "pnpm",
                        "--filter",
                        "@banter/web",
                        "exec",
                        "playwright",
                        "--version",
                    )
                    if version_command not in runner_versions:
                        probe = run_command(list(version_command), record, capture=True)
                        output = getattr(probe, "output", "")
                        if probe.returncode or _last_line(output) != "Version 1.52.0":
                            raise RepairError(
                                "Required Playwright runner version is missing or unsupported; "
                                "approved helper pin is 1.52.0"
                            )
                        runner_versions[version_command] = "1.52.0"
                    record["runner_version"] = runner_versions[version_command]
                    browser_report = out / f"browser-{index}" / "playwright.json"
                    code = run_command(
                        [
                            sys.executable,
                            str(Path(__file__).with_name("test_browser_runner.py")),
                            "--report",
                            str(browser_report),
                            "--minimum-cases",
                            str(check.minimum_cases),
                            check.path,
                        ],
                        record,
                    )
                    if (
                        code
                        or not browser_report.is_file()
                        or browser_report.stat().st_size > 4 * 1024 * 1024
                    ):
                        raise RepairError(
                            "Required native browser check failed; private diagnostics retained"
                        )
                    count = require_browser_pass(
                        json.loads(browser_report.read_text()),
                        root=workspace.resolve(),
                        expected_path=path,
                        minimum_cases=check.minimum_cases,
                    )
                    receipt = browser_report.parent / "browser-summary.json"
                    data = json.loads(receipt.read_text())
                    if data.get("verified") is not True or data.get("api_teardown") != "verified":
                        raise RepairError("Native browser/API fixture teardown was not verified")
                    record.update(
                        {
                            "passed": True,
                            "executed_cases": count,
                            "fixture_auth": data["fixture_auth"],
                            "api_teardown": data["api_teardown"],
                            "provider_delivery": data["provider_delivery"],
                        }
                    )
                    continue
                prefix = (
                    [*execution_runtime.unit_command(check), "run", "./" + check.path]
                    if execution_runtime is not None
                    else ["pnpm", "exec", "vitest", "run", "./" + check.path]
                )
                if check.kind == "web-unit":
                    local = path.relative_to(workspace.resolve() / "apps/web")
                    prefix = [
                        "pnpm",
                        "--filter",
                        "@banter/web",
                        "exec",
                        "vitest",
                        "run",
                        "./" + str(local),
                    ]
                version_command = (*prefix[:-2], "--version")
                if version_command not in runner_versions:
                    probe = run_command(list(version_command), record, capture=True)
                    last_line = _last_line(getattr(probe, "output", ""))
                    version = (
                        re.match(r"^vitest/(3\.2\.\d+)(?:\s|$)", last_line)
                        if last_line is not None
                        else None
                    )
                    if probe.returncode or version is None:
                        raise RepairError(
                            "Required Vitest runner version is missing or unsupported; "
                            "supported CLI line is 3.2.x"
                        )
                    runner_versions[version_command] = version.group(1)
                record["runner_version"] = runner_versions[version_command]
                code = run_command(
                    [
                        *prefix,
                        *(
                            ["--poolOptions.forks.singleFork"]
                            if execution_runtime is not None
                            else []
                        ),
                        "--pool=forks",
                        "--no-file-parallelism",
                        "--maxWorkers=1",
                        "--minWorkers=1",
                        "--reporter=json",
                        "--outputFile=" + str(report),
                    ],
                    record,
                )
                if (
                    report.is_symlink()
                    or not report.is_file()
                    or report.stat().st_size > 4 * 1024 * 1024
                ):
                    raise RepairError("Required check has no bounded structured result")
                content = redact(report.read_text(), secrets)
                report.write_text(content)
                report.chmod(0o600)
                data = json.loads(content)
                if code:
                    raise RepairError(
                        "Required worker check exited unsuccessfully; diagnostics retained"
                    )
                count = require_pass(data, expected_path=path, minimum_cases=check.minimum_cases)
                record.update({"passed": True, "executed_cases": count})
            if not_required:
                evidence["not_required_checks"] = not_required
            if database:
                database.close()
                evidence["fixture_teardown"] = "verified"
            checked = CheckedCandidate(
                job.id,
                revision,
                profile.path,
                profile.digest,
                tuple(records),
                evidence["fixture_teardown"],
                evidence.get("integration_commit", ""),
                authorization,
                evidence["process_teardown"],
            )
            checked.assert_current(job, target, workspace, base)
            evidence["local_checks_passed"] = True
            if profile.human_gates:
                evidence["acceptance_blockers"] = [
                    summary_text(value, 800, secrets) for value in profile.human_gates
                ]
                raise RepairError(
                    "Mandatory human acceptance evidence is unavailable; publication blocked"
                )
            if stop.is_set():
                raise RepairError("Canceled after verification; publication remains blocked")
            evidence.update(checked.evidence)
            return checked
        except Exception as exc:
            evidence["reason"] = summary_text(str(exc), 1500, secrets)
            raise RepairError(evidence["reason"], evidence) from exc
        finally:
            retained_secrets = list(secrets)
            for registry in out.glob("browser-*/browser-secrets.jsonl"):
                if self.observation:
                    self.observation.register_private_file(job.id, registry)
                if not registry.is_symlink() and registry.stat().st_size <= 4 * 1024 * 1024:
                    for line in registry.read_text().splitlines():
                        try:
                            value = json.loads(line)
                            if isinstance(value, str):
                                retained_secrets.append(value)
                        except ValueError:
                            continue
            # Cancellation can bypass the success-path parser. Sanitize owned files regardless.
            for report in out.rglob("*.json"):
                if report.is_symlink() or not report.is_file():
                    continue
                if report.stat().st_size > 4 * 1024 * 1024:
                    report.write_text('{"error":"oversized raw reporter rejected"}')
                else:
                    report.write_text(redact(report.read_text(), tuple(retained_secrets)))
                report.chmod(0o600)
            if database and not database.closed:
                try:
                    database.close()
                    evidence["fixture_teardown"] = "verified"
                except Exception as exc:
                    evidence["fixture_teardown"] = "not verified"
                    evidence["cleanup_error"] = summary_text(str(exc), 1500, secrets)
            receipt = out / "summary.json"
            receipt.touch(mode=0o600)
            receipt.write_text(json.dumps(evidence, indent=2))
            if self.observation:
                # Register only producer-selected roles after credential discovery and
                # sanitization, including on cancellation/failure. Never scan arbitrary
                # files in a workspace or publish internal summaries/credential registries.
                for role, path, check_index in registered_sources:
                    try:
                        self.observation.register_file(
                            job.id,
                            role,
                            path,
                            display_name=(
                                f"Required check {check_index + 1} {role.replace('_', ' ')}"
                            ),
                            check_index=check_index,
                            secrets=tuple(retained_secrets),
                        )
                        if (
                            role == "check_result"
                            and path.name == "playwright.json"
                            and path.is_file()
                        ):
                            self._screenshots(job.id, path, check_index, tuple(retained_secrets))
                    except (OSError, RuntimeError):
                        log.warning("Selected check evidence was withheld for job %s", job.id)
                self.observation.register_private_file(job.id, receipt)

    def _screenshots(self, job_id, report, check_index, secrets):
        if report.is_symlink() or report.stat().st_size > 4 * 1024 * 1024:
            return
        try:
            data = json.loads(report.read_text())
        except (ValueError, OSError):
            return
        pending, inspected = [data], 0
        while pending and inspected < 10000:
            item = pending.pop()
            inspected += 1
            if isinstance(item, dict):
                if item.get("contentType") == "image/png" and isinstance(item.get("path"), str):
                    path = Path(item["path"])
                    if not path.is_absolute():
                        path = report.parent / path
                    try:
                        self.observation.register_file(
                            job_id,
                            "browser_failure_screenshot",
                            path,
                            display_name="Browser failure screenshot",
                            check_index=check_index,
                            secrets=secrets,
                        )
                    except (OSError, RuntimeError):
                        pass  # An arbitrary attachment path never becomes downloadable.
                pending.extend(item.values())
            elif isinstance(item, list):
                pending.extend(item[:1000])
