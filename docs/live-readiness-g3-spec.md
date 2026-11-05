# Live readiness G3 — proposed interfaces and offline test seams

**Prepared 2026-11-04; owner confirmed G3 interfaces/offline seams on 2026-11-05.**

The owner accepted [G2 source/offline evidence](live-readiness-g2-evidence.md) and
requested continuation to G3, then selected **Approve G3 seams**. The interfaces,
semantics and exact guarded selections below are authorized for source-only
implementation and offline testing under
[the execution plan](live-readiness-execution-plan.md). This is not a G3 pass.
Q1–Q24 remain accepted; operational and later-gate permissions are not reopened
or inferred.

## Scope and preserved restrictions

- Prepare backend/frontend source, additive audit schema, selected tests, repository
  service template and source runbooks. Preserve the existing uncommitted owner work
  in both `gitlab-autofix` and `../gitlab-autofix-frontend`.
- Implementation, after confirmation, uses synthetic identities, two disposable
  accounts, private temporary SQLite and owned evidence files under `/tmp/opencode`.
  Dependencies, check/capability adapters and transport observations are fake.
- No operational `.env`, project/policy configuration, SQLite/accounts/backlog,
  installed unit, processes, SSH, Funnel, tailnet or ingress inspection/mutation.
  No service startup, native socket/listener, browser, PG, model/agent/MCP process,
  company GitLab contact or real publication.
- No dependency installation/update, `dist` overwrite, wheel/release build,
  repository initialization/commit/tag/push or remote creation. G4 copy/inspection,
  G5 versioning/release, every G6 permission and activation remain separate.
- At preparation, the 74 G2 source hashes and case-ledger hash still matched the
  accepted snapshot. No application test or Runtime/Store construction was run.
  An ancestor-instruction glob returned unrelated pathname metadata; no returned
  file was opened. Subsequent instruction checks used exact paths only.

## Source findings

1. `BrowserAuthentication` already preserves distinct accounts, audience-bound
   sessions and transaction-time control authorization. Its password reset does
   not re-enable a disabled account. There is no atomic selected-account recovery.
2. Durable Operator Actions/refusals and webhook receipts exist, but there is no
   complete metadata-only authentication/account/access audit. Existing action,
   report, claim and request-binding retention must not become the new audit policy.
3. Confidential logs/artifacts are authenticated at request entry. G3 must record
   access without copying content or credentials and test revocation during reads.
4. G1 already provides held/draining/unknown UI, symmetric hold and no resume/admin
   control. G3 should qualify those interfaces and close gaps, not duplicate them.
5. `HTTPServing.stop()` drains HTTP work before `Runtime.stop()` establishes its
   shutdown hold. An explicit pre-drain transition must fence late execution
   admission while retaining ownership through HTTP/worker finalization.
6. The repository template still specifies `Restart=on-failure`, a 30-second stop
   deadline and initial control-group signalling. These conflict with manual
   restart and admitted-work draining. The installed unit remains uninspected.

## Proposed modules and interfaces

### 1. Security audit: one validated metadata writer

Introduce a deep `SecurityAudit` module shared by authentication, owner-local
administration, Operator Controls and monitoring reads. Its small interface records
validated events using an optional caller-owned transaction, aggregates polling,
and expires only its own metadata. An injected clock makes windows deterministic.

- Event families: login/logout and authentication refusals; account create,
  password reset, disable, session revoke and recovery; control admission/result,
  refusal and deliberate replay; operational metadata/log reads and individual
  artifact downloads. Neither operator gets different rights or visibility.
- Allow only enumerated event/outcome/reason/audience categories, verified account
  UUIDs or derived OS-owner UID, canonical numeric/UUID resource identities,
  server-generated correlation IDs, timestamps and bounded counters. Keep each
  serialized event within 1 KiB; reject unexpected fields and invalid identities.
- Exclude usernames/actor labels, submitted account names, passwords/hashes,
  cookie/session identifiers or digests, CSRF, raw request keys or their hashes,
  bodies/query strings, cursors, headers/IPs/forwarded identities, paths/filenames,
  target titles, diagnostics and confidential content. Existing credential/request
  storage is not copied into audit. Unknown unauthenticated actors remain anonymous;
  a supplied username or identity header is not an authenticated principal.
- Record successful authentication/admin/control effects and their audit metadata
  in the same transaction. Commit refusal metadata before raising its public error;
  do not insert a refusal into a transaction that the exception then rolls back.
  Replays are observations of the original intent, never new execution permission.
- HTTP policy/parser/session/CSRF refusals also receive safe metadata, including
  failures before a principal is established. Normalize from known route categories,
  not arbitrary request text. Avoid double-counting the same logical event.
- An audit failure blocks ordinary mutation, account recovery and confidential
  response release with a bounded unavailable result. Audit is not a replacement
  for existing authentication, ownership, CSRF, idempotency or hold guards.
