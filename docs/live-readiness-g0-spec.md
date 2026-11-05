# Live readiness G0 — source interfaces and acceptance specification

**2026-11-03. Owner-confirmed source interfaces and G1 test seams.**

The owner selected **G0 → G1**, then selected **Approve G1 seams** after reviewing
this specification and the proposed policy schema. This authorizes the documented
G1 source implementation and selected offline checks, not G2–G6 or
Operational Activation. The [confirmed execution plan](live-readiness-execution-plan.md)
remains the governing acceptance specification; Q1–Q24 are not being reopened.

## Authority and source baseline

- Backend source: `gitlab-autofix`; baseline HEAD
  `60a0d8d501d99bd98e57c6d63567f9b090dea83e`, with existing tracked and untracked
  owner work. HEAD is not the identity of the current uncommitted source or a release.
- Frontend source: neighboring `../gitlab-autofix-frontend`. Its existing source,
  authentication fixes, dependencies and historical `dist` must be preserved.
  Source inspection found no Git metadata there; creating a repository is G5 work.
- At interface confirmation, preparation had used source reads and read-only Git status/identity only. No tests,
  Runtime/Store construction, operational configuration/state inspection, network
  discovery, accounts, listener/browser/PG/model processes or repository writes
  other than this new source document have been performed.
- G1 edits may cover the two source projects, their contract copies, fixtures,
  selected tests and source documentation. Do not replace existing `dist`, change
  lockfiles/dependencies or install anything as part of G1.
- Operational `.env`, project/policy configuration, SQLite, service units, account
  records, queues, SSH, Funnel and tailnet configuration remain untouched.
- G4 copy/storage/inspection, G5 commits/tags/versioning/publication, every G6
  permission and activation still require separate exact approval.

## Source findings at G0 confirmation

At confirmation, the plan's Runtime/Store, legacy publication, account recovery
and repository-unit findings were present. Two additional startup dependencies
matter to a genuinely passive implementation:

1. `AgentRuns` constructs `Supervisor`, whose constructor can probe the systemd
   user manager. Held construction must defer execution-adapter construction,
   not merely omit `GitLab.identity()` or select `offline=True`.
2. `MonitoringQueries` calls `Store.monitoring_key()`, which currently inserts a
   cursor key. Explicit preparation must seed this key; compatible held serving
   must read it without implicit initialization. Similarly, held adapter assembly
   must not create missing evidence directories as an implicit preparation step.

`PublicationVerifier.deliver()` currently supports existing-MR candidates only;
ordinary issue/new-MR delivery is not qualified. The G1 change must not turn this
G2 gap into permission to execute legacy coding/publication.

Current implementation/results are recorded in
[the G1 source evidence ledger](live-readiness-g1-evidence.md); this section is the
pre-implementation source baseline, not a claim that completed G1 gaps remain.

## Scope to preserve, not activate

Source qualification uses the existing synthetic project `123`, `team/service`,
fake Automation Owner identity and two distinct disposable Dashboard Operators.
These are fixture identities, not approved company resources.

| Resource/event class | Required general-operation coverage | G1 treatment |
| --- | --- | --- |
| Eligible MR terminal pipeline requiring repair | Fresh owner/MR/branch/revision authority; independent checks; worker delivery | Admission/launch/publication hold seams; positive coding qualification deferred to G2 |
| Eligible MR reporting-only pipeline | Fresh authority; read-only agent tools; no publication | Hold seams; reporting qualification deferred to G2 |
| Eligible issue becoming ready, new branch/MR | Fresh issue authority, designated non-default delivery, checks and unique eligible MR evidence | Fail closed until G2 supports the class |
| Eligible issue reusing an MR | Both fresh issue and MR authority; checks and worker delivery | Fail closed without qualified policy coverage |
| Deliberate manual issue/MR request | Shared principal-owned admission/refusal and budgets/claims | Held refusal, including `--once`; no new prepare-only or publication-approval assumption |
| Duplicate, busy, exhausted, canceled or interrupted work | Preserve durable identity/history/effects; explicit negative evidence | Deterministic hold and owner-control cases in G1; full general-path coverage in G2 |

