# V2 dashboard monitoring API plan

Status: Planning baseline approved by the operator in Q51. The operator subsequently
explicitly confirmed v1 readiness and authorized execution of all five implementation
slices. The opt-in local backend is implemented; see
[setup, integration and verification](monitoring-setup.md). The planning interview below
is preserved as the requirements baseline, not as a claim that live deployment was tested.

## Confirmed scope

- V2 work in this repository is the dashboard monitoring API/backend.
- The web dashboard is a separate frontend project that consumes this backend's APIs.
- This repository remains the automation backend; frontend implementation is outside
  this plan.
- The first version's dashboard and monitoring interfaces are local-only. Public or
  private remote dashboard access setup is deferred to a later version.
- The shared design and v1 readiness gates were explicitly confirmed before implementation.

## Product direction

The Monitoring Dashboard makes automation activity, execution history and outcomes,
supporting evidence, operational health and work requiring human attention easier to
understand without manually gathering CLI output, logs and report files.

Frontend screens are outside this plan. The agreed endpoint map appears below;
response schemas are specified by the checked-in OpenAPI contract.

## Agreed requirements

### Audience and login — Q3

- The dashboard is for one Dashboard Operator: the project operator.
- A login flow is required.
- Signup, email confirmation and forgot-password flows are outside this version.

### Operator controls — Q4

- This version includes controls for starting Automation Jobs, requesting Job
  Cancellation, performing Budget Resets and acknowledging attention items; it is not read-only.
- Detailed action interfaces still need to be agreed.
- Additional controls are deferred until after this version.

### Freshness — Q5

- Show queued/running jobs and status changes within a few seconds.
- Q26 sets the normal connected-operation freshness target to five seconds.
- Q31 selects polling; Q33 selects coarse observed phases and last-process-output time.

### Monitoring coverage — Q6

- Monitor Autofix's activity, with relevant GitLab context, rather than all GitLab activity.
- Broader monitoring is deferred until after this version.

### Login mechanism — Q7

- Use one locally managed username/password account, not GitLab login.
- Provisioning and password recovery use local commands as agreed in Q13.
- Q22 specifies cookie-based sessions without time-based expiry; Q29 specifies restart behavior.

### Network access — Q8 superseded by local-only scope correction

- The frontend will be accessed locally and call local backend interfaces.
- Do not introduce public or private remote dashboard access setup in this version.
- Login remains required for local dashboard access.
- The earlier choice of private Tailscale dashboard access is deferred, not an active
  requirement for this version.
- Existing webhook delivery is outside this scope correction and must not be broken.
  Monitoring routes must not be added to its publicly forwarded surface.
- Q21 confirms a separate loopback-only monitoring port; Q28 selects a local frontend proxy.
  Coordinated server lifecycle remains to be specified.

### Starting work — Q9

- Start queues an Automation Job for an existing GitLab issue or MR.
- Starting/stopping the Autofix service and editing configuration are outside this version.

### Cancellation — Q10

- Cancel requests that pending or running work stop; it does not roll back commits or MRs.
- The dashboard must preserve and display Publication Evidence even when a job is canceled.

### Attempt resets — Q11

- Reset one MR's attempt count to zero, preserving its execution history.
- Resetting does not automatically start another run.

### Information coverage — Q12

The initial interfaces cover:

- Service overview, queue and active jobs.
- Searchable job history.
- Job details and Execution Reports.
- Verification Evidence and Publication Evidence.
- Job logs.
- Service health and per-MR attempt budgets.

Exact response fields and interface contracts remain open; information depth and
health scope are further defined below.

### Account setup and recovery — Q13

- Create the account and reset a lost password through local backend-host commands.
- No default password or public account-management routes.
- Password resets invalidate existing login sessions.

### Control safeguards — Q14–15

- Manual starts obey existing project, eligibility, repair-scope, attempt-budget and
  configured dry-run/live rules. They do not accept arbitrary agent instructions or
  bypass existing safeguards.
- Retrying the same control request must not accidentally start duplicate jobs.
- Refuse a Budget Reset while its MR has queued/running work.
- Retain an audit record of each control request's target, time and result.

### History search — Q16

- Filter by project, issue/MR, job status and date range.
- Return newest jobs first, with pagination.

### Logs and evidence — Q17

- Follow job logs during a run and inspect them afterward.
- Expose redacted logs and explicitly allowed, job-owned artifacts only.
- Include detailed verification evidence: check logs, machine-readable results and
  browser failure screenshots where available.
- Do not expose arbitrary filesystem paths, workspace browsing or credential files.

