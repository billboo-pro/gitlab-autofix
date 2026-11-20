"""Metadata-only evidence from owned source-stage fixtures, never operational state."""

import hashlib
import json
import os
import re
import sqlite3
from pathlib import Path

import pytest

TARGET_FIELDS = {
    "project_id",
    "mr_iid",
    "kind",
    "branch",
    "target_branch",
    "source_sha",
    "base_branch_sha",
    "source_branch_exists",
    "pipeline_status",
    "pipeline_current",
}
CHECK_FIELDS = {
    "kind",
    "path",
    "minimum_cases",
    "create",
    "passed",
    "exit",
    "executed_cases",
    "runner_version",
    "process_teardown",
    "canceled",
}
VERIFICATION_FIELDS = {
    "verified",
    "job_id",
    "project_id",
    "mr_iid",
    "branch",
    "base",
    "commit",
    "tree",
    "diff_sha256",
    "repair_profile_sha256",
    "standing_policy_id",
    "standing_rule_id",
    "standing_policy_sha256",
    "standing_policy_set_sha256",
    "fixture_teardown",
    "process_teardown",
    "local_checks_passed",
    "integration_commit",
}


def selected(data, fields):
    return (
        {key: value for key, value in data.items() if key in fields}
        if isinstance(data, dict)
        else {}
    )


