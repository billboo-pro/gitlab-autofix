# Live readiness execution plan — confirmed

**2026-11-03. Q1–Q24 confirmed by the owner.**
Shared plan accepted; no implementation or gate execution is approved.
The operational/company GitLab hold remains active. No gate, service startup,
operational migration, account operation, ingress change, coding run, publication,
commit or push is authorized by this draft or by answers to planning questions.

## Agreed goal and root decisions

- **Q1:** Live Readiness covers **General Automation and the Monitoring Dashboard**,
  not only dashboard access or one supervised pilot. General operation remains limited
  to explicitly approved eligibility/project scope; it is not unrestricted automation.
- **Q2:** Verification uses disposable state/two test accounts/fake dependencies first,
  before production changes. The operational service/state stay untouched during those tests.
- **Q3:** Minimum audit covers authentication/account administration/revocation,
  Operator Actions/refusals and confidential log/artifact access. Routine polling is
  aggregated; credentials, cookies, CSRF, raw request keys and confidential content are excluded.
- **Q4:** Migration/preservation is rehearsed on an owner-approved protected copy of
  actual state, not just synthetic fixtures. Original state stays untouched; older
  backups are never restored over newer committed effects.
- **Ordering:** Live verification is the final readiness phase, after source/policy,
  migration/release and test preparation, **before activation**. Its specific network,
  GitLab, browser, PG, model and publication permissions are still separate decisions.

Readiness is not activation; a successful scoped pilot is not evidence that every
general-automation path is covered. Canonical terms are in [the glossary](../GLOSSARY.md).

## Agreed safety and release directions — Q5–Q11

- **Q5:** Implement a supported fail-closed Automation Hold in the existing Runtime.
  Monitoring must not implicitly start agents, drain the queue or perform recovery.
  Automation enablement is an explicit post-gate transition. Held admissions,
  active-work/publication behavior and operational authority are defined below.
- **Q6:** Every automatic coding path, including ordinary MR and issue delivery,
  requires independently observed checks and worker-controlled publication. Reusable
  project-level Standing Automation Policies permit general operation without new
  per-run human approval; missing/unsupported coverage fails closed.
  [Accepted planning ADR](adr/0003-worker-controlled-publication-for-general-automation.md).
- **Q7:** Local OS-owner recovery explicitly and atomically re-enables the selected
  disabled identity, rotates its password and revokes its sessions. Preserve its ID,
  other operators and admitted work; no new HTTP recovery/signup route.
- **Q8:** Initial live release disables automatic service restart and reconciles normal
  stop with drained/quiescent shutdown. Document an explicit owner emergency-stop and
  recovery path rather than blind restart after uncertain effects.
- **Q9:** Version both source projects, pin dependency/toolchain identities, match
  contract fingerprints and package one coordinated release manifest. Preserve the
  separate projects and existing work; remote creation/push is not implied.
- **Q10:** New security/access audit metadata defaults to 30-day retention unless an
  applicable policy requires longer. Aggregate routine polling into one-minute actor/
  resource windows; record deliberate downloads individually. Existing durable job,
  history/request bindings and session lifetime are unaffected.
- **Q11:** Prefer native Windows Tailscale Services only after an authorized inventory
  confirms tag ownership, supported patched clients, plan/quota and effective access
  policy. If additional retagging, cost or host/process changes are needed, stop and
  return that decision to the owner; no silent fallback or constraint change.

## Preserved decisions

Individual accounts; equal dashboard controls/visibility; local owner-only account
administration; one Runtime and optional identified 5173 dashboard adapter; separate
webhook/API applications; distinct private HTTPS authority; preserved owner identity,
budgets, claims, history and no session timeouts. Public Funnel and owner-local SSH
behavior stay unchanged. No second WSL Tailscale daemon or existing-host retagging is approved.

## Agreed execution boundaries — Q12–Q17

- **Q12:** Held startup performs no GitLab/LLM contact, automatic schema migration,
  job recovery, queue claiming or operational-history pruning. Authentication/audit
  writes are explicit dashboard-access exceptions. Required upgrades/recovery have
  separate maintenance approval; incompatible state refuses startup.