### Webhook decision history — Q18

- Retain Webhook Receipts and their Intake Decisions, including duplicate and ignored
  deliveries, so the dashboard can explain why work did not start.
- Do not retain entire raw webhook bodies.
- This requires new backend collection; existing job history is not a complete receipt feed.

### Attention acknowledgment — Q19

- Include an Attention Acknowledgment action in this version.
- Acknowledgment clears a job's unseen indicator, not its outcome, blocker or requirement
  for human attention.

### Health scope — Q20

- Show current receiver/worker liveness, queue age/count, running jobs and available
  slots/memory.
- No historical CPU/memory graphs or automatic restart/cancellation/recovery.

### Local listener — Q21

- One project may expose the webhook and monitoring interfaces on different ports.
- Monitoring uses a separate loopback-only port that is not forwarded by Funnel.
- Do not introduce additional Funnel/Tailscale setup for monitoring in this version.
- Exact serving-module orchestration remains open; a second worker runtime is not
  implied by a second HTTP listener.

### Browser login sessions — Q22

- Use a browser session cookie and preserve login through page reloads.
- No automatic time-based login expiry: the proposed 12-hour expiry was explicitly rejected.
- Provide explicit logout; password reset invalidates all sessions.
- No browser-local-storage access tokens, remember-me option or refresh-token flow.
- Q29 selects backend-restart persistence while the browser cookie remains; Q30 specifies
  login throttling, CSRF protection and strict allowed-host/origin checks.

### Job-state representation — Q23

- Expose Job Lifecycle (queued/running/finished), Execution Outcome, verification and
  publication separately.
- A finished job is not necessarily successful; a canceled job may still have Publication Evidence.

### Receipt-feed admission — Q24

- Include only deliveries that pass webhook authentication.
- Retain safe metadata, Intake Decision/reason and any related job; no raw bodies or secrets.
- Authentication failures belong in security logs/counters, not this receipt feed.

### Retention defaults — Q25

| Data | Default retention |
| --- | --- |
| Structured job reports and action history | Indefinite |
| Webhook Receipts | 30 days |
| Agent/check logs and browser artifacts | 14 days |

- Make retention periods configurable and protect active-job files.
- Retention must not reset budgets or erase Pipeline Claims.

### Freshness target — Q26

- Status changes are visible within five seconds during normal connected operation.
- Identify disconnected/stale data rather than presenting it as current.

### HTTP contract conventions — Q27

- Use the endpoint map below, versioned under `/api/v1`.
- Use JSON with `snake_case` fields, UTC timestamps and structured errors.
- Check in an OpenAPI contract for the separate frontend to consume.
- Do not expose raw SQLite rows, internal report objects or filesystem paths as the contract.

### Local frontend integration — Q28

- The frontend's local HTTP server proxies `/api` to the local monitoring listener.
- Browser requests therefore use one origin despite separate projects/processes.
- Credentialed cross-origin setup is outside this version; document proxy requirements
  here without implementing frontend configuration in this repository.

### Session persistence — Q29

- Authenticated sessions survive backend restarts while the browser cookie remains.
- Use a browser-session cookie, not permanent sign-in. Closing the browser may require login again.
- Page reloads and backend restarts do not introduce login expiry; no idle or absolute timeout.

### Browser security — Q30

- Enforce login throttling, CSRF protection for changes and strict allowed-host/origin checks.
- Loopback access is not a substitute for browser security.

### Live-update mechanism — Q31

- Use polling, approximately every two seconds, with incremental log reads.
- No SSE/WebSockets in this version.
- Keep the five-second normal connected-operation freshness target.

### Readable GitLab context — Q32

- Expose configured project paths, issue/MR titles and links, branches and observed revisions.
- Capture Observed GitLab Context during normal processing rather than fetching GitLab
  on every history read.
- Missing older information remains unavailable; it must not be invented or backfilled
  as though it had been observed historically.

### Coarse live progress — Q33

- Expose backend-observed Execution Phases and last-process-output time.
- Only report preparation, agent execution, checks and publication-related steps when
  actually observed. Managed and legacy publication paths must remain distinguishable.
- No invented completion percentage, agent thought stream or automatic hung verdict.

### Shared control module — Q34

- HTTP and CLI controls invoke the same control module and existing automation runtime.
- Implement safeguards and auditing once; do not create duplicate worker pools or invoke
  CLI subprocesses from HTTP handlers.

### Busy-target policy — Q35

- Refuse a new independent manual Start with `409 target_busy` if its Requested Resource
  or known resolved target already has queued/running work.
