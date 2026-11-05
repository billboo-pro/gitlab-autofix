# Live readiness G1 — source implementation and offline evidence

**2026-11-03. Source-only evidence; not Live Readiness or activation.**

The owner authorized G0 → G1, then confirmed the interfaces and selected test
seams in [the G0 specification](live-readiness-g0-spec.md). No later source stage,
operational inspection/copy, service startup, company GitLab access, native
browser/PG/model work, publication, repository versioning or activation was granted.
The [confirmed plan](live-readiness-execution-plan.md) remains governing.

## Implemented source interfaces

- `Store(path)` now opens existing compatible private state passively. It refuses
  missing/old/future/malformed state without preparation, migration or backup.
  `Store.upgrade(path)` is separate explicit stopped-owner preparation; owner and
  schema checks precede effects. Monitoring cursor initialization occurs there,
  not during monitoring construction.
- Every Runtime start establishes a new held execution epoch after acquiring its
  exclusive lock. Held construction/start defers GitLab identity, execution adapters
  and systemd probes; no workers, recovery, pending-intent interruption, queue claim
  or operational retention are started. Monitoring assembly validates already
  prepared evidence storage rather than creating it.
- Admission/claim/effect fences are shared through SQLite transactions. Holds
  refuse webhook/manual/one-shot work, fence late dependency results, and preserve
  existing jobs, claims, budgets, identities and request ownership. Historical work
  cannot become claimable merely because another process is enabled.
- Agent launch is fenced at the public process-launch seam. Worker publication is
  separately admitted after checks/fresh authority; default/target branch delivery
  is prohibited. Already admitted publication can finish, with draining and its
  observed result preserved. Unknown delivery outcomes retain an uncertainty
  record and hold execution; no claim/attempt refund or publication undo occurs.
- Unprofiled automatic coding now refuses rather than taking the legacy agent-owned
  publication path, including issue/new-MR work. This is a fail-closed safety fence,
  **not implemented Standing Automation Policy qualification or G2 coverage**.
- Owner-local `automation status/hold/enable/recover/release-backlog` interfaces
  distinguish explicit current-release permission from individual recovery and
  historical dispositions. Recovery selects one job/action/receipt, never bulk
  replays work, and preserves unknown effects. Native process recovery requires
  its separate explicit capability; PostgreSQL cleanup is not implied.
- Held cancel/acknowledge/reset requests remain refused unless the actual OS owner
  uses an exact operation/subject-specific maintenance interface. There is no
  all-controls bypass, maintenance start permission or HTTP resume operation.
- Authenticated `Health` contains a bounded automation observation. Both operators
  have the same session/CSRF/idempotency-protected `POST /automation/hold`. The
  frontend shows held/draining/unknown states, fences ordinary mutations, retains
  principal/unknown-intent safeguards and offers no enable/recovery/admin control.
  A tracked hold prevents a late pre-hold health response from unpausing controls.

**Production enablement deliberately remains blocked:** the default qualification
adapter returns `qualification_required`. Matching hashes/evidence references do
not bypass missing policy, paired-release and Live Readiness qualification. Positive
transition tests use a fixture qualification/execution adapter; no production
execution permission or operational policy was installed.

## Fresh selected results

| Approved check | Observed result | What this establishes |
| --- | --- | --- |
| Guarded backend public seams and selected account/auth regressions | **62 passed** | Temporary-state hold, ownership, admission/effect races, preservation and in-process authenticated behavior |
| Guarded frontend selection, five files | **33 passed** | Fixture-transport/jsdom hold UI, same rights, immutable retry, stale/late observation and existing control/contract behavior |
| Focused backend Ruff lint | Passed | Selected changed Python sources/tests meet configured lint rules |
| Focused backend Ruff format check | Passed; 27 files | Selected Python source formatting |
| Frontend TypeScript check | Passed | Source declarations and consumers agree |
| Focused frontend ESLint | Passed | Changed frontend source/test lint |
| In-process OpenAPI validation | Passed; **20 operations** | Local references, schemas, examples and hold session/CSRF/idempotency contract |
| Paired contracts / generated declarations | Byte-identical contracts; declarations match temporary local generator output | Source contract agreement, not packaged artifact/release identity |
| Standing-policy v1 draft schema | Locally valid; empty coding checks rejected | G0 schema specification only, not a production policy loader or meaningful-check qualification |
| Read-only `git diff --check` | Passed | No whitespace errors in the tracked combined working diff |

Backend entry point:

```text
.venv/bin/python -B scripts/test_source_stage.py <approved files/cases>
```

The exact selected files are the five `tests/test_automation_*.py` files,
`tests/test_monitoring_auth.py`, and the seven account-independence/authentication
case names allowlisted in `scripts/test_source_stage.py`. Contract validation runs
in process from `tests/test_automation_monitoring.py`, not its subprocess/native lane.

Frontend entry point, from `../gitlab-autofix-frontend`:

```text
node scripts/test-offline.mjs src/controls/AutomationHold.test.tsx src/api/controls.test.ts src/controls/Controls.test.tsx src/screens/Overview.test.tsx src/fixtures/contract.test.ts
```

Both selections were run serially with fake execution/transport dependencies.
Backend guards precede collection and reject network/listener/subprocess/signalling
effects, operational environment/process probes and SQLite outside the owned test
directory. Frontend guards forbid listeners and unmocked fetch; browser mode, HMR
and test API are disabled. No broad native-serving/browser/agent suite was run.

Fixture identities/resources are synthetic: project `123`, `team/service`, fake
Automation Owner, disposable operator accounts, fake release/policy hashes and
in-memory delivery observations. Required-check results in publication-admission
fixtures are explicitly fake; they do not establish meaningful check/CI coverage.
Temporary backend state/accounts and fixture workers were cleaned up. No real
repair/model process, remote clone/publication or company contact occurred.

## Source identity and preserved work

Baseline backend HEAD: `60a0d8d501d99bd98e57c6d63567f9b090dea83e`, with existing
owner changes. The tracked diff also contains prior owner work; it is not solely
this execution. Existing frontend source/authentication work was preserved. No
Git repository was created for the frontend, and no commit/tag/push was made.

Protected source references (source files only, **not an operational-state copy**):

- Before-edit preservation: `/tmp/opencode/live-readiness-g1-source-before-kkw0lc8l`.
- Source identity manifest:
  `/tmp/opencode/live-readiness-g1-evidence-a9atps20/source-identities.json`.
- Manifest SHA-256:
  `67388ddbdc776a168245f02145f6e0c2114a37b2366ceba43938c8e5ce928c38`.
- Paired contract SHA-256:
  `88feb7703fcd9569f4d2c08944bee6ae3a5ea926f31a7f0085b1a0dc3ea89fbf`.
- Temporary generated declaration reference:
  `/tmp/opencode/live-readiness-g1-types-7c97w8ir/schema.d.ts`.

These identify uncommitted source/check evidence, **not a coordinated release**.
Existing `dist`, dependencies and lockfiles were not replaced. Operational `.env`,
project/policy configuration, SQLite, accounts, queues, installed units, SSH,
Funnel and tailnet configuration were not inspected or modified.

## Gate disposition and remaining blockers

- **G0:** owner-confirmed source interfaces/test seams and policy-schema direction.
  Actual operational/live resource approvals remain separate and uninspected.
- **G1:** source implementation and the selected offline evidence are available
  for owner review. This is not native lifecycle/browser qualification or blanket
  regression coverage. Unselected historical tests have not been rerun as proof
  of this changed held-start interface.
- **G2–G3:** not authorized or executed. Real standing-policy qualification,
  ordinary MR and issue/new/reused-MR delivery/check coverage, full security/access
  auditing/retention, atomic disabled-account recovery, repository unit policy and
  the emergency recovery runbook remain required.
- **G4–G6:** not authorized or executed. Protected actual-state rehearsal, reviewed
  inventories/dispositions, paired immutable release/compatible held fallback,
  approved actual origin/ingress, native/TLS/browser/state/capability and narrowly
  scoped end-to-end evidence remain mandatory.
- **Operational Activation:** not authorized. Company GitLab hold remains active.
  No real backlog was released or execution resumed. Missing mandatory coverage
  remains a readiness blocker, never a reason to weaken checks or reduce scope.

Owner go/no-go review of this source evidence is still distinct from approval of
the next stage. Request G2 source permission separately; keep actual-state copies,
repository operations, live verification/maintenance and activation approvals separate.

## Subsequent owner decisions

The owner accepted this offline/source evidence, then authorized G2 source-only
preparation and implementation **after interface/test-seam confirmation**, with
disposable local Git fixtures and fake dependencies. The proposed next confirmation
is [the G2 specification](live-readiness-g2-spec.md). Earlier gate-status entries
above describe the G1 evidence snapshot, not a new operational permission.
G3–G6 and activation remain separately blocked.