- **Q13:** A hold immediately blocks new work admissions/launches. Previously admitted
  work may reach a safe boundary; publication not already admitted is blocked. A push
  already in flight may complete and must be reconciled. Report a draining/transition
  state until the boundary is established, not an instantaneous freeze. No implicit
  cancellation, attempt refund or publication undo.
- **Q14:** Held webhook/manual starts receive an explicit refusal without queueing work.
  Monitoring/authentication remain available. Other state-changing operator controls
  require specifically authorized maintenance. Both operators follow the same rules;
  keep safe refusal metadata and do not assume webhook redelivery or automatic replay.
- **Q15:** Preserve historical queued/running/pending records but require inventory and
  explicit disposition before cutover. Activation is not a bulk backlog resume or a
  claim/budget/history reset; historical release/recovery is a distinct decision.
- **Q16:** After explicit activation, worker publication is automatic only when the
  applicable Standing Automation Policy, Required Checks, teardown and fresh target
  authority pass with no outstanding human gate. Only authorized non-default branch/MR
  delivery; no force push/merge. Missing evidence or a human gate blocks publication.
- **Q17:** Qualification covers each authorized project/resource class and issue delivery,
  existing-MR repair, reporting-only/refusal/budget/duplicate behavior, cancellation,
  interrupted work and publication. Combine deterministic fixtures with narrowly
  approved live checks at the final gate. Unsupported required flows remain blocked.

## Agreed release and qualification boundaries — Q18–Q23

- **Q18:** Every process start/reboot/manual restart enters Automation Hold. Standing
  policies persist, but execution permission does not automatically resume. Enabling
  the current release requires an explicit owner action after checks/reconciliation.
- **Q19:** Activation, migration, recovery and historical backlog release are local
  OS-owner operations. Either Dashboard Operator can request a hold; neither can resume
  General Automation through HTTP/UI. Other existing dashboard rights remain identical.
  Maintenance authority is action/subject-specific, not a blanket control bypass.
- **Q20:** Ship a tested schema-compatible, held fallback with matching backend/frontend
  artifacts. Preserve and reconcile newer effects; no older-state restoration after
  any newer committed effects. Backup restoration is only a pre-new-effects procedure.
- **Q21:** The initial release explicitly accepts the existing trusted, non-adversarial
  same-Linux-user agent model for permitted repositories. Private workspaces, tool rules
  and independent checks are soft guardrails, not a compromised-agent/host-secret sandbox.
  If applicable organizational requirements demand enforceable isolation, stop and add
  that prerequisite before unattended operation; do not describe this model as containment.
- **Q22:** Final live qualification is staged: disposable-data native/HTTPS/browser/access
  checks without agents/GitLab; separately approved read-only GitLab/worker-MCP/test
  capability checks; then narrowly approved end-to-end automation on designated resources.
  Stop at the first failed prerequisite. Qualification never activates the preserved queue.
- **Q23:** Live coding qualification is serial, one agent, explicitly named targets/checks
  and approved attempt/resource/cost limits. No unreviewed retries or scope expansion.
  Exact limits and resources require explicit approval before the final gate. Missing
  mandatory evidence blocks Live Readiness, not justifies weakening the checks.

## Baseline source gaps to close

These are read-only source findings, not fresh operational observations:

- Production Runtime construction can contact GitLab and migrate state. Startup then
  interrupts pending controls/receipts, performs recovery/housekeeping, and drains queued
  work. No supported production dashboard-only/true-pause mode exists.
  `src/autofix/runtime.py:25–81,171–219`; `src/autofix/store.py:70–163`;
  `src/autofix/serving.py:163–243`.
- General queued/webhook work permits absent profiles and legacy agent-controlled
  publication, including issue delivery. Supervised coding repairs require profiles;
  one scoped success does not cover general automation.
  `src/autofix/worker.py:121–127`; `src/autofix/agent_runs.py:159–170`;
  [scoped-publication ADR](adr/0002-worker-controlled-publication-for-scoped-mr-repairs.md).
- `--once` is not automatically prepare-only. With passing checks and no human gate,
  publication can happen immediately; no separate publication-approval CLI exists.
  `src/autofix/agent_runs.py:281–314`; `src/autofix/cli.py:23–106`.