class SourceStageEvidence:
    def __init__(self, root: Path, directory: Path, temporary: Path, selections, stage="G2"):
        self.root = root
        self.directory = directory
        self.temporary = temporary
        self.selections = selections
        self.stage = stage
        self.cases = {}
        self.errors = []
        paths = set((root / "src/autofix").rglob("*.py"))
        paths.update((root / "src/autofix").glob("*.cjs"))
        paths.update((root / "prompts").glob("*.md"))
        paths.update(root / name.split("::")[0] for name in selections)
        paths.update(
            root / name
            for name in (
                "pyproject.toml",
                "uv.lock",
                "GLOSSARY.md",
                "scripts/test_source_stage.py",
                "scripts/source_stage_evidence.py",
                "scripts/validate_monitoring_contract.py",
                "tests/conftest.py",
                "tests/automation_helpers.py",
                "tests/general_automation_helpers.py",
                "tests/test_test_databases.py",
                "docs/standing-automation-policy-v1.schema.json",
                "docs/v2-monitoring-openapi.json",
                "docs/live-readiness-g2-spec.md",
                "docs/live-readiness-execution-plan.md",
            )
        )
        if stage in {"G3", "G4", "G5", "G6MR"}:
            paths.update(
                root / name
                for name in (
                    "docs/live-readiness-g3-spec.md",
                    "docs/emergency-stop-recovery.md",
                    "docs/monitoring-setup.md",
                    "deploy/gitlab-autofix.service.in",
                    "tests/monitoring_helpers.py",
                    "tests/test_monitoring_storage.py",
                    "docs/live-readiness-g4-spec.md",
                    "scripts/rehearse_state.py",
                    "src/autofix/state_snapshot.py",
                    "src/autofix/state_rehearsal.py",
                    "docs/live-readiness-g5-spec.md",
                    "scripts/release_manifest.py",
                    "src/autofix/release_manifest.py",
                    "src/autofix/release_artifacts.py",
                    "src/autofix/release.py",
                    "release/release.json",
                )
            )
        if stage == "G6MR":
            paths.update(
                root / name
                for name in (
                    "docs/live-readiness-g6-5-mr-only-plan.md",
                    "docs/mr-only-activation-evidence.md",
                    "tests/test_release_artifacts.py",
                    "tests/test_mr_only_admission.py",
                    "tests/test_mr_release_qualification.py",
                    "tests/test_owned_merge_requests.py",
                    "tests/test_pipeline_switch.py",
                    "docs/live-readiness-g6-5-pipeline-switch-evidence.md",
                )
            )
        paths.update(
            path for path in (root / "tests/fixtures").glob("*") if path.suffix in {".json", ".sql"}
        )
        self.source = {}
        for path in sorted(paths):
            if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(root):
                raise RuntimeError(
                    "Source evidence requires existing repository-owned regular files"
                )
            self.source[path.relative_to(root).as_posix()] = hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
        self.source_digest = hashlib.sha256(
            json.dumps(self.source, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    def owned(self, path):
        return isinstance(path, Path) and path.resolve().is_relative_to(self.temporary)

    def capture(self, item):
        settings = item.funcargs.get("settings")
        store = item.funcargs.get("store")
        result = {"policy_files": [], "jobs": [], "worker_summaries": [], "git_refs": []}
        temporary_case = item.funcargs.get("tmp_path")
        if self.owned(temporary_case):
            heads = [*temporary_case.glob("*/HEAD"), *temporary_case.glob("*/.git/HEAD")]
            for head in sorted(heads):
                if head.is_symlink() or not self.owned(head) or head.stat().st_size > 512:
                    continue
                git_dir = head.parent
                refs = {}
                for ref in sorted((git_dir / "refs/heads").rglob("*")):
                    if (
                        not ref.is_file()
                        or ref.is_symlink()
                        or not self.owned(ref)
                        or ref.stat().st_size > 128
                    ):
                        continue
                    value = ref.read_text().strip()
                    if re.fullmatch(r"[a-f0-9]{40}", value):
                        refs[ref.relative_to(git_dir).as_posix()] = value
                packed = git_dir / "packed-refs"
                if (
                    packed.is_file()
                    and not packed.is_symlink()
                    and self.owned(packed)
                    and packed.stat().st_size <= 65536
                ):
                    for line in packed.read_text().splitlines():
                        parts = line.split()
                        if (
                            len(parts) == 2
                            and re.fullmatch(r"[a-f0-9]{40}", parts[0])
                            and parts[1].startswith("refs/heads/")
                        ):
                            refs.setdefault(parts[1], parts[0])
                result["git_refs"].append(
                    {
                        "fixture": git_dir.relative_to(temporary_case).as_posix(),
                        "head": head.read_text().strip(),
                        "refs": refs,
                    }
                )
        if settings is None or not self.owned(settings.state_dir):
            result["binding_scope"] = "no state fixture; source/interface assertions only"
            return result
        from autofix.automation import configuration_digest

        result["fixture_config_digest"] = configuration_digest(settings)
        result["configured_projects"] = sorted(settings.projects)
        for name in ("automation-policies", "repair-profiles"):
            parent = settings.state_dir / name
            if parent.is_symlink():
                result["policy_files"].append({"directory": name, "observation": "symlink refused"})
                continue
            for path in sorted(parent.glob("*.json")):
                if path.is_symlink() or not self.owned(path) or path.stat().st_size > 65536:
                    result["policy_files"].append(
                        {"directory": name, "observation": "unsafe fixture file"}
                    )
                    continue
                body = path.read_bytes()
                result["policy_files"].append(
                    {"directory": name, "sha256": hashlib.sha256(body).hexdigest()}
                )
        if store is not None and self.owned(store.path):
            try:
                result["runtime_binding"] = store.automation.snapshot()
                status = store.status(limit=100)
                result["attempts"] = status["attempts"]
                result["claimed_pipeline_count"] = status["claimed_pipelines"]
                for job in status["jobs"]:
                    report = job["result"]
                    publication = report.get("publication", {})
                    result["jobs"].append(
                        {
                            "job_id": job["id"],
                            "outcome": job["status"],
                            "target": selected(report.get("execution_target"), TARGET_FIELDS),
                            "standing_authorization": selected(
                                report.get("standing_authorization"),
                                {
                                    "policy_id",
                                    "rule_id",
                                    "policy_sha256",
                                    "policy_set_sha256",
                                },
                            ),
                            "verification": selected(
                                report.get("worker_verification"), VERIFICATION_FIELDS
                            ),
                            "checks": [
                                selected(check, CHECK_FIELDS)
                                for check in report.get("worker_verification", {}).get("checks", [])
                            ],
                            "publication": selected(
                                publication, {"verified", "owner", "branch", "commit"}
                            ),
                            "push": selected(
                                publication.get("push"),
                                {"verified", "local_commit", "remote_commit"},
                            ),
                            "merge_request": selected(
                                publication.get("merge_request"), {"verified", "iid", "state"}
                            ),
                        }
                    )
            except (RuntimeError, KeyError, TypeError, sqlite3.Error):
                result["runtime_binding"] = {
                    "observation": "incompatible or deliberately damaged fixture"
                }
            if self.stage in {"G3", "G4"}:
                from autofix.security_audit import KINDS

                try:
                    with store.snapshot() as connection:
                        state = connection.execute(
                            "SELECT retention_days,gap_count FROM security_audit_state "
                            "WHERE singleton=1"
                        ).fetchone()
                        result["audit_metadata"] = {
                            "retention_days": state[0],
                            "missing_evidence_count": state[1],
                            "records": connection.execute(
                                "SELECT COUNT(*) FROM security_audit_events"
                            ).fetchone()[0],
                            "poll_windows": connection.execute(
                                "SELECT COUNT(*) FROM security_audit_events "
                                "WHERE window_started IS NOT NULL"
                            ).fetchone()[0],
                            "event_counts": [
                                dict(row)
                                for row in connection.execute(
                                    "SELECT kind,outcome,COUNT(*) AS records,"
                                    "SUM(count) AS observations FROM security_audit_events "
                                    "GROUP BY kind,outcome ORDER BY kind,outcome"
                                )
                                if row["kind"] in KINDS
                                and row["outcome"]
                                in {"allowed", "refused", "pending", "replayed", "interrupted"}
                            ],
                            "accounts": connection.execute(
                                "SELECT COUNT(*) FROM dashboard_accounts"
                            ).fetchone()[0],
                            "enabled_accounts": connection.execute(
                                "SELECT COUNT(*) FROM dashboard_accounts WHERE enabled=1"
                            ).fetchone()[0],
                            "sessions": connection.execute(
                                "SELECT COUNT(*) FROM browser_sessions"
                            ).fetchone()[0],
                        }
                except sqlite3.Error:
                    result["audit_metadata"] = {
                        "observation": "deliberately incompatible synthetic schema"
                    }
        parent = settings.state_dir / "check-evidence"
        if not parent.is_symlink():
            for path in sorted(parent.glob("job-*/summary.json")):
                if (
                    not self.owned(path)
                    or path.is_symlink()
                    or path.stat().st_size > 4 * 1024 * 1024
                ):
                    continue
                data = json.loads(path.read_text())
                result["worker_summaries"].append(
                    {
                        **selected(data, VERIFICATION_FIELDS),
                        "checks": [
                            selected(check, CHECK_FIELDS) for check in data.get("checks", [])
                        ],
                    }
                )
        result["binding_scope"] = "owned synthetic fixture metadata; not operational qualification"
        return result

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_makereport(self, item, call):
        outcome = yield
        report = outcome.get_result()
        case = self.cases.setdefault(
            item.nodeid,
            {
                "case_id": item.nodeid,
                "expected_behavior": item.originalname or item.name,
                "source_digest": self.source_digest,
                "resources": (
                    "owned temporary SQLite/content and fake transport; no native capability"
                    if self.stage in {"G3", "G6MR"}
                    else "owned temporary state/Git, fake dependencies; no live capability"
                ),
                "phases": {},
            },
        )
        case["phases"][report.when] = {
            "outcome": report.outcome,
            "duration_seconds": report.duration,
        }
        if report.when == "call":
            try:
                case["bindings"] = self.capture(item)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError):
                self.errors.append(item.nodeid)
                case["binding_error"] = (
                    "owned fixture metadata capture incomplete; no raw diagnostics copied"
                )

    def finish(self, exit_status, *, temporary_removed):
        changed = [
            name
            for name, digest in self.source.items()
            if hashlib.sha256((self.root / name).read_bytes()).hexdigest() != digest
        ]
        data = {
            "stage": f"{self.stage} source-only final run; not a release or activation",
            "selections": self.selections,
            "pytest_exit_status": int(exit_status),
            "source_digest": self.source_digest,
            "source_sha256": self.source,
            "changed_source_paths": changed,
            "binding_errors": self.errors,
            "local_fixture_owner_uid": os.getuid(),
            "owned_temporary_root_removed": temporary_removed,
            "reviewer_status": "owner review pending",
            "cases": list(self.cases.values()),
        }
        path = self.directory / "case-ledger.json"
        with path.open("x") as out:
            json.dump(data, out, sort_keys=True, indent=2)
        path.chmod(0o600)
        if changed or self.errors or not temporary_removed:
            raise RuntimeError("Source-stage evidence binding or cleanup is incomplete")
