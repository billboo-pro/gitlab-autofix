# Live readiness G2 — proposed interfaces and offline test seams

**Prepared 2026-11-03; owner-confirmed interfaces/test seams for G2 execution.**

The owner accepted the G1 offline evidence and authorized **G2 source-only
preparation and implementation after interface/test-seam confirmation**, allowing
disposable local Git fixtures and fake dependencies. This document is that proposed
confirmation surface, subsequently accepted with **Approve G2 seams**. Implementation
and selected offline tests are now authorized. It does not reopen Q1–Q24 or authorize G3–G6/activation.
The [confirmed plan](live-readiness-execution-plan.md),
[G0 interfaces/schema](live-readiness-g0-spec.md) and
[G1 evidence](live-readiness-g1-evidence.md) remain governing.

## Scope and preserved restrictions

- Work on backend source, prompt templates, policy-schema/package resource wiring,
  source documentation and explicitly selected tests. Preserve existing source and
  owner changes. No dependency installation/update or source-repository commit,
  tag, push, remote creation or packaged release is implied.
- Use synthetic projects/accounts/identities, temporary private SQLite and Git
  clones/bare remotes under owned `/tmp/opencode` directories. Fixture commits and
  non-force delivery to owned **local filesystem remotes only** are permitted;
  these are not source-repository operations or qualification publication.
- No operational `.env`, project/policy files, database, accounts, backlog, installed
  unit, SSH/Funnel/tailnet or ingress inspection/mutation. No company GitLab contact,
  real repair/model/MCP process, native serving, PostgreSQL server/client or browser.
- Actual projects, runner installations, eligibility/rights, live targets, origin,
  costs, resource limits, organizational requirements and mandatory live evidence
  remain gated/uninspected. Unsupported required coverage blocks readiness; do not
  replace it with an unrelated check or silently exclude the required class.
- Production enablement remains fail-closed pending the later release/readiness
  prerequisites. A valid policy file alone is not an execution grant or activation.

## Source findings to address

1. The G1 activation grant currently carries separate project/event/intake/target
   lists. General policies need **per-project/per-rule coverage**, not the Cartesian
   product of independent lists: authority for one project must not spill to another.
2. `RepairProfile`/`CheckedCandidate` currently assume an identified MR and a
   fixed approved head. A Standing Automation Policy must be reusable while each
   run binds a newly observed, immutable Execution Target and candidate revision.
3. Issue-new targets currently omit the observed target-branch base. Clone preparation
   chooses the configured default rather than an explicitly bound target/base.
   General issue delivery needs fresh branch-absence/base authority and no repinning.
4. The worker publisher accepts existing-MR candidates only. It needs separate
   issue-new and issue-reused delivery with fresh issue/MR/default/protection/branch
   authority and unique independently observed MR evidence.
5. Managed prompt construction currently changes issue context into MR context,
   while the issue template still contains agent-owned push/MR instructions.
   General coding must retain the originating issue and permit **prepare only**.
6. Required-check execution currently constructs its own native supervisor and uses
   profile-specific identity. It needs injected execution/capability adapters for
   guarded qualification, without treating agent-written reporter data as evidence.

## Proposed deep modules and interfaces

### 1. Standing policy selection and immutable run authority

Introduce a `StandingAutomationPolicies` module using the reviewed v1 schema.
Its interface loads a bounded private owner-supplied policy set, reports exact
supported coverage, and authorizes **one** job/Execution Target/intake source.

- Validate exact fields/version/types, private regular-file ownership, bounded
  size/rules, unique policy/rule identities and semantic path/runner restrictions.
  Unknown fields, duplicate keys, ambiguous matching and missing coverage refuse.
- Match the configured project ID/path and preserved Automation Owner, explicit
  webhook/manual and event/target class, allowed source/target branches, file scope,
  Required Checks and unresolved human gates. No broad/default rule is invented.
- Return an immutable `RunAuthorization`: policy/rule IDs and exact digests,
  project/owner/intake/event identity, complete fresh target/base observation,
  changed-file scope, checks, human gates and permitted delivery kind.
- Revalidate the policy identities and run binding before launch, independent
  verification and publication. Policy edits or target advances cannot silently
  repin an existing run or turn its previous evidence into current proof.
- Existing narrower Repair Profiles remain explicit supplemental authority:
  intersect file scope, union mandatory checks/gates, preserve reviewed handoffs
  and their fixed-head checks. A stale profile is not silently ignored, rewritten
  or used to relax standing authorization.
- Represent activation coverage as project/rule-bound entries tied to the policy-set
  fingerprint. Queue admission can recognize covered event/intake classes; final
  target authorization must still select exactly one matching rule after resolution.
  This does not implement or bypass the later Live Readiness qualification gate.