- Disabled-account reset does not re-enable that identity, and no account-enable
  operation exists. Owner recovery needs an explicit policy/interface.
  `src/autofix/browser_auth.py:117–155`; `src/autofix/cli.py:63–83`.
- The repository service template's 30-second stop deadline and failure restart differ
  from serving's quiescence/ownership promises. The installed unit was not inspected.
  `deploy/gitlab-autofix.service.in:14–17`; `src/autofix/serving.py:288–313`.
- Required evidence still includes native three-listener lifecycle, two-principal real
  HTTPS/browser behavior, actual ingress/grants/reachability, real-state preservation,
  versioned release/compatible rollback, current GitLab/worker capabilities and meaningful
  checks for every authorized automatic coding flow. Prior passes are historical.
- [Private-ingress research](private-ingress-feasibility.md) establishes a conditional
  native Windows Tailscale Services route with a distinct private hostname/VIP while
  preserving the node Funnel endpoint. It requires a suitably tag-owned host, patched
  clients, eligible plan/quota and effective narrow grants. Those installed/account
  facts remain uninspected. Adding a Service/name/certificate is not approved; neither
  retagging, paid-plan changes nor an additional host/process may be assumed. Ordinary
  Serve on the existing public hostname is not a substitute. Mac-forward and separate
  node/proxy alternatives remain unselected.

## Execution order and gate ownership

All gates require their own recorded evidence. An owner-approved source-work stage
does not authorize an operational or live stage. Company GitLab stays untouched until
the owner explicitly lifts its hold and approves the relevant final-gate access.

| Gate | Work | Prerequisites | Exit evidence |
| --- | --- | --- | --- |
| **G0 — freeze scope and acceptance** | Confirm this plan, allowed project/resource/event classes, standing-policy schema, publication conditions and the test/evidence matrix. Preserve existing eligibility, budgets/claims, no-force/no-merge and network/control boundaries. | Final shared-plan confirmation; source-only implementation approval is separate. | Reviewed interfaces, permission matrix, negative cases and required-check/runner coverage. Unknown actual host/account facts have explicit stop conditions. |
| **G1 — true hold and activation boundary** | Passive Runtime/Store startup; every start held; gate webhook/manual admission, job claiming, launches and publication admission; drain/report in-flight work; owner-local enable/recovery/backlog commands; symmetric authenticated UI hold request. | G0 and approved offline source/test seams. | Temp-state tests prove no GitLab/LLM contact, migrations/recovery/pruning/queue drains on held startup; blocked starts create no jobs; no new publication admission after hold; transitions and in-flight outcomes remain honest; restart cannot resume. |
| **G2 — qualify all general coding paths** | Reusable Standing Automation Policies with fresh per-run target binding; extend prepared-candidate/worker verification and publication to ordinary MR and issue/new-MR/reused-MR delivery. Remove unprofiled/legacy publication fallback for the authorized scope. | G0; G1 admission/activation interfaces. | Public worker/publication seams over temp clones, fake GitLab and owned fixtures prove file/revision/authority checks, meaningful case/file/count evidence, no skips/empty results, teardown, budgets/claims and fail-closed unsupported flows. No real agent/model/network or live publication. |
| **G3 — audit, recovery and lifecycle preparation** | Metadata-only auth/admin/control/read auditing, 30-day bounded retention and one-minute polling aggregation; atomic selected-account recovery; UI hold/transition state; repository service manual-restart/quiescent-stop policy and emergency recovery runbook. | G1–G2 interfaces; accepted audit/account/control semantics. | In-process/temp-state tests prove account independence/identity preservation, audit privacy/bounds, no mutation bypass and preserved history. Source shutdown/template policy reconciled; native binding/browser behavior remains deferred to G6. |
| **G4 — real-state rehearsal and cutover inventory** | With specific copy/inspection approval, create a protected consistent copy and backup of actual state; inventory schemas/accounts/jobs/pending actions/claims/budgets/legacy ownership; rehearse upgrade, failure rollback and compatible held fallback; propose each historical record's disposition. | G1–G3 offline passes; owner-approved access/copy/storage/cleanup scope; no operational Store initialization. | Exact preservation comparisons and ownership counts without secret/content exposure. Original unchanged; no coding/recovery/network. Historical binary rollback prohibited; newer-state fallback and no-overwrite rule proved. |
| **G5 — versioned paired release** | Preserve/version both source projects; build reproducibly with pinned dependencies/toolchain; create immutable coordinated backend/frontend/policy/schema/test-evidence manifest plus compatible held fallback and runbooks. | G1–G4 evidence; separate approval for local repository/commit/tag work. No remote creation/push implied. | Source identities and artifact hashes; exact packaged contract/bundle metadata/asset checks; primary/fallback schema and interface compatibility; local offline/test-client artifact checks. Temporary `dist` or an uncommitted tree is not a release. Actual origin binding is finalized in G6. |
| **G6 — final live verification** | Run the staged process below with separately approved permissions. Refine the release candidate using the actual approved origin/configuration, never a guessed hostname. | G0–G5 passes; exact per-stage permissions/resources/limits and company-hold lift where needed. | Fresh transport/browser/native/state/capability/end-to-end evidence across every authorized flow; cleanup, compatible held fallback, preserved production backlog and operator go/no-go. Any unmet requirement keeps readiness blocked. |

