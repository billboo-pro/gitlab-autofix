# MR pipeline switch — offline source extension

**2026-11-20. Owner-approved feature defaults implemented in working source;
not deployed, live-qualified or activated.** This extends the confirmed public
MR-only test seams. No service, real agent, GitLab/provider request, operational
state/configuration change, commit/tag/push or package upgrade was performed.

## Delivered semantics

- **Separate feature switch:** initial global activation stays local-owner-only and
  release/evidence-bound. Owner activation alone leaves pipeline automation Off.
  Either authenticated operator can subsequently use the confirmed dashboard switch.
- **Off:** atomically fence work admissions, job claiming, launches and new publication
  admission; cancel queued MR-autofix jobs, request running-job cancellation and
  terminate only their owned marker-scoped processes. No history/claim/budget refund.
- **Webhook Off:** keep the listener/address and ingress configuration unchanged;
  acknowledge authenticated ignored deliveries without jobs or pipeline claims.
  Global Automation Hold retains its distinct refusal rules.
- **Read-only monitoring:** local job views and the shared bounded GitLab owned-MR
  inventory continue while the owner-activated Runtime's feature is Off. Manual
  Run / Retry and other ordinary mutations are disabled; safety cancellation remains
  possible at the existing control interface. Global Hold remains cached-only.
- **On:** arm future permitted failed-pipeline work only. Closed agents, canceled jobs
  and earlier queues are not resumed. Switch epochs and activation identity fence
  old jobs and pending starts across Off/On and subsequent owner activations.
- **Honest stopping:** show Stopping until job finalization and marker-scoped process
  cleanup are confirmed. Process-stop effects outlive a terminal job report; surviving
  processes, crashes or unknown cleanup block On and need reconciliation. Already
  in-flight publication may finish; any observed delivery is retained, not undone.
- **Restart:** always globally held and feature Off. Stale Runtime/switch revisions
  and another account's request key refuse. The interface remains authenticated,
  CSRF-protected, audited and deliberately idempotent; actions are not auto-retried.

## Source and selected test seams

The shared Automation module owns the switch and job/effect fencing. Operator Controls
owns confirmed principal-bound actions and process-stop completion. Runtime, Store,
Intake and publication continue using the normal authority interfaces; no SQLite
enablement bypass or live permission was installed. `Health.pipeline_automation`
and the matched backend/frontend contract provide On/Off/Stopping/unknown observations.
The dashboard separates this switch from global Hold and keeps owned-MR views available.

Selected source tests cover default Off/held restart, authenticated switch/monitoring,
future-webhook acceptance and Off acknowledgment, queued/running cancellation, native
cleanup races/survivors, audit-loss safety, stale selection/activation intents, no old
queue resume, UI confirmation/read-only monitoring and explicit rearming after cleanup.
Native cleanup is a fake public dependency in this lane; no real process is signaled.

Final validation passed:

| Selected offline lane | Result |
| --- | --- |
| Guarded backend public interfaces: four current MR-only/switch files and nine existing hold/auth/policy/MCP/artifact/fallback files | **173 passed**, zero binding errors; owned temporary state removed |
| Twelve frontend render/control/client/polling/fixture/mobile files | **78 passed** |
| Changed Python Ruff, TypeScript typecheck and changed frontend ESLint | Passed |
| Local OpenAPI validation and identical backend/frontend contract copies | **22 operations, 309 references, 10 examples**; networking denied |

Final implementation hashes and case bindings are retained below. This results
summary follows validation; the historical 160-backend/75-frontend checkpoint is
preserved, not overwritten or claimed as a live model/repair/deployment pass.

## Durable evidence and remaining gates

Persistent owner-only directory:

`/home/hrywi/.local/state/gitlab-autofix-qualification/pipeline-switch-source-20261120T073947Z-acd0aed8/`

It retains the owner defaults/scope in `permission.json`, final guarded backend case
bindings, frontend logs and the validation summary. No secret or company content
is copied into this repository; temporary synthetic state is separately cleaned up.

The next work remains exact selected-model validation, one coordinated versioned
build, one approved live MR-only qualification, then G6.6 held production checks,
G6.7 review and separate owner activation. Live safety evidence must now include
`pipeline_switch_verified`, `off_stops_work`, and `on_does_not_resume`; synthetic source
approval fixtures must never be installed as readiness evidence. Auto-issue stays deferred.
