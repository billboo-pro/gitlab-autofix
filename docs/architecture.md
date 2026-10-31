# Architecture and version boundary

## V1 — webhook-only automation

The backend receives authenticated GitLab events and starts short-lived agent runs.
It does not track an end-to-end workflow waiting for a future pipeline. A later
pipeline is another webhook event and another independently checked job.

```mermaid
flowchart TD
    Webhook[GitLab webhook] --> Intake[Authenticate, validate project and event]
    Intake --> Queue[Durable operational queue]
    Queue --> Worker[Available worker and memory admission]
    Worker --> Eligibility[Re-check GitLab eligibility]
    Eligibility --> Pipeline{Pipeline event?}
    Pipeline -->|Yes| Running{Individual jobs still running?}
    Running -->|Yes| Skip[Skip without claiming pipeline ID]
    Running -->|No| Claim[Atomically claim pipeline ID]
    Claim --> Status{Pipeline status}
    Status -->|Success| ReportAgent[Read-only reporting agent]
    Status -->|Failed or canceled| FixAgent[Repair agent if safe and within budget]
    Pipeline -->|Issue| Issue[Implement issue or reuse one eligible MR]
    Issue --> FixAgent
    ReportAgent --> Report[Structured execution report]
    FixAgent --> Report
    Report --> Cleanup[Stop all owned processes and release slot]
```

### Module responsibilities

- `app.py`: Flask webhook and minimal health endpoint. No slow GitLab calls or agents
  run inside the webhook request.
- `rules.py` / `intake.py`: pure filtering, readiness transitions and durable admission.
- `store.py`: queue serialization, atomic pipeline claims, issue delivery dedupe,
  repair budgets, cancellation requests and execution reports. This is operational
  storage required by automation, not a monitoring database.
- `worker.py`: the narrow Automation Job interface coordinates resolved work and report completion.
- `targets.py`: resolves the authorized Execution Target while preserving the original trigger.
  Branch serialization, budget and history use the resolved MR identity rather than a guessed issue branch.
- `publication.py`: the deep Publication module combines real local Git, remote commit and
  current issue/MR evidence. Push success alone cannot certify Publication.
- `agent_runs.py`: the deep Agent Run module owns pre-launch preparation, markers, cancellation,
  private resources and teardown. Execution, operator cancellation and restart cross this seam.
- `runner.py` / `processes.py`: internal prompt/result and OS adapters used by Agent Runs;
  process-group/job-tag and systemd-scope modes retain their substantive cleanup implementation.
- `workspaces.py`: isolated, app-owned clones; no switching/resetting the personal clone.
- `gitlab.py`: bounded, TLS-verified GitLab reads for eligibility and publication evidence.
- `cli.py`: local operation and report inspection; no public operator/control APIs.

### Event semantics

**Pipelines:** only MR-event pipelines on open, owner-authored MRs. Accept `success`,
`failed`, `canceled`; query paginated jobs and bridges for still-running jobs before
claiming. The chart's `Completed` flag is a permanent **Pipeline Claim**, not the job
outcome and not a claim that CI passed. Automatic duplicates are ignored after claiming,
even if a run fails. A deliberate local manual run may reconsider the ID.

Successful pipelines run an agent with shell, edits and GitLab write tools denied.
Failed/canceled pipelines permit code repairs only when actionable. Superseded or
source-stale pipelines can be reported but cannot modify newer source code.

**Issues:** process `open` and eligibility-changing `update` events. Require current
open state, owner assignment and `ready-for-agent`. Ordinary edits do not start jobs.
Removal/withdrawal events update readiness bookkeeping without launching an agent.
An existing, unambiguous owner-authored MR is reused; foreign/ambiguous MRs or a branch
without an eligible MR require review. No duplicate MR or overwriting newer commits.

### Bounds and failures

- Two agent slots by default. Work on the same MR, issue or resolved branch serializes.
- Three MR repair runs total; the initial new-issue implementation is separate.
  Report-only agents do not consume repair attempts. Budgets persist until explicitly reset.
- No automatic repeat when a run fails without publication. Preserve the report/changes
  and require review. No claim is made that a published change has passed new CI.
- No overall agent watchdog or scope runtime limit. Individual Git/HTTP/MCP/control
  calls remain bounded. A hung agent can occupy a slot until locally canceled.
- Cleanup runs after completion, failure, cancellation and shutdown. Interrupted runs
  are reported for review, not automatically relaunched on restart; accepted queued work
  remains durable. The interactive OpenCode background service is not stopped.
- Agent session storage is ephemeral: every standalone OpenCode run receives
  `OPENCODE_DB=:memory:`. `--standalone` by itself isolates only the server, not the
  default persistent database. An abrupt kill/reboot therefore leaves no agent session
  for a later shared server to recover outside Agent Run ownership. Autofix's operational
  queue, logs, reports and preserved code changes stay durable; personal OpenCode history
  is neither shared with new automation runs nor cleared during cleanup.
