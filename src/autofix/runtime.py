import fcntl
import logging
import threading
import time
import uuid
from dataclasses import dataclass

from autofix.agent_runs import AgentRuns
from autofix.automation import AutomationError, configuration_digest
from autofix.config import Settings
from autofix.controls import OperatorControls, local_actor
from autofix.gitlab import GitLab
from autofix.intake import Intake
from autofix.models import Event, Identity
from autofix.owned_merge_requests import OwnedMergeRequests
from autofix.processes import available_memory_mb
from autofix.ready_issues import ReadyIssues
from autofix.release import release_identity
from autofix.release_qualification import ManualBanterQualification, MRReleaseQualification
from autofix.retention import MonitoringRetention
from autofix.storage_retention import WorkspaceRetention
from autofix.store import Store
from autofix.worker import Worker

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ExecutionAdapters:
    api: GitLab
    identity: Identity
    runs: AgentRuns
    worker: Worker


class Runtime:
    def __init__(
        self,
        settings: Settings,
        *,
        offline: bool = False,
        offline_user_id: int = 1,
        memory_available=None,
        release_id=None,
        policy_digest=None,
        qualifier=None,
        execution_factory=None,
    ):
        settings.validate_service(offline=offline)
        self.settings = settings
        self.offline = offline
        self.offline_user_id = offline_user_id
        bound_qualification = getattr(qualifier, "__self__", None)
        self._release_qualification = (
            (ManualBanterQualification if settings.manual_banter else MRReleaseQualification)(
                settings
            )
            if qualifier is None
            else bound_qualification
            if isinstance(bound_qualification, MRReleaseQualification)
            else None
        )
        identities = self._release_qualification.identities() if self._release_qualification else {}
        self.release_id = release_id if release_id is not None else identities.get("release_id")
        self.policy_digest = (
            policy_digest if policy_digest is not None else identities.get("policy_digest")
        )
        self.config_digest = configuration_digest(settings)
        self._qualifier = qualifier or self._release_qualification.qualify
        self.release_kind = release_identity()["kind"]
        if self.release_kind == "held-fallback":
            self._qualifier = self._refuse_held_fallback
        self._execution_factory = execution_factory or self._execution_adapters
        self.api: GitLab | None = None
        self.identity: Identity | None = None
        self.store = Store(settings.db_path)
        self.automation = self.store.automation
        self.intake = Intake(self.store, settings.projects, self.identity)
        self.controls = OperatorControls(settings, self.store)
        self.stop_event = threading.Event()
        self._queue_exit = threading.Event()
        self._closing = False
        # Execution adapters include systemd/capability probes. Do not even
        # construct them as a side effect of monitoring or held startup.
        self.runs: AgentRuns | None = None
        self.worker: Worker | None = None
        self._memory_available = memory_available or available_memory_mb
        self.threads: list[threading.Thread] = []
        self._lockfile = None
        self._claim_lock = threading.Lock()
        self._reservations: dict[int, float] = {}
        self._heartbeat = 0.0
        self._heartbeat_at = None
        self.receiver_observer = None
        self._owner_request_lock = threading.Lock()
        self._shutdown_lock = threading.RLock()
        self._shutdown_held = False
        self.retention_interval_seconds = 1800.0
        self.owned_merge_requests = OwnedMergeRequests(settings, self.inventory_context)
        self.ready_issues = ReadyIssues(settings, self.inventory_context)

    def inventory_context(self):
        """Only already admitted execution adapters may supply read-only MR metadata."""
        if not self.automation.enabled() or self.api is None or self.identity is None:
            return None
        return self.api, self.identity, self.automation.runtime_id

    def start(self) -> None:
        if self._lockfile is not None or self.stop_event.is_set():
            raise RuntimeError("Runtime has already been started or stopped")
        self._lockfile = (self.settings.state_dir / "service.lock").open("a")
        try:
            fcntl.flock(self._lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            self._lockfile.close()
            self._lockfile = None
            raise RuntimeError("Another service owns this state directory") from exc
        self.automation.begin_runtime(
            release_id=self.release_id,
            config_digest=self.config_digest,
            policy_digest=self.policy_digest,
        )
        self._heartbeat = time.monotonic()
        self._heartbeat_at = time.time()
        self._start_thread("runtime-heartbeat", self._housekeeping)
        log.info("Runtime ready in Automation Hold; no execution or recovery admitted")

    def _start_thread(self, name: str, target) -> None:
        thread = threading.Thread(name=name, target=target, daemon=True)
        thread.start()
        self.threads.append(thread)

    @staticmethod
    def _refuse_held_fallback(_request):
        raise AutomationError(
            "held_fallback",
            "This packaged held fallback can never enable General Automation",
        )

    def run_once(self, event: Event, key: str) -> dict:
        """Own the state and execute exactly one manual MR; never start the queue pool."""
        if event.kind == "issue_fix" or not key.startswith(f"manual:{event.resource}:"):
            raise RuntimeError("One-shot execution is restricted to an explicit manual MR")
        resource = {
            "project_id": event.project_id,
            "resource_type": "merge_request",
            "resource_iid": event.iid,
        }
        return self._run_owned_once(resource, key, event)

    def run_manual_once(self, project_id, mr_iid):
        """Supervised CLI adapter: normal shared admission, then only its selected job."""
        return self._run_owned_once(
            {"project_id": project_id, "resource_type": "merge_request", "resource_iid": mr_iid},
            str(uuid.uuid4()),
        )

    def _run_owned_once(self, resource, key, selected_event=None):
        if self.worker is None:
            raise RuntimeError("Automation Hold refuses one-shot execution; no work was queued")
        if self._lockfile is not None or self.threads:
            raise RuntimeError("One-shot requires a new, unstarted runtime")
        self._lockfile = (self.settings.state_dir / "service.lock").open("a")
        try:
            fcntl.flock(self._lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            self._lockfile.close()
            self._lockfile = None
            raise RuntimeError("Another service owns this state directory") from exc
        job = None
        try:
            if self.store.running_jobs():
                raise RuntimeError(
                    "Existing running records need review; one-shot does not recover other jobs"
                )
            pg_reserve = (
                self.settings.test_postgres.memory_mb
                if self.settings.test_postgres and self.settings.test_postgres.projects
                else 0
            )
            if (
                not self.settings.dry_run
                and self._memory_available() < self.settings.min_available_mb + pg_reserve
            ):
                raise RuntimeError("Insufficient RAM admission headroom; no manual job queued")
            self.controls.interrupt_pending()
            reply = self.controls._apply(
                "start", resource, key=key, actor=local_actor(), selected_event=selected_event
            )
            if reply.body["replayed"]:
                raise RuntimeError("Explicit manual key already exists; no other job selected")
            with self.store.snapshot() as connection:
                queued = connection.execute(
                    "SELECT dedupe_key FROM jobs WHERE id=?", (reply.body["job_id"],)
                ).fetchone()
            job = self.store.claim(key=queued["dedupe_key"])
            if job is None:
                raise RuntimeError(
                    "Selected manual job could not be claimed; no fallback job selected"
                )
            self.worker.process(job, 1, supervised=True)
            report = self.store.report(job.id)
            if report is None:
                raise RuntimeError("Selected job has no final report; operator review required")
            return report
        except BaseException:
            if job:
                self.store.request_cancel(job.id)
                self.store.finish(
                    job,
                    "canceled",
                    {
                        "reason": (
                            "Supervised one-shot interrupted; inspect preserved work "
                            "and any publication"
                        ),
                        "requires_human_review": True,
                        "publication": {"verified": False},
                    },
                )
            raise
        finally:
            self.stop()  # Retain exclusive ownership through cleanup and report finalization.

    def _work(self, slot: int) -> None:
        last_warning = 0.0
        while not self._queue_exit.is_set():
            try:
                if not self.automation.work_enabled():
                    self._queue_exit.wait(0.1)
                    continue
                with self._claim_lock:
                    now = time.monotonic()
                    reserved = sum(
                        1024 for started in self._reservations.values() if now - started < 15
                    )
                    available = self._memory_available() - reserved
                    pg_reserve = (
                        self.settings.test_postgres.memory_mb
                        if self.settings.test_postgres and self.settings.test_postgres.projects
                        else 0
                    )
                    required = self.settings.min_available_mb + pg_reserve
                    allowed = self.settings.dry_run or available >= required
                    job = self.store.claim() if allowed else None
                    if job:
                        self._reservations[job.id] = now
                if job:
                    try:
                        self.worker.process(job, slot)
                    finally:
                        with self._claim_lock:
                            self._reservations.pop(job.id, None)
                elif not allowed and now - last_warning > 60:
                    log.warning(
                        "Agent admission paused: available_mb=%s required_mb=%s",
                        max(0, available),
                        required,
                    )
                    last_warning = now
            except Exception:
                log.exception("Worker %s loop failed", slot)
            self._queue_exit.wait(0.1)

    def _housekeeping(self) -> None:
        while not self.stop_event.is_set():
            self._heartbeat = time.monotonic()
            self._heartbeat_at = time.time()
            self.process_owner_requests()
            self.stop_event.wait(0.1)

    def _run_retention_pass(self) -> None:
        """Prune expired workspaces, orphaned execution dirs and monitoring history.

        Never runs while the runtime is in Automation Hold or shutting down.
        Workspace retention runs before monitoring retention so report compaction
        cannot hide workspace paths.
        """
        if not self.automation.enabled() or self._closing or self.stop_event.is_set():
            return
        try:
            storage = WorkspaceRetention(
                self.settings, self.store, stop_event=self.stop_event
            ).prune()
            if storage.workspaces_removed or storage.execution_dirs_removed or storage.failed:
                log.info(
                    "Storage retention pass completed: workspaces=%s execution_dirs=%s "
                    "bytes=%s skipped=%s failed=%s",
                    storage.workspaces_removed,
                    storage.execution_dirs_removed,
                    storage.bytes_reclaimed,
                    storage.skipped,
                    storage.failed,
                )
        except Exception:
            log.exception("Workspace retention pass failed")
        if not self.automation.enabled() or self._closing or self.stop_event.is_set():
            return
        try:
            monitoring = MonitoringRetention(self.settings, self.store).prune()
            if any(monitoring.values()):
                log.info("Monitoring retention pass completed: %s", monitoring)
        except Exception:
            log.exception("Monitoring retention pass failed")

    def _retention_loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                self._run_retention_pass()
            except Exception:
                log.exception("Retention loop iteration failed")
            self.stop_event.wait(self.retention_interval_seconds)

    def process_owner_requests(self):
        """Only explicit requests for this process can reach qualification.

        Default production qualification binds packaged artifacts, narrow policies
        and protected owner evidence. Missing preparation refuses before adapters.
        """
        with self._owner_request_lock:
            for request in self.automation.pending_enable_requests():
                effect_id = None
                adapters = None
                try:
                    if self._closing:
                        raise AutomationError("runtime_stopping", "Runtime shutdown is in progress")
                    grant = self._qualifier(request)
                    if set(grant.projects) - self.settings.projects.keys():
                        raise AutomationError(
                            "invalid_authorization",
                            "Qualification exceeds configured project scope",
                        )
                    effect_id = self.automation.prepare_enable(request, grant)
                    execution_stop = threading.Event()
                    adapters = self._execution_factory(
                        self.settings, self.store, execution_stop, self.automation
                    )
                    if adapters.identity.id != grant.automation_owner_id or (
                        self.settings.user_id and adapters.identity.id != self.settings.user_id
                    ):
                        raise AutomationError(
                            "identity_mismatch",
                            "Observed application identity does not match approved ownership",
                        )
                    if self._release_qualification is not None:
                        self._release_qualification.assert_current(request, grant)
                    self.automation.commit_enable(request, grant, effect_id)
                except Exception as exc:
                    if adapters is not None:
                        adapters.runs.close()
                    if effect_id:
                        self.automation.finish_effect(effect_id, reason="activation_refused")
                    self.automation.reject_enable_request(
                        request["id"],
                        exc.code if isinstance(exc, AutomationError) else "activation_failed",
                    )
                    continue
                if self.runs is not None:
                    self.runs.close()
                self.api, self.identity, self.runs, self.worker = (
                    adapters.api,
                    adapters.identity,
                    adapters.runs,
                    adapters.worker,
                )
                self.intake.identity = self.identity
                self.controls.api = None if self.offline else self.api
                existing = {thread.name for thread in self.threads if thread.is_alive()}
                for slot in range(1, self.settings.max_agents + 1):
                    if f"worker-{slot}" not in existing:
                        self._start_thread(f"worker-{slot}", lambda slot=slot: self._work(slot))
                if "storage-retention" not in existing:
                    self._start_thread("storage-retention", self._retention_loop)

    def _execution_adapters(self, settings, store, stop, automation):
        from autofix.automation_policies import StandingAutomationPolicies
        from autofix.runner import Runner
        from autofix.workspaces import Workspaces

        api = GitLab(settings.gitlab_url, settings.gitlab_token)
        identity = (
            Identity(settings.user_id or self.offline_user_id, "offline")
            if self.offline
            else api.identity()
        )
        policies = StandingAutomationPolicies.load(settings, identity)
        runs = AgentRuns(
            settings,
            store,
            Runner(settings, automation=automation),
            Workspaces(settings, api),
            stop,
            policies=policies,
        )
        worker = Worker(settings, store, api, identity, runs, stop, offline=self.offline)
        return ExecutionAdapters(api, identity, runs, worker)

    def healthy(self) -> bool:
        return (
            not self.stop_event.is_set()
            and not self._closing
            and time.monotonic() - self._heartbeat < 60
            and all(thread.is_alive() for thread in self.threads)
            and (self.receiver_observer is None or self.receiver_observer())
        )

    def health_snapshot(self):
        with self._claim_lock:
            now = time.monotonic()
            reserved = sum(1024 for started in self._reservations.values() if now - started < 15)
            postgres = self.settings.test_postgres
            memory = max(
                0,
                self._memory_available()
                - reserved
                - (postgres.memory_mb if postgres and postgres.projects else 0),
            )
            slots = (
                max(0, self.settings.max_agents - len(self._reservations))
                if self.worker and self.automation.work_enabled()
                else 0
            )
        return {
            "status": "stopping"
            if self.stop_event.is_set() or self._closing
            else "healthy"
            if self.healthy()
            else "degraded",
            "receiver_alive": self.receiver_observer() if self.receiver_observer else None,
            "worker_threads_alive": sum(
                thread.is_alive() for thread in self.threads if thread.name.startswith("worker-")
            ),
            "worker_threads_expected": self.settings.max_agents if self.worker else 0,
            "housekeeping_heartbeat": self._heartbeat_at,
            "available_slots": slots,
            "available_memory_mb": memory,
            "capacity_observed": time.time(),
            "automation": self.automation.snapshot(),
        }

    def begin_shutdown(self) -> None:
        """Fence admissions before HTTP drain; keep ownership and admitted work alive."""
        with self._shutdown_lock:
            self._closing = True
            self._queue_exit.set()
            if (
                self._lockfile is not None
                and self.automation.runtime_id
                and not self._shutdown_held
            ):
                self.automation.hold(self.automation.runtime_id, reason="shutdown_hold")
                self._shutdown_held = True

    def stop(self) -> None:
        with self._shutdown_lock:
            self.begin_shutdown()
            if self._lockfile is None:
                self.stop_event.set()
                return
            for thread in list(self.threads):
                if thread.name.startswith("worker-"):
                    thread.join()  # Hold is not cancellation; admitted work reaches its boundary.
            self.stop_event.set()
            for thread in list(self.threads):
                thread.join()
            if self.runs is not None:
                self.runs.close()
            self._lockfile.close()
            self._lockfile = None
            log.info("Service stopped; queued work and execution reports remain durable")
