# G4 — protected copy rehearsal and preservation evidence

**2026-11-05. Ready for owner acceptance of G4; not G5, G6, Live Readiness or activation.**

The owner confirmed the [G4 copy/rehearsal specification](live-readiness-g4-spec.md)
and its exact database/storage scope. This ledger reports synthetic interface results
and the one approved actual-state rehearsal under
[the execution plan](live-readiness-execution-plan.md). No operational service,
GitLab, model/agent, browser, installed unit or ingress was used.

## Implemented interfaces

- `StateSnapshot.capture()` reads the exact approved database/WAL/SHM/ownership files
  through no-follow descriptors only. It requires private ownership, supported link
  identity, nonblocking lock acquisition, WAL/SHM presence stability and no rollback
  journal. It never opens original state through SQLite.
- Raw images are retained unchanged. SQLite recovery/backup occurs only on an owned
  materialized copy; integrity and canonical baseline creation happen there. The
  original identity/hash/mode/timestamps are rechecked after capture and rehearsal.
- `StateRehearsal` inventories supported state privately and refuses unknown tables,
  columns or schema mappings before a working clone changes. Explicit upgrade,
  preservation comparisons, injected rollback and held-source fallback use only
  disposable protected copies.
- Historical status/report/target/claim mappings require explicit supported conditions
  and counts; unexplained row/table/column changes block the gate. Original account/
  session/request/budget/claim/history identities are compared without exposing their
  values. Synthetic audit effects after upgrade must survive fallback; old restoration
  refuses once newer effects exist.
- Held fallback uses the existing source Runtime/Store interfaces, copy-root Settings,
  fake capacity and an execution factory that raises if called. It creates no GitLab/
  worker adapter or queue work and is **not** a packaged/immutable fallback release.
- Proposed dispositions are metadata-only and marked unapplied. No old job was
  released, canceled, retried or recovered; no budget/claim/history was changed.

## Fresh synthetic results

| Seam | Cases | Scope |
| --- | ---: | --- |
| Snapshot capture, WAL, unsafe scope and original-change refusal | 12 passed | Filesystem-only original access, exact preservation, private baseline, busy/missing/foreign/link/journal/size/boundary refusals |
| Rehearsal inventory, migration mappings, rollback, fallback, dispositions and cleanup | 10 passed | Current/legacy preservation, explicit mappings, unknown schema/table/column refusal, transactional failure, newer-effect retention and unfamiliar-copy cleanup refusal |
| G3 audit/auth/control/retention/lifecycle and G1 held-start regressions | 93 passed | Existing accepted interfaces under their unchanged guards |

**115 G4/G3/G1 cases** passed in the guarded G4 synthetic lane; all setup/call/teardown
phases passed, the metadata collector reported no binding errors and no changed source,
and its owned temporary root was removed. The six-file G2 regression (**129 passed**)
and the five-file guarded frontend selection (**34 passed**) also passed separately.
Focused Ruff lint/format and `git diff --check` passed. The first synthetic ledger is
historical: it was invalidated when the G4 specification wording changed, and the exact
selection was rerun against the final identity. No older ledger/source was substituted.

## Actual-state rehearsal result

| Observation | Result |
| --- | --- |
| Exact target / copy method | `/home/hrywi/.local/state/gitlab-autofix/autofix.sqlite3`; filesystem read-only original plus nonblocking existing-lock coordination; original never connected to SQLite/Store |
| Original files checked | Database, present empty WAL, SHM and ownership lock; before/after device/inode/mode/owner/link/size/hash/time identities preserved |
| Database/WAL bound | **1,236,992 bytes**, below the 256 MiB bound; no automatic retry |
| Source schemas | `schema:2`, `schema:3`, `schema:monitoring:1` |
| Inventory | 17 tables; 1 account; 2 sessions; 0 queued/running jobs; 2 budget records; 22 Pipeline Claims; 0 pending actions/receipts; 0 request bindings |
| Copy upgrade | `schema:monitoring:3`; **all tables preserved** under exact comparisons; one legacy account mapping; 0 report/claim/status/target/principal-binding legacy mappings required |
| Rollback rehearsal | Injected migration failure preserved the transaction and one private pre-migration backup on the copy |
| Compatible held fallback | Held; no execution adapter; newer synthetic audit effect preserved; old restore refused |
| Historical dispositions | No queued/running/pending/effect subjects required proposals; no proposal applied |
| Cleanup | Three run-created transient clone directories removed; raw image, canonical baseline and protected evidence retained |