The configured allowlist, owner eligibility, terminal/running-job checks, branch
restrictions, claims and budgets are not broadened. Actual authorized project IDs,
test capabilities, exact origins and live targets remain uninspected/unapproved.
Missing mandatory coverage blocks activation/readiness; it does not shrink scope.

## Proposed deep modules and interfaces

### Store: passive open versus explicit preparation

- Ordinary `Store(path)` opens an **existing compatible** database without creating
  directories, migrating, backing up, chmodding or seeding metadata. Missing, old,
  future, malformed or symlinked state refuses the open with a maintenance-required
  error. Connection opens must not recreate a disappeared database.
- A separately named `Store.upgrade(path)` is the explicit stopped-owner
  preparation/migration interface. It preserves private backup and transactional
  migration behavior. G1 exercises it only on disposable synthetic databases.
- Preparation installs an additive automation-schema identity and the monitoring
  cursor key. Existing jobs, requests, accounts/sessions, claims and attempt counts
  are preserved; historical jobs receive no execution permission by default.
- Read/status/account commands no longer cause incidental preparation/migration.
  Existing local account administration remains local; selected-account recovery
  semantics are G3, not silently bundled into this stage.

### Automation: one shared state and admission seam

A new deep `Automation` module owns the durable execution fence and its invariants.
Runtime, Store, intake, controls and the worker share its interface; separate
process-local booleans are not sufficient for owner-local commands and HTTP races.

- After exclusive Runtime ownership is acquired, establish a **new runtime ID**
  in held state. This bounded lifecycle-coordination write is not schema migration
  or job/action/receipt recovery. Constructing Runtime/Store remains passive.
- Grants bind to this runtime ID and exact release/configuration/policy identities.
  A previous process's grant never authorizes a new process. Standing policies may
  persist; execution grants do not survive restart.
- Admission checks share the SQLite transaction that enqueues/claims work. The
  final effect check also repeats after dependency reads; a request cannot reserve
  while enabled and commit a new job after a hold wins.
- Every queued job carries explicit execution-fence ownership. Historical jobs
  and earlier-runtime jobs are excluded from ordinary claim selection, even after
  enablement. They require individual reviewed disposition.
- Agent launch and publication use separately recorded effect admissions at their
  actual effect seams. Already admitted effects can finish; new admissions fail
  immediately after hold commits. A launch/push already crossing its admitted
  effect seam is in flight, not falsely claimed to have been frozen or undone.
- Report `draining` while current admitted work/effects have not reached their
  safe boundary. Report `held` only after that boundary. Old unresolved effects
  instead require reconciliation and block enablement; startup does not fabricate
  their result or recover them automatically.
- An admitted job stopped before launch/publication preserves its work and records
  an honest blocked/human-required result. A hold is not cancellation, an attempt
  refund, a publication undo or a budget/history/claim reset.
- Refusal/control/lifecycle records contain bounded metadata only, not payloads,
  credentials, cookies, CSRF material, raw request keys or confidential content.
  G3 adds the complete access/authentication audit and retention behavior.

### Runtime: held lifecycle and lazy execution adapters

- All constructors/start/restart paths, including offline and one-shot paths,
  enter hold. `offline` is dependency isolation, not an execution authorization.
- Held startup owns the lock and an observation heartbeat only. It does not create
  execution adapters, fetch GitLab identity, contact LLM/PG, probe systemd, interrupt
  pending controls/receipts, recover jobs/fixtures, claim jobs or prune history.
- In-process tests call the same Runtime lifecycle interface as production; no
  dashboard-only substitute is used as proof of the held production path.
- Owner-local enable requests are processed against the owning runtime ID through
  the shared local-state seam, never an HTTP resume endpoint. Execution-adapter
  construction occurs only after a valid explicit grant, with a final fence check.
