# Local verification: smallest useful capability

## Current behavior

The receiver continues to use SQLite. No database, Redis, Docker, browser or full app
environment is started by the receiver. An operator can provision a dedicated native
PostgreSQL 17 cluster with `bash deploy/setup-test-postgres.sh`, then explicitly select
`TEST_PG_PROJECT_IDS`. An empty project list keeps new database acquisitions disabled.
Ambient `PG*` and `DATABASE_URL` remain scrubbed; setting them in `.env` alone does not enable
tests. Only an acquired project-scoped Test Lease supplies generated fixture credentials.

`prompts/verification.md` defines the shared Verification Gate for coding jobs. Required
checks must reach the affected behavior and actually pass on the final working tree. A
missing required database/route/race check is a `needs_human` blocker before commit/push,
not a reason to publish after unrelated units. Existing code work is preserved for review.
This is prompt guidance, not a new hard test-attestation mechanism; publication verification
still independently establishes delivery, not correctness of every agent claim.

Role templates also contain minimum verification/scope safeguards and introduce no new
template variables. An already-running receiver can continue rendering those templates.
Reload the receiver when safe to activate updated code/configuration;
do not interrupt active jobs merely to reload a prompt change.

## Native PostgreSQL lane

Prefer a project-specific, operator-provisioned loopback PostgreSQL test server using the
same version as the target project's CI. Docker is optional: a native server or one bounded
PostgreSQL container can provide the same SQL capability. A full deployed app and Redis
are not prerequisites unless the selected checks actually require them.

A suitable disposable-database helper can create a fresh database, apply the complete
migration chain, execute explicit relevant test paths and refuse skipped required cases.
Inspect that helper at the authorized MR revision. Some projects provide an existing-server
mode; others default to Docker or silently raise worker limits. Repository documentation
does not by itself authorize infrastructure startup.

Use self-seeded fixture users/tenants for integration tests, not a personal application
account. A database role/connection is still necessary; it must be confined to a test-only
server and isolated fixtures. Browser/device acceptance may need a separate test login and
operator evidence, independently of SQL verification.

The implemented lane establishes:

1. An explicit project-scoped test capability and credential-safe environment delivery;
   no ambient production URLs, credential-file reads or blanket environment forwarding.
2. A disposable database ownership/lease record, appropriate migrations and permissions,
   bounded connection/control requests, and cleanup after success, failure and cancellation.
   Hard kills can bypass a helper's `finally`; recovery must identify only owned fixtures.
   Never reset/truncate an existing personal/staging/production database or sweep resources
   solely because their names resemble test resources.
3. Real worker/concurrency limits. Run heavy validation sequentially; inspect helpers rather
   than assume environment caps override hardcoded settings. Keep the configured single-agent
   deployment for a pilot, and measure combined agent/test/server RAM before expanding it.
4. Resource accounting outside the agent process tree. An operator's server or Docker daemon
   is not automatically included in or stopped by an agent's cgroup/job-tag cleanup. Budget
   those resources separately, and leave unowned servers/containers alone.
5. Exact-head regression execution with meaningful red-before/green-after evidence, executed
   counts, skipped/unavailable checks and teardown results. Full CI may need additional storage
   fixtures; a focused PostgreSQL lane is not a claim that every CI/device check ran locally.

## Setup and operation

The five-stage wizard targets Ubuntu 24.04/WSL with systemd. It opens official installation
documentation before package setup. PostgreSQL 17 plus client tooling is required; the
implementation uses `psql`, not a new Python database dependency. Installing server packages
can also create a distribution default `main` cluster; the wizard leaves other clusters alone.

Only `17/autofix` is created/configured, bound to `127.0.0.1` on the selected port. Default
shared buffers are 64 MiB and the separate systemd unit has a configurable 512 MiB cap with
swap disabled. These are operator limits, not measured requirements. Existing matching
test clusters are preserved; an unrelated existing cluster with that name is refused.
The cluster is manual-start by default; the wizard optionally offers systemd startup.
Neither choice launches an application stack.