The database-only inventory shows no operational backlog requiring disposition at
snapshot time. It does **not** freshly prove GitLab eligibility, external file/process/
test-lease ownership, policy/resource capability or current publication state. The
inventory bound required no access to content directories, logs, workspaces, `.env`,
accounts' credentials or other state files; external resources remain uninspected.

The empty WAL and SHM are still coordinated for identity/presence safety. No claim is
made that a single database snapshot alone proves native process or external-resource
quiescence. The owner's stopped/paused-writer attestation plus the ownership lock,
stable identities and copy integrity are the recorded prerequisites.

## Protected references

- Owner review directory:
  `/tmp/opencode/live-readiness-g4-owner-review-evidence-x0w8bobv/`.
- Final synthetic ledger: `synthetic-final/case-ledger.json` — **115 cases**,
  **85 source inputs**.
  SHA-256: `b5a3ba5b104dee3399ba45143ecb0e6a437b5a8c4bc0e80cd321a8fa3995fd84`.
- Protected actual evidence:
  `/tmp/opencode/live-readiness-g4-protected-kp_r_xrx/`. Contains
  `rehearsal-result.json`, `source-identities.json`, `state/snapshot.json`,
  raw database copy, canonical baseline, private inventory, preservation, rollback,
  fallback and disposition records, plus one comparison key.
- Coordinated G4 source/evidence references:
  `checks/g4-validation.json`; **9 G4 implementation/spec/test inputs**, manifest
  SHA-256 `599ec785d370ff0dbf85362cd1f489fbae4553ffb4879b57c3ab52f03447200d`.
- Actual-run output: `actual-run-output.txt`; source identities in the protected
  directory bind the executed implementation. All evidence directories are owner-
  private `/tmp/opencode` storage; raw/inventory files remain protected and local.

The protected actual-run identity covers **44 inputs**; **43 implementation/code/test
inputs remain byte-identical**. Only this G4 evidence/specification documentation
changed afterwards (to record the result); no executed code or schema input changed.
That documentation edit is outside the executed-identity claim and is not represented
as a rerun.

The raw database/baseline may contain confidential credentials, sessions, reports or
target data. Repository records intentionally contain only sanitized counts, schemas,
booleans, hashes and references. They must never be uploaded or pasted into notes.
Retain or delete protected raw/baseline evidence only under a separate owner decision;
no automatic cleanup or secure-erasure claim is made.

## Gate disposition and remaining blockers

**Recommended: accept G4 source/schema/copy evidence and schedule G5 separately.**
Owner acceptance remains the gate-exit decision. This does not establish:

- A packaged, immutable primary or schema-compatible held fallback artifact, paired
  backend/frontend contract/bundle identity, pinned toolchain or release origin.
- Actual file-content, process/lease, policy/resource, GitLab capability, native
  lifecycle or ingress preservation/qualification.
- Any historical backlog disposition applied, account operation, recovery, migration,
  service start, company access, publication or activation.

No operational backup was restored or overwritten; no newer effect was discarded.
Production qualification still fails closed. G5 versioning/build/fallback and every G6
live/maintenance permission remain separate. The company GitLab hold is still active.

## Subsequent owner decision — 2026-11-05

The owner accepted the G4 copy/schema/preservation evidence and requested G5.
That handoff does not itself authorize repository initialization/commits/tags or
artifact builds. [The G5 specification](live-readiness-g5-spec.md) records the
proposed versioning, build, manifest, primary/held-fallback and offline artifact
checks requiring separate confirmation before those operations.