- The production qualification adapter must deny enablement while standing-policy,
  qualified-path, paired-release, reconciliation or readiness evidence is missing.
  **G1 is not an activatable release.** Positive transition tests inject a fixture
  qualification adapter through the same interface, not a production bypass flag.
- Normal stop keeps ownership until admitted work/finalization exits. Native
  listener/shutdown and repository unit-policy qualification remain G3/G6 work.

### Intake, controls, agent launch and publication

- Held authenticated webhooks receive an explicit `automation_held` refusal and
  safe receipt metadata, without enqueueing, claiming a pipeline, recording an
  issue eligibility transition for later replay or relying on redelivery.
- New manual starts refuse before GitLab pipeline selection, then are checked
  again transactionally before enqueue. A previously committed principal-owned
  intent may return its historical result; that replay has no new execution effect.
  Pending reservations are not automatically executed or interrupted on restart.
- `AgentRuns`, `Runner` and the process-launch adapter check agent-launch authority
  at the actual launch seam. A fake runner is not proof that a real launcher would
  reject late launches; include a public-launcher refusal case with `Popen` denied.
- Worker publication admits an exact candidate/target effect only after independent
  checks, teardown and fresh authority. Its admission is repeated at the push seam.
  A hold that wins before admission prevents push/MR writes. An already admitted
  push keeps its observations and reconciliation requirements.
- Until G2 supplies general coding qualification, missing/unsupported policies or
  prepared-candidate support must block launch/publication. No activation adapter
  may fall through to unprofiled `agent_legacy` coding.

## Permission matrix and owner-local operations

| Operation | Either Dashboard Operator while held | While explicitly enabled | Local OS owner |
| --- | --- | --- | --- |
| Authenticate, monitor, read permitted evidence | Allowed, with existing audiences/revocation/CSRF rules | Same | Same local administration rules |
| Request Automation Hold | Allowed, authenticated and symmetric | Allowed; can initiate draining | Allowed |
| Start work / launch agent / admit publication | Refused; historical response replay is not a start | Only qualified scope and fresh guards | No blanket hold bypass |
| Cancel / acknowledge / reset budget | Refused without exact maintenance authority | Existing equal operator rights and guards | Explicit operation/subject-specific maintenance only |
| Enable General Automation | No HTTP/UI operation | No HTTP/UI operation | Explicit runtime/release/config/policy/readiness/reconciliation binding |
| Migrate / recover / release historical work | No HTTP/UI operation | No HTTP/UI operation | Individually named maintenance/disposition; no bulk resume |

Proposed local command group: `autofix automation status`, `hold`, `enable`,
`recover` and `release-backlog`. Non-read commands require the actual OS owner;
owner identity is derived from local ownership, never a caller-supplied browser
actor. Enable/release requests require the current runtime ID and exact release
and policy identities plus non-sensitive approval/evidence references. In G1,
production enable/release refuses missing future qualification rather than
accepting a hash or reference as proof that an unsupported path is safe.

Recovery selects one job, action or receipt explicitly. It preserves evidence,
marks uncertainty/human review as appropriate, and never launches/replays work.
Historical release selects one reviewed queued job, does not reset attempts or
claims, and cannot release a running/uncertain job without prior reconciliation.
Held owner maintenance of existing controls must name the operation and its exact
subject; there is no `--bypass-hold`, all-controls maintenance mode or HTTP enable.

## Monitoring contract and frontend

- Add a bounded automation snapshot to authenticated `Health` (and therefore
  `Overview.health`): state, runtime ID, release/policy identity where known,
  current admitted-work/publication counts, historical-backlog count,
  reconciliation-required flag, safe reason code and observation timestamp.
  No Runtime observation means unknown/fail-closed, never an invented enabled state.
- Add `POST /api/v1/automation/hold` with an explicitly observed `runtime_id`,
  verified session, current CSRF, exact Origin and principal-owned Idempotency-Key.
  It uses the shared Operator Controls interface and retained Action Result.
  A stale runtime ID cannot mutate a restarted runtime. A replay is historical,
  not a fresh hold of a different process.