### G6 sub-gates — live verification stays last

1. **Authorize discovery and validate ingress eligibility.** Inspect client versions,
   existing host identity/tags, effective additive grants, plan/quota/commercial eligibility,
   installed service policy and Windows/WSL requirements through approved read-only means.
   Source research is not deployment evidence. Native Services remains preferred only
   if its prerequisites hold. Retagging, paid changes, upgrades, alternate hosts/proxies,
   changed trusted peers or networking/firewalls require a new owner decision.
2. **Approve actual ingress/configuration and bind release identity.** Owner selects a
   non-sensitive distinct HTTPS name (certificate-transparency exposure acknowledged),
   Service/certificate lifecycle and exact two-person access. Preserve node Funnel and
   owner SSH. Build/hash the primary and held fallback with the approved backend/frontend
   origins and policy manifest; no Host/Origin/Cookie Domain or broad-CORS workarounds.
3. **Disposable-state native/TLS/browser qualification.** Use two separate accounts and
   the real production adapter/held-start path, not only a test bypass. Test native
   three-listener routing, bind failure, drains/shutdown/restart, page/API CSP, real
   Secure/HttpOnly/Strict host-only cookies, audiences/CSRF, account switch/revocation/
   recovery, stale/poll/log/blob lifecycle and late-cookie/response races. Prove unchanged
   Host/Origin and observed IPv4-loopback peer across Windows/WSL; exclude invitee SSH,
   unrelated services/raw backend ports and public dashboard reachability. No GitLab,
   model/repair agents or operational queue; only owned approved fixtures/processes.
4. **Explicitly permit read-only company/capability checks.** After the company hold is
   lifted for this scope, verify the dedicated application identity, project rights and
   actual worker-MCP reads, current eligibility/source/pipeline/running-job observations,
   supported tool/test capability versions and measured memory headroom. Do not substitute
   interactive MCP success for worker capability or use `doctor`/Runtime construction as
   an unreviewed probe. PG/model/provider checks need their specific resource permission.
5. **Narrow end-to-end general-path qualification.** Owner approves designated test
   projects/branches/issues/MRs and each exact candidate/check/attempt/resource/cost scope.
   Use disposable state and owned fixture leases, one agent serially, no unreviewed
   retries. Verify the real eligible-event/manual/admission-to-agent-to-worker-check-to-
   non-force-delivery path for every authorized coding class, plus post-publication CI
   and required acceptance evidence where mandatory. Negative/reporting/budget/duplicate/
   cancel/interruption cases must also be evidenced; deterministic fixtures can cover
   unsafe negatives without creating destructive live effects. Preserve operational
   claims/budgets/work; a designated qualification does not release the real backlog.
6. **Approve maintenance and validate production while held.** Only after preceding
   isolated/capability qualifications pass, approve stopped-service backup/migration,
   selected account provisioning/recovery, repository-unit/config/ingress changes and
   reviewed historical dispositions individually. Start the identified production
   candidate in Automation Hold only under explicit held-serving approval. Recheck real
   owner/session/history preservation, invitee reachability and privacy, effective grants,
   audit/recovery, unknown-effect reconciliation and fallback compatibility. No automatic
   backlog resume, agent launch or publication. Auth/audit writes are newer committed
   effects; they do not license overwriting state with the pre-maintenance backup.
