# G6.5 — narrow end-to-end qualification preparation

**2026-11-08. Bounded disposable G6.5 execution approved; rc.2 MCP blockers found
before coding. Narrow fixes and conditional local rc.3 release/requalification approved.
Production activation/maintenance and additional resource lanes remain held.**

**Initial-release scope narrowed — 2026-11-20:** auto-issue delivery is postponed.
The owner-selected minimum is failed-MR-pipeline repair, running-work monitoring,
an owned-MR list and per-MR Run / Retry plus job cancellation, using the proposed
`litellm/tencent-kimi-k3.1-pro` worker model (not yet validated). See
[the MR-only feature plan](live-readiness-g6-5-mr-only-plan.md). The broader cases
below remain historical/future scope, not prerequisites to silently enable issue
work or evidence that MR-only readiness/activation already passed.

**Latest availability/recovery checkpoint — 2026-11-20:** the protected G6.5
state/evidence and rc.3 packages referenced below were lost. Both rc.3 source tags
survive unchanged. Separately approved read-only recovery/reconciliation now records
the issue and both fixture MRs closed, retained source heads, **24 successful issue-new
CI jobs**, and a seed pipeline with 17 successful/one failed/six skipped jobs. The seed
failure's cause and original head authorization remain unverified. No coding eligibility
or missing local worker/oracle/policy/artifact evidence is recreated; see
[the recovery ledger](live-readiness-g6-5-recovery-evidence.md). The checkpoints below
are historical, not replacement proof or permission to reopen/recreate work. Next is
separately approved artifact/oracle/attempt recovery and a fresh qualification scope.

The [confirmed execution plan](live-readiness-execution-plan.md) remains governing.
G6.4 established dedicated-app read capability, not eligible target authority.
Its closed/non-owned MR is not reused as a coding target. Operational state,
accounts, queue, claims, budgets, `.env`, installed unit and production holds remain
unchanged. Source-repository pushes and changes to existing release tags remain
prohibited; the separately approved new local rc.3 identity does not replace rc.2.

## Approved planning scope and observations

The owner selected **Approve reads**, using the same frozen configured project as
G6.4. Approval permits at most 25 GETs and 2 MiB of retained responses, limited to
branch identity, CI/dependency/test/migration configuration and directly relevant
source/test files at one pinned revision. Necessary local model/provider/PG/resource
planning metadata may be inspected privately; auth/key files, secret output and
all execution/write permissions remain excluded.

- One default-branch revision was pinned for planning; it is not a fresh execution
  authorization. **14 GETs** were made: 13 succeeded and the selected migration
  helper reference returned 404. Retained response bodies total **104,084 bytes**.
  No retry, alternate revision, helper execution or claim of PG readiness follows.
- Root **Vitest 3.2.4** and the worker's expected web-package filter are present;
  web **Playwright 1.52.0** is pinned. Literal root unit-test configuration matches
  the proposed synthetic unit paths without a matching literal exclusion. This is
  static compatibility evidence, not executed tests or installed-clone proof.
- CI uses **10 component references from one other project on the same GitLab
  instance**, across eight full-version refs. Those component definitions have not
  been read: the configured-project-only permission does not cover them. Whether
  qualification pushes run deployment, publication, review-model or other external
  actions, and their CI cost, remains unqualified.
- The configured worker model is `litellm/claude-kimi-k3`. It has no matching
  definition in the inspected local configuration. Four same-provider alternatives
  are defined, but none has nonzero pricing metadata or verified worker availability.
  Zero/missing configured prices are **not** proof of free requests or a spend cap.
- The project has a selected loopback PG configuration. No authentication, server
  identity/version, lease, migration or teardown operation was performed.
- Available memory at the bounded planning read was **6,481 MB**. Agent/check/PG
  peaks and enforceable resource limits have not been verified.

The original YAML parser lacked GitLab's `!reference` constructor. Its diagnostic
exposed one short CI reference label/source line in tool output, not a credential;
no company content was added to this repository. Subsequent diagnostics are
captured privately, with safe data-only parsing rather than project-code execution.

### Approved CI planning extension and model selection

The owner subsequently approved the exact referenced-component read scope: one
additional same-instance CI project, at most 40 additional GETs, combined retained
response bodies still at most 2 MiB, and 512 KiB per response. Recursive include
expansion, new/unrelated project/code inventory and all execution/writes remain
excluded. The owner selected **`litellm/tencent-kimi-k2.7-code` for the disposable
qualification proposal only**. Operational model/configuration is unchanged;
credential-file access, model requests, billing and spending are not authorized.