- An identical retry of an existing request returns its original Action Result rather
  than applying the current busy guard as though it were a new action.
- This deliberately changes current CLI behavior for separate manual starts; automated
  webhook admission and worker branch serialization retain their existing authority.

### Reset guards and unresolved issue work — Q36

- Guard against active original-MR jobs and issue-origin jobs already bound to the MR.
- Do not block every MR reset because unrelated unresolved issue work exists in its project.
- An unresolved issue job cannot be treated as known MR work by guessing its branch.
- Coordinate reset guard/mutation, target binding and attempt charging transactionally.
  Work that binds to the MR after a reset uses the post-reset budget.

### Manual MR pipeline policy — Q37

- Select the latest observed MR pipeline using the normal backend policy; reject an
  absent or nonterminal selected pipeline.
- Successful or stale pipeline work may be reporting-only, not a forced repair.
- No caller-supplied pipeline, branch, revision or force-repair overrides in this version.
- Preserve subsequent worker freshness, running-CI, eligibility, scope and budget checks.

### Control request/response protocol — Q38

- Start, cancel, reset and acknowledgment require an `Idempotency-Key`.
- Identical retries return the same action/result. Reusing a key with different input
  returns `409` without applying another effect.
- Start/cancel return `202` with an action ID and job ID when available. Request acceptance
  is distinct from execution completion; the frontend follows the linked action/job.
- Reset/acknowledgment return `200` once applied.
- Refused actions are audited without applying their effects.
- Action Result and Execution Outcome are separate claims.

### List pagination and date semantics — Q39

- Use opaque cursors, 50 records by default and a maximum page size of 100.
- Sort newest first. Job date filters use created/queued time, not agent-launch or finish time.
- UTC date ranges have inclusive starts and exclusive ends.
- Receipt/action ranges use their respective receipt/request timestamps.

### Evidence/legacy availability — Q40

- Explicitly identify missing legacy fields, pending evidence, expired files, withheld
  content and capped logs; do not interpret missing evidence as a failed check.
- Allow text, JSON and PNG evidence only initially, not active HTML/SVG or arbitrary files.
- Unknown artifacts return `404`; expired content returns `410` while retained metadata
  explains its availability.
- Project unknown legacy values conservatively instead of inventing status/evidence or
  fetching current GitLab data as though it were historical context.

### Opt-in local rollout — Q41

- The monitoring listener is disabled unless explicitly enabled.
- With monitoring disabled, preserve existing v1 listener/deployment behavior.
- When enabled, invalid authentication configuration or inability to bind the local
  monitoring port fails startup clearly, without an insecure or silently half-working mode.
- Validate prerequisites before launching automation workers.

### Serving stack — Q42

- Retain Flask/Waitress; no framework migration in this version.
- One serving module coordinates restricted webhook and local-monitoring applications
  and one automation Runtime.
- Require lifecycle and route-isolation tests. If the serving approach cannot meet the
  guarantees, revisit the approach rather than silently weakening them.

### Manual-start input — Q43

- Accept only `project_id`, `resource_type` (`issue` or `merge_request`) and `resource_iid`.
  The IID is the issue/MR number within that project, not a global GitLab object ID.
- No resource browsing/search endpoints in this version. The frontend can use known
  jobs, manual identifiers or parse a pasted URL against configured projects.
- Do not accept arbitrary URLs, prompts, pipeline IDs, branches, revisions or profile overrides.

### Terminal-job controls — Q44

- A new Cancel request is valid only for queued/running jobs; reject terminal jobs with `409`.
- Acknowledgment is valid only for finished jobs requiring attention.
- Repeated acknowledgment preserves its original seen time. Successful control replays
  retain their original results even if the job has since finished.
- No undo or bulk acknowledgment in this version.

### Interrupted actions — Q45

- Commit control effects and their Action Results transactionally. A committed action
  remains replayable without another effect or new pipeline selection.
- Unfinished controls become Interrupted Actions after restart; do not automatically
  execute them again. A new deliberate request/key is required.
- Already-queued Automation Jobs retain normal v1 restart behavior. This is distinct
  from replaying an unfinished control request or restarting an interrupted Agent Run.

### Storage and migration — Q46

- Extend the existing operational SQLite store for account/session state, actions,
  receipts, progress and artifact metadata; no additional database or message broker.
- Use additive migrations with the service stopped and a backup taken.
- Preserve existing jobs, reports, budgets and Pipeline Claims; do not invent historical
  titles, phases or receipt relationships during migration.
