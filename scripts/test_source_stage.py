"""Run approved listener-free G1/G2/G3/G4 source seams in owned disposable state.

This is not the general regression, native-serving, browser or agent lane. Guards
are installed before importing application/tests, including during collection.
"""

import configparser
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
APPROVED = {
    "tests/test_automation_hold.py",
    "tests/test_automation_admission.py",
    "tests/test_automation_publication_hold.py",
    "tests/test_automation_owner_controls.py",
    "tests/test_automation_monitoring.py",
    "tests/test_monitoring_auth.py",
    "tests/test_standing_automation_policies.py",
    "tests/test_general_automation_authority.py",
    "tests/test_general_automation_checks.py",
    "tests/test_general_automation_publication.py",
    "tests/test_general_automation_worker.py",
    "tests/test_general_automation_lifecycle.py",
    "tests/test_worker_mcp_authority.py",
}
G2_FILES = {name for name in APPROVED if "general_automation" in name} | {
    "tests/test_standing_automation_policies.py",
    "tests/test_worker_mcp_authority.py",
}
G3_FILES = {
    "tests/test_security_audit.py",
    "tests/test_security_audit_http.py",
    "tests/test_security_audit_retention.py",
    "tests/test_monitoring_account_recovery.py",
    "tests/test_lifecycle_preparation.py",
}
G4_FILES = {"tests/test_state_snapshot.py", "tests/test_state_rehearsal.py"}
G5_FILES = {
    "tests/test_release_manifest.py",
    "tests/test_release_artifacts.py",
    "tests/test_release_fallback.py",
}
G6_MR_FILES = {
    "tests/test_pipeline_switch.py",
    "tests/test_mr_only_admission.py",
    "tests/test_mr_release_qualification.py",
    "tests/test_owned_merge_requests.py",
}
ACCOUNT_CASES = {
    "test_two_dashboard_accounts_have_distinct_identity_and_independent_sessions",
    "test_monitoring_validation_refuses_an_invalid_second_enabled_account",
    "test_password_reset_revokes_only_the_selected_dashboard_account",
    "test_multi_account_password_reset_requires_a_subject_without_revoking_either_account",
    "test_disable_winning_password_verification_race_cannot_create_a_session",
    "test_disabling_one_account_blocks_its_sessions_and_login_but_not_other_operators",
    "test_one_accounts_failed_logins_do_not_lock_out_another_operator",
}


def approved(selection, stage="G1"):
    path, _, case = selection.partition("::")
    files = (APPROVED - G2_FILES) | G3_FILES if stage == "G3" else APPROVED
    if stage == "G4":
        files = G4_FILES | G3_FILES | {"tests/test_automation_hold.py"}
    if stage == "G5":
        files = G5_FILES | G4_FILES | G3_FILES | {"tests/test_automation_hold.py"}
    if stage == "G6MR":
        files = G6_MR_FILES | APPROVED | G5_FILES | {"tests/test_monitoring_controls_http.py"}
    return path in files or (path == "tests/test_monitoring_accounts.py" and case in ACCOUNT_CASES)