### 2. Fresh target and owned workspace preparation

Extend the existing `TargetResolver.resolve()` and `Workspaces.prepare()` seams.

- Preserve original triggers, owner eligibility, stale/current pipeline decisions,
  running-job checks, existing issue-MR ambiguity rules, claims and attempt budgets.
- For a new issue branch, record its observed absence and the exact target-branch
  base revision separately; do not describe an absent branch as an observed source
  head. Prepare only that bound base and refuse an advanced/mismatched checkout.
- For existing/reused MRs, bind the selected MR, source/target branch and observed
  source head. Never switch to another MR, create a duplicate or retry a moved target.
- Fresh per-run private clones preserve prior unpublished work. Disable agent push
  destinations and unrelated hooks. Default/protected/fork/foreign delivery remains
  refused; an unsupported or missing authority observation is not a fabricated pass.

### 3. Prepared-candidate coding and independent verification

Use the same public `Worker.process()`, `AgentRuns.execute()` and `RepairChecks.run()`
seams for ordinary MR repair, issue-new, issue-reused and reporting-only work.

- All coding requires standing authorization and a prepared candidate. No
  unprofiled/legacy agent publication path or post-hoc agent claim certification.
- Keep issue context and selected reused-MR identity in prompts; tell the agent to
  make only a clean local candidate, not push/create remote commits/MRs/discussions.
  Reporting-only work retains read-only tools and never authorizes coding/delivery.
- Generalize candidate/check binding to issue-new targets with no MR IID yet.
  Bind job, policy/rule/profile identities, target/base, commit/tree/diff and all
  Required Checks. Verification must remain independently produced by the worker.
- Inject a check-execution adapter and owned test-capability adapter rather than
  constructing native processes during offline qualification. Production adapters
  retain the existing runner semantics; tests use deterministic owned report producers.
- Enforce reachable-history and final file scope, exact owned check files,
  runner/version support, positive case counts, matching per-file assertion evidence,
  no failures/skips/todos/empty or aggregate-only passes, unchanged candidate and
  verified teardown. A native PG/browser fixture is **not** run to obtain this evidence.
- Missing capability, incomplete required proof, changed policy, dirty candidate,
  cleanup failure or outstanding human gate preserves work and blocks publication.
  Local passing checks do not establish new CI or complete issue acceptance.

### 4. Worker-controlled branch/MR delivery

Extend `PublicationVerifier.deliver()`; add only a narrowly typed worker MR-creation
operation to the GitLab adapter, not a generic write/merge/force interface.

- Recheck fresh owner/project/default/protection/issue/MR/branch authority immediately
  before the G1 publication-admission seam. Candidate and authorization must still
  match; admitted work may drain under the existing hold semantics.
- Existing/reused MR: deliver the independently checked revision only to the exact
  authorized non-default source branch at its expected old head. Recheck both issue
  and MR for reused issue work, then independently observe branch and MR delivery.
- Issue-new: require the designated branch still absent, target/base unchanged and
  no competing/ambiguous MR. Deliver one checked candidate, then create the required
  MR under the same specifically admitted publication intent. Do not silently switch
  resource class or reuse an unexpected MR to manufacture success.
- MR title/body is bounded worker-controlled metadata, not arbitrary agent-authored
  publication instructions. Do not infer closing/completion/staged-delivery approval.
  Incomplete mandatory scope/evidence or a human gate is a Human-Required Outcome.
- Preserve partial branch delivery if MR creation/evidence fails. Do not delete,
  undo, refund, retry coding or restore a backup. Uncertain writes remain held and
  require reconciliation; observation-only propagation reads stay explicitly bounded.

**Non-force conditional delivery:** a pre-push check must compare Git's advertised
remote object ID with the bound expected head (all zeroes for branch creation), and
accept exactly the bound candidate/ref. Use a worker-owned private `core.hooksPath`
override for that guard, not repository/agent hooks. A nonzero guard exit aborts push;
the receive-pack old-object check handles changes after advertisement. The normal
push remains fast-forward-only: no `--force`, force-with-lease, merge or deletion.

