# G2 lifecycle slice — source-only evidence

**2026-11-04. One completed slice; G2 exit and later gates remain incomplete.**

Authority: the owner-confirmed [G2 seams](live-readiness-g2-spec.md), under the
[execution plan](live-readiness-execution-plan.md). This slice uses only owned
temporary SQLite/Git, fake GitLab/candidate/check/controller dependencies and the
already permitted worker pre-push guard. It installs no operational policy and
does not execute a real agent, model, PostgreSQL client/server, browser or service.

## Corrections locked down red → green

1. **Agent teardown before verification/delivery.** The failing worker fixture
   showed a changed remote branch despite cleanup failure. `AgentRuns.execute()`
   now independently completes agent cleanup before running checks. Cleanup errors
   preserve candidate/report details and require hold/reconciliation.
2. **Independent check process teardown.** A passing report plus a failing check
   cleanup previously produced `published`. `RepairChecks.run()` now requires its
   supervisor cleanup for each command and binds that teardown to `CheckedCandidate`.
   Failure cannot authorize delivery. The native supervisor implementation also
   refuses an unreaped parent or still-observed tagged children; native behavior
   was not run or qualified in this slice.
3. **Honest late-error evidence.** A final cleanup error previously hid already
   observed publication behind an unverified default report. The Agent Run now
   retains its publication conclusion before final teardown, so Human-Required
   Outcomes preserve known delivery rather than imply rollback.

`Automation.record_cleanup_failure()` retains an unknown cleanup effect for the
bound job/epoch. Terminal reporting and later fixture-resource cleanup do not
erase that uncertainty, resume work, refund attempts or release claims.

## Observed lifecycle matrix

All **20** cases in `tests/test_general_automation_lifecycle.py` passed:

| Cases | Observed behavior |
| --- | --- |
| Agent/check cleanup failures (2) | Candidate retained, branch unchanged, execution held and reconciliation required |
| Cancellation after preparation (3 coding classes) | Local candidate retained, no delivery; charged MR budgets/claims preserved |
| Cancellation during worker checks (1) | Owned diagnostics retained/redacted, no push |
| Exhausted MR budgets (repair/reused issue, 2) | No agent launch or refund; originating issue and resolved MR remain distinct |
| Pipeline duplicate receipts (1) | One job, claim and attempt through queued/running/terminal redelivery |
| Manual replay/busy/terminal/principal races (1) | Original request binding/report/effects retained; no ownership transfer or extra work |
| Cancellation before launch (queued/claimed, 2) | No attempt/claim; historical control replay does not execute work |
| Interruption/restart/selected recovery (1) | Running and queued records preserved; restart held, no implicit recovery/replay/refund |
| Fresh check leases and teardown (2) | Agent resources closed before a distinct worker lease; cleanup failure preserves owned lease evidence and blocks publication |
| Late cleanup failure (1) | Already observed delivery retained, outcome requires review and reconciliation |
| Issue redelivery (new/reused, 2) | One original job/delivery; no extra branch/MR or charge |
| Shared resolved branch (1) | Competing issue waits without charge; original request identity is retained |
| Cancellation after admitted delivery (1) | Cancellation retains independently observed publication; no undo/refund |

The lease cases use the real `TestDatabases`/`DatabaseLease` source interfaces with
an in-process owned controller and result producer. They establish lifecycle logic,
not a real PostgreSQL connection, migration, meaningful project oracle or acceptance.
The default source-stage subprocess/network guard remained active except for the
explicit G2-owned Git/guard children. No native cancellation/recovery sweep was run.

## Fresh verification and source checkpoint

- **109 passed:** 47 current G2 cases plus 62 selected G1/auth/account regressions.
  The run selected only the six confirmed G2 files, five G1 automation files,
  `tests/test_monitoring_auth.py` and the seven confirmed account cases.
- Focused Ruff lint passed; **22 files** passed its format check.
- `git diff --check` passed. No frontend declaration or bundle was changed.
- Backend HEAD remains `60a0d8d501d99bd98e57c6d63567f9b090dea83e`.
  Existing owner work and these changes remain uncommitted. HEAD is neither the
  current source-content identity nor a release, and the combined diff is not
  exclusively this agent's work.
- Protected checkpoint:
  `/tmp/opencode/live-readiness-g2-lifecycle-evidence-GvThy6OB/`.
  `selected-tests.txt`, `ruff-check.txt`, `ruff-format.txt`, `diff-check.txt` and
  `source-identities.json` record results, toolchain and content hashes. This is a
  slice checkpoint, not the final per-case G2 identity/qualification ledger.
- Disposable state/clones/reporters were cleaned by the guarded runner after
  preservation/teardown assertions; synthetic lease resources were explicitly
  cleaned through their owned fake controller. The protected result checkpoint
  contains source identities and sanitized output, not operational state.

Scope exception: an ancestor `AGENTS.md` glob returned unrelated pathname metadata,
including historical operational workspace names. No returned file was opened;
no operational content/configuration/account/backlog was read or changed. The
exception is recorded rather than claiming that no out-of-repository discovery
occurred. All subsequent inspection was source-scoped.

## Next authorized slice

Continue policy-bound publication race and partial/unknown-write cases, then review
policy/coverage/runner/guard/package compatibility and bind the final G2 ledger.
Unsupported mandatory coverage remains blocked. Owner review of completed G2
evidence is still required; this slice does not authorize G3 or operational/live,
source-versioning, release or activation work.