- A safety hold must not leave execution enabled merely because audit recording
  failed: if state is still writable, establish the held fence, report the audit
  failure rather than normal audited success, and require owner review. Never
  fabricate missing audit evidence or automatically retry the original effect.

### 2. Access aggregation and independent retention

- Aggregate routine polling into UTC-aligned 60-second windows keyed by verified
  actor, audience, route/resource category, canonical subject and outcome. Retain
  count and first/last observation; separate accounts/resources/windows do not mix.
  Log-tail polling is aggregated without storing log text, offsets or cursors.
- Record each deliberate artifact download individually, even repeated downloads
  within the same minute. Record admitted/served or refused access, not proof that
  the browser received, saved or accepted all bytes. No response body inspection.
- Recheck current principal/account version and audience at the confidential-read
  release seam, with the audit write, so revocation/recovery winning the read race
  prevents response release. No long SQLite write lock across content-file reads.
- New audit metadata defaults to **30 days**; an explicit applicable longer policy
  is supported, never silently shortened or disabled. Routine aggregation does not
  collapse deliberate security/control/download events.
- Logical expiry uses the policy cutoff; physical pruning removes at most **500
  expired audit rows per call**, using indexed bounded selection. No eviction of
  unexpired mandatory events merely to manufacture a size bound. This is bounded
  metadata/batch/window evidence, not a measured production capacity guarantee.
- No audit initialization/pruning at Store/Runtime construction or held startup.
  Explicit access/audit writes may perform bounded expiry of audit metadata only;
  a stopped-owner audit-only maintenance seam handles an otherwise idle store.
  Never call broad operational `MonitoringRetention.prune()` as a held exception.
- Do not change jobs/reports/actions, durable request ownership, claims, budgets,
  backups or authenticated-session lifetime. No idle/absolute session timeout,
  content-file cleanup, operational-history pruning or implicit database vacuum.

### 3. Passive schema compatibility and selected-account recovery

Install audit tables/indexes through explicit `Store.upgrade()` only. Advance the
monitoring schema identity additively; ordinary passive open must refuse missing,
malformed or future audit schema without preparing, backing up or writing it.
Preserve prior records and create no fabricated historical audit observations.
Only synthetic G2-era state is upgraded here; actual-state rehearsal is G4.

Add `BrowserAuthentication.recover_account(username, password)` and owner-local
`autofix monitoring account-recover --username NAME`:

- Always select an explicit existing disabled account. Missing/ambiguous/enabled
  subjects refuse; no replacement account, bulk enable or standalone HTTP enable.
- Derive and verify local OS ownership, never a caller-supplied dashboard actor.
  Prompt twice without echo; no password argument/environment input or output.
- Require a new valid password. In one transaction re-enable the same ID/username,
  rotate its password/version, revoke all of its local/private sessions, clear only
  its account throttle and record recovery metadata. Audit/error failure rolls the
  recovery back; recheck the selected version against concurrent administration.
- Preserve the other operator's credentials/sessions/throttle, global abuse
  backstop, admitted jobs, original actors/request ownership, claims and budgets.
  Existing password reset remains distinct and never silently re-enables an account.
- Recovery is an authentication operation, not Automation Hold release, work
  recovery or historical disposition. No signup/admin/recovery HTTP/UI route.

### 4. Source lifecycle, template and emergency runbook

- Add an idempotent Runtime shutdown-admission interface used before HTTP draining:
  mark stopping, establish hold and stop claiming; do not cancel admitted workers,
  set their cancellation event prematurely or release `service.lock` early.
- Keep the public `HTTPServing.start()/request_stop()/wait()/stop()` interface.
  Inject a narrow serving-transport adapter for listener binding/pumping/closing
  and dispatcher quiescence. The production adapter keeps pinned Waitress 3.0.2
  behavior; an in-process fake exercises orchestration without opening sockets.
- Close admission, establish shutdown hold, stop accepts, drain admitted WSGI work
  and iterables, wait for actual dispatcher exit, then drain/finalize workers and
  release Runtime ownership. A finite dispatcher timeout is not quiescence.
  Bind/I/O/cleanup failure does not activate another adapter or erase uncertainty.
- Repository template direction: `Restart=no`, `TimeoutStopSec=infinity`, explicit
  main-process SIGTERM and `KillMode=mixed`. Use a direct identified Python entrypoint
  rather than an `uv run` startup wrapper/dependency synchronization. Final immutable
  interpreter/release identity is G5; installed main-PID/cgroup behavior is G6.
- `KillMode=mixed` can still kill residual cgroup processes when the main process
  exits. The main process must therefore outlive normal finalization. No claim that
  infinity prevents every forced stop, host reboot, OOM or external signal.
