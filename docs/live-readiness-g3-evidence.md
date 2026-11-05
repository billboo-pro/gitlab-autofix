# G3 — completed source preparation and bound offline evidence

**2026-11-05. Ready for owner acceptance; not Live Readiness or activation.**

The owner accepted G2, then selected **Approve G3 seams** against
[the G3 specification](live-readiness-g3-spec.md). The
[execution plan](live-readiness-execution-plan.md) remains governing. This ledger
reports source/offline results only; it does not authorize G4 or operational work.

## Implemented source interfaces

- `SecurityAudit` validates typed, bounded metadata. Authentication/account
  administration, control results/refusals/replays and confidential access exclude
  names/labels, credential/session/CSRF material, request keys/digests, headers/IPs,
  queries/cursors, paths/filenames, diagnostics and content.
- Routine polling aggregates by actor/audience/resource/outcome into UTC 60-second
  windows. Deliberate downloads/security/control events remain individual. Access
  observations describe response admission/release, never verified client receipt.
- Default audit retention is 30 days; an explicit longer policy is a durable floor.
  Indexed expiry removes at most 500 expired audit rows per call. Store/Runtime
  construction and held startup never initialize or prune audit/history. Explicit
  stopped-owner `SecurityAudit.prune()` is audit-only; sessions/history/claims/
  budgets/request ownership remain independent. No production capacity or secure-
  erasure guarantee is claimed.
- Monitoring schema **v3** adds audit storage/indexes through explicit stopped-owner
  upgrade. Passive open refuses missing/malformed/future schema without repair or
  backup. Synthetic v2 upgrade/transaction failure preserves prior state and creates
  no fabricated historical audit observations. This is not a real-state rehearsal.
- `monitoring account-recover --username NAME` selects one existing disabled
  identity. Two hidden matching prompts, new password, fresh account/version and OS
  ownership checks precede atomic re-enable/password rotation/session revocation/
  selected-throttle cleanup/audit. Other accounts, global abuse protection and
  admitted work remain unchanged. Reset stays distinct; no HTTP/admin/signup route.
- Audit failure rolls ordinary effects/recovery back or withholds content. A valid
  new safety hold still fences writable state, returns unavailable rather than
  audited success and preserves a durable missing-evidence marker. Historical or
  conflicting request keys cannot become fresh holds. Missing evidence blocks
  enablement; no automatic gap-clearing/direct-SQL bypass was added.
- Confidential response release revalidates account/version/audience after content
  preparation. Revocation winning that race releases no bytes; the other operator
  remains independent. Real TLS/browser/late-cookie/transport races remain G6.
- Runtime establishes shutdown hold before HTTP drain. The production orchestrator
  retains ownership through admitted WSGI/iterable close, dispatcher exit and worker
  finalization. Its injected transport seam allows offline orchestration tests;
  pinned native Waitress behavior has not been freshly qualified.
- Existing UI now explicitly displays/fences **stopping**, including the interval
  before the persisted held/draining transition. Held/draining/unknown/stale and
  principal/late-response fences remain; no resume or maintenance bypass.
- Repository template: direct release interpreter, `Restart=no`,
  `TimeoutStopSec=infinity`, SIGTERM and `KillMode=mixed`. The
  [emergency/held recovery runbook](emergency-stop-recovery.md) distinguishes normal
  drain, explicitly approved escalation, unknown-effect preservation and compatible
  held fallback. Installed unit/main PID/cgroups were not inspected or changed.

## Fresh selected results

| Approved seam | Cases/result | Evidence scope |
| --- | ---: | --- |
| G3 typed audit/auth/control transactions and failures | 26 passed | Privacy/type/size bounds, independent security/control events, replays, overflow, no mutation bypass and writable-store safety hold |
| G3 production Flask test-client adapter | 15 passed | Two principals, polling versus downloads, early refusals, private-audience metadata, revocation/read release, audit failure and paired policy refusal |
| G3 audit retention/passive Store/synthetic upgrade | 20 passed | Exact cutoff/windows, longer policy, bounded maintenance, preservation, incompatible indexes/schema and migration rollback |
| G3 BrowserAuthentication/CLI recovery | 11 passed | Explicit disabled subject, hidden arguments/prompts, atomic failure/races, same ID, independent sessions/throttles/global backstop/history |
| G3 Runtime/HTTPServing fake transport/template | 8 passed | Early hold, late admission refusal, bind/I/O refusal, WSGI/dispatcher/worker ownership, no cancellation/refund, manual-restart source policy |
| G1 approved hold/auth/account regressions | 62 passed | Also passed separately in the default no-subprocess lane |
| G2 approved six-file regression | 129 passed | Existing separate owned local-Git lane; no new operation/transport permission |
| Guarded frontend five-file selection | 34 passed | Serial fixture/jsdom UI/control/contract observations, not browser/native proof |
| Focused backend lint/format; frontend TypeScript/ESLint; diff check | Passed | 18 Python files format checked; source checks only, no bundle/wheel/release build |