This closes the check/advertisement race without weakening the no-force decision.
The guard is a trusted same-user soft guardrail, **not adversarial containment**.
If the allowed transport cannot demonstrate these semantics, fail closed and return
the required decision; do not introduce a force option or alternate delivery route.
Primary reference: [Git pre-push hook specification](https://git-scm.com/docs/githooks#_pre_push).

### 5. Reports and compatibility

Record policy/rule/source/candidate identities and independently observed checks,
teardown, publication/partial effects and safe refusal codes in Execution Reports
and owned evidence artifacts. Preserve prior history, claims, request bindings and
account/session identities. Do not fabricate current observations for old records.

Prefer existing monitoring projections for worker-managed verification/delivery;
introduce no new HTTP control. If a public evidence field is required, make the
paired contract/frontend declaration change explicit and qualify it through the
existing listener-free contract/fixture seams. No serving, bundle deployment or
origin/ingress changes are included.

## Exact test seams proposed for confirmation

| Selected file / public seam | Catches | Does not establish |
| --- | --- | --- |
| `tests/test_standing_automation_policies.py` — load/coverage/authorize/current-binding | Schema/privacy/bounds, unique matching, per-project/rule isolation, reusable fresh heads, stale policy/profile refusal | Installed policies, real project support or organizational approval |
| `tests/test_general_automation_authority.py` — Automation/Store/TargetResolver/Workspaces | Coverage versus admission, fresh branch/MR/base binding, scope/default/protection/fork refusals, held/restart/backlog fences | Company eligibility/rights or actual operational-state preservation |
| `tests/test_general_automation_checks.py` — RepairChecks/CheckedCandidate | Real temporary Git revision/history/file checks plus independent owned reporter parsing/counts/teardown and tamper negatives | Native PG/browser execution or real meaningful project oracles |
| `tests/test_general_automation_publication.py` — publisher/worker pre-push guard | Non-force exact-head/absence delivery to owned bare remotes, MR-create/reuse fake API, races, partial/unknown effects | Remote GitLab publication, credentials, live transport or post-publication CI |
| `tests/test_general_automation_worker.py` — Worker/AgentRuns/Runner prompt interface | Eligible-event/manual-to-target-to-fake-prepare-to-real-worker-verification-to-local-delivery for each coding class; report-only, missing coverage, human gates | A real agent/MCP/model run or full issue acceptance |
| `tests/test_general_automation_lifecycle.py` — public intake/control/worker/lease seams | Budgets/claims, duplicate/busy/terminal races, cancellation, interrupted work, teardown and no automatic replay/refund | Native shutdown/process recovery or actual backlog disposition |

Regression selection: the approved five G1 `tests/test_automation_*.py` files,
`tests/test_monitoring_auth.py`, the seven G1 account cases and in-process contract
validation. Adapt only the genuinely listener-free cases from existing worker,
publication, managed-repair and prompt/check suites; name any additional exact case
before running it. Do not run `test_agent_runs`, native serving, browser, PG, isolation
or a broad suite as an unreviewed regression probe.

Frontend source checks, only if paired evidence declarations change: TypeScript,
focused ESLint and the already guarded fixture/contract/control selection. No dev,
preview, browser, native backend or production bundle process; no `dist` overwrite.

## Fixture process/resource permissions

The G1 guard currently rejects every subprocess. A **separate explicit G2 mode**
must not weaken that G1 default. G2 may allow only:

1. Local Git commands with cwd, repositories, worktrees and all local remotes inside
   the runner-owned `/tmp/opencode` root; fixture init/clone/fetch/read/add/commit/
   checkout/ordinary push and controlled fixture ref setup. No source-repository
   commands, URLs, SSH/HTTP, submodules, arbitrary aliases or external helpers.
2. The exact worker-owned pre-push guard invoked by that Git, with known source
   identity and bounded stdin, and Git's local receive-pack for the owned bare remote.
3. Cleanup of **only runner-created owned Git children**, not a process scan or broad
   signalling. All model/agent/systemd/PG/browser/serving subprocesses remain denied.

Use isolated Git HOME/config, disable system/global configuration/signing/unrelated
hooks and allow filesystem transport only. Verify allowed arguments/paths/remotes
before launch. Python/network guards and denied operational environment/SQLite
access precede collection; no blanket subprocess allowance or network fallback.
Fake candidate/check/MR/capability adapters run in process and never impersonate
proof of actual worker-MCP, installed tests, production state or acceptance.

Run serially over owned fixtures. Keep failed candidates/reports long enough to
assert preservation, then clean only those owned fixtures. Repository notes contain
sanitized counts/results/references, never credentials, raw state or confidential
target/security/content-bearing evidence. Pin source/config/policy/target identities
for each case and label local Git delivery as fixture-only, not live publication.

## Confirmation and exit criteria

Confirm these interfaces, the selected test files/regressions, narrowly allowed local
Git/worker-guard process semantics, and optional paired read-side evidence changes
before coding. Implementation proceeds in vertical red → green slices, not bulk
imagined tests. If another seam, resource, dependency or constraint change becomes
necessary, stop and return it to the owner instead of expanding this approval.

G2 exits only with fresh evidence for all authorized general classes and their
negative cases over these public seams. Missing required runner/resource/check
coverage remains a blocker. Report G2 source results for owner review; do not start
G3, copy actual state, version source, perform live verification or activate.