The component reader verified the dedicated app identity, pinned the additional
project and two component version→commit identities, and read two direct templates.
It then stopped at **`nested_ci_include_requires_separate_scope`**, rather than
silently following children. Eight additional GETs were made; cumulative planning
totals are **22 GETs** and **138,795 response bytes**. No project code executed.

The stopped template directly includes two child components. Data-only substitution
of documented supplied/default inputs resolves both to literal references in the
**same already-approved CI project**, without catalog/version guessing or any child
read. These exact references are frozen privately. Their definitions and any
further dependencies still need a narrow explicit change to the no-recursion scope;
CI automatic effects/cost are not yet qualified.

### Bounded child reads and exact ref-namespace correction completed

The owner approved same-project literal dependencies within the existing budget,
maximum 16 unique template files and depth three. A later full-version **tag**
lookup returned 404. Rather than guessing another version or declaring the actual
CI reference broken, the reader stopped and the owner explicitly authorized the
documented tag→same-named-branch resolution, with no tag retry or ref substitution.

The bounded dependency graph is now read: **12 instances, 11 unique template
files, depth two**. Nine ref→commit bindings use **seven tags and two branches**.
The branch references look like full versions but remain mutable; their exact
namespace/revision must be revalidated before any later execution/publication.
No reference was repinned to a different name or prefix.

Totals: **34 of 40 additional CI GETs** used; **48 cumulative planning GETs**;
**263,955 combined response bytes**, below 2 MiB. No new project outside the
approved application/component pair was read. The original migration-helper
404 is unchanged; no helper execution or PG readiness is implied.

Data-only structural analysis observes review/model, deployment/release and
artifact/cache definitions. Thirty of 60 job definitions/extensions use extends
or GitLab references; 12 unique literal helper paths are referenced. These are
**possible action classes, not proof those jobs run on fixture branches**. Actual
merged rule selection, necessary helper behavior, CI effects and billing still
need qualification/permission before any push. No CI pipeline was triggered.

### Selected-provider metadata reads completed

The owner approved exactly two metadata-only GETs using the selected existing
inline provider credential in memory/HTTP Authorization only. The model catalog
and filtered deployment/pricing endpoint succeeded: **22,998 bytes read** and
**two selected routes** advertising function calling and **nonzero input/output
prices**. Raw provider responses, upstream routing/credentials and unrelated
model/account fields were not retained; only whitelisted selected-model metadata
is stored privately. No auth/key files, invoice/account inventory or inference.

This resolves advertised model presence/pricing, **not actual OpenCode worker
compatibility, billing entitlement, an enforceable dollar ceiling, or permission
to spend**. The tentative USD 10 ceiling is not approved. No gateway/key/budget
configuration was changed. See
[the read-only planning ledger](live-readiness-g6-5-planning-evidence.md).

### Worker allowance approved; own-key limit check completed

On the owner's request to continue, separate explicit selections approved **USD 10
total worker-inference financial authority only** and one header-only current-key
`GET /key/info`. No model/process, fixture, delivery, CI-cost or key/gateway change
permission follows from the financial allowance.

The single GET succeeded. The current key is active, but its own row declares no
total key cap, selected-model cap or additional budget windows. Owner/linked
bindings are present; their limits were not read or inferred. This therefore does
**not substantiate a qualification-specific USD 10 ceiling**. Echoed credentials/
hashes, names/IDs, other-model/account data and raw response were discarded; only
safe current-key budget fields remain protected. No auth/key files or mutation.

Proposed next decision: create a **separate** temporary qualification credential,
never lower/alter the shared current key. Initial proposed cap **USD 5**, non-resetting,
expiry **24 hours**, one parallel request, only the selected model and chat/model-
catalog/own-budget routes. Reserve the remaining USD 5 against the owner's ceiling;
advertised full-token per-request envelopes fall below that reserve, but gateway
retry/accounting delay and in-flight cost still require review before inference.
Creating/verifying/storing that new credential needs explicit narrowly scoped
provider-write permission. Alternatively the owner can supply a dedicated capped
credential privately or choose a conservative-bound review without key changes.

### Scoped qualification-key creation refused