**271 distinct backend cases** passed, with all setup/call/teardown phases passing.
Both bound backend ledgers have zero binding errors, no changed execution-source
hashes and removed runner-owned temporary roots. The in-process monitoring contract
case passes with **20 operations** and paired contract copies unchanged.

Only the exact confirmed selections were run. Broad/native serving, CLI/migration,
browser/PG/model/agent/isolation suites were not used as regression probes. The old
native-serving fake Runtime helper was adapted for the new admission phase, but its
native cases were not executed or represented as fresh passes.

## Bound identity and protected references

- Backend HEAD: `60a0d8d501d99bd98e57c6d63567f9b090dea83e`. Source is uncommitted
  and includes preserved owner work; HEAD/the combined diff is not this agent's
  exclusive work or a coordinated release identity.
- Protected evidence directory:
  `/tmp/opencode/live-readiness-g3-owner-review-evidence-8y91s9zx/`.
- G3/G1 ledger: `g3-and-g1/case-ledger.json` — **142 cases**, **80 source inputs**.
  SHA-256: `cab9bb63214c891bec4ffaae572db6c704712b73bd1b8adffa2e18c61aeb560f`.
- G2 regression ledger: `g2-regression/case-ledger.json` — **129 cases**,
  **68 source inputs**.
  SHA-256: `9efbda32f634f64f1c2b47df948775e5e61e9acf209b90539a49d13cce9fcfb3`.
- Coordinated source archive/manifest: `source/source-identities.json`,
  **187 backend/frontend source inputs**, including **99 frontend inputs**.
  Manifest SHA-256:
  `e66283dc2be51843a23f18f04675c4f621d8d94866989f2416cb83ef25707f91`.
- `checks/ledger-validation.json`, `checks/final-source-validation.json`, focused
  source-check output and `frontend/test-output.txt` bind results/cleanup and confirm
  no source drift. Common backend identities agree across both lanes.
- Before-edit source preservation:
  `/tmp/opencode/live-readiness-g3-source-before-36vwujt8/` — source only, not state.

The collector records source identity, phase outcomes, synthetic configuration/runtime/
policy/target bindings where applicable, audit category/count/retention/gap summaries,
ownership/budget/claim observations and cleanup. Account/session rows, credentials,
content and raw diagnostics are excluded. Case-specific configuration replacements
are source-defined synthetic inputs, not installed release/ingress facts. Repository
notes carry only sanitized counts/hashes/references; protected evidence is not a backup
of operational state or a claim of present-day qualification.

The disclosed preparation ancestor glob returned unrelated pathname metadata only;
no returned file was opened. Subsequent instruction checks were exact-path scoped.

## Disposition and remaining gates

**Recommended: accept the G3 source/offline evidence.** Owner acceptance remains the
gate-exit decision. Unsupported actual requirements remain blockers, not permission
to weaken checks or silently reduce scope.

No operational `.env`, state/accounts/backlog, installed unit/processes, SSH/Funnel/
tailnet/ingress, company GitLab, real model/agent/MCP/PG/browser or live publication
was inspected/used/changed. No repository initialization/commit/tag/push, dependency
update, `dist` overwrite or packaged primary/fallback release occurred.

G4 still needs exact access/copy/storage/cleanup approval for protected real-state
rehearsal/inventory. G5 versioning/release/fallback and every G6 native/live/maintenance
permission remain separate. Production qualification still fails closed; no queue
was activated, historical backlog released, or Live Readiness declared. Proceed to
G4 only after owner review and its specific permission, never automatically.

## Subsequent owner decision — 2026-11-05

The owner requested continuation to G4. A read-only identity comparison found all
**187 source inputs unchanged** and the coordinated manifest hash still matching
the accepted snapshot. G3 source/offline evidence is accepted for that handoff.

The owner then confirmed the exact database target, stopped/paused writers and
the bounded copy/storage scope recorded in
[the G4 specification](live-readiness-g4-spec.md). G4 implementation/rehearsal
seams still require confirmation before execution. No operational file was opened
or copied by this handoff, and G5/G6/activation remain separately blocked.
