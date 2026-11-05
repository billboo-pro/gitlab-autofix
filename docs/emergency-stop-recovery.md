# Owner emergency stop and held recovery — source runbook

**G3 source preparation, 2026-11-05. No operational execution is authorized.**

The [execution plan](live-readiness-execution-plan.md) governs every permission.
Commands below are future owner instructions, not approval to inspect processes,
start/stop an installed unit, access operational state/accounts, contact GitLab,
recover native resources, migrate, change ingress or enable automation now.
G3 uses disposable state and fake transport only; installed unit/main PID/cgroups,
native shutdown, real HTTPS/browser behavior and actual preservation remain G6.

## Safety invariants

- A hold blocks new admissions/launches/publication admissions. Already admitted
  work or a push may drain. It is not cancellation, refund, rollback or proof that
  an in-flight effect did not happen. Keep partial work and uncertainty.
- Every start/reboot/manual restart enters hold. Neither Dashboard Operator can
  resume automation through HTTP/UI. Owner-local enablement requires the identified
  Runtime/release/configuration/Standing Automation Policy and readiness evidence.
- Do not restore an older state/backup after any newer committed effect, including
  authentication, session, audit or control writes. Use the schema-compatible held
  fallback; arbitrary historical binaries are not a rollback procedure.
- Unknown effects, missing mandatory audit evidence, cleanup failure or unsupported
  reconciliation stay held. No direct-SQL clearing, fabricated observations,
  automatic replay/retry, bulk backlog release or budget/claim/history reset.
- Same-Linux-user agents are trusted/non-adversarial. Private workspaces, tool rules
  and independent checks are soft guardrails, not compromised-agent containment.

## 1. Prefer a deliberate normal hold and quiescent stop

Only with the separately recorded permission for the actual release/state/unit:

1. Either authenticated operator requests **Automation Hold**, or the OS owner
   uses `autofix automation hold --runtime-id OBSERVED_ID`. Preserve the exact intent
   and its result. A stale Runtime ID refuses; never retry with silently changed
   input. A historical replay is not a fresh hold of another Runtime.
2. Observe held/draining, admitted work/publication counts and reconciliation state.
   A lost response is an unknown control outcome, not proof of no effect. Use a
   deliberate identical retry only with its original principal/request binding.
3. The owner stops the identified unit (`systemctl stop gitlab-autofix.service`,
   with the separately approved privilege). Do not substitute `restart` or launch
   another process while normal stop is pending.
4. The repository policy is `Restart=no`, `TimeoutStopSec=infinity`,
   `KillSignal=SIGTERM`, `KillMode=mixed`. The direct release interpreter is the
   main process; no `uv run` wrapper or dependency synchronization occurs at start.
   Rendering/installing the actual pinned interpreter/unit is separate G5/G6 work.
5. Normal source shutdown closes HTTP admission, establishes the execution hold,
   stops accepts, drains admitted WSGI work/iterable close and actual dispatcher
   exit, then worker finalization. Runtime ownership lasts through cleanup.
   A stopping observation can precede the completed database hold transition;
   do not claim an instantaneous freeze or interpret a listener close as quiescence.

An unbounded stop can remain pending when a dependency or child will not reach its
boundary. That is a reason for an explicit owner decision, not an automatic timeout
or permission to drop ownership. `KillMode=mixed` can kill residual cgroup processes
when the main process exits; infinity does not prevent external kills, OOM or reboot.
Native main-PID/scope behavior must be verified under G6, not inferred from this file.

## 2. Explicit emergency escalation

If exposure or uncertain effects require an emergency stop:

1. Name the release, exact installed unit and individually recorded owned run
   markers; record the failure, observed time, required signal/resource scope and
   owner approval in protected storage. Do not dump environment, credentials,
   cookies, request keys, accounts or confidential target content into repository notes.
2. Try the supported hold if available. If audit recording fails but state remains
   writable, the source control establishes a safety fence and returns unavailable,
   not normal audited success. Its durable missing-evidence marker blocks enablement.
   If the store itself cannot establish a fence, report that uncertainty honestly.
