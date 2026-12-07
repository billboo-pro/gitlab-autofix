import argparse
import fcntl
import getpass
import json
import os
import shutil
import signal
import sqlite3
import sys
import threading
import uuid
from dataclasses import replace
from pathlib import Path

from autofix.config import ConfigError, Settings
from autofix.controls import OperatorControls, local_actor
from autofix.gitlab import GitLab
from autofix.runtime import Runtime
from autofix.security_audit import SecurityAudit
from autofix.store import Store
from autofix.text import configure_logging, redact


class SafeArgumentParser(argparse.ArgumentParser):
    def error(self, _message):
        # Unknown/invalid arguments may include accidentally supplied credentials.
        super().error("Invalid command arguments; use --help for supported options.")


def parser() -> argparse.ArgumentParser:
    root = SafeArgumentParser(description="Webhook-only GitLab automation")
    root.add_argument("--root", type=Path, default=Path(os.environ.get("AUTOFIX_HOME", Path.cwd())))
    commands = root.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Run webhook receiver and job workers")
    serve.add_argument("--offline", action="store_true", help="Dry-run with no GitLab or LLM calls")
    serve.add_argument("--user-id", type=int, default=1, help="Identity for offline fixtures only")
    status = commands.add_parser(
        "status", help="Inspect local execution records and attempt counts"
    )
    status.add_argument("--limit", type=int, default=20)
    report = commands.add_parser("report", help="Print a structured execution report")
    report.add_argument("job_id", type=int)
    cancel = commands.add_parser(
        "cancel", help="Cancel queued/running work and stop owned processes"
    )
    cancel.add_argument("job_id", type=int)
    cancel.add_argument(
        "--maintenance-ref", help="Exact owner-approved held cancellation; not a blanket bypass"
    )
    cancel.add_argument(
        "--idempotency-key", help="Reuse only to retry the identical operator intent"
    )
    acknowledge = commands.add_parser(
        "acknowledge", help="Mark finished human-required work seen, not resolved"
    )
    acknowledge.add_argument("job_id", type=int)
    acknowledge.add_argument("--maintenance-ref", help="Exact owner-approved held acknowledgment")
    acknowledge.add_argument("--idempotency-key")
    run = commands.add_parser("run", help="Queue a manual run, or execute one MR with --once")
    run.add_argument("kind", choices=("mr", "issue"))
    run.add_argument("iid", type=int)
    run.add_argument("--project", type=int)
    run.add_argument("--idempotency-key")
    run.add_argument(
        "--target-branch",
        choices=("main", "staging"),
        help="Target MR branch for issue runs (main or staging; default: main)",
    )
    run.add_argument(
        "--resume-from-job",
        type=int,
        help="Resume a preserved needs_human/canceled job workspace with a bounded 60-step run",
    )
    run.add_argument(
        "--once", action="store_true", help="Execute only this MR with the receiver stopped"
    )
    models = commands.add_parser("models", help="Inspect or owner-refresh the fixing-model catalog")
    model_commands = models.add_subparsers(dest="models_command", required=True)
    model_commands.add_parser("list", help="Print the safe local fixing-model inventory")
    refresh = model_commands.add_parser(
        "refresh", help="Import complete model metadata without inference"
    )
    source = refresh.add_mutually_exclusive_group(required=True)
    source.add_argument("--server", help="Explicit existing local OpenCode V2 server")
    source.add_argument(
        "--config-source", type=Path, help="Complete owned native JSON/JSONC model inventory"
    )
    refresh.add_argument(
        "--directory", type=Path, help="Trusted catalog Location for server metadata"
    )
    replay = commands.add_parser(
        "replay-candidate",
        help="Verify and publish a preserved needs_human/canceled candidate commit ($0 LLM cost)",
    )
    replay.add_argument("--job-id", type=int, required=True)
    replay.add_argument("--idempotency-key")
    reset = commands.add_parser("reset-attempts", help="Reset a reviewed MR or issue repair budget")
    reset.add_argument("iid", type=int)
    reset.add_argument(
        "--kind",
        choices=("mr", "issue"),
        default="mr",
        help="Target kind whose attempt budget to reset (default: mr)",
    )
    reset.add_argument(
        "--maintenance-ref",
        help="Exact owner-approved held budget reset; claims/history remain",
    )
    reset.add_argument("--project", type=int)
    reset.add_argument("--idempotency-key")
    monitoring = commands.add_parser(
        "monitoring", help="Local dashboard account administration and offline migration"
    )
    monitoring_commands = monitoring.add_subparsers(dest="monitoring_command", required=True)
    monitoring_commands.add_parser(
        "migrate", help="Upgrade operational SQLite offline, taking a private backup"
    )
    account = monitoring_commands.add_parser(
        "account-create", help="Provision an individual account; hidden password prompts"
    )
    account.add_argument("--username", required=True)
    reset_password = monitoring_commands.add_parser(
        "password-reset", help="Reset one account's password and revoke its sessions"
    )
    reset_password.add_argument("--username", help="Required when several accounts exist")
    recover_account = monitoring_commands.add_parser(
        "account-recover",
        help="Re-enable one disabled identity with a new password and no sessions",
    )
    recover_account.add_argument("--username", required=True)
    monitoring_commands.add_parser(
        "account-list", help="List account identities/status without secrets"
    )
    for name, help_text in (
        ("account-disable", "Disable one account and revoke its sessions"),
        ("session-revoke", "Revoke one account's sessions without changing its password"),
    ):
        command = monitoring_commands.add_parser(name, help=help_text)
        command.add_argument("--username", required=True)
    automation = commands.add_parser(
        "automation", help="Local owner execution hold and explicit permissions"
    )
    automation_commands = automation.add_subparsers(dest="automation_command", required=True)
    automation_status = automation_commands.add_parser(
        "status", help="Read the current execution fence"
    )
    automation_status.add_argument("--request-id", help="Inspect one owner-local enable request")
    hold = automation_commands.add_parser(
        "hold", help="Hold the explicitly observed Runtime; never cancel or undo work"
    )
    hold.add_argument("--runtime-id", required=True)
    hold.add_argument("--idempotency-key")
    enable = automation_commands.add_parser(
        "enable", help="Request owner enablement; missing qualification fails closed"
    )
    for name in (
        "runtime-id",
        "release-id",
        "config-digest",
        "policy-digest",
        "readiness-ref",
        "reconciliation-ref",
    ):
        enable.add_argument(f"--{name}", required=True)
    backlog = automation_commands.add_parser(
        "release-backlog", help="Review/hold or explicitly release one historical queued job"
    )
    backlog.add_argument("--job-id", required=True, type=int)
    backlog.add_argument("--approval-ref", required=True)
    backlog.add_argument(
        "--keep-held", action="store_true", help="Record review without granting any execution"
    )
    for name in ("runtime-id", "release-id", "config-digest", "policy-digest"):
        backlog.add_argument(f"--{name}")
    recover = automation_commands.add_parser(
        "recover", help="Recover one reviewed interrupted subject while stopped; never replay"
    )
    recovery_subject = recover.add_mutually_exclusive_group(required=True)
    recovery_subject.add_argument("--job-id", type=int)
    recovery_subject.add_argument("--action-id")
    recovery_subject.add_argument("--receipt-id")
    recover.add_argument("--approval-ref", required=True)
    recover.add_argument(
        "--owned-processes",
        action="store_true",
        help="Explicit capability for only this job's recorded process marker; no PG recovery",
    )
    commands.add_parser("doctor", help="Check tooling/configuration without starting an agent")
    commands.add_parser("service-template", help="Print the systemd unit; never runs sudo")
    postgres = commands.add_parser(
        "test-pg", help="Inspect/smoke-test the isolated native test capability"
    )
    pg_commands = postgres.add_subparsers(dest="pg_command", required=True)
    pg_commands.add_parser("check", help="Verify test-server identity/version without an agent")
    pg_commands.add_parser("setup-sql", help="Print guarded bootstrap SQL for the operator")
    smoke = pg_commands.add_parser(
        "smoke", help="Verify generated job permissions and owned cleanup"
    )
    smoke.add_argument("--project", type=int)
    activate = pg_commands.add_parser(
        "activate", help="Atomically enable a verified staged test profile"
    )
    activate.add_argument("--staged", type=Path, required=True)
    activate.add_argument("--projects", required=True)
    repair = pg_commands.add_parser(
        "repair-config", help="Repair a known owned test-cluster literal"
    )
    repair.add_argument("--instance", required=True)
    repair.add_argument("--port", type=int, required=True)
    return root