def main():
    selections = sys.argv[1:]
    stage = "G1"
    if selections[:1] == ["--stage"]:
        if len(selections) < 3 or selections[1] not in {"G1", "G2", "G3", "G4", "G5", "G6MR"}:
            raise SystemExit("Select the explicit G1–G6MR source-stage lane.")
        stage = selections[1]
        selections = selections[2:]
    git_mode = stage in {"G2", "G5"}
    evidence_directory = None
    if selections[:1] == ["--evidence-dir"]:
        if len(selections) < 3:
            raise SystemExit("Evidence capture requires a private owned directory and selections")
        evidence_directory = Path(selections[1]).absolute()
        if (
            evidence_directory.is_symlink()
            or not evidence_directory.is_dir()
            or not (
                evidence_directory.resolve().is_relative_to(Path("/tmp/opencode"))
                or (
                    stage == "G6MR"
                    and evidence_directory.resolve().is_relative_to(
                        Path.home() / ".local/state/gitlab-autofix-qualification"
                    )
                )
            )
            or evidence_directory.stat().st_uid != os.getuid()
            or evidence_directory.stat().st_mode & 0o077
            or (evidence_directory / "case-ledger.json").exists()
        ):
            raise SystemExit("Evidence must use a fresh private runner-owned approved directory")
        selections = selections[2:]
    if not selections or any(not approved(selection, stage) for selection in selections):
        raise SystemExit(
            "Select explicit approved source-stage files/cases; broad suites are refused."
        )
    if Path.cwd().resolve() != ROOT:
        raise SystemExit("Run the source-stage lane from its source repository.")
    os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT / "src"))

    with tempfile.TemporaryDirectory(
        prefix=f"live-readiness-{stage.lower()}-", dir="/tmp/opencode"
    ) as owned:
        temporary = Path(owned)
        os.environ["TMPDIR"] = owned
        tempfile.tempdir = owned
        approved_children = set()
        launching = threading.local()
        git_binary = shutil.which("git")
        original_popen = subprocess.Popen
        commands = {
            "init",
            "config",
            "clone",
            "fetch",
            "add",
            "commit",
            "checkout",
            "push",
            "rev-parse",
            "rev-list",
            "log",
            "status",
            "branch",
            "diff",
            "diff-tree",
            "merge-base",
            "check-ref-format",
            "update-ref",
            "show",
            "remote",
            "merge-tree",
            "cat-file",
        }
        flags = {
            "init": {"-b", "--bare"},
            "config": {"--get", "--remove-section"},
            "clone": {"--bare", "--no-hardlinks", "--quiet"},
            "fetch": {"--prune", "--no-tags", "--quiet"},
            "add": {"--all"},
            "commit": {"-m", "-am", "--quiet"},
            "checkout": {"-b", "-B", "--quiet"},
            "push": {"--quiet"},
            "rev-parse": {"--verify", "--short", "-q"},
            "rev-list": {"--reverse", "--parents"},
            "log": {"--oneline", "--branches", "--not", "--remotes"},
            "status": {"--porcelain", "--short"},
            "branch": {"--show-current", "--list"},
            "diff": {
                "--binary",
                "--full-index",
                "--no-ext-diff",
                "--no-textconv",
                "--name-only",
                "--no-renames",
                "-z",
            },
            "diff-tree": {
                "--root",
                "--no-commit-id",
                "--name-only",
                "--no-renames",
                "-r",
                "-m",
                "-z",
            },
            "merge-base": {"--is-ancestor"},
            "check-ref-format": {"--branch"},
            "update-ref": set(),
            "show": {"--no-patch", "--quiet", "--format=%P"},
            "remote": set(),
            "merge-tree": {"--write-tree"},
            "cat-file": {"-p", "-t", "-e"},
        }
        if stage == "G5":
            # Manifest tests need owned local annotated tags and complete status output.
            commands.add("tag")
            flags["init"].add("-q")
            flags["rev-list"].update({"-n"})
            flags["status"].update({"--porcelain=v1", "--untracked-files=all"})
            flags["tag"] = {"-a", "-m"}

        def owned_config(repository):
            path = repository / (".git/config" if (repository / ".git").is_dir() else "config")
            if not path.exists():
                return configparser.RawConfigParser()
            if (
                path.is_symlink()
                or not path.resolve().is_relative_to(temporary)
                or path.stat().st_size > 65536
            ):
                raise AssertionError("Unsafe fixture Git config path")
            config = configparser.RawConfigParser(strict=False)
            config.read_string(path.read_text())
            for section in config.sections():
                if section == "core":
                    keys = {
                        "repositoryformatversion",
                        "filemode",
                        "bare",
                        "logallrefupdates",
                        "hookspath",
                    }
                    if (
                        config.has_option(section, "hookspath")
                        and config.get(section, "hookspath") != "/dev/null"
                    ):
                        raise AssertionError("Unreviewed repository hooks are refused")
                elif section == "user":
                    keys = {"name", "email"}
                elif section.startswith('remote "'):
                    keys = {"url", "fetch", "pushurl"}
                elif section.startswith('branch "'):
                    keys = {"remote", "merge"}
                else:
                    raise AssertionError("Unreviewed Git includes, filters or helpers are refused")
                if set(config.options(section)) - keys:
                    raise AssertionError("Unreviewed fixture Git config is refused")
            return config

        def owned_remote(value, cwd, *, push=False):
            if value == "origin":
                config = owned_config(cwd)
                key = (
                    "pushurl" if push and config.has_option('remote "origin"', "pushurl") else "url"
                )
                if not config.has_option('remote "origin"', key):
                    raise AssertionError("Fixture origin has no observed owned URL")
                value = config.get('remote "origin"', key)
            remote = (cwd / value).resolve()
            if not remote.is_relative_to(temporary) or not remote.is_dir() or ":" in value:
                raise AssertionError("Fixture transport escaped its owned local repository")
            owned_config(remote)
            return remote

        def fixture_popen(command, *arguments, **options):
            cwd = Path(options.get("cwd") or Path.cwd()).resolve()
            if (
                not git_mode
                or not isinstance(command, (list, tuple))
                or not command
                or command[0] not in {"git", git_binary}
                or not cwd.is_relative_to(temporary)
                or options.get("shell")
                or options.get("executable")
                or options.get("preexec_fn")
                or options.get("pass_fds")
            ):
                raise AssertionError("Only owned local Git children are permitted in G2 tests")
            argv = list(command[1:])
            index = 0
            hook_override = None
            while index < len(argv) and argv[index] == "-c":
                if index + 1 >= len(argv) or not argv[index + 1].startswith("core.hooksPath="):
                    raise AssertionError("Only the exact worker hooks override is permitted")
                hook = argv[index + 1].split("=", 1)[1]
                hook_override = hook
                if hook != "/dev/null" and not Path(hook).resolve().is_relative_to(temporary):
                    raise AssertionError("Hook path must be owned")
                index += 2
            if index >= len(argv) or argv[index] not in commands:
                raise AssertionError("Unsupported fixture Git command")
            operation = argv[index]
            owned_config(cwd)
            operands = [value for value in argv[index + 1 :] if not value.startswith("-")]
            if operation in {"clone", "fetch", "push"}:
                if not operands:
                    raise AssertionError("Fixture transport needs an explicit owned remote")
                owned_remote(operands[0], cwd, push=operation == "push")
                if operation == "clone" and (
                    len(operands) != 2
                    or not (cwd / operands[1]).resolve().is_relative_to(temporary)
                ):
                    raise AssertionError("Fixture clone destination escaped its owned root")
            if operation == "remote" and operands[:1] == ["add"]:
                if len(operands) != 3 or operands[1] != "origin":
                    raise AssertionError("Only the owned fixture origin is supported")
                owned_remote(operands[2], cwd)
            if any(
                value.startswith("-") and value not in flags[operation] | {"--"}
                for value in argv[index + 1 :]
            ):
                raise AssertionError("Unapproved fixture Git option")
            if hook_override not in {None, "/dev/null"}:
                from autofix.publication_guard import assert_publication_hook
                from autofix.repair_checks import RepairError

                push = argv[index + 1 :]
                if push[:1] == ["--"]:
                    push = push[1:]
                if operation != "push" or len(push) != 2 or ":refs/heads/" not in push[1]:
                    raise AssertionError("Worker hooks require one exact owned candidate/ref push")
                candidate, ref = push[1].split(":", 1)
                try:
                    assert_publication_hook(
                        Path(hook_override),
                        remote=push[0],
                        branch=ref.removeprefix("refs/heads/"),
                        candidate=candidate,
                    )
                except RepairError as exc:
                    raise AssertionError("Unapproved fixture hook code or binding") from exc
            if operation == "config":
                values = argv[index + 1 :]
                if values[:1] in (["--get"], ["--remove-section"]):
                    if len(values) != 2 or not values[1].startswith("branch."):
                        raise AssertionError("Unsupported owned branch config operation")
                elif (
                    len(values) != 2
                    or values[0]
                    not in {"user.name", "user.email", "core.hooksPath", "remote.origin.pushurl"}
                    or (values[0] == "core.hooksPath" and values[1] != "/dev/null")
                    or (
                        values[0] == "remote.origin.pushurl"
                        and values[1] != "disabled://worker-managed"
                    )
                ):
                    raise AssertionError(
                        "Unsupported fixture Git config; helpers/hooks are refused"
                    )
            for value in argv:
                if (
                    value
                    in {
                        "--global",
                        "--system",
                        "--force",
                        "--mirror",
                        "--no-verify",
                        "--recurse-submodules",
                        "-f",
                    }
                    or value.startswith(
                        (
                            "--force-",
                            "+",
                            "--git-dir",
                            "--work-tree",
                            "--upload-pack",
                            "--receive-pack",
                            "--exec",
                        )
                    )
                    or ("://" in value and value != "disabled://worker-managed")
                    or ".." in PurePosixPath(value).parts
                ):
                    raise AssertionError("Unsafe/nonlocal fixture Git argument")
                if (
                    value.startswith("/")
                    and value != "/dev/null"
                    and not Path(value).resolve().is_relative_to(temporary)
                ):
                    raise AssertionError("Git path escaped its owned fixture root")
            env = {"PATH": os.defpath, "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}
            home = temporary / "git-home"
            home.mkdir(mode=0o700, exist_ok=True)
            env.update(
                {
                    "HOME": str(home),
                    "XDG_CONFIG_HOME": str(home),
                    "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_CONFIG_GLOBAL": "/dev/null",
                    "GIT_ALLOW_PROTOCOL": "file",
                    "GIT_PROTOCOL_FROM_USER": "0",
                    "GIT_TERMINAL_PROMPT": "0",
                    "GIT_CONFIG_COUNT": "0",
                }
            )
            env.pop("SSH_AUTH_SOCK", None)
            env["GIT_SSH_COMMAND"] = "/bin/false"
            options["env"] = env
            options["start_new_session"] = True
            launching.allowed = True
            try:
                process = original_popen(
                    [
                        git_binary,
                        "-c",
                        "core.hooksPath=/dev/null",
                        "-c",
                        "core.fsmonitor=false",
                        "-c",
                        "commit.gpgsign=false",
                        *command[1:],
                    ],
                    *arguments,
                    **options,
                )
            finally:
                launching.allowed = False
            approved_children.add(process.pid)
            return process

        if git_mode:
            subprocess.Popen = fixture_popen

        def guard(event, args):
            if event == "subprocess.Popen" and git_mode and getattr(launching, "allowed", False):
                return
            if event in {"os.kill", "os.killpg"} and git_mode and args[0] in approved_children:
                return
            if event in {
                "socket.bind",
                "socket.connect",
                "socket.getaddrinfo",
                "subprocess.Popen",
                "os.system",
                "os.fork",
                "os.posix_spawn",
                "os.kill",
                "os.killpg",
            }:
                raise AssertionError(f"Native/network effect forbidden in source tests: {event}")
            if event == "sqlite3.connect":
                value = os.fspath(args[0])
                if value == ":memory:":
                    return
                if value.startswith("file:"):
                    value = unquote(value[5:].split("?", 1)[0])
                if not Path(value).resolve().is_relative_to(temporary):
                    raise AssertionError(
                        "Only owned disposable SQLite is permitted in source tests."
                    )
            if event == "open" and isinstance(args[0], (str, bytes, os.PathLike)):
                path = Path(os.fsdecode(args[0]))
                if path.name == ".env" or str(path).startswith("/proc/"):
                    raise AssertionError("Operational environment/process probes are forbidden.")
            if event in {"os.listdir", "os.scandir"} and args and args[0] == "/proc":
                raise AssertionError("Operational process inventory is forbidden in source tests.")

        sys.addaudithook(guard)
        import pytest

        evidence = None
        if evidence_directory is not None:
            from source_stage_evidence import SourceStageEvidence

            evidence = SourceStageEvidence(ROOT, evidence_directory, temporary, selections, stage)
        result = pytest.main(
            ["-q", "-p", "no:cacheprovider", "--basetemp", str(temporary / "pytest"), *selections],
            plugins=[evidence] if evidence is not None else None,
        )
    if evidence is not None:
        evidence.finish(result, temporary_removed=not temporary.exists())
    return result


if __name__ == "__main__":
    raise SystemExit(main())