The owner explicitly approved one separate provider-key creation POST and one
header-only verification GET, with the proposed USD 5/non-resetting/24-hour/
single-model/single-concurrency/limited-route scope. The **one POST returned HTTP
403**. The reader stopped: no retry, alternate identity, permission/role change,
existing-key change or verification GET. No new credential was returned or stored,
and no inference/process launched. The creation intent/alias is retained for
provider-admin reconciliation; absence of a server-side record is not inferred
from the lack of a returned credential.

The financial USD 10 allowance remains approved, but a scoped key/cost-control
prerequisite is still unresolved. Next choose a provider-admin manual procedure
(reconcile the exact intent, create one restricted key, hidden capture to protected
storage) or a conservative-bound review with no key changes. Do not acquire admin
credentials, widen routes/roles, lower the shared key, rerun the refused POST or
launch a paid probe by inference from the earlier approval.

### Owner selects a read-only conservative-bound review

The owner selects **Review bound instead**: no admin wizard, elevated identity,
key/provider mutation or paid request. Review uses retained authenticated quotes,
the application wrapper and primary public SDK/gateway documentation. Conditional
arithmetic finds that four jobs × 24 steps × an example four client attempts can
exceed USD 10 at full advertised token limits before hidden/gateway costs. A
hypothetical hard smaller token envelope can nominally fit, but no such wire/call
control is currently proven or applied. See
[the cost-bound review](live-readiness-g6-5-cost-bound-review.md). Public SDK
research ran separately under the research skill; it is not an application-worker
or live coding qualification. Its completed
[pinned 2.2.5 findings](live-readiness-g6-5-sdk-cost-research.md) identify eleven
ordinary retry-sequence attempts, additional continuation/maintenance paths and
wire/HTTP-hook coverage uncertainties. The corrected arithmetic no longer fits
USD 10 for the earlier hypothetical 16k/2k four-job envelope. A candidate offline
pre-send admission design needs exact separate approval; no paid probe follows.

## Current owner-approved direction — estimated spend, bounded execution

The owner explicitly removes the strict dollar cap: report estimated tokens/spend
as OpenCode does, prevent indefinite loops/repeated jobs/cost spikes, and continue
qualification. No new capped key, dollar-admission guard or provider-account change
is needed. Earlier strict-cap research and the refused 403 intent remain historical
evidence, not a current execution blocker or product feature.

The owner separately approves the exact initial batch below: immutable rc.2 primary,
fresh protected disposable state/workspaces, one 180-second/four-step/2-GiB model
preflight; three coding plus one reporting launch serially, one launch per case,
20-minute/24-step/4-GiB agent bounds and serial one-worker/2-GiB independent checks.
Fixture-only public Runtime grant, project-only clone/fetch, fixed unit oracles,
one staged issue/two app-owned MRs/two non-default sources/four total non-force
pushes including seed, bounded normal fixture CI and close-only owned teardown
are approved. Deployment/release/registry-publication/auto-merge/force-push effects
remain excluded; stop before writes if those exclusions cannot be qualified.
No original state/config/queue/unit, source-repository push, key/account changes,
package upgrades, new infrastructure or required-resource waiver follows.

## Execution prerequisites — current checkpoint

- Immutable manifest/wheel/extracted primary contents verified. The first isolated
  SDK launch exited `provider.no-route` before usage, despite 2-GiB cap verification.
  The owner explicitly approved **one corrected preflight** with provider env binding
  and narrower integration restrictions; failed evidence is retained, not erased.
- Corrected actual standalone model preflight passed: peak **425 MB**, estimate
  approximately **USD 0.000433**. No company content/tools/MCP or app Runtime.
- Dedicated app identity, same-owner SSH transport and fresh project-only clone
  passed. Current baseline CI/package bytes equal the pinned planning inputs;
  actual PNPM matches the project **11.8.0** declaration.
- Frozen OFFLINE install failed only because cached packages were missing; lock
  unchanged, peak 1,142 MB, no network fallback. The owner separately approves one
  10-minute/2-GiB frozen install downloading missing locked packages only, with
  scripts/hooks/upgrades/auth/config changes excluded. It passed with PNPM 11.8.0,
  peak 824 MB and the lockfile unchanged; the prior offline failure is retained.
- Data-only include/extends/reference/feature-rule analysis finds no automatic
  forbidden match on either fixture source. Eleven owned helper files reviewed;
  one generic commit-path match is a read-only GET, verified structurally without
  executing helpers or weakening CI. Two mutable component refs revalidated.
