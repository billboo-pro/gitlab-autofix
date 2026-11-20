# MR-only initial release — minimum feature plan

**2026-11-20. Owner-selected product scope; implementation and execution permissions
remain separate.** This narrows the initial release, not the long-term project goal
and not an assertion that the original all-flow G6.5 matrix passed.

The owner prioritizes automatic failed-MR-pipeline repair, a dashboard showing its
running work, an owned-MR list with brief details, per-MR Run / Retry plus job
cancellation, and a pipeline-automation On/Off switch. Auto-issue delivery is postponed. The
[recovery ledger](live-readiness-g6-5-recovery-evidence.md) preserves the lost-checkpoint
findings and retained GitLab effects; no old job is resumed from that summary.

**Offline source stage approved and implemented:** the owner separately selected
the four public test seams and approved source changes in both projects. The new
qualification reader, failed-only/failure-job fences, owned-MR snapshots and frontend
row controls are present in working source. This is not a versioned build or live
qualification. Model availability and production state/configuration remain untouched.
The installed evidence interface is documented in
[MR-only activation evidence](mr-only-activation-evidence.md).
Selected offline verification is recorded in
[the source checkpoint](live-readiness-g6-5-mr-only-source-evidence.md): 160 backend
and 75 frontend passes. Model/build/live/maintenance/activation gates remain pending.
The separately approved switch extension is included in working source; its current
semantics and final evidence are recorded in
[the switch checkpoint](live-readiness-g6-5-pipeline-switch-evidence.md).

**Current progression decision:** the owner closed standalone model investigation
after one final local-only check and explicitly accepts selected-model compatibility
as an assumption for proceeding. Gateway metadata passed; an actual native worker
pass is not claimed. Next is [the rc.4 paired release proposal](live-readiness-g6-5-rc4-plan.md),
then one designated real MR qualification. Do not repeat standalone model probes or
reconstruct deferred auto-issue evidence as release preparation.

## Confirmed product decisions

- **Run / Retry Autofix** means a Manual Autofix Start: a fresh deliberate job for
  the selected MR using current pipeline/target authority and existing attempt limits.
  It is not continuation of an old agent process/session, a budget reset, or global
  enablement. Reuse the existing manual-start path, which supports deliberate
  reprocessing while preserving automatic pipeline deduplication and job history.
- **Owned MRs** means open MRs authored by the existing configured Automation Owner
  within the existing allowed project scope. Both Dashboard Operators see the same
  list; dashboard identities are not separate GitLab ownership selectors. List
  membership is not coding permission: green/running/unsupported MRs remain visible
  with their actual eligibility and status rather than gaining a repair grant.
- **Initial repair coverage** is supported code repairs with explicit, meaningful
  Required Checks. Freeze the exact supported files/checks/failure classes before
  qualification. Unsupported or unclassified failures require human review; no
  unchecked agent launch/publication or arbitrary project-wide repair permission
  follows from one unit-fixture pass.
- **Worker model:** `litellm/tencent-kimi-k3.1-pro`. This supersedes the earlier
  qualification-model preference for the new release proposal. Its actual provider
  availability, routing, tool compatibility and pricing have **not** been verified.
  The old Kimi 2.7 qualification is not proof for this model; no silent fallback.
  A read-only current catalog check now finds the exact model active with nonzero
  quoted prices, but the app config has no selected provider definition and the
  operational model is unchanged. The inherited provider mapping and native probe
  remain unverified; see [the model checkpoint](live-readiness-g6-5-mr-model-evidence.md).
  A separately approved inherited-settings read found the provider but no static
  selected-model entry and stopped before HTTP. Literal-name gateway metadata reads
  and isolated probe preparation now need their explicit scope; no alias/config was added.
  The subsequently approved literal-name gateway pass confirms model accessibility;
  its deployment-info response hit the per-response size bound before pricing/tool
  support could be verified. A single bounded selected-group metadata read is the
  next proposed approval; no broader inventory, cap increase or paid probe was performed.
  That separately approved compact read now passed: exact model access, advertised
  function calling and gateway prices USD 2/M input / 10/M output verified. Native
  compatibility is still unproven; the next proposal is one bounded synthetic preflight
  with a private temporary model definition, not an operational config change.
  Approved native preflights verified private-loopback/cgroup/cleanup but stopped
  before inference because effective Build metadata did not reflect the four-step
  cap. A separately approved local-only diagnostic proves the config was read with
  `steps: 4` from owned sources while the effective field stayed absent. Resolve
  that OpenCode config-to-agent application gap before a fresh paid probe; no native
  pass, cost consumption or production configuration change is inferred.
  That earlier standalone-probe next step is now superseded by the owner's final
  assumption/progression decision. Compatibility is accepted for release preparation,
  not falsely recorded as observed; actual qualification supplies the real worker evidence.
- **Global enablement remains local OS-owner-only.** A fresh start/restart remains
  held. Either existing Dashboard Operator can use qualified per-MR controls while
  enabled; neither gains a dashboard global-enable control.
- **Cancel** requests cancellation of the selected queued/running Automation Job,
  not cancellation/retry of GitLab CI. It does not undo an admitted push or existing
  publication. Unknown/interrupted effects still need reconciliation.
- **Pipeline Automation Switch:** either authenticated operator may arm future
  qualified failed-pipeline work or switch it Off inside the already owner-activated
  Runtime. It is not global activation. Off cancels queued/current running MR-autofix
  work and requests termination of its owned agent processes. The webhook address
  remains up, authenticates requests and acknowledges ignored deliveries without
  admitting work. On never replays ignored deliveries or resumes agents/canceled jobs
  or the old queue. Manual Run / Retry is also blocked while Off.
