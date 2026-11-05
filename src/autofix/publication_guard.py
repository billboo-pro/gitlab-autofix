"""Worker-owned pre-push validation of advertised authority, without force flags."""

import hashlib
import os
import re
import sys
from pathlib import Path

from autofix.repair_checks import RepairError

OID = re.compile(r"^[a-f0-9]{40}$")
_OWNED_HOOKS = {}


def publication_hook(
    directory: Path, *, remote: str, branch: str, candidate: str, expected: str | None
):
    if not OID.fullmatch(candidate) or (expected is not None and not OID.fullmatch(expected)):
        raise RepairError("Publication guard needs exact candidate/expected revision")
    if not branch or branch.startswith(("-", "/")) or any(ord(char) < 32 for char in branch):
        raise RepairError("Publication guard branch is unsafe")
    if directory.is_symlink() or directory.exists():
        raise RepairError("Publication guard requires a new private owned directory")
    directory.mkdir(mode=0o700, parents=True)
    if directory.stat().st_uid != os.getuid():
        raise RepairError("Publication guard directory is not locally owned")
    values = (remote, f"refs/heads/{branch}", candidate, expected or "0" * 40)
    script = f"""#!{sys.executable}
import sys
remote, ref, candidate, expected = {values!r}
lines = sys.stdin.read(4097)
valid = len(lines) <= 4096 and len(sys.argv) == 3 and sys.argv[2] == remote
rows = lines.splitlines()
valid = valid and len(rows) == 1
if valid:
    fields = rows[0].split()
    valid = len(fields) == 4 and fields[1:] == [candidate, ref, expected]
if not valid:
    sys.stderr.write("Worker publication authority changed; push refused.\\n")
    sys.exit(1)
"""
    path = directory / "pre-push"
    path.write_text(script)
    path.chmod(0o700)
    _OWNED_HOOKS[directory.resolve()] = (values, hashlib.sha256(script.encode()).hexdigest())
    return directory


def assert_publication_hook(directory: Path, *, remote: str, branch: str, candidate: str):
    """Only the exact worker-created code/binding is an approved hook process."""
    registration = _OWNED_HOOKS.get(directory.resolve())
    path = directory / "pre-push"
    if (
        registration is None
        or directory.is_symlink()
        or path.is_symlink()
        or not path.is_file()
        or directory.stat().st_uid != os.getuid()
        or directory.stat().st_mode & 0o077
        or path.stat().st_uid != os.getuid()
        or path.stat().st_mode & 0o077
        or path.stat().st_size > 4096
        or registration[0][:3] != (remote, f"refs/heads/{branch}", candidate)
        or hashlib.sha256(path.read_bytes()).hexdigest() != registration[1]
    ):
        raise RepairError("Worker publication hook identity or binding is not current")
