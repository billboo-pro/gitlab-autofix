#!/usr/bin/env bash
# Run the test suite with the approved temp root.
#
# The state-snapshot/rehearsal tests require their capture destination to live
# under /tmp/opencode (a deliberate safety boundary in StateSnapshot.capture).
# Pytest derives tmp_path from TMPDIR, so this wrapper pins it.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export TMPDIR=/tmp/opencode
mkdir -p "$TMPDIR"
cd "$root"
exec uv run pytest "$@"