- Keep committed request/effect bindings durable even if configurable retention later
  removes other details. Retention must not make an old request execute twice.

### Collection and listener enablement — Q47

- Collect the agreed monitoring metadata even when the monitoring listener is disabled.
- Listener enablement controls HTTP exposure, not whether compact monitoring history exists.
- Collection is bounded/private and does not change worker authority or create another worker pool.

### Incremental logs and artifact expiry — Q48

- Return at most 64 KiB of redacted text per read, with an opaque continuation cursor.
- Default to the latest tail; allow beginning-of-log reads when no cursor is supplied.
- Explicitly signal capped output and changed log generations; do not silently join
  incompatible byte streams after a rewrite/rotation.
- Protect active-job files. Their default 14-day retention window begins when the job finishes.
- Expose only public-display-safe output; raw internal/credential files remain private.

### Acceptance criteria — Q49

- Validate the checked-in OpenAPI document, references, schemas and examples with
  development tooling added during implementation.
- Test restricted routes on both real local ports, startup/failure/shutdown ownership,
  account/session/CSRF/revocation behavior, retry/race safety, safe artifact/log access,
  expiry/retention and legacy projections.
- Preserve existing v1 regressions and invariants.
- Use fake GitLab/agents and local HTTP tests. No frontend or live GitLab mutation is
  required to accept the monitoring backend.

### Delivery and implementation gate — Q50

- Deliver contract/data foundations, local authentication/read interfaces, safe controls,
  final verification and setup documentation, with tests accompanying each slice.
- Do not wait for or implement the separate frontend.
- Implementation requires explicit confirmation of v1 readiness and approval of the
  completed plan. Interview completion is not permission to start implementation.

## Agreed HTTP endpoint map

Q27 approved this endpoint map; it is now implemented with the checked-in schemas and
semantics. The prefix `/api/v1` identifies the first monitoring
interface version, independently of the product's v2 name. Paths below are relative to it.