- **Off versus Stopping:** Off fences admissions immediately; show Stopping until
  job finalization and native process cleanup are established. A push already in
  flight may finish, and effects/history/attempts are never undone or refunded.
  Uncertain cleanup blocks rearming and requires owner reconciliation.
- **Restart:** every new process starts globally held and with the feature Off.
  Owner activation alone leaves the switch Off; a separate dashboard On is required.
  Switch revision and Runtime identity reject stale intents, including across a new
  owner activation within the same process.

## Minimal dashboard defaults

Reuse the existing Overview, Jobs, Job Detail, log and Operator Action modules.
Keep existing two-second status polling; no new WebSocket or thought-stream feature.
Show observed execution phase, lifecycle/outcome, last update and links to details.
Job completion, publication and subsequent CI status remain separate observations.

Owned-MR rows should show: MR IID/title, source → target branch, latest observed CI
status, current/latest Autofix job status, last GitLab observation and a GitLab link.
Add Run / Retry Autofix and Cancel for the associated active job, with confirmation,
honest pending/refusal results and disabled controls when authority/freshness is missing.
The server selects/rechecks the target; the browser supplies no branch/SHA/prompt override.

Recommended refresh default: one bounded, shared backend-owned metadata cache per
project, refreshed at most every 30 seconds while automation is enabled. Dashboard
polling must not multiply GitLab requests per tab/operator. While held, serve clearly
stale cached metadata or an honest unavailable/empty snapshot; no held-start GitLab
contact. Read-only refresh while held would require an explicit different permission.
Feature Off is distinct from global Hold: the qualified Runtime stays activated, so
shared MR metadata and local job/status reads keep updating without agent execution.

## Source delivery and remaining gates

1. **Real activation wiring — source implemented.** Default Runtime construction now
   reads prepared manifest/policy identities without outbound work. The production
   MR-only reader verifies paired artifacts, installed package bytes and protected
   owner-reviewed model/case/safety/reconciliation attachments. It rechecks changes
   before enablement. Missing evidence refuses; held fallback cannot enable. Installing
   genuine release/evidence/configuration and production activation are still gated.
2. **Failed-only screening — source implemented.** Webhook intake, manual selection and fresh worker
   resolution must exclude issue, successful and canceled pipelines from coding.
   Current `mr_fix` classification also includes canceled pipelines; a target-class
   selector alone is not a failed-only filter. Qualified grants carry a failed-only
   fence and exact qualified CI job names; unknown failures stop before agent launch.
   Publication repeats current pipeline/failure authority. Preserve current-head, ownership,
   fork/default-branch, running-job, budget and publication guards.
3. **Owned MR Inventory module — source implemented.** One read-only snapshot interface hides scoped
   GitLab reads, bounded pagination/bytes/time, cache/freshness and job associations.
   It cannot enable automation, construct execution adapters while held or launch
   agents. Extend matched backend/frontend contract copies and client types as needed.
4. **Focused frontend adaptation — source implemented.** The owned-MR view and row controls use the
   existing Operator Action interface. Restrict manual-start presentation to MRs;
    preserve existing auth/account-switch/late-response/idempotency safeguards.
5. **Pipeline switch — source implemented.** A confirmed authenticated switch uses
   the same audited, principal-owned action interface. Durable feature revisions fence
   old jobs and pending starts; Off cancellation/process effects and uncertain cleanup
   are recorded. The UI distinguishes On, Off, Stopping and unknown, stays read-only
   while Off, and refreshes status after a recorded change without retrying the action.

No production configuration or state is changed by these decisions. Operational
model/policy installation, migration, accounts/unit changes and actual starts remain
separately approved operations.

## Short completion sequence

1. Approve and implement the focused offline source stage in both source projects,
   with selected listener-free temporary-state/fake-dependency checks. No company or
   provider request, real agent, package upgrade, operational state operation,
   source commit/tag/push or service start is implied.
2. **Model preparation decision recorded.** Selected gateway access/prices and
   advertised function calling passed. The owner explicitly accepts the unproven
   standalone compatibility as an assumption and requests no further standalone
   probes. Real model/usage evidence comes from the designated worker MR qualification;
   no false native pass or automatic inference permission follows.
3. After launch-critical edits settle, approve one coordinated identified primary/
   held-fallback build. Preserve old tags and artifacts; do not build rc.3 just to
   immediately replace it after feature changes.
4. Approve a fresh disposable MR-only qualification scope: exact eligible MR,
   source/base/checks, CI effects, model/attempt/time/memory limits and cleanup.
   Inspect the retained seed's failure/check bytes before choosing it; it is closed
   and its original authorization is lost. Reopening/reuse or a new resource is a
   separate explicit decision. Known consumed attempts are not refunded.
5. Demonstrate one real automated failed-pipeline intake → agent → independent
   checks → non-force worker update → settled current-head CI for the initial
   supported repair class. Cover manual Run / Retry, Cancel, duplicate/excluded/stale/
   unauthorized requests and hold/restart with focused owned fixtures rather than
   unnecessary paid or destructive live negatives. Save evidence outside `/tmp`.
6. Accept the **MR-only** qualification, then separately approve G6.6 held production
   preservation/deployment checks, G6.7 scoped readiness review and owner activation.

Defer auto-issue/new/reused-MR delivery qualification and lost issue-specific receipts,
AI success-report execution, unrelated resource qualification and cosmetic redesign.
Tests needed for permitted repairs, secure monitoring, state preservation, honest
outcomes and fail-closed execution/publication are not deferred.