def project_for(settings: Settings, project_id: int | None):
    if project_id is None and len(settings.projects) == 1:
        return next(iter(settings.projects.values()))
    if project_id not in settings.projects:
        raise ConfigError("Choose a configured project with --project NUMERIC_ID")
    return settings.projects[project_id]


def api_for(settings: Settings) -> GitLab:
    if not settings.gitlab_token:
        raise ConfigError("Set GITLAB_TOKEN first")
    return GitLab(settings.gitlab_url, settings.gitlab_token)


def service_running(settings):
    try:
        with (settings.state_dir / "service.lock").open("r") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
    except FileNotFoundError:
        pass
    return False


def serve(settings: Settings, args) -> None:
    from autofix.serving import HTTPServing

    runtime = Runtime(settings, offline=args.offline, offline_user_id=args.user_id)
    serving = None
    previous = {}
    try:
        serving = HTTPServing.for_runtime(runtime)
        for sig in (signal.SIGINT, signal.SIGTERM):
            previous[sig] = signal.getsignal(sig)
            signal.signal(sig, lambda *_: serving.request_stop())
        serving.start()
        for name, address in serving.addresses.items():
            print(
                f"{name}: http://{address[0]}:{address[1]} (dry_run={settings.dry_run})", flush=True
            )
        serving.wait()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            if serving:
                serving.stop()
            else:
                runtime.stop()
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)