- Write `docs/emergency-stop-recovery.md`: separately authorized normal hold/stop,
  explicit emergency escalation against the identified unit/owned run markers,
  preservation of partial/unknown effects, selected stopped-owner recovery and
  compatible held fallback. No broad process kill, automatic restart/retry, budget
  refund, publication undo, direct-SQL bypass or older backup overwrite after new
  effects. Unsupported reconciliation stays held and returns to the owner.
- Documentation commands are future instructions, not approval to inspect or run
  systemd, native process recovery, migration, ingress or operational accounts now.

### 5. Existing UI and contract

Use the existing Health automation projection and deliberate hold control. Qualify
held/draining/unknown/stopping, stale observations, account switch/revocation and
late-response fencing. No dashboard enable, account administration or maintenance
bypass. Prefer no new HTTP operation/field; if paired declarations must change,
name and confirm that change before coding rather than expanding this interface.

## Exact offline seams proposed for confirmation

| Selected file / public seam | Required evidence | Explicitly deferred |
| --- | --- | --- |
| `tests/test_security_audit.py` — audit/auth/control transaction interfaces | Validated fields, privacy sentinels, successful/refused/replayed events, rollback/failure and safety-hold behavior | Real security traffic and organizational retention approval |
| `tests/test_security_audit_http.py` — production Flask test-client adapter | Two principals; parser/authority/session/CSRF refusals; reads/log aggregation/downloads; revocation during release; no admin/resume bypass | Real TLS/cookies/browser/native transport |
| `tests/test_security_audit_retention.py` — clock/audit/Store seams | Exact 60-second/cutoff behavior, bounded batches, longer policy, preserved sessions/history/request/claim/budget records, passive schema refusal and synthetic upgrade rollback | Actual-state copy/migration, disk erasure/capacity and fallback release |
| `tests/test_monitoring_account_recovery.py` — BrowserAuthentication and CLI parser/dispatch | Explicit disabled subject, owner authority, hidden prompts, atomic rollback/races, identity and other-account/work preservation | Operational account administration |
| `tests/test_lifecycle_preparation.py` — Runtime/HTTPServing with fake transport; template renderer | Early shutdown hold, late admission refusal, retained lock through WSGI/dispatcher/worker finalization, failure/idempotence/restart-held behavior, source manual-restart policy | Native listeners, installed unit/main PID/cgroups and emergency signals |

Backend regressions: the five G1 `tests/test_automation_*.py` files,
`tests/test_monitoring_auth.py`, and the same seven account cases named in
`scripts/test_source_stage.py`. Contract validation remains in process. Do not run
whole `test_serving`, `test_cli`, account/migration/retention suites or broad tests.

If shared Store/control/lifecycle edits affect G2, rerun the exact six G2 files
listed in its specification, under the existing separate G2 local-Git guard only.
No new Git operation/transport/permission is added by G3.

Frontend: the existing guarded selection in `../gitlab-autofix-frontend`:
`src/controls/AutomationHold.test.tsx`, `src/api/controls.test.ts`,
`src/controls/Controls.test.tsx`, `src/screens/Overview.test.tsx` and
`src/fixtures/contract.test.ts`. TypeScript and focused ESLint are source checks;
no dev/preview/build/browser process or new dependency. These are fixture/jsdom
observations, not native/browser proof.

Extend the backend runner with an explicit **G3 no-subprocess mode** and exact
allowlist before collection. Preserve the default G1 prohibition and separate G2
Git lane. Deny network/listeners/subprocesses/signals, operational `.env` and `/proc`
probes, and SQLite outside the runner-owned root. Use explicitly constructed
Settings and CLI `parser()/dispatch()`, never operational `Settings.load()`/`main()`
or `doctor`. Fake transports/tool paths do not certify installed behavior.

## Confirmation and exit

Confirm these interfaces, failure/privacy/retention/recovery/shutdown semantics,
selected files and narrowly separated fixture permissions **before coding**.
Implement vertical red → green slices and retain per-case source/config/schema/
principal/scope bindings, observed results and cleanup in protected evidence.
Extend the metadata-only collector for G3 without exporting credentials, audit
rows containing account identities, content or state snapshots into repository notes.

G3 exits with fresh selected offline evidence and the source template/runbook
reconciliation, then owner acceptance. Missing required behavior remains a blocker.
If another seam/resource/contract or permission is needed, stop and ask. Do not
start G4, version a release, perform live/native checks or activate after a G3 pass.

Documentation references: [Flask request lifecycle](https://flask.palletsprojects.com/en/stable/lifecycle/),
[Waitress dispatcher source](https://github.com/Pylons/waitress/blob/v3.0.2/src/waitress/task.py),
[systemd kill policy](https://www.freedesktop.org/software/systemd/man/latest/systemd.kill.html)
and [service policy](https://www.freedesktop.org/software/systemd/man/latest/systemd.service.html).
These explain source semantics; no installed/version/account fact was inspected.