- No reconciler or GitLab polling. A missed webhook or skipped running-job check is not
  reconsidered unless another webhook or deliberate manual run arrives.

### Verification and acceptance

Coding prompts receive the shared `prompts/verification.md` policy. A Required Check must
exercise the affected behavior and actually execute; unrelated passing units, skipped
integration cases and standalone simulations cannot substitute for route/SQL/race proof.
The prompts require a human-required result before commit/push when required verification
is unavailable or fails. Repeated review findings are triaged against the approved spec and
correct regression seam, rather than patched speculatively or dismissed as CI load.

Issue implementations account for every must-have criterion. Partial delivery requires
explicit approved staged scope and an accurate non-closing reference; otherwise incomplete
work is human-required. Reporting agents distinguish CI, Publication, review and acceptance,
and disclose incomplete pagination instead of claiming full coverage.

Without an explicit Repair Profile these are **prompt guardrails**, not machine-verified
test attestations. Profile-scoped MR repairs instead use a worker-owned publication gate:
the agent prepares local commits only; the worker stops it, verifies approved checks on the
final revision with fresh owned fixtures, checks teardown/human gates and current authority,
then performs a non-force push and independently verifies delivery. Test selection/oracles,
new CI and complete acceptance remain separate obligations, not blanket attestation.
See [supervised repair readiness](mr-repair-readiness.md) and ADR-0002.

`run mr --once` holds the service lock and executes exactly its selected manual job without
starting the receiver/pool or recovering unrelated running records. The service remains
stopped through operator review; no repair-budget reset is implicit.
The default remains service-free. The opt-in native PostgreSQL Test Capability is acquired
by Agent Runs only for explicitly selected projects and coding tasks. A dedicated controller
validates the test-server identity/version, creates a restricted role and disposable database,
records a Test Lease before creation, and forwards only generated fixture credentials.
An owned helper runs migrations and selected Vitest files serially, refusing skipped/empty
checks. Process cleanup precedes role revocation, session termination, owned-database deletion
and verified role/registry teardown. Files plus the server ownership registry survive hard
kills; startup recovers only this state directory's leases after acquiring the service lock.

The operator-owned database server is not stopped by agent cleanup and is outside the agent's
memory peak. Its configured cap is additionally reserved by admission. A server outage leaves
lease evidence for recovery and blocks new PG-capable jobs, but does not stop webhook reception.
SQLite remains the operational store; no Docker/Redis or monitoring schema is introduced.
See [native test setup](local-verification.md).

### Reports

Each completed/skipped/canceled execution has a structured result in its existing job
record, plus a private JSON artifact. It includes observed source/event identifiers,
diagnosis, attempted solutions, relevant discussions, actual checks/limitations,
publication evidence, outcome and prior execution references. Agent claims and independent
GitLab push/MR verification are distinguishable. Reports are for operating/testing v1;
they are not a frontend API contract.

## V2 — monitoring backend, separate frontend

V2 work in this repository is the dashboard monitoring API/backend. A separate frontend
project will consume its interfaces; this repository remains the automation backend.
The [monitoring plan](v2-monitoring-api-plan.md) and [contract](v2-monitoring-openapi.json)
record the agreed local-only scope, login, observation and operator-control requirements.
The operator subsequently confirmed v1 readiness and authorized implementation. The
[local setup/integration guide](monitoring-setup.md) describes the implemented opt-in backend.

Initial monitoring uses a separate unforwarded loopback listener, not the existing
public webhook surface. Remote dashboard setup and frontend implementation are deferred.

The v2 module seams are:

- `controls.py`: shared HTTP/CLI admission, durable retry bindings, audit and atomic effects.
- `monitoring.py`: bounded snapshot DTOs, cursor/filter semantics and conservative legacy evidence.
- `browser_auth.py` / `monitoring_app.py`: local account/session administration and the restricted
  authenticated HTTP adapter, including CSRF and exact local host/origin guards.
- `observation.py` / `evidence.py`: observed context/phases/output, producer-selected safe artifacts
  and file ownership/integrity checks, collected even with the listener disabled.
- `monitoring_storage.py` / `retention.py`: additive offline SQLite foundations and bounded pruning,
  preserving budgets, claims, compact evidence and durable request/effect bindings.
- `serving.py`: exactly one Runtime and separate restricted Flask/Waitress applications/ports;
  ownership outlives admitted HTTP mutations, dispatcher shutdown and automation finalization.

The original execution-target observation is retained separately from the operational target's
subsequent publication association. Neither a delivered MR nor a passing check retroactively
rewrites the original request or certifies full issue acceptance.

## Explicit v1 exclusions

No external notification delivery or retained notifier abstraction; no long-lived CI
workflow tracker, reconciliation service, monitoring tables/endpoints or frontend files.
The only HTTP endpoints remain `/gitlab-webhook` and `/healthz`.