def refresh_models(settings, store, args):
    """Local OS-owner metadata operation; never activates automation or launches an agent."""
    from autofix.model_selection import OpenCodeConfigCatalogSource, OpenCodeHTTPModelSource

    try:
        path = settings.opencode_config or settings.root / "config/opencode.json"
        config = json.loads(path.read_text())
    except (OSError, ValueError):
        raise ConfigError(
            "Prepare a valid owned worker provider configuration before refreshing models."
        ) from None
    if args.config_source is not None:
        if args.directory is not None:
            raise ConfigError("The catalog directory applies only to server discovery.")
        source = OpenCodeConfigCatalogSource(args.config_source)
    else:
        source = OpenCodeHTTPModelSource.from_service(
            settings,
            server=args.server,
            directory=args.directory or settings.root,
        )
    return store.model_selection.refresh(config, source, bootstrap=settings.model)


def service_template(settings: Settings) -> str:
    template = (settings.root / "deploy/gitlab-autofix.service.in").read_text()
    binaries = [sys.executable, *[shutil.which(name) for name in ("opencode", "node")]]
    if not all(binaries):
        raise ConfigError("Use the release interpreter and provide opencode/node before rendering")
    paths = list(
        dict.fromkeys(
            [str(Path(binary).parent) for binary in binaries]
            + ["/usr/local/bin", "/usr/bin", "/bin"]
        )
    )
    values = {
        "ROOT": str(settings.root),
        "USER": getpass.getuser(),
        "UID": str(os.getuid()),
        "PYTHON": binaries[0],
        "PATH": ":".join(paths),
    }
    for key, value in values.items():
        if any(character in value for character in ("\n", "\r", "%")):
            raise ConfigError("Service paths cannot contain newlines or percent signs")
        template = template.replace(f"@{key}@", value.replace("\\", "\\\\").replace('"', '\\"'))
    return template