- Extend action kinds/results for hold without attributing a nonexistent job or
  GitLab resource. Update both checked-in contract copies and generated frontend
  declarations; preserve strict schema/operation/security validation.
- The frontend displays held/draining/unknown honestly, offers the same deliberate
  hold request to both accounts, and never offers enable/recovery/account admin.
  Disable ordinary mutation affordances while held, draining, unknown or stale;
  backend refusal remains authoritative. Preserve unknown-intent, account-switch,
  revocation and late-response fences. Never automatically retry a hold.

## Standing Automation Policy v1 — schema direction frozen in G0

The machine-readable draft is
[`standing-automation-policy-v1.schema.json`](standing-automation-policy-v1.schema.json).
This specifies the G2 interface; G1 does **not** install operational policies or
claim implemented general coding qualification. Schema validation is necessary,
not sufficient: private ownership, unique rule identities, unambiguous matching,
branch authority and runner/file semantics are independently enforced in G2.

| Field | Required meaning and constraints |
| --- | --- |
| `version`, `id` | Exactly supported schema version; bounded owner-approved policy identity |
| `project_id`, `project_path` | Exact numeric configured project and path; no discovery-based broadening |
| `automation_owner_id` | Preserved Automation Owner identity, independently rechecked before execution/delivery |
| `rules` | Bounded, nonempty list of explicitly covered event/resource classes; ambiguous matching refuses |
| Rule `id`, `intake_sources`, `event_classes` | Unique bounded rule identity and explicit webhook/manual plus `mr_fix`/`mr_success`/`issue_fix` coverage; no implicit manual/event authorization |
| Rule `target_classes` | Explicit subset of `pipeline_repair`, `pipeline_report`, `issue_new`, `issue_existing`; no default class coverage |
| Rule `target_branches`, `source_branches` | Reviewed branch constraints within configured scope; source/default/protected/fork restrictions remain enforced |
| Rule `scope`, `allowed_changes` | Bounded approved intent and file scope; no ambient whole-repository authority or environment/secret edits |
| Rule `checks` | Explicit owned check files, supported runner kind and positive minimum case counts; nonempty for coding |
| Check `kind`, `path`, `minimum_cases`, `create` | Supported independent runner, safe relative exact path, integer ≥1 and explicitly approved missing-file creation; no suite glob or arbitrary command |
| Rule `human_gates` | Explicit pending mandatory acceptance criteria; nonempty unresolved gates block publication |
| Rule `delivery` | `worker_non_force_mr` for coding; `none` for a separate reporting-only rule; no merge/force option |

Reject unknown fields/versions, duplicate identities, malformed/private-file
ownership, unsupported check kinds/classes and incomplete coding coverage. Hash
the exact accepted policy and bind its identity plus fresh Execution Target,
source/base and candidate revisions into per-run evidence. A standing policy is
not a fixed-head Repair Profile; any narrower reviewed profile intersects policy
authority and cannot relax it. Reporting-only rules never authorize coding/writes.

Current source runner inventory: explicit TypeScript `unit`, `web-unit`, `pg` and
`browser` check files, with positive case counts and runner-specific result parsing.
PG/browser checks additionally need owned Test Capability/teardown evidence.
This is source capability inventory only, not proof that any installed project
has meaningful checks or that an actual worker can run them. Other required
languages/runners or dynamically selected files require explicit G2 support and
qualification; do not substitute an unrelated passing suite or weaken an oracle.

## Exact G1 test seams proposed for approval

**Backend:** add focused public-interface cases in:

- `tests/test_automation_hold.py` — passive open/constructor/start/restart,
  incompatible schema, heartbeat/lifecycle and preserved pending/history records.
- `tests/test_automation_admission.py` — Store/Intake/OperatorControls admission,
  cross-connection hold races, manual/one-shot refusal, claims/budgets/backlog fences.
- `tests/test_automation_publication_hold.py` — public Worker/AgentRuns/Runner/
  launcher/publisher seams; denied late launch/publication and honest in-flight
  effect results, using fake dependencies and no real check/agent process.