The concrete frontend contract is [OpenAPI 3.1.2](v2-monitoring-openapi.json).

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/auth/login` | Local username/password login |
| GET | `/auth/session` | Login state/current operator and browser-auth bootstrap |
| POST | `/auth/logout` | End the current login session |
| GET | `/overview` | Queue/activity/attention summary |
| GET | `/health` | Detailed current health and capacity |
| GET | `/projects` | Safe configured-project choices, not raw configuration |
| GET | `/jobs` | Filtered, paginated history and active/attention views |
| POST | `/jobs` | Queue work for an existing issue or MR |
| GET | `/jobs/{job_id}` | Job detail, projected report and verification/publication evidence |
| POST | `/jobs/{job_id}/cancel` | Request cancellation without rollback |
| PUT | `/jobs/{job_id}/acknowledgment` | Mark an attention item seen |
| GET | `/jobs/{job_id}/logs` | Bounded incremental redacted log reads |
| GET | `/jobs/{job_id}/artifacts` | Allowlisted evidence manifest and availability |
| GET | `/jobs/{job_id}/artifacts/{artifact_id}` | Read allowed job-owned artifact content |
| GET | `/projects/{project_id}/merge-requests/{mr_iid}/attempt-budget` | Current attempt count/limit and reset availability |
| POST | `/projects/{project_id}/merge-requests/{mr_iid}/attempt-budget/reset` | Audited reset to zero, subject to active-work guards |
| GET | `/webhook-receipts` | Receipt/decision history with related job references |
| GET | `/actions` | Operator-action audit history |
| GET | `/actions/{action_id}` | Action result and linked work |

Response fields, errors, authentication bootstrap, request identities, pagination and
availability semantics are defined by the contract draft. Existing internal result
records and filesystem paths are not automatically part of this interface.

## Frontend integration and authentication flow

1. Bind the frontend HTTP server locally and proxy `/api` unchanged to the separate
   loopback monitoring listener. Do not forward that listener or frontend proxy publicly.
2. Call `GET /api/v1/auth/session` for login state and a session-bound CSRF token. Anonymous
   bootstrap is allowed, but reveals no operational data. Browser cookies remain HttpOnly.
3. Send username/password JSON to `POST /api/v1/auth/login` with the CSRF header and the
   bootstrap cookie. Successful login rotates session identity and CSRF material.
4. Use the authenticated cookie for reads; use that cookie plus `X-CSRF-Token` for changes.
   Start/cancel/reset/acknowledgment also use a fresh `Idempotency-Key` for each new intent,
   reusing the key only for transport retries of the same intent.
5. Poll overview/active jobs and incremental log chunks about every two seconds. Mark
   retained frontend snapshots stale/disconnected when fresh requests fail.
6. Logout revokes the current server-backed session and clears its cookie. Local CLI
   password reset revokes all sessions. Neither operation cancels already-admitted work.

Use opaque, revocable server-backed sessions, not a client-only signed cookie that
cannot support revocation. Store password/session secrets safely; never return them in
DTOs, errors, artifacts or audit payloads. There is no server idle/absolute session expiry,
and browser-session cookies have no permanent-sign-in expiry/remember-me setting.

Host/origin checks must use explicitly permitted local origins, not caller-provided
forwarded headers. Local proxying does not replace CSRF validation. Display text and
downloaded evidence remain untrusted content; the frontend must not render them as active HTML.

## Module design

- **Operator Controls module:** one interface for start/cancel/reset/acknowledge, with
  durable request identity, audit, admission guards and atomic effects. HTTP and CLI are
  adapters at this seam; neither owns separate repair policy.
- **Monitoring Queries module:** bounded stable DTOs for overview, jobs, reports,
  receipts, actions, budgets, logs and artifact manifests. It hides storage layouts,
  legacy normalization, consistent database snapshots and availability rules.
- **Browser Authentication module:** local account administration and opaque session/
  CSRF handling; independent of the Automation Owner's GitLab credentials.
- **Execution Observation module:** capture observed context, phases/output timestamps,
  receipt/decision/job references and explicitly registered display-safe artifacts.
- **HTTP Serving module:** own both restricted applications/listeners, coordinated
  lifecycle and exactly one Runtime/state owner. Never mount the monitoring application
  on the publicly forwarded listener or choose it using untrusted Host/forwarded headers.

Do not introduce hypothetical storage/provider adapters or a general event bus. Reuse
SQLite and existing GitLab/agent seams. Real temporary SQLite and local HTTP tests cross
the same interfaces as callers; lifecycle tests must prove the serving approach before
it is allowed to control live work.

## Planned implementation slices

1. **Contract and lifecycle feasibility:** full contract validation/tooling; demonstrate
   restricted dual-port startup/shutdown with a fake Runtime. Stop/revisit if the retained
   serving stack cannot meet isolation/ownership guarantees.
2. **Data foundations:** additive offline migrations, action/request bindings, immutable
   receipts, phase/context/output capture and artifact registry. Verify legacy preservation.
3. **Authentication and reads:** local account commands, revocable sessions, CSRF/origin
   guards, polling-friendly projections, pagination, evidence/log access and availability.
4. **Shared controls:** route HTTP/CLI through the control module; test retries, conflicts,
   known-target reset races, cancellation/publication counterexamples and crash recovery.
5. **Hardening and handoff:** retention, startup failure/disabled behavior, regression and
   exposure tests; local setup/proxy documentation and frontend examples. No frontend build.

Tests accompany every slice. A listener close alone is not proof that HTTP mutators have
stopped; ownership must remain until mutating work and automation finalization are quiescent.

## Required verification scenarios

- Public webhook app returns no monitoring/auth/data routes, including implicit static
  routes, method variants and encoded paths. Local app exposes no webhook bypass.
- Monitoring disabled creates no additional listener and needs no dashboard account;
  enabled invalid account/port fails before automation starts.
- Login/bootstrap/CSRF rotation, host/origin rejection, rate limiting, page reload/backend
  restart persistence, logout and password-reset revocation; no time-based expiry.
- Concurrent identical starts create one action/effect; mismatched key reuse has none;
  new starts on known busy targets are refused. Replay does not reselect a pipeline.
- Reset guard/count/audit are atomic across HTTP/CLI and worker binding/charging, including
  issue jobs reusing MRs and unresolved jobs that bind after a reset.
- Cancel accepted does not mean stopped; canceled jobs retain independently observed
  publication. New terminal cancellation is refused; acknowledgment never resolves a blocker.
- Restart preserves committed effects, marks unfinished actions interrupted and never
  automatically repeats them; existing queued/running job recovery stays v1-compatible.
- Required-check gaps remain gaps; agent claims, publication, verification and full issue
  acceptance are not conflated. Missing/expired/withheld artifacts do not turn passes into failures.
- Artifact IDs cannot read arbitrary paths, configs/secrets, symlinks or active content;
  logs/JSON are safely redacted, PNGs remain confidential, and capped/rotated logs are explicit.
- Retention protects active files, starts artifact windows at completion, preserves report/
  request bindings/budgets/claims and never recursively deletes unrelated workspaces or state.
- Filters/date boundaries/cursors/page caps, unknown legacy values and five-second normal
  freshness remain correct under concurrent updates and temporary failures.

## Deferred scope

Frontend implementation; public/private remote dashboard setup or TLS ingress; GitLab
OAuth/signup/email/forgot-password; multiple users/roles/tenants; service administration,
configuration/profile editing, arbitrary prompts/force modes, target browsing/search,
bulk/undo acknowledgment; SSE/WebSockets, long-term resource graphs, automatic recovery,
external notifications, full GitLab monitoring and long-lived CI reconciliation.

## Existing baseline

- [Architecture](architecture.md#reports) describes the existing Execution Reports as
  internal operational records, not a frontend API contract.
- [Architecture](architecture.md#v2--monitoring-backend-separate-frontend) defers v2
  implementation until v1 is ready. Planning does not remove that implementation gate;
  the readiness criterion still needs to be clarified.
- [Domain language](../GLOSSARY.md) distinguishes Automation Jobs, Agent Runs,
  Publication, Verification Evidence and Human-Required Outcomes. A dashboard must not
  collapse these into an unsupported claim that a repair succeeded.

## Pre-implementation backend facts

These source findings were recorded during planning, before implementation. They
explain the baseline that constrained the design, not the current implementation
status or additional approved interface requirements.

- [Job storage](../src/autofix/store.py) already retains local job IDs, normalized
  triggers, resolved targets, lifecycle status, timestamps, cancellation requests and
  final results. Existing query helpers are limited; general filtering and pagination
  are not a public contract.
- Job lifecycle, agent claims, independent Publication Evidence and worker-owned
  Verification Evidence are distinct. There is no normal generic job `failed` status,
  and a canceled job can still have verified publication.
- [Agent execution](../src/autofix/agent_runs.py) and
  [process supervision](../src/autofix/processes.py) write private logs, but do not
  retain structured progress phases, last-activity timestamps or resource time series.
  Much detailed evidence becomes available only when a run ends.
- [Runtime health](../src/autofix/runtime.py) currently checks thread liveness and a
  housekeeping heartbeat, not agent progress, dependency availability or health history.
- Events ignored before admission generally have only application-log visibility.
  Jobs skipped after admission have persisted results. There is no complete webhook
  receipt history, operator audit trail or attention acknowledgment/resolution record.
- Reports, logs and check/browser artifacts can contain confidential discussions,
  source information, diagnostics and screenshots. The state directory also contains
  credential-bearing files; it is not a safe directory to expose wholesale. Artifact
  indexing and redaction are not uniform across all run paths.
- [Deployment](../deploy/setup.sh) currently uses public Tailscale Funnel forwarding.
  The [HTTP app](../src/autofix/app.py) has a webhook shared secret and unauthenticated
  health check, but no dashboard authentication, authorization or origin policy.
  A separate frontend project does not itself require cross-origin deployment.
- [CLI controls](../src/autofix/cli.py) rely on local operator authority. Their
  availability does not establish a safe remote-control API or an actor audit trail.

### Local integration source findings

- [Service orchestration](../src/autofix/cli.py) constructs and starts one Runtime,
  then constructs its HTTP app/server. App construction does not start another runtime.
  The existing state owner exposes store, intake, run control and health observations;
  a second listener need not imply a second worker pool.
- Starting a second Runtime against the same state is not a safe listener wrapper.
  [Runtime ownership](../src/autofix/runtime.py) acquires an exclusive service lock,
  performs recovery and retains ownership through worker finalization on shutdown.
- Store operations use separate connections and transactional writes, while composite
  reads currently lack a common snapshot transaction. Shared-listener lifecycle still
  requires a documented server design; these source facts do not establish that two
  independently controlled Waitress servers are safe.
- Configured project paths, derived issue/MR links and observed branches/revisions are
  available for display. Human-readable project names and issue/MR titles are not
  persisted; adding them needs explicit collection rather than reconstruction.
- Coarse preparation, agent, check and publication observation points exist, but phase
  transitions and last-output times are not retained. Legacy agent publication and
  managed worker publication differ; a phase must not imply worker-owned publication
  or verification that did not occur.
- Intake currently collapses acceptance to booleans/English reasons. Created/matched
  job IDs and detailed duplicate causes are not retained as a complete immutable
  receipt-to-decision-to-job relationship. The new receipt history needs explicit
  collection rather than reconstructing links from mutable pipeline claims.

### HTTP serving documentation findings

- Lockfile versions are Flask 3.1.3 and Waitress 3.0.2; installed versions were not checked.
- Flask documents multiple application instances in one process and request-local
  contexts. This does not make shared Runtime mutations automatically thread-safe.
- Waitress's documented multiple-listener option serves the same application on every
  socket; it does not establish distinct public and local route sets.
- Exact-version source gives independently created servers separate socket maps and
  dispatchers, but their blocking loops, startup rollback, failure supervision and
  shutdown are not an independently supervised multi-listener contract.
- A serving module must explicitly manage both restricted applications/listeners and
  one Runtime owner. Simply duplicating the existing `run()`/`close()` sequence is not
  a sufficient lifecycle design. The selected module must prove the agreed failure and
  ownership policy; documentation/source inspection is not an execution test.
- Exposure tests must cover implicit framework routes as well as explicit routes;
  Flask registers a static route by default unless disabled.
- No dual-listener embedding behavior was execution-tested during planning.

Primary sources:

- [Flask application factories](https://flask.palletsprojects.com/en/stable/patterns/appfactories/)
- [Flask request contexts](https://flask.palletsprojects.com/en/stable/reqcontext/)
- [Waitress design](https://docs.pylonsproject.org/projects/waitress/en/stable/design.html)
- [Waitress arguments](https://docs.pylonsproject.org/projects/waitress/en/stable/arguments.html)
- [Waitress 3.0.2 server implementation](https://github.com/Pylons/waitress/blob/v3.0.2/src/waitress/server.py)
- [Waitress 3.0.2 dispatcher implementation](https://github.com/Pylons/waitress/blob/v3.0.2/src/waitress/task.py)

### OpenAPI reference and validation findings

- OpenAPI 3.1.2 is the current 3.1 patch and supports JSON Schema Draft 2020-12
  representations, cookie credentials, header requirements and anonymous operation overrides.
- Cookie authentication and a CSRF header can be represented as requirements combined
  with AND. OpenAPI declarations document those requirements; they do not enforce them.
- Nullability uses JSON Schema types/unions, not a `nullable: true` validation assertion.
- Raw PNG, text and JSON artifact responses can have their actual media types rather
  than encoding every artifact into a JSON envelope.
- The repository and inspected virtual environment have no PyYAML, JSON Schema or
  OpenAPI validator. JSON syntax/local-reference checks can use the standard library;
  full document/schema/example validation needs additional development tooling.
- No full contract validation or dependency installation has occurred during planning.

Primary sources:

- [OpenAPI 3.1.2](https://spec.openapis.org/oas/v3.1.2.html)
- [Official OpenAPI schema catalogue](https://spec.openapis.org/oas/#schema-iterations)
- [OpenAPI 3.1 document schema](https://spec.openapis.org/oas/3.1/schema/2026-08-03)
- [OpenAPI 3.1 document/schema validation base](https://spec.openapis.org/oas/3.1/schema-base/2026-08-03)

### Manual-control source baseline

- Current ordinary CLI starts queue work rather than admit execution. Issue starts do
  not fetch the issue before enqueue; the worker rechecks open/assignment/ready-label
  eligibility, without requiring a new became-ready transition.
- MR starts fetch the MR and select the greatest pipeline ID among the ten returned by
  the current adapter. No pipeline or a nonterminal latest returned pipeline rejects
  before enqueue. The pipeline is pinned; the worker does not silently switch to a newer one.
- Successful pipelines are reporting-only. Failed/canceled pipelines permit repairs
  only when current and covering the source head; stale pipelines become reporting-only.
  Worker/preparation still recheck eligibility, running CI jobs, scope, capabilities,
  budget and revision freshness.
- Normal queued work honors present Repair Profiles but permits their absence under
  existing legacy policy. Mandatory profiles belong to supervised `--once` coding repairs;
  the monitoring interface must not silently introduce or bypass that different mode.
- Distinct current manual invocations can both queue for the same target and are
  execution-serialized. Refusing additional independent manual starts would be a new
  policy choice, separate from the already-agreed same-request retry guarantee.
- Reset guards must consider both original MR resources and issue-origin jobs bound
  to a resolved MR. Unresolved queued issue jobs do not yet reveal their future MR;
  the known-association semantics agreed in Q36 apply instead of guessing from branches.
- Manual pipeline claims deliberately replace the claim's job/time association. An
  attempt is charged after preparation and before agent launch, and is not refunded for
  subsequent failures. Budget Reset does not unclaim pipelines or refund work automatically.
- Idempotency, audit/result recording, reset guards and state effects need transactional
  coordination. Existing boolean enqueue helpers and unguarded counter deletion do not
  already supply those guarantees.

Sources: [CLI](../src/autofix/cli.py), [target resolution](../src/autofix/targets.py),
[store](../src/autofix/store.py), [worker](../src/autofix/worker.py),
[agent execution](../src/autofix/agent_runs.py).

### Deferred remote-access research

Remote dashboard setup is outside the current local-only version. These findings are
preserved for future planning, not adopted as its deployment design. They describe
documented capabilities and repository-prescribed settings, not verified live configuration.

- Current setup forwards public HTTPS on the Windows Tailscale node to the unrestricted
  local receiver on port 5000. Adding dashboard routes to that target would publish them.
- Serve and Funnel cannot provide different privacy levels on the same node's same
  external port, even with different URL paths. Different external ports or different
  nodes/hostnames can provide public/private separation.
- Whatever topology is selected, the public upstream must expose only explicitly
  permitted public routes, rather than a root proxy to the full dashboard application.
- A separate frontend project can share one private HTTPS origin with its backend
  interfaces. Different local upstream ports do not require cross-origin browser access.
- Cookies are not isolated by port. Using one hostname for public and private listeners
  therefore needs explicit cookie/exposure analysis; different origins alone are not
  sufficient isolation.
- Forwarded headers and CORS do not establish network-private access. Proxy trust and
  public-path restrictions must be fail-closed and verified, not inferred from headers.
- Webhook URL changes, remote frontend hosting and public health-check exceptions would
  need explicit decisions if remote dashboard access is revisited.

Primary sources:

- [Tailscale Funnel limitations](https://tailscale.com/docs/features/tailscale-funnel#requirements-and-limitations)
- [Tailscale Serve limitations](https://tailscale.com/docs/features/tailscale-serve#limitations)
- [Tailscale Serve hosting examples](https://tailscale.com/docs/reference/examples/serve)
- [Browser origin definition](https://developer.mozilla.org/en-US/docs/Web/Security/Defenses/Same-origin_policy#definition_of_an_origin)
- [Cookie port isolation limitations](https://www.rfc-editor.org/rfc/rfc6265.html#section-8.5)

## Gate record

No product decision remains open in the interview tree. Q51 was planning sign-off only;
the subsequent implementation request separately confirmed v1 readiness and authorized
execution. No live GitLab, frontend or operational deployment activation was performed.

- Final shared-understanding/contract planning sign-off: completed in Q51.
- Explicit operator confirmation of v1 readiness: completed before implementation.
- Separate authorization to execute the plan: completed before implementation.
- Full OpenAPI/schema/example validation: development tooling and CI gate implemented.
- Serving-module lifecycle/isolation: real local-port and fake/real Runtime ownership,
  rollback, failure and quiescent-shutdown tests implemented without reducing guarantees.

`publication.method` was added as a small contract clarification to satisfy Q33's
managed-versus-legacy distinction. Older/unobserved methods remain `unknown`; they are
not reconstructed from current configuration or agent claims. Delivery's original
resolved target snapshot also remains distinct from a newly published MR association.

## Planning verification

- OpenAPI JSON parses with duplicate-key rejection.
- All 273 local references resolve; all 19 operations match the agreed endpoint table.
- Path parameters, unique operation IDs, security declarations and required control
  request keys pass structural checks.
- Ten examples pass smoke checks for the schema features they use, including the
  canceled-job/verified-publication counterexample and anonymous/authenticated login state.
- These are standard-library syntax/reference/shape checks, not full OpenAPI/JSON Schema
  validation. Dedicated contract validation remains an implementation/CI gate.
- No application tests, live GitLab/agent calls, dependency installations, migrations,
  frontend work or operational deployment changes occurred during planning.

## Implementation verification

After separate v1-readiness confirmation and implementation authorization:

- Full OpenAPI/Draft 2020-12 validation passes: 19 operations, 273 local references
  and 10 examples, with duplicate-key rejection and no external-reference fetching.
- `uv run pytest`: **262 passed**, including the original 212-test v1 baseline and
  the new local HTTP, authentication, control/race, evidence, retention and migration tests.
- Ruff lint/format checks and `git diff --check` pass; source distribution and wheel build.
- Real local ports prove restricted applications, bind rollback, disabled behavior,
  supervised I/O failure and shutdown ownership through in-flight HTTP control work.
- Migrations/accounts/controls exercised in temporary test state only. No live state
  migration, frontend build, GitLab/LLM mutation or monitoring deployment enablement
  was performed. Monitoring remains disabled by default.
