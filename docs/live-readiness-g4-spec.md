# Live readiness G4 — bounded actual-state rehearsal specification

**2026-11-05. Owner confirmed target/copy scope and selected Approve G4 seams.**

The owner accepted [G3 source evidence](live-readiness-g3-evidence.md), requested
G4, confirmed stopped/paused writers and approved the exact target and private
copy-only scope below. This document confirms the remaining interfaces/tests before
execution under [the execution plan](live-readiness-execution-plan.md). The owner
subsequently confirmed the interfaces, exact selections, bounds and copy-only
scenarios below. Implementation and the one approved rehearsal are now authorized;
this is not gate acceptance or permission for later stages.

## Approved resources and retained prohibitions

- Exact original database:
  `/home/hrywi/.local/state/gitlab-autofix/autofix.sqlite3`.
- Only its present `-wal`/`-shm` sidecars and existing sibling `service.lock` may
  be read/checked. No directory sweep, `.env`, configuration/policy files, logs,
  artifacts, workspaces, older backups or unrelated state access is implied.
- The owner separately approved existence/metadata-only checking of the exact
  `autofix.sqlite3-journal` filename. Presence refuses capture; no journal content
  read/copy/recovery/checkpoint/deletion is authorized.
- The owner confirmed **service stopped; all other local writers paused**. This
  attestation is a prerequisite, not an inferred installed/process observation.
  A nonblocking exclusive lock on the existing ownership file and stable file
  identity/content checks still gate capture. A missing/busy/unsafe lock refuses;
  never create/chmod/repair an original lock or stop/restart a service.
- Use a fresh owner-private directory under `/tmp/opencode`, directories 0700,
  files 0600 (retained raw images may be read-only). The full database can contain
  credentials/session/security/content-bearing data: keep it local/protected;
  never upload it, print raw rows or put it in source/repository notes.
- Retain the baseline/raw backup and protected evidence until owner review and a
  separate deletion decision. Clean only manifest-owned transient rehearsal copies
  created by this run, with closed handles and exact-path/identity checks.
- Original access is filesystem read plus the approved transient coordination lock
  only. **No original SQLite connection, Store/Runtime initialization, migration,
  checkpoint, recovery, pruning, account operation, job/effect mutation or restore.**
- No GitLab/network, agent/model/MCP/PG/browser/native listener/process/signal,
  installed-unit/ingress/SSH/Funnel/tailnet operation. No source commit/tag/push,
  dependency change or packaged primary/fallback release. G5/G6 and activation
  remain separately blocked.

Execution bounds: at most **256 MiB combined database/WAL**, **2 GiB total
new rehearsal storage**, serial execution and no automatic retry. Check available
space only on the approved storage filesystem. An exceeded bound/unknown requirement
stops and returns to the owner; do not silently increase limits or drop records.

## Snapshot interface — original never enters SQLite

Introduce a small `StateSnapshot.capture(source, private_directory)` interface:

1. Check the exact approved paths without following symlinks; require regular,
   privately owned files, supported ownership/link identities and existing lock.
   Recheck opened descriptors against named files and refuse replacement races.
2. Acquire the existing read-only ownership descriptor's nonblocking exclusive
   coordination lock. Preserve original file modes/ownership/bytes; no source
   permission, timestamp or journal-mode changes.
3. Record protected before identities/hashes, copy the main database and any WAL
   into an owner-private raw image, then repeat identities/content checks. WAL
   absence/presence must remain stable. Check original SHM for preservation only;
   it contains coordination/cache state, not durable database content.
4. Keep the raw image unchanged. Materialize a separate writable **copy** with its
   copied WAL; only there may SQLite recover/rebuild SHM. Use the backup interface
   on that disposable copy to produce a canonical consistent baseline and verify
   its integrity. Never use `immutable=1`, online backup or checkpoint on original
   state as a shortcut around the no-connection rule.
5. Verify original preservation again after rehearsal. Changed bytes/identity or
   inconsistent state fails the gate; retain evidence, do not undo someone else's
   newer effects. A coordination lock alone is not native quiescence evidence.

No public raw-state dump/SQL interface is added. CLI orchestration requires the
recorded exact source/evidence scope; application/test guards precede collection and
deny original SQLite connects and forbidden native/network/environment effects.

## Rehearsal interface — only new copies can change

Introduce `StateRehearsal` over an owned snapshot, with inventory, upgrade/
preservation comparison and held-fallback scenario operations:

- Bind source/configuration/schema and snapshot identities in protected evidence.
  Inventory schemas, enabled/disabled identities/sessions, jobs and legacy target/
  process markers, pending actions/receipts, durable request ownership/tombstones,
  claims/budgets, audit state and admitted/unknown effects where present.
- Detailed subjects/IDs/references stay in protected inventory. Repository results
  expose only reviewed counts, preservation booleans, supported schema identities
  and source/evidence references. Do not copy credential/content columns into audit,
  stdout, test reports or sanitized notes; equality comparisons happen privately.