def test_postgres(settings: Settings, args) -> None:
    from autofix.postgres_setup import activate_config, bootstrap_sql, repair_cluster_config
    from autofix.test_databases import PsqlControl, TestDatabases

    if args.pg_command == "repair-config":
        repair_cluster_config(
            Path("/etc/postgresql/17/autofix/postgresql.conf"), args.instance, args.port
        )
        print("Owned test-cluster loopback literal verified/repaired; no databases reset")
        return
    if args.pg_command == "activate":
        activate_config(settings.root, args.staged, args.projects)
        print("Verified PostgreSQL capability configured; reload the receiver when idle")
        return
    if not settings.test_postgres:
        raise ConfigError(
            "Prepare TEST_PG_INSTANCE_ID and controller credentials with the native setup wizard"
        )
    if args.pg_command == "setup-sql":
        print(bootstrap_sql(settings.test_postgres))
        return
    control = PsqlControl(settings.test_postgres)
    control.verify()
    if args.pg_command == "check":
        print("Isolated PostgreSQL 17 identity and controller authentication verified")
        print(
            "Enabled project IDs:",
            ",".join(map(str, sorted(settings.test_postgres.projects))) or "none",
        )
        return
    project = project_for(settings, args.project)
    # A separate durable owner/lock isolates operator smoke cleanup from active service jobs.
    root = settings.state_dir / "test-smoke"
    root.mkdir(mode=0o700, exist_ok=True)
    with (root / "smoke.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Another PostgreSQL smoke test is active") from exc
        config = replace(settings.test_postgres, projects=frozenset({project.id}))
        fixtures = TestDatabases(replace(settings, state_dir=root, test_postgres=config))
        errors = fixtures.recover()
        if errors:
            raise RuntimeError("Previous smoke fixtures need cleanup: " + "; ".join(errors))
        marker = "autofix-" + uuid.uuid4().hex
        lease = fixtures.acquire(project.id, marker, threading.Event())
        try:
            env = lease.environment
            role = PsqlControl(replace(config, user=env["PGUSER"], password=env["PGPASSWORD"]))
            result = role.query(
                "job permission smoke",
                """
SELECT json_build_object('superuser', rolsuper, 'createdb', rolcreatedb,
                         'createrole', rolcreaterole) FROM pg_roles WHERE rolname=current_user;
""",
                database=env["PGDATABASE"],
            )
            if result != {"superuser": False, "createdb": True, "createrole": False}:
                raise RuntimeError(
                    "Generated test role does not have the required restricted permissions"
                )
            nested = "prove_smoke_" + uuid.uuid4().hex[:16]
            role.query(
                "nested fixture smoke",
                """
CREATE TABLE autofix_smoke(id integer);
CREATE DATABASE :"nested";
SELECT json_build_object('smoke', true);
""",
                {"nested": nested},
                database=env["PGDATABASE"],
            )
        finally:
            lease.close()
        print(
            "PASS: restricted role, disposable/nested databases and verified teardown; "
            "no model or GitLab job"
        )