7. **Readiness review.** Bind all evidence to the exact release/config/policy/schema and
   permitted scope. Confirm fixture teardown, preserved work, no unresolved mandatory
   checks, no secret-bearing output and no unapproved topology/cost/trust change.
   Declare Live Readiness only when every required gate passes. Otherwise remain held.

## Acceptance and evidence ledger

For each case record: release/source/config/policy identity, scope/target revision,
approved seam/resources, expected behavior, observed result, evidence location,
operator/automation principal where applicable, cleanup and reviewer go/no-go.
Store real target/security/content-bearing evidence in protected operator storage;
repository notes carry sanitized results/references only, never credentials or raw state.

Minimum case families:

- Held constructor/start/restart; incompatible schema; no outbound/recovery/pruning;
  authenticated/symmetric control refusals; new/replayed intent; draining/in-flight publish.
- Standing-policy coverage and fresh authority for issue/new/reused MR, repair and
  reporting-only work; meaningful checks; unsupported/missing/human gates; no legacy writes.
- Claims and budgets, busy/duplicate/terminal races, cancellations and interrupt recovery;
  old backlog fences; no ownership/history transfer or fabricated current observations.
- Auth/account recovery/audiences/CSRF/late-response fencing and secure real cookies;
  audit privacy, access aggregation, retained metadata bounds and independent history.
- Native static/API/webhook separation; actual ingress peer/authority; effective grants;
  fail-closed bind/release identity and shutdown; current worker/test capabilities.
- Real-state migration/preservation, historical tombstones, primary/fallback artifacts,
  compatible held recovery and no backup overwrite after new effects.

Unsupported mandatory project/resource/check coverage is a blocker, not silent scope
reduction. No CI oracle weakening, repinning advanced targets, speculative success,
bulk action, budget reset, force publication or force push is allowed to obtain a pass.

## Evidence baseline and permission boundaries

The 2026-11-02 recorded 281 backend/99 guarded frontend passes and temporary compiled/
extracted-wheel checks are useful baselines, not fresh proof of the new hold/general
policy/audit/recovery work or final ingress/runtime qualification. Earlier browser/native
checks likewise do not cover the new release. Do not run a broad serving/browser/agent
suite during the current hold; source-stage tests are explicitly selected listener-free
public seams with temporary state/fake dependencies. New test seams are confirmed before coding.

No existing operational `.env`, SQLite, accounts, live unit, queue, SSH, Funnel or
tailnet configuration is modified by this plan. Operational inspection/copies, repository
versioning, infrastructure maintenance, native/browser/PG/model processes, company GitLab,
qualification publication and activation each need their own exact scope approval.
The accepted same-user trust model is explicitly not an adversarial sandbox; incompatible
organizational requirements reopen isolation as a prerequisite, not a waived risk.

## Operational Activation — separate after readiness

Live Readiness permits a go/no-go decision, not automatic operation. After a successful
review, the owner separately authorizes local release of Automation Hold for the identified
release and Standing Automation Policy scope. Historical work is released only through
its already reviewed, explicit dispositions. Any process restart returns held; either
operator can request hold, but only owner-local operations can enable or perform recovery.

Stop/hold on failed checks, changed target authority, unknown publication/state outcome,
unexpected exposure, missing resource headroom, policy mismatch or cleanup failure. Keep
effects/partial work and reports; do not refund claims/attempts or restore older state over
new effects. Use the compatible held fallback and owner reconciliation/runbook.

## Final confirmation

Q1–Q23 are accepted planning decisions, and Q24 confirmed the complete shared plan.
The planning interview is complete. Installed/account facts, exact origin, live targets/resources/cost
limits and organizational requirements remain explicit gated discoveries/approvals,
not silently assumed facts. If a gate contradicts an accepted constraint, stop and
return the required change to the owner.

The owner's confirmation does **not** authorize implementation or any gate execution.
Next, request the specific source stages the owner wishes to authorize;
keep G4 operational-copy access, G5 repository operations and G6 live/maintenance/activation
permissions separate. No source changes or execution start merely from this draft.