- Use explicit `Store.upgrade()` on a disposable working clone only. Preserve
  existing account IDs/credentials/versions/sessions, request key ownership/results,
  budgets/claims/jobs/history and uncertainty. No recovery or historical release.
- Compare every original row/value against explicit supported migration mappings.
  Known additive fields/tables, singleton-account conversion, retained owner
  bindings and documented legacy execution-report/target transformations must be
  distinguished from unexplained loss/change. Unknown schema/mapping/content does
  not become an ignored table or a fabricated current observation: stop for review.
- Rehearse migration failure transaction rollback and pre-new-effects backup use
  only on working copies. Never restore a baseline over later committed effects.
- After controlled **synthetic audit metadata** is committed on a working copy,
  prove that compatible held fallback keeps that newer effect and prior data, while
  older-state restoration is refused. No real account login/reset/recovery or use
  of copied passwords/cookies is needed.
- Held/fallback checks use the accepted G3 backend/frontend source identities and
  existing listener-free Runtime seam, explicitly constructed copy-root Settings,
  fake capacity/dependencies and default fail-closed qualification. No native
  serving, execution-adapter construction, queue claims, pruning or recovery.
- This is **source/schema compatibility**, not a shipped paired fallback artifact.
  Immutable interpreter/toolchain/origin/build/release identity and primary/fallback
  packaging are G5/G6 work; arbitrary historical binaries are not rollback targets.
- Produce a proposed disposition for every historical queued/running/pending or
  uncertain subject: keep held, individually reconcile, or owner review required.
  These are proposals only. No target eligibility/right is freshly observed, no
  attempt refunded, no owner transferred, and nothing is released/canceled/replayed.

This initial approval covers SQLite migration-relevant state, not file-content,
installed-process/lease, project-policy or native transport preservation. Database
references to uninspected external resources remain explicit obligations. If they
are mandatory to close G4, request their exact additional scope rather than claiming
full preservation from a database-only rehearsal.

## Exact seams proposed for confirmation

| Selected seam | Required proof | Not established |
| --- | --- | --- |
| `tests/test_state_snapshot.py` — snapshot interface over owned synthetic main/WAL/lock files | Consistent copied WAL content, original byte/mode/identity preservation, private storage, busy/missing/foreign/symlink/hardlink/replacement/size refusals, original SQLite-connect prohibition | Actual installed service/process quiescence or original-state access |
| `tests/test_state_rehearsal.py` — inventory/Store upgrade/comparison/held-fallback interfaces | Exact row/identity/binding/budget/claim/history preservation; supported legacy mappings; fail-closed unknown schema; injected rollback; newer-effect retention and no old overwrite; non-executing per-record proposals; privacy/owned cleanup | Company authority, account operation, native resources or packaged fallback |
| Explicit `scripts/rehearse_state.py` run after synthetic passes | One approved actual-state snapshot, protected inventory, exact preservation/rollback/fallback comparisons, before/after original checks, sanitized results and cleanup | G5/G6, deployment, Live Readiness or activation |

Regression selection: the five approved G3 test files and `tests/test_automation_hold.py`.
If shared Store/auth/control/runtime code needs correction, name the affected already
approved G1/G2 cases and rerun them under their unchanged separate guards. No broad
suite, dependency installation, native process or unrestricted subprocess allowance.

Extend the guarded source runner with an explicit G4 **synthetic-only**, no-subprocess
selection for the two new files. The actual-copy entry point installs separate exact-
path permissions, allows SQLite only under its new owned copy root and blocks all
native/network effects. Neither lane loads operational `Settings.load()`/`.env`,
`doctor`, operational Store or a broad production test configuration.

## Confirmation and exit

Confirm these interfaces/seams, snapshot method, execution bounds and copy-only
fallback/newer-effect scenarios before coding or reading the original. Work in
vertical red → green slices, run selected synthetic cases first, then stop at the
first failed prerequisite in the one approved actual rehearsal. Bind every outcome
to exact source/snapshot/schema/scope and protected evidence; no secret-bearing output.

G4 exits only with owner-reviewed preservation/inventory/disposition evidence and
no unresolved mandatory obligation. Report blockers honestly; do not treat an
incomplete database-only scope as a blanket real-state or release pass. G5, G6 and
Operational Activation each still require their exact separate authorization.

Primary references: [SQLite WAL](https://www.sqlite.org/wal.html),
[WAL/SHM file lifecycle](https://www.sqlite.org/walformat.html), and
[backup interface](https://www.sqlite.org/c3ref/backup_finish.html). These describe
copy semantics, not installed/schema/state facts; the original remains uninspected.

## Recorded confirmation

The owner confirmed the interfaces, exact selections, execution bounds, metadata-only
journal stop condition and copy-only scenarios. The subsequent synthetic and one
approved actual-state rehearsal results are recorded in
[the G4 evidence ledger](live-readiness-g4-evidence.md). That evidence is source/
copy compatibility only and does not establish a packaged fallback or G5/G6.