def dispatch(settings: Settings, args) -> None:
    if args.command == "test-pg":
        test_postgres(settings, args)
        return
    if args.command == "service-template":
        print(service_template(settings))
        return
    if args.command == "doctor":
        for tool in ("uv", settings.opencode_bin, "git", "ssh", "node", "npx", "pnpm"):
            print(f"{tool}: {shutil.which(tool) or 'MISSING'}")
        print(
            f"Mode: {'dry run' if settings.dry_run else 'LIVE'}; max agents: {settings.max_agents}"
        )
        if settings.gitlab_token:
            api = api_for(settings)
            identity = api.identity()
            if settings.user_id and identity.id != settings.user_id:
                raise ConfigError("Configured user ID does not match the token owner")
            print(f"Token owner: {identity.username} (id {identity.id})")
            for project in settings.projects.values():
                api.project(project)
                print(f"Project verified: {project.id} {project.path}")
        else:
            print("GitLab not checked: GITLAB_TOKEN is unset")
        return
    if args.command == "serve":
        serve(settings, args)
        return
    if (
        args.command == "monitoring"
        and args.monitoring_command == "migrate"
        and service_running(settings)
    ):
        raise ConfigError("Offline migration requires the service to be stopped")
    if args.command == "monitoring" and args.monitoring_command == "migrate":
        settings.prepare_state()
        store = Store.upgrade(settings.db_path)
    else:
        store = Store(settings.db_path)
    if args.command == "models":
        catalog = (
            refresh_models(settings, store, args)
            if args.models_command == "refresh"
            else store.model_selection.catalog()
        )
        print(json.dumps(catalog, indent=2))
        return
    if args.command == "automation":
        if args.automation_command == "status":
            value = (
                store.automation.request_status(args.request_id)
                if args.request_id
                else store.automation.snapshot()
            )
            print(json.dumps(value, indent=2))
        elif args.automation_command == "hold":
            reply = OperatorControls(settings, store).apply(
                "hold",
                {"runtime_id": args.runtime_id},
                key=args.idempotency_key or str(uuid.uuid4()),
                actor=local_actor(),
            )
            print(json.dumps(reply.body, indent=2))
        elif args.automation_command == "enable":
            request_id = store.automation.request_enable(
                **{
                    name: getattr(args, name)
                    for name in (
                        "runtime_id",
                        "release_id",
                        "config_digest",
                        "policy_digest",
                        "readiness_ref",
                        "reconciliation_ref",
                    )
                }
            )
            print(
                json.dumps(
                    {
                        "request_id": request_id,
                        "state": "pending",
                        "message": "Owner request recorded; execution remains held until "
                        "qualification and final guards pass.",
                    }
                )
            )
        elif args.automation_command == "release-backlog":
            if args.keep_held:
                store.automation.review_backlog(args.job_id, approval_ref=args.approval_ref)
                print(
                    "Selected historical job reviewed and kept held; "
                    "no execution permission granted."
                )
            else:
                values = {
                    name: getattr(args, name)
                    for name in ("runtime_id", "release_id", "config_digest", "policy_digest")
                }
                if not all(values.values()):
                    raise ConfigError(
                        "Historical release requires exact "
                        "Runtime/release/configuration/policy identities"
                    )
                store.automation.release_backlog(
                    args.job_id, approval_ref=args.approval_ref, **values
                )
                print(
                    "Only the selected reviewed historical job was released; "
                    "claims/budgets/history unchanged."
                )
        elif args.automation_command == "recover":

            def recover_marker(marker):
                from autofix.processes import kill_tagged, stop_scope

                stop_scope(marker)
                kill_tagged(marker)

            reply = store.automation.recover(
                "job"
                if args.job_id is not None
                else "action"
                if args.action_id is not None
                else "receipt",
                args.job_id if args.job_id is not None else args.action_id or args.receipt_id,
                approval_ref=args.approval_ref,
                recover_processes=recover_marker if args.owned_processes else None,
            )
            print(json.dumps(reply, indent=2))
        return
    if args.command == "monitoring":
        from autofix.browser_auth import BrowserAuthentication

        if args.monitoring_command == "migrate":
            print(
                f"Migration complete; backup: {store.migration_backup}"
                if store.migration_backup
                else "Schema is current; no migration or backup was needed"
            )
            ownership = store.control_request_ownership()
            print(
                f"Request ownership: {ownership['principal_owned']} principal-owned; "
                f"{ownership['owner_unavailable']} owner unavailable (reserved, non-executable)"
            )
            return
        authentication = BrowserAuthentication(
            store, audit=SecurityAudit(store, retention_days=settings.audit_retention_days)
        )
        if args.monitoring_command == "account-list":
            print(json.dumps(authentication.accounts(), indent=2))
            return
        if args.monitoring_command == "account-disable":
            authentication.disable(args.username)
            print("Selected dashboard account disabled; admitted work and other accounts unchanged")
            return
        if args.monitoring_command == "session-revoke":
            authentication.revoke_sessions(args.username)
            print("Selected account's sessions revoked; password and admitted work unchanged")
            return
        if args.monitoring_command == "password-reset" and args.username is None:
            if len(authentication.accounts()) > 1:
                raise ConfigError("Password reset requires --username when several accounts exist")
        password = getpass.getpass("New local dashboard password (12+ characters): ")
        if password != getpass.getpass("Confirm new password: "):
            raise ConfigError("Passwords did not match; account state was not changed")
        if args.monitoring_command == "account-create":
            authentication.provision(args.username, password)
            print("Local dashboard account created; no HTTP listener was enabled")
        elif args.monitoring_command == "account-recover":
            authentication.recover_account(args.username, password)
            print("Selected disabled account recovered; password rotated and its sessions revoked")
        else:
            authentication.reset_password(password, username=args.username)
            print("Selected dashboard password replaced; that account's sessions revoked")
    elif args.command == "status":
        print(json.dumps(store.status(max(1, args.limit)), indent=2))
    elif args.command == "report":
        report = store.report(args.job_id)
        if report is None:
            raise ConfigError("Unknown job ID")
        print(json.dumps(report, indent=2))
    elif args.command in {"cancel", "acknowledge"}:
        controls = OperatorControls(settings, store)
        values = {"key": args.idempotency_key or str(uuid.uuid4())}
        if args.maintenance_ref:
            reply = controls.apply_maintenance(
                args.command, {"job_id": args.job_id}, approval_ref=args.maintenance_ref, **values
            )
        else:
            reply = controls.apply(
                args.command, {"job_id": args.job_id}, actor=local_actor(), **values
            )
        print(f"Action {reply.body['action_id']}: {reply.body['result']['message']}")
    elif args.command == "reset-attempts":
        project = project_for(settings, args.project)
        controls = OperatorControls(settings, store)
        values = {"key": args.idempotency_key or str(uuid.uuid4())}
        budget_payload = (
            {"project_id": project.id, "issue_iid": args.iid}
            if args.kind == "issue"
            else {"project_id": project.id, "mr_iid": args.iid}
        )
        if args.maintenance_ref:
            reply = controls.apply_maintenance(
                "reset_budget",
                budget_payload,
                approval_ref=args.maintenance_ref,
                **values,
            )
        else:
            reply = controls.apply(
                "reset_budget",
                budget_payload,
                actor=local_actor(),
                **values,
            )
        print(f"Action {reply.body['action_id']}: {reply.body['result']['message']}")
    elif args.command == "replay-candidate":
        if args.job_id < 1:
            raise ConfigError("Job ID must be positive")
        if not service_running(settings):
            raise ConfigError("Replay requires the existing service to be running")
        controls = OperatorControls(settings, store)
        reply = controls.apply(
            "replay_candidate",
            {"job_id": args.job_id},
            key=args.idempotency_key or str(uuid.uuid4()),
            actor=local_actor(),
        )
        print(
            f"Action {reply.body['action_id']}: job {reply.body['job_id']} queued "
            f"({reply.body['result']['message']})"
        )
    elif args.command == "run":
        if args.iid < 1:
            raise ConfigError("IID must be positive")
        if args.once and args.kind != "mr":
            raise ConfigError("--once is restricted to supervised MR runs")
        if args.once and args.resume_from_job is not None:
            raise ConfigError("--resume-from-job is for queue-only starts, not --once execution")
        if args.target_branch is not None and args.kind != "issue":
            raise ConfigError(
                "--target-branch is only supported for issue runs, not merge requests"
            )
        if args.target_branch is not None and args.resume_from_job is not None:
            raise ConfigError("--target-branch cannot be combined with --resume-from-job")
        if args.resume_from_job is not None and args.resume_from_job < 1:
            raise ConfigError("--resume-from-job must be a positive job ID")
        project = project_for(settings, args.project)
        if not args.once:
            if not service_running(settings):
                raise ConfigError("Queue-only starts require the existing service to be running")
            controls = OperatorControls(
                settings,
                store,
                api_for(settings) if (args.kind == "mr" or args.target_branch) else None,
            )
            payload = {
                "project_id": project.id,
                "resource_type": "issue" if args.kind == "issue" else "merge_request",
                "resource_iid": args.iid,
            }
            if args.target_branch is not None:
                payload["target_branch"] = args.target_branch
            if args.resume_from_job is not None:
                payload["resume_from_job_id"] = args.resume_from_job
            reply = controls.apply(
                "start",
                payload,
                key=args.idempotency_key or str(uuid.uuid4()),
                actor=local_actor(),
            )
            print(
                f"Action {reply.body['action_id']}: job {reply.body['job_id']} queued; "
                "execution admission remains pending."
            )
            return
        if args.idempotency_key:
            raise ConfigError(
                "--idempotency-key is for queue-only starts, not supervised --once execution"
            )
        if args.once:
            runtime = Runtime(settings)
            runtime.controls.api = api_for(settings)
            previous = {}
            try:
                for sig in (signal.SIGINT, signal.SIGTERM):
                    previous[sig] = signal.getsignal(sig)
                    signal.signal(sig, lambda *_: runtime.stop_event.set())
                report = runtime.run_manual_once(project.id, args.iid)
            finally:
                runtime.stop()
                for sig, handler in previous.items():
                    signal.signal(sig, handler)
            print(f"One-shot job {report['job_id']}: {report['outcome']}; service remains stopped")
            if report["outcome"] not in {"published", "reported", "dry_run"}:
                raise RuntimeError(
                    "One-shot requires review; inspect its report before restarting automation"
                )
            return


def main() -> None:
    args = parser().parse_args()
    settings = None
    try:
        settings = Settings.load(args.root)
        configure_logging(settings.secrets)
        dispatch(settings, args)
    except (ConfigError, RuntimeError, OSError, sqlite3.Error) as exc:
        print(f"Error: {redact(str(exc), settings.secrets if settings else ())}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