3. With explicit approval, escalate against **only the identified unit/owned
   resources**, using the syntax supported by the separately inspected installation.
   This runbook does not pre-approve `systemctl kill`, sudo, forced signals or scans.
   Never use broad `pkill`/`killall`, process-name guessing or unrelated cgroups.
4. Agent scopes can be outside the main unit's cgroup. Killing the main unit alone
   is not evidence that its owned children/test leases are gone. Separately verify
   recorded scope ownership and resource teardown; a matching name prefix alone
   is not ownership. PG cleanup requires its own exact capability/permission.
5. Keep reports, candidates, claims, charged attempts, pending controls/receipts and
   partial publication. A kill/disconnect is not cancellation completion, a refund,
   delivery failure or publication undo. Do not restart blindly.

## 3. Stopped-owner reconciliation and compatible held recovery

- Confirm the owning process/resources are quiescent through approved observations.
  Inventory the selected running job, pending action/receipt, effect and lease records
  without executing the preserved queue. Acquire exclusive state ownership; a stale
  PID, unlocked descriptor or closed port alone is insufficient native evidence.
- `autofix automation recover` selects one `--job-id`, `--action-id` or `--receipt-id`
  plus its `--approval-ref`. It never launches/replays work. Job recovery with
  `--owned-processes` requires separate permission for the recorded marker; it does
  not imply PG/browser cleanup, network access or reconciliation of publication.
- Unknown pushes/MR writes require separately approved independent observations of
  the exact target/revision. Preserve later competing/new effects; do not repin,
  force-push, merge, delete a branch/MR or overwrite newer state to obtain certainty.
- Missing audit evidence is not erased by restoring logging or restarting. The G3
  source has no automatic gap-clearing/re-enable operation. If a supported reviewed
  reconciliation interface is unavailable, stop and return that decision to the
  owner; do not improvise a database edit or assert recovered readiness.
- Select the coordinated **schema-compatible held fallback** and its matching
  frontend/configuration/policy manifest only after G4/G5 qualification. G3 has not
  built or tested a release/fallback artifact. Preserve newer state and reconcile
  effects; pre-new-effects backup restoration is a different, explicitly scoped path.
- A separately approved held start still cannot claim historical jobs. Each old
  record needs its reviewed disposition. New owner enablement is distinct from
  historical release and remains blocked until all readiness/reconciliation checks pass.

## 4. Selected dashboard-account recovery

Only under explicit account/state approval, using the compatible release locally:

```text
autofix monitoring account-recover --username EXACT_DISABLED_USERNAME
```

Two hidden matching password prompts are required. Recovery selects one existing
disabled identity, uses a new password, re-enables that same ID/username, rotates its
version, revokes both local/private sessions and clears only its account throttle.
The change and audit record commit together or neither commits. Other accounts,
global abuse protection, admitted jobs, original actors/request ownership, claims
and budgets remain unchanged. There is no HTTP/signup/recovery route.

An enabled account uses the separate `password-reset` operation; reset does not
re-enable a disabled account. Concurrent selected-account changes refuse recovery
rather than repinning. Provisioning a replacement identity is not owner recovery.

## 5. Audit policy and review

New typed security/access metadata defaults to 30 days. An explicit longer policy
is a durable floor; another default adapter or restart cannot silently shorten it.
Routine actor/resource/audience/outcome polling aggregates into UTC 60-second
windows; deliberate downloads/security/control events stay individual. Counts and
metadata are bounded; this is not a production disk-capacity or secure-erasure claim.

Access/audit writes remove at most 500 expired audit rows per call, never operational
history/content or authenticated sessions. Constructor/held startup does not prune.
The public `SecurityAudit.prune()` interface is stopped-OS-owner **audit-only**
maintenance; its actual invocation/state scope still requires approval. Do not use
the broad operational retention module as a held exception. Protected owner-local
`SecurityAudit.events()` observations exclude expired rows and all credential/content
material; no HTTP audit/admin feed or expanded operator authority was added.

Record exact source/release/configuration/policy/schema and target identities,
observed outcomes and uncertainty, fixture/resource cleanup and owner go/no-go.
Repository notes contain sanitized counts/references only. Readiness is not activation.