- Fixed owner-oracle bytes are sealed for the 10/8/8 cases. The repair seed executed
  eight real assertions: seven passed and exactly the intended overflow case failed.
  One owned issue and the separate repair MR were created; one approved non-force
  repair-seed push occurred. No issue-new branch/push or coding-model launch occurred.

## rc.2 blockers and approved rc.3 remediation

- Disposable job **#1** is preserved as `needs_human`: the observer mistook an empty
  unfinished report for completion and requested Hold. The worker correctly refused
  execution before its run marker, model launch or publication. The observer now
  waits for an actual terminal outcome. The owner approved one reviewed fresh admission,
  not a reset/refund or automatic retry.
- Preserved job **#2** then failed actual worker-MCP preflight before coding. A fast
  offline replay reproduces rc.2 asking `get_merge_request` for MR IID `"None"` on
  an issue-new target. The pinned MCP 2.3.7 server also rejects/ignores the managed
  negative-lookahead deny filter; interactive MCP success does not cure that defect.
- The owner approved explicit originating `issue_iid` propagation through
  `AgentRuns` → `Runner.preflight` → `GitLabMCPProbe.verify`. New-issue authority reads
  worker identity, issue identity/project/eligibility and the pinned target-base branch;
  existing/reused-MR strict checks remain. Branch absence remains independently owned
  by the backend target resolver/publisher, not inferred from an MCP error.
- Managed and report-only profiles now use the supported pinned-server
  `GITLAB_READ_ONLY_MODE=true` boundary and remove the rejected deny regex. This is a
  2.3.7-supported most-restrictive flag, not a package upgrade or global configuration
  change. Report-only shell/edit denial and worker-owned publication stay intact.
- Guarded listener-free source validation passed **206 G2 cases** and **56 G5 cases**,
  with zero binding errors and owned temporary roots removed. Public profile tests,
  malformed-target/failed-read negatives, Ruff, offline lock consistency and diff checks
  passed. Actual cached stdio catalog testing exposed 73 read-only tools, then 76 after
  release-tool discovery; no write/API escape hatch was exposed and four direct write
  calls were refused before network activity. The first offline catalog harness assumed
  a tool error instead of the server's JSON-RPC refusal; both its failure and the corrected
  passing evidence are preserved. These are not live target-authority passes.
- Conditional coordinated local **1.0.0-rc.3** branches/commits/annotated tags and
  offline primary/held-fallback builds are approved, using the unchanged private origin.
  Frontend changes are release metadata only: no UI, contract or polling change.
  Those local commits/tags/builds and artifact-bound held/fallback checks are now complete;
  see [the rc.3 ledger](live-readiness-g6-5-rc3-evidence.md). The new owned release
  directory is `/tmp/opencode/live-readiness-g6-5-rc3-4ew1hex6/`.
- Existing fixture jobs/claims/history/oracles/effects are retained. Live qualification
  must import a **new immutable rc.3 extraction**, never edited source or the G6.3 rc.2
  package. Fresh authority and reviewed new admissions remain mandatory, within the
  original three-coding/one-report/four-push bounds; no failed-job rerun is automatic.
- The bounded seed-CI waiter timed out. A subsequent single diagnostic observed a
  failed pipeline covering the current seed head, but did not prove every individual
  job had settled. That prerequisite still needs a fresh bounded observation.

### Fresh rc.3 checkpoint

The owner separately approved three metadata GETs after the old 40-read CI budget
was exhausted. Identity and both mutable CI heads still match; the old ledger is
unchanged. Fresh actual rc.3 MCP issue/base authority passed. The one reviewed
rc.3 issue-new admission produced job #3 with a real fixed 10-case pass and verified
non-force worker delivery/MR creation. Jobs #1/#2 remain byte-for-byte unchanged;
the disposable Runtime is held after normal stop. The bounded current-head CI waiter
timed out; one subsequent snapshot found 17 successful, six created and one running
job, no failures, with the delivered head still matching. Further bounded observation
needs the recorded decision; no retry/cancel/play/runner change or additional coding.
This is not a CI pass inferred from local checks. One coding application-agent launch consumed
22 steps; OpenCode's estimate is USD 0.19510272 (conservative full-cache quote
USD 0.6772224), not an invoice or cap. The other approved cases/resource gaps remain.

