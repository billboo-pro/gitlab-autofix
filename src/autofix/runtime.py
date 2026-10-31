import fcntl
import logging
import sqlite3
import threading
import time
import uuid

from autofix.agent_runs import AgentRuns
from autofix.config import Settings
from autofix.controls import OperatorControls, local_actor
from autofix.gitlab import GitLab
from autofix.intake import Intake
from autofix.models import Event, Identity
from autofix.processes import available_memory_mb
from autofix.retention import MonitoringRetention
from autofix.runner import Runner
from autofix.store import Store
from autofix.worker import Worker
from autofix.workspaces import Workspaces

log = logging.getLogger(__name__)


class Runtime:
    def __init__(self, settings: Settings, *, offline: bool = False, offline_user_id: int = 1):
        settings.validate_service(offline=offline)
        settings.prepare_state()
        self.settings = settings
        self.api = GitLab(settings.gitlab_url, settings.gitlab_token)
        self.identity = (
            Identity(settings.user_id or offline_user_id, "offline")
            if offline
            else self.api.identity()
        )
        if not offline and settings.user_id and settings.user_id != self.identity.id:
            raise RuntimeError("GITLAB_USER_ID does not match the token owner")
        self.store = Store(settings.db_path)
        self.intake = Intake(self.store, settings.projects, self.identity)
        self.controls = OperatorControls(settings, self.store, None if offline else self.api)
        self.stop_event = threading.Event()
        self.runs = AgentRuns(
            settings, self.store, Runner(settings), Workspaces(settings, self.api), self.stop_event
        )
        self.worker = Worker(
            settings,
            self.store,
            self.api,
            self.identity,
            self.runs,
            self.stop_event,
            offline=offline,
        )
        self.threads: list[threading.Thread] = []
        self._lockfile = None
        self._claim_lock = threading.Lock()
        self._reservations: dict[int, float] = {}
        self._heartbeat = 0.0
        self._heartbeat_at = None
        self.receiver_observer = None

    def start(self) -> None:
        self._lockfile = (self.settings.state_dir / "service.lock").open("a")
        try:
            fcntl.flock(self._lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            self._lockfile.close()
            self._lockfile = None
            raise RuntimeError("Another service owns this state directory") from exc
        self.controls.interrupt_pending()
        self.runs.recover()
        self._heartbeat = time.monotonic()
        self._heartbeat_at = time.time()
        self._start_thread("housekeeping", self._housekeeping)
        for slot in range(1, self.settings.max_agents + 1):
            self._start_thread(f"worker-{slot}", lambda slot=slot: self._work(slot))
        log.info(
            "Service ready: dry_run=%s max_agents=%s scoped=%s",
            self.settings.dry_run,
            self.settings.max_agents,
            self.runs.scoped,
        )

    def _start_thread(self, name: str, target) -> None:
        thread = threading.Thread(name=name, target=target, daemon=True)
        thread.start()
        self.threads.append(thread)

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
                and available_memory_mb() < self.settings.min_available_mb + pg_reserve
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
        while not self.stop_event.is_set():
            try:
                with self._claim_lock:
                    now = time.monotonic()
                    reserved = sum(
                        1024 for started in self._reservations.values() if now - started < 15
                    )
                    available = available_memory_mb() - reserved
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
            self.stop_event.wait(1)

    def _housekeeping(self) -> None:
        next_prune = 0.0
        while not self.stop_event.is_set():
            self._heartbeat = time.monotonic()
            self._heartbeat_at = time.time()
            if time.monotonic() >= next_prune:
                try:
                    MonitoringRetention(self.settings, self.store).prune()
                except (OSError, RuntimeError, sqlite3.Error):
                    log.warning("Monitoring retention deferred; owned files were not discarded")
                next_prune = time.monotonic() + 3600
            self.stop_event.wait(5)

    def healthy(self) -> bool:
        return (
            not self.stop_event.is_set()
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
                available_memory_mb()
                - reserved
                - (postgres.memory_mb if postgres and postgres.projects else 0),
            )
            slots = max(0, self.settings.max_agents - len(self._reservations))
        return {
            "status": "stopping"
            if self.stop_event.is_set()
            else "healthy"
            if self.healthy()
            else "degraded",
            "receiver_alive": self.receiver_observer() if self.receiver_observer else None,
            "worker_threads_alive": sum(
                thread.is_alive() for thread in self.threads if thread.name.startswith("worker-")
            ),
            "worker_threads_expected": self.settings.max_agents,
            "housekeeping_heartbeat": self._heartbeat_at,
            "available_slots": slots,
            "available_memory_mb": memory,
            "capacity_observed": time.time(),
        }

    def stop(self) -> None:
        self.stop_event.set()
        if self._lockfile is None:
            return
        self.runs.close()
        for thread in self.threads:
            thread.join()  # Keep ownership until bounded preflight/finalization has exited.
        self._lockfile.close()
        self._lockfile = None
        log.info("Service stopped; queued work and execution reports remain durable")
