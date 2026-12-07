"""Owner-reviewed, artifact-bound MR-only readiness. No network, migration or enable write."""

import hashlib
import json
import math
import os
import re
import stat
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath

from autofix.automation import ActivationGrant, AutomationError, configuration_digest
from autofix.automation_policies import StandingAutomationPolicies
from autofix.model_selection import selection_policy, validate_selection_policy
from autofix.models import Identity
from autofix.monitoring_types import APIError
from autofix.release_artifacts import ArtifactError, inspect_packaged_pair, verify_installed_backend
from autofix.release_manifest import ManifestError, ReleaseManifest, release_configuration
from autofix.repair_checks import RepairError
from autofix.store import Store
from autofix.verification_runtimes import VerificationRuntimeError, VerificationRuntimes

REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
SHA = re.compile(r"[a-f0-9]{40}$")
HASH = re.compile(r"[a-f0-9]{64}$")


def refused(code="qualification_required"):
    return AutomationError(code, "MR-only release qualification is missing, stale or unsupported")


def private_json(path):
    path = Path(path)
    try:
        info = path.lstat()
        parent = path.parent.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
            or info.st_nlink != 1
            or info.st_size > 256 * 1024
            or not stat.S_ISDIR(parent.st_mode)
            or parent.st_uid != os.getuid()
            or parent.st_mode & 0o077
        ):
            raise refused("unsafe_qualification_evidence")
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(descriptor, "rb") as source:
            content = source.read(256 * 1024 + 1)
        if len(content) > 256 * 1024:
            raise refused("unsafe_qualification_evidence")

        def unique(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("Duplicate evidence field")
                result[key] = value
            return result

        value = json.loads(content, object_pairs_hook=unique)
        if not isinstance(value, dict):
            raise refused("invalid_qualification_evidence")
        return value, hashlib.sha256(content).hexdigest()
    except (OSError, ValueError, TypeError, RecursionError):
        raise refused("qualification_required") from None


class MRReleaseQualification:
    def __init__(self, settings, *, package_dir=None):
        self.settings = settings
        self.package_dir = Path(package_dir) if package_dir else Path(__file__).parent

    def _manifest(self):
        if self.settings.release_manifest_file is None:
            raise refused()
        private_json(self.settings.release_manifest_file)
        try:
            manifest = ReleaseManifest.load(self.settings.release_manifest_file)
            sources = manifest.data.get("repositories")
            if not isinstance(sources, dict) or set(sources) != {"backend", "frontend"}:
                raise refused("invalid_release_manifest")
            for name, source in sources.items():
                if (
                    not isinstance(source, dict)
                    or source.get("dirty") is not False
                    or source.get("version") != manifest.data["release_id"]
                    or source.get("tag") != "v" + manifest.data["release_id"]
                    or not isinstance(source.get("commit"), str)
                    or not SHA.fullmatch(source["commit"])
                    or source.get("remote")
                    not in (
                        {"absent"}
                        if name == "frontend"
                        else {"absent", "origin_recorded_unpublished"}
                    )
                ):
                    raise refused("invalid_release_manifest")
            if (
                not isinstance(manifest.data.get("toolchain"), dict)
                or not manifest.data["toolchain"]
            ):
                raise refused("invalid_release_manifest")
            if (
                manifest.data.get("policy") != {"files": [], "absent": True}
                or not isinstance(manifest.data.get("fallback"), dict)
                or manifest.data["fallback"].get("compatible_schema") != "v3"
            ):
                raise refused("invalid_release_manifest")
            return manifest
        except ManifestError:
            raise refused("invalid_release_manifest") from None

    def _policies(self):
        if type(self.settings.user_id) is not int or self.settings.user_id < 1:
            raise refused("owner_identity_required")
        try:
            return StandingAutomationPolicies.load(
                self.settings, Identity(self.settings.user_id, "configured-owner")
            )
        except RepairError:
            raise refused("standing_policy_required") from None

    def identities(self):
        """Read-only held bootstrap; absent preparation stays held with unknown identities."""
        try:
            manifest = self._manifest()
            policies = self._policies()
            VerificationRuntimes(self.settings).validate()
            return {"release_id": manifest.sha256, "policy_digest": policies.digest}
        except (AutomationError, ValueError, OSError, VerificationRuntimeError):
            return {"release_id": None, "policy_digest": None}

    def assert_current(self, request, grant):
        if self.qualify(request) != grant:
            raise refused("qualification_changed")

    def _record(self, reference):
        if (
            not isinstance(reference, str)
            or not REFERENCE.fullmatch(reference)
            or ".." in reference
        ):
            raise refused("unsafe_evidence_reference")
        return private_json(self.settings.state_dir / "readiness" / (reference + ".json"))[0]

    def _attachment(self, descriptor, binding, kind):
        if not isinstance(descriptor, dict) or set(descriptor) != {"path", "sha256"}:
            raise refused("invalid_evidence_attachment")
        relative = descriptor["path"]
        if (
            not isinstance(relative, str)
            or len(relative) > 256
            or "\\" in relative
            or PurePosixPath(relative).is_absolute()
            or ".." in PurePosixPath(relative).parts
            or len(PurePosixPath(relative).parts) != 1
            or not isinstance(descriptor["sha256"], str)
            or not HASH.fullmatch(descriptor["sha256"])
        ):
            raise refused("unsafe_evidence_reference")
        data, digest = private_json(self.settings.state_dir / "readiness" / relative)
        if digest != descriptor["sha256"]:
            raise refused("evidence_hash_mismatch")
        self._binding(data, binding, kind)
        return data

    @staticmethod
    def _binding(data, binding, kind):
        if (
            type(data.get("format_version")) is not int
            or data["format_version"] != 1
            or data.get("kind") != kind
            or any(data.get(key) != value for key, value in binding.items())
        ):
            raise refused("evidence_identity_mismatch")

    def _assert_supported_runtime(self):
        if (
            self.settings.max_agents != 1
            or self.settings.dry_run
            or self.settings.systemd_scope != "on"
            or self.settings.agent_memory_mb != 4096
            or self.settings.vitest_workers != 1
        ):
            raise refused("unsupported_activation_mode")

    def _assert_model_selection(self, policy):
        try:
            validate_selection_policy(policy)
            Store(self.settings.db_path).model_selection.require_provider(policy["provider_digest"])
        except (APIError, RuntimeError, OSError, ValueError):
            raise refused("model_catalog_required") from None

    def _assert_packaged_pair(self, manifest):
        root = Path(self.settings.release_manifest_file).parent
        configuration = release_configuration(self.settings.monitoring_private_origin)
        if (
            manifest.data.get("configuration") != configuration
            or list(self.settings.monitoring_origins) != configuration["monitoring_origins"]
        ):
            raise refused("release_configuration_mismatch")
        if (
            not self.settings.monitoring_enabled
            or self.settings.monitoring_frontend_dir != root / "primary/frontend"
        ):
            raise refused("paired_frontend_required")
        try:
            inspect_packaged_pair(
                root / "primary",
                root / "fallback",
                release_id=manifest.data["release_id"],
                private_origin=self.settings.monitoring_private_origin or None,
            )
            wheel = next((root / "primary/backend").glob("*.whl"))
            verify_installed_backend(self.package_dir, wheel)
        except (ArtifactError, ManifestError, KeyError, StopIteration, OSError):
            raise refused("release_artifact_mismatch") from None

    def qualify(self, request):
        try:
            VerificationRuntimes(self.settings).validate()
        except VerificationRuntimeError:
            raise refused("execution_runtime_required") from None
        manifest = self._manifest()
        policies = self._policies()
        binding = {
            "release_id": manifest.sha256,
            "config_digest": configuration_digest(self.settings),
            "policy_digest": policies.digest,
            "automation_owner_id": self.settings.user_id,
            "model": self.settings.model,
            "model_selection_policy": selection_policy(self.settings),
        }
        if any(
            request.get(key) != binding[key]
            for key in ("release_id", "config_digest", "policy_digest")
        ):
            raise refused("identity_mismatch")
        self._assert_supported_runtime()
        self._assert_packaged_pair(manifest)
        ready = self._record(request.get("readiness_ref"))
        reconciled = self._record(request.get("reconciliation_ref"))
        self._binding(ready, binding, "mr-only-readiness")
        self._binding(reconciled, binding, "mr-reconciliation")
        self._assert_model_selection(binding["model_selection_policy"])
        for record in (ready, reconciled):
            if (
                record.get("approved") is not True
                or type(record.get("approved_by_uid")) is not int
                or record["approved_by_uid"] != os.getuid()
            ):
                raise refused("owner_review_required")
        if (
            reconciled.get("unresolved_effects") is not False
            or reconciled.get("historical_work_kept_held") is not True
        ):
            raise refused("reconciliation_required")
        model = self._attachment(ready.get("model_evidence"), binding, "mr-model-qualification")
        if any(
            model.get(key) is not True
            for key in (
                "metadata_verified",
                "native_verified",
                "tool_calling_verified",
                "usage_recorded",
            )
        ):
            raise refused("model_qualification_required")
        if any(
            type(model.get(key)) not in {int, float}
            or not math.isfinite(model[key])
            or model[key] <= 0
            for key in ("input_price", "output_price")
        ):
            raise refused("model_pricing_unverified")
        safety = self._attachment(ready.get("safety_evidence"), binding, "mr-safety-qualification")
        if any(
            safety.get(key) is not True
            for key in (
                "excluded_events_refused",
                "duplicate_refused",
                "hold_restart_verified",
                "manual_retry_budget_preserved",
                "cancel_verified",
                "pipeline_switch_verified",
                "off_stops_work",
                "on_does_not_resume",
            )
        ):
            raise refused("safety_qualification_required")
        coverage = policies.coverage()
        if not coverage or any(
            entry["event_classes"] != ["mr_fix"]
            or entry["target_classes"] != ["pipeline_repair"]
            or entry["human_gates"]
            or set(entry["intake_sources"]) != {"webhook", "manual"}
            for entry in coverage
        ):
            raise refused("mr_only_policy_required")
        descriptors = ready.get("cases")
        if not isinstance(descriptors, list) or len(descriptors) != len(coverage):
            raise refused("required_coverage_missing")
        cases = [
            self._attachment(value, binding, "mr-pipeline-qualification") for value in descriptors
        ]
        jobs = []
        for entry in coverage:
            matches = [
                case
                for case in cases
                if all(case.get(key) == entry[key] for key in ("project_id", "policy_id"))
                and case.get("rule_id") == entry["id"]
            ]
            if len(matches) != 1:
                raise refused("required_coverage_missing")
            case = matches[0]
            if (
                case.get("trigger_transport") != "gitlab-webhook"
                or case.get("pipeline_status_before") != "failed"
                or case.get("pipeline_status_after") != "success"
                or case.get("pipeline_current_after") is not True
                or case.get("pipeline_source_sha_after") != case.get("candidate_sha")
                or case.get("pipeline_id_before") == case.get("pipeline_id_after")
                or not isinstance(case.get("source_branch"), str)
                or not isinstance(case.get("target_branch"), str)
                or not any(
                    fnmatchcase(case["source_branch"], pattern)
                    for pattern in entry["source_branches"]
                )
                or not any(
                    fnmatchcase(case["target_branch"], pattern)
                    for pattern in entry["target_branches"]
                )
                or case["source_branch"]
                in {
                    case["target_branch"],
                    self.settings.projects[entry["project_id"]].default_branch,
                }
                or case.get("source_sha") == case.get("candidate_sha")
                or any(
                    case.get(key) is not True
                    for key in ("worker_controlled", "publication_verified", "cleanup_verified")
                )
                or any(
                    not isinstance(case.get(key), str) or not SHA.fullmatch(case[key])
                    for key in ("source_sha", "candidate_sha")
                )
                or any(
                    type(case.get(key)) is not int or case[key] < 1
                    for key in ("mr_iid", "pipeline_id_before", "pipeline_id_after")
                )
            ):
                raise refused("live_mr_qualification_required")
            checks = case.get("checks")
            if not isinstance(checks, list) or len(checks) != len(entry["checks"]):
                raise refused("required_checks_missing")
            for required in entry["checks"]:
                observed = [
                    check
                    for check in checks
                    if isinstance(check, dict)
                    and (check.get("kind"), check.get("path"))
                    == (required["kind"], required["path"])
                ]
                if len(observed) != 1 or any(
                    observed[0].get(key) != value
                    for key, value in (
                        ("revision", case["candidate_sha"]),
                        ("exit_code", 0),
                        ("skipped", 0),
                        ("passed", True),
                    )
                ):
                    raise refused("required_checks_missing")
                if (
                    type(observed[0].get("cases")) is not int
                    or observed[0]["cases"] < required["minimum_cases"]
                ):
                    raise refused("required_checks_missing")
                if (
                    observed[0].get("passed") is not True
                    or type(observed[0].get("exit_code")) is not int
                    or type(observed[0].get("skipped")) is not int
                ):
                    raise refused("required_checks_missing")
            failure_jobs = case.get("failure_jobs")
            if (
                not isinstance(failure_jobs, list)
                or not 1 <= len(failure_jobs) <= 32
                or any(
                    not isinstance(name, str)
                    or not name
                    or len(name) > 255
                    or any(ord(char) < 32 for char in name)
                    for name in failure_jobs
                )
                or len(set(failure_jobs)) != len(failure_jobs)
            ):
                raise refused("failed_job_coverage_missing")
            jobs.append(
                {
                    "project_id": entry["project_id"],
                    "policy_id": entry["policy_id"],
                    "rule_id": entry["id"],
                    "jobs": failure_jobs,
                }
            )
        grant = ActivationGrant(
            request["runtime_id"],
            binding["release_id"],
            binding["config_digest"],
            binding["policy_digest"],
            self.settings.user_id,
            tuple(sorted({entry["project_id"] for entry in coverage})),
            ("mr_fix",),
            ("webhook", "manual"),
            ("pipeline_repair",),
            worker_controlled=True,
            coverage=coverage,
            pipeline_statuses=("failed",),
            failure_jobs=tuple(jobs),
            pipeline_switch=True,
            model_selection_policy=binding["model_selection_policy"],
        )
        grant.validate(request)
        return grant


class ManualBanterQualification(MRReleaseQualification):
    """Manual-only Banter V1 grant: operator-confirmed issues and failed MRs.

    Reuses the packaged-pair/artifact/policy binding of the MR-only reader, but
    requires manual-only intake, issue delivery coverage and failed-only MR
    repair. The human gate is the authenticated Queue-fix admission action, not
    a policy acceptance gate (a non-empty ``human_gates`` list blocks publication,
    and V1 delivers after Required Checks pass). Webhook delivery is never admitted.
    """

    MANUAL_EVENTS = frozenset({"mr_fix", "issue_fix"})
    MANUAL_TARGETS = frozenset({"pipeline_repair", "issue_new", "issue_existing"})

    def _assert_supported_runtime(self):
        if (
            not 1 <= self.settings.max_agents <= 2
            or self.settings.dry_run
            or self.settings.systemd_scope != "on"
            or self.settings.agent_memory_mb != 4096
            or self.settings.vitest_workers != 1
        ):
            raise refused("unsupported_activation_mode")

    def qualify(self, request):
        try:
            VerificationRuntimes(self.settings).validate()
        except VerificationRuntimeError:
            raise refused("execution_runtime_required") from None
        manifest = self._manifest()
        policies = self._policies()
        binding = {
            "release_id": manifest.sha256,
            "config_digest": configuration_digest(self.settings),
            "policy_digest": policies.digest,
            "automation_owner_id": self.settings.user_id,
            "model": self.settings.model,
            "model_selection_policy": selection_policy(self.settings),
        }
        if any(
            request.get(key) != binding[key]
            for key in ("release_id", "config_digest", "policy_digest")
        ):
            raise refused("identity_mismatch")
        self._assert_supported_runtime()
        self._assert_packaged_pair(manifest)
        ready = self._record(request.get("readiness_ref"))
        reconciled = self._record(request.get("reconciliation_ref"))
        self._binding(ready, binding, "manual-banter-readiness")
        self._binding(reconciled, binding, "manual-banter-reconciliation")
        self._assert_model_selection(binding["model_selection_policy"])
        for record in (ready, reconciled):
            if (
                record.get("approved") is not True
                or type(record.get("approved_by_uid")) is not int
                or record["approved_by_uid"] != os.getuid()
            ):
                raise refused("owner_review_required")
        if (
            reconciled.get("unresolved_effects") is not False
            or reconciled.get("historical_work_kept_held") is not True
        ):
            raise refused("reconciliation_required")
        coverage = policies.coverage()
        events, targets = set(), set()
        if not coverage:
            raise refused("manual_banter_policy_required")
        for entry in coverage:
            events |= set(entry["event_classes"])
            targets |= set(entry["target_classes"])
            if (
                list(entry["intake_sources"]) != ["manual"]
                or not entry["event_classes"]
                or set(entry["event_classes"]) - self.MANUAL_EVENTS
                or set(entry["target_classes"]) - self.MANUAL_TARGETS
                or "pipeline_report" in entry["target_classes"]
            ):
                raise refused("manual_banter_policy_required")
        if events != self.MANUAL_EVENTS or targets - self.MANUAL_TARGETS:
            # V1 must cover both ready issues and failed-MR repair; reporting stays out.
            raise refused("manual_banter_coverage_required")
        grant = ActivationGrant(
            request["runtime_id"],
            binding["release_id"],
            binding["config_digest"],
            binding["policy_digest"],
            self.settings.user_id,
            tuple(sorted({entry["project_id"] for entry in coverage})),
            ("mr_fix", "issue_fix"),
            ("manual",),
            ("pipeline_repair", "issue_new", "issue_existing"),
            worker_controlled=True,
            coverage=coverage,
            pipeline_statuses=("failed",),
            failure_jobs=(),
            pipeline_switch=False,
            model_selection_policy=binding["model_selection_policy"],
        )
        grant.validate(request)
        return grant