Evidence: `evidence/rc3-mcp-fix-release-permission.json`,
`rc3-g2-final-source-cases/case-ledger.json`, `rc3-g5-final-source-cases/case-ledger.json`,
and `execution/offline-mcp-catalog-protocol-v2/catalog-result.json` under the protected
G6.5 directory. No production/unit/state/account/backlog change, source remote push,
provider/key mutation, extra fixture resource or required-resource waiver is approved.

## Initial live batch — approved subject to prerequisites

The following is a concrete mechanical-path proposal, **not a reduction of the
required General Automation/project-resource coverage**. PG/browser and any other
mandatory behavior still need exact meaningful checks and separate resources.
Passing these unit fixtures alone cannot close all of G6.5 or declare Live Readiness.

Use one new qualification issue in the selected project, explicitly approved in
two successive qualification phases, and one separate deliberately defective test
MR. Keep the issue open between phases; do not imply real issue completion or infer
staged-delivery permission. Both resulting MRs must be authored by the dedicated
app identity. The normal new-issue source branch is `fix/issue-<assigned IID>`;
the separate repair source is an exact owned `autofix-g65/repair-<nonce>` branch.
Neither default-branch writes nor merge/force-push authority is requested.

All proposed source/check files are confined to the new synthetic
`apps/api/src/autofix-g65/` namespace. Exact contents/assertions and assigned
issue/MR/branch/revision identities must be frozen privately before execution.

| Case | Exact proposed behavior/check | Delivery evidence |
| --- | --- | --- |
| Issue-new | Create a strict decimal nonnegative safe-integer parser; `issue-new.unit.test.ts`, minimum 10 explicit boundary/invalid-input cases | Real eligible intake → standing authorization → agent → independent worker checks → one non-force branch push and worker-created MR |
| Issue-existing | Explicit second fixture phase adds safe successor/overflow handling; retain the original 10 cases and add `issue-reused.unit.test.ts`, minimum 8 cases | Fresh issue plus the uniquely eligible existing MR; update only that bound source branch, with no duplicate MR |
| Pipeline repair | Owner-seeded separate MR with a deliberate overflow defect and a fixed `mr-repair.unit.test.ts`, minimum 8 cases; observed red-before/green-after required | Current terminal pipeline/source/owner authority → real repair → worker checks → non-force update of that MR |
| Reporting only | One current successful pipeline after qualification delivery | Read-only report/agent behavior; no coding or publication permission |

Freeze owner-reviewable regression assertions/test bytes, not just test counts.
No fake reporters, skipped/todo/empty/wrong-file results, test-oracle weakening,
CI suppression, altered existing checks or fabricated acceptance. Run the actual
supported runners; require candidate/history/file scope, cleanup and fresh target
authority at the normal worker verification/publication seams. Post-publication
CI at the delivered head and any mandatory acceptance evidence remain separate.

Use real Runtime/Intake/Controls/Worker/AgentRuns/Runner/Workspaces/check/publisher
modules over **fresh protected disposable state**. Any fixture-only qualification
grant at the public Runtime seam needs explicit permission and exact release/config/
policy binding; do not patch the packaged production qualifier, fake final readiness
or bypass hold by editing SQLite. No native HTTP listeners are proposed by this
initial batch; an in-process event envelope is not claimed as an externally
delivered GitLab webhook. The installed service and historical queue stay held.

Deterministic negative/reporting/budget/duplicate/cancel/interruption coverage can
use explicitly selected owned G2 seams rather than destructive live experiments.
Those exact selections and artifact/source identities must be included in the
execution permission; no broad suite or unreviewed recovery/retry is implied.

## Approved initial execution bounds — not a strict dollar ceiling

- **One agent serially**, one launch per case: at most three coding launches plus
  one report-only launch; zero unreviewed run retries. Preserve consumed attempts,
  claims, reports and partial/unknown delivery; never reset/refund to get a pass.
- Agent reservation/cap: **4,096 MB**; independent checks at most **2,048 MB**,
  one test worker, after agent-process teardown. Verify actual cgroup/cap support
  and fresh headroom before launch; unsupported caps fail closed. Any PG/browser
  server is a separately approved and separately accounted resource.
- Proposed agent watchdog **1,200 seconds**, native worker check command bound
  **600 seconds**, build-agent maximum **24 model steps**. Timeout/steps bound
  activity but are not a dollar cap; provider transport retries and hidden
  maintenance requests must be accounted for rather than called free.