Stage 2 normalizes the IPv4 setting to `listen_addresses = '127.0.0.1'` and runs PostgreSQL's
configuration parser before starting. PostgreSQL-common's writer can mistake an unquoted
IPv4 address for a numeric value. A rerun accepts the original bare or quoted cluster
identity, verifies the staged UUID/port and existing cap, repairs only the known loopback
literal, and preserves a one-time `.autofix-unquoted.bak` configuration backup. It does not
recreate/reset the cluster or overwrite unrelated tuning. Unexpected identity/port/listen
settings require manual review instead of automatic repair.

Wizard values/passwords are first written to a mode-600 staging file inside private state.
Interrupted setup does not partially enable the live `.env`. The controller role and control
database are bootstrapped only after the server's explicit cluster identity and version match.
The controller is privileged **only on that dedicated test server** and never forwarded to a
job. The control database's CONNECT permission is revoked from PUBLIC. Each job role is a
new never-reused LOGIN/CREATEDB role, without superuser, role creation, replication or RLS bypass.
Tests can connect to `postgres` maintenance and create sibling fixture DBs, but do not own it.

The controller registry records role OID, marker, project and state-directory owner identity.
On teardown the app disables the job role, terminates its sessions, enumerates databases by
that exact owner OID, drops only those non-protected databases, drops the role and verifies
registry removal. This covers nested fixture databases that the outer project helper would
otherwise miss. A changed role OID, server UUID, owner, protected DB or unreadable record
stops destructive cleanup for human review; evidence is retained. Startup retries owned
cleanup only after the receiver's exclusive state lock. A moved state directory requires
review rather than guessing a previous owner's resources.

The app copies an owned helper into the authorized clone's `.git` directory and supplies its
invocation in the coding prompt. It runs `pnpm migrate`, then selected Vitest paths one at a
time with fork/worker caps and no file parallelism. Required result JSON must report nonzero
executed tests, all passed, zero pending/todo/skipped cases. Each individual command has a
default 600-second timeout; that is not an overall agent watchdog. The helper is removed
on graceful completion. A hard kill can leave an inert helper file in `.git`; it contains
no credentials, cannot run without a supplied lease, and must not be swept by broad file
deletion. Database roles/owned fixtures are recovered independently. Project S3/browser/device
suites still require their own explicit
capabilities; an accepted UAT filename can still use a fake DB, so choose tests by actual seam.

`autofix test-pg check` verifies authentication/identity. `autofix test-pg smoke --project ID`
uses a separate durable owner/lock and tests a restricted role plus nested database cleanup;
it does not clean live agent leases or run LLM/GitLab/app tests. Setup activates scope only
after these checks, atomically preserving unrelated `.env` settings and keeping one agent.
No native cluster is provisioned by the agent during implementation, and no MR is retried.

When the server is stopped/unavailable, fixture cleanup is retained/deferred and database
jobs fail closed; the webhook receiver keeps running. Start the test cluster and reload the
idle receiver to retry retained cleanup. To disable new acquisitions, clear project IDs but
retain the controller profile until prior leases have been cleaned. Never manually sweep
databases by prefix or delete lease records to hide a failed teardown.

As with existing v1 guardrails, running as the Linux user is not a hard OS sandbox. Keeping
administrative credentials out of job environments reduces exposure but cannot isolate
same-user arbitrary shell access. Protect configuration/state and use no real app data on
this cluster. A hard isolation requirement would need a separate OS user or sandbox.

## Review before another repair window

Classify each reported finding against the exact source revision, approved issue scope and
security decisions: confirmed defect, supported risk needing runtime proof, false positive,
or unclear requirement. An AI verdict alone is not proof, and an old assertion may be stale
when an approved decision changes behavior.

For SQL/route/concurrency changes, use the real database-backed path. A gate test must prove
that its intended operation is reached, the correct point is paused, and the relevant side
effect completes before asserting. A longer timeout cannot repair an unreachable operation.
Pure parsing/composition defects usually need focused unit/property regressions instead of
additional infrastructure.

Keep local verification, CI success, review approval and full issue acceptance separate.
Required Browser/profile/device behavior cannot silently become a follow-up while retaining
a complete issue-closing claim. Explicitly approve a scope split or complete the requirement;
use selective CI/staging/operator evidence for real-device behavior.

Respect the existing repair budget. A manual counter reset is not new correctness evidence;
repeated unresolved security/spec concerns warrant human review before another repair window.
Private project/security audits belong in protected local state, not a potentially public
repository. No monitoring schema or future dashboard database choice is established here.