- `tests/test_automation_owner_controls.py` — OS-owner authority, epoch/identity
  binding, blocked unqualified enable, individually selected maintenance/recovery/
  disposition and no HTTP resume route.
- `tests/test_automation_monitoring.py` — in-process Flask test clients, two
  disposable accounts, symmetric hold/refusals, CSRF/revocation/idempotency and
  strict contract projections.

Selected regression seams: listener-free authentication cases in
`tests/test_monitoring_auth.py`, account independence cases in
`tests/test_monitoring_accounts.py`, and in-process `validate()` from
`scripts/validate_monitoring_contract.py`. Explicit fixture setup changes may be
needed to replace implicit Store migration and synthetic work seeding. Do not
run the whole suite or subprocess-based contract/native-serving cases.

**Frontend:** guarded serial jsdom/fixture-transport cases in new
`src/controls/AutomationHold.test.tsx` plus selected existing
`src/api/controls.test.ts`, `src/controls/Controls.test.tsx`,
`src/screens/Overview.test.tsx` and `src/fixtures/contract.test.ts`.
Use `scripts/test-offline.mjs`/`vitest.offline.config.ts`, with the existing listener
preload guard and forbidden unmocked fetch. Frontend compiler/typechecking and
focused lint are source checks, not builds/releases or native browser evidence.

Both lanes use owned temporary files/state under `/tmp/opencode`, explicitly
constructed Settings, fake GitLab/model/PG/worker/check dependencies, and denied
network/listener/native-effect adapters. Backend guards deny socket bind/listen/
connect, real subprocess launch, process signalling and actual memory/capability
probes during selected application tests. Do not load the operational `.env`,
initialize an operational Store, invoke `doctor`, start a native service/browser/
PG/model, execute a real repair agent, use company GitLab or make a remote write.
No local repository commits/pushes are required by this G1 test selection.

### Required G1 evidence matrix

| Case family | Expected result |
| --- | --- |
| Held constructor/open/start/restart | No outbound/probes/migration/recovery/pruning/claim/launch; restart held with fresh epoch |
| Missing/old/future/malformed state | Refusal without database/directory initialization or upgrade; explicit temp-state upgrade is separate |
| Existing queued/running/pending records | Byte/logical preservation of original records; no startup interruption/replay or bulk backlog release |
| Held webhook/new/manual/one-shot intent | Explicit safe refusal before dependency selection; zero new jobs/claims/attempts/issue replay bindings |
| Hold versus dependency/enqueue/claim/launch/publication race | Final transaction/effect admission wins deterministically; no post-hold new effect admission |
| Already admitted work/push | Draining until safe boundary; honest partial/full observations; no fabricated freeze/cancel/refund/undo |
| Owner enable and restart | Exact OS owner/epoch/identity/qualification guards; default production adapter fails closed; old grants never resume |
| Selected maintenance/recovery/backlog | No blanket control permission, no other record mutation, no attempt/claim/history reset, no uncertain-effect erasure |
| Two-principal hold/control requests | Equal rights, session/CSRF/revocation checks, principal-owned replay and no enable endpoint |
| Frontend hold/stale/account-switch/unknown outcome | Honest display and mutation gating, one deliberate request, no replay expansion/late-principal restoration |
| Monitoring contract | Both copies/declarations agree; strict schema/security/operation checks still enforced |

Record each observed case with source/config/policy fixture identity, exact seam,
expected/observed result, evidence reference, cleanup and reviewer disposition.
Do not report a G1 pass until fresh selected evidence exists. G2–G6 and Live
Readiness remain blocked even if all G1 source cases pass.

## Recorded source-stage confirmation

The owner confirmed the interfaces above, including bounded runtime-coordination
metadata writes after ownership, explicit Store preparation, historical-work
fencing, fixture qualification adapter, both source-project paths and the selected
guarded test seams. If implementation discovers that another seam/resource/permission is
needed, stop and request that scope instead of expanding the approval silently.