- Strict USD 10 ceiling is **superseded by the owner**. Report estimated spend and
  tokens, keep the approved work/resource/attempt bounds, and stop on unexpected
  repetition/spikes. Estimates are not invoices or hard accounting controls.
  Only the specifically allowed fixture CI effects are permitted; no production
  budget feature or provider-account setting is being implemented.
- Proposed positive writes: one fixture issue creation and one explicitly scoped
  phase amendment; one owned repair-branch seed/MR creation; three worker coding
  deliveries and the issue-new worker MR creation. Freeze exact cardinalities and
  observed targets before approval. Automatic CI effects cannot be silently added.

After execution, hold and normally stop only the disposable Runtime; verify owned
agent/check/fixture teardown and retain newest evidence/effects. Closing the exact
created issue/MRs requires recorded teardown permission. Do not delete branches,
reset histories/budgets, undo a push, restore older state or stop unowned resources.

## Remaining prerequisites and separate permissions

1. Finish the specifically approved frozen dependency materialization and fresh
   test/target prerequisites. No automatic failed-job/preflight rerun or package
   upgrade; changed authority/CI/resource/cleanup/unknown effects stop the batch.
2. Run only the approved initial native worker/non-force fixture cases and normal
   scoped CI effects. Aggregate per-case token/estimated-cost evidence; missing
   price/usage must be reported, never treated as free.
3. Required PG/browser/other resource coverage is not waived by this unit-backed
   mechanical batch. Any additional exact project behaviors, leases/listeners/
   processes/checks need their own permission before use. No production serving,
   migration/account/unit/backlog maintenance or source-repository push is implied.

## Protected records

Directory: `/tmp/opencode/live-readiness-g6-5-g7diptfj/`.

- `evidence/permission.json`, `frozen-planning-scope.json`,
  `planning-read-ledger.json`, `planning-checkpoint-sanitized-summary.json`,
  `required-permission-sanitized-surface.json`, `parser-diagnostic-note.json`.
- `evidence/ci-component-read-permission.json`, `qualification-model-selection.json`,
  `ci-component-read-ledger.json`, `ci-component-read-sanitized-checkpoint.json`.
- `evidence/ci-child-read-permission.json`, `ci-ref-namespace-permission.json`,
  `ci-namespace-and-graph-sanitized-summary.json`, `ci-effect-sanitized-planning-summary.json`.
- `evidence/provider-metadata-read-permission.json`, `provider-selected-safe-metadata.json`,
  `provider-metadata-sanitized-summary.json`, `provider-price-capability-sanitized-summary.json`.
- `evidence/worker-spend-approval.json`, `provider-key-budget-read-permission.json`,
  `provider-own-budget-safe-result.json`, `provider-own-budget-sanitized-summary.json`.
- `evidence/provider-qualification-key-create-permission.json`, `provider-key-create-intent.json`,
  `provider-qualification-key-result.json`, `provider-qualification-key-sanitized-summary.json`.
- `evidence/cost-bound-review-permission.json`, `gateway-cost-bound-public-research.json`,
  `cost-bound-arithmetic-sanitized-summary.json`; `planning/cost-bound-arithmetic-review.json`.
- `planning/local-metadata.json`, retained pinned manifests/configuration,
  `resource-check-attempt-proposal.json`, `external-ci-read-proposal-v2.json`,
  `model-selection-proposal.json`.
- `planning/ci-components/direct-read-results.json` and
  `direct-child-read-proposal-v2.json` retain the exact stopped scope and child refs.
- `planning/ci-components/graph-read-results-namespace-v2.json`, `effect-structure.json`
  and `planning/provider-metadata-read-proposal.json` record current completion and
  the approved/completed provider read surface. `model-cost-prerequisite-proposal.json`
  records the earlier financial/probe proposal; `dedicated-provider-key-proposal.json`
  records the current still-unapproved key-provisioning and in-flight-cost surface.

Raw project/CI/config/identity/ref content remains there; repository notes contain
only these sanitized observations, proposed synthetic scope and permission limits.
Earlier no-execution statements describe their historical planning checkpoints.
Current execution records are under `execution/evidence/` and approvals under
`evidence/estimated-spend-policy-supersession.json`, `bounded-g65-execution-permission.json`,
`corrected-model-preflight-permission.json` and `locked-dependency-download-permission.json`.
No source commit/tag/push, production startup/activation or operational mutation
occurred; immutable rc.1/rc.2 identities remain unchanged.
