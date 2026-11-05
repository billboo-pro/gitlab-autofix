# Preparation and activation gates

**Operational hold: active.** The owner has disabled the backend service and will
start it manually only when ready. The company GitLab problem is unresolved for
this preparation. Do not start backend/frontend/test listeners, repair/research
agents, jobs or containers; do not change operational accounts/state or ingress.
No live pilot, publication, merge or general automation is authorized.

This checklist records readiness, not permission to run its future steps.

The 2026-11-03 [execution plan](live-readiness-execution-plan.md) records the owner's
broader **General Automation plus Monitoring Dashboard** goal and Q1–Q24 confirmation,
with live verification last, before separate Operational Activation. It adds true
hold/general-publication/audit/recovery/release work beyond the earlier B1–B5 slice.
The shared plan is confirmed; stage-specific execution permissions remain pending;
the historical evidence and authorization boundaries below still apply.

Coordinated work breakdowns: [backend plan](remote-dashboard-implementation-plan.md)
and [frontend plan](../../gitlab-autofix-frontend/docs/remote-dashboard-implementation-plan.md).

## Current evidence — 2026-11-02

| Area | Status / limit |
| --- | --- |
| Retention retry and malformed-input defects | Fixed in working source with red/green regressions; not deployment evidence. |
| Authenticated local frontend | Login-cookie race fixed; 8 real-cookie browser checks and 2 fixture browser checks passed before this hold. |
| Regression checks | 57 frontend tests and 328 backend tests passed; typecheck/lint/format/contract/build checks passed before the hold. |
| Current offline backend slice | B1–B5 core source preparation; 281 tests passed, 2 process-running cases excluded. Lint/format/OpenAPI and extracted-wheel checks pass; no operational migration or release. [Status and exact command](backend-implementation-status.md). |
| Coordinated frontend handoff | Contract/types and origin/build agreement synchronized; 99 guarded source tests, typecheck/lint and fresh temporary production build pass. Existing frontend `dist` untouched. [Execution](frontend-handoff-execution.md). |
| Backend operation | Read-only check: inactive/dead, MainPID 0, unit disabled. No restart performed. |
| Frontend/Autofix agents | Stopped and no active/tagged Autofix work observed at shutdown; do not restart for fresh testing during the hold. |
| Target-specific pilot | Historical profile was not usable for a new target. A new target was inspected read-only; no repair ran and no new authority profile was installed. |
| Company GitLab | Hold remains. Earlier token/pipeline observations are stale prerequisites, not evidence the company problem is resolved. |
| Remote access | Individual-account/request policy and single-Runtime production adapter source prepared offline. Actual hostname/ingress, native serving, joint release and real HTTPS/tailnet verification remain blocked. |

Identity decision subsequently confirmed: **individual dashboard accounts**.
Distinct private hostname is the accepted security direction; its actual origin
and ingress mechanism remain open. No second WSL Tailscale
daemon is required or approved; invitees should need only Tailscale membership,
permitted dashboard connectivity and their own dashboard credentials.
The owner's loopback SSH forwarding can coexist and needs no configuration reversal.

The frontend fixes live in the neighboring, currently unversioned frontend
directory. They must be included in its reproducible release, not mistaken for
part of this backend's Git diff. Verification details and limitations are in
[authenticated frontend verification](authenticated-frontend-verification.md).

## Allowed preparation while stopped

- [x] Preserve the fixes and verification evidence already obtained.
- [x] Document required remote-access changes, sources, risks and open choices.
- [x] Separate technical readiness from service/pilot/publication authorization.
- [x] Obtain approval for B1–B4 core source work and the agreed temporary-state/in-process seams.
- [x] Select single-Runtime B5 source hosting and synchronize the technical contract/build handoff.
- [ ] Finalize audit policy, versioned release and actual ingress before operational use.
- [ ] Version/package the backend and frontend fixes for reproducible release.
- [x] After approval, write offline module/schema/test-client fixtures without
      networking, accounts on operational state or process/service activation.

Do not rerun the full test/browser commands indiscriminately: some start owned
HTTP listeners or binaries. Those were permitted earlier but are held now.
Keep target/security reviews in protected operator state, not this repository.

## Gate A — permission to resume verification

All items require fresh observations **after** the owner lifts the hold:

- [ ] Owner confirms company GitLab availability and explicitly permits access/testing.
- [ ] Dedicated application identity/project scope and worker MCP reads verify;
      interactive MCP access is not a substitute for worker capability.
- [ ] Current service state, queue, pending actions, budgets and preserved work are
      inspected without automatically recovering, draining or resetting them.
- [ ] Approved test capabilities, fixture ownership/cleanup, actual memory headroom
      and required tool versions are checked. Old passes are not new capability proof.
- [ ] Owner separately permits any isolated HTTP/browser/PG fixture processes.

Passing Gate A does not start the operational service or authorize a coding run.

## Gate B — exact supervised pilot approval

- [ ] Owner chooses one currently eligible open MR and a fresh terminal pipeline
      covering its exact branch/source SHA, with no running jobs.
- [ ] Findings are checked against the approved issue/rulings. An outdated test
      oracle is not permission to undo approved behavior or weaken CI.
- [ ] Private Repair Profile pins project/MR/branches/base SHA, a narrow allowed-file
      scope and explicit required check files with meaningful assertions/counts.
- [ ] Any actual failing-CI seam is covered; unsupported check runners or missing
      runtime/visual/acceptance evidence remain blockers, not unrelated passes.
- [ ] Pilot/publication policy is explicitly chosen. Recommended first attempt:
      prepare only, with a mandatory operator-review gate preventing publication.
- [ ] Owner explicitly authorizes the one attempt, its test resources/model use,
      stopping/restarting policy and cancellation procedure. No counter reset is implied.
- [ ] Recheck pinned head, authority, budget and capability immediately before use.
      If anything advanced, stop rather than silently repinning approval.

The receiver-off `--once` path is only a future option. It must not be run during
this hold. It executes one selected job, not general queued work; retained history
and claims are not cleared. See [repair readiness](mr-repair-readiness.md).

## Gate C — review the result before any wider operation

- [ ] Observe the report, prepared revision, actual check results, fixture teardown
      and blockers. Keep agent claims separate from worker evidence.
- [ ] Operator reviews candidate scope and required acceptance/visual evidence.
- [ ] Publication, if wanted, receives separate explicit approval and fresh
      non-force target/candidate authority checks. No merge is implied.
- [ ] New CI at the published head and issue acceptance are independently reviewed.
      A published commit is not a Verified Repair or permission for general automation.
- [ ] General automation stays disabled until a separate go/no-go decision defines
      eligible target coverage, controls, resource limits, monitoring and rollback.

## Separate remote-dashboard gate

Remote access is not a shortcut to Gate B or C. Before its eventual rollout:

- [x] Individual-account identity and equal two-user dashboard capabilities selected; core backend behavior tested offline.
- [ ] Actual distinct private hostname, ingress trust and effective two-user access approved.
- [ ] Effective tailnet policy excludes invitee shell/unrelated-service access and
      does not alter the public webhook Funnel route.
- [ ] Real migration/legacy-retry policy, owner identity and revocation tested on a copy.
- [ ] Frontend principal isolation and private-HTTPS cookie/origin tests pass.
- [ ] Production serving, Windows/WSL reachability, startup and rollback verified.
- [ ] Owner separately approves maintenance, ingress activation and eventual startup.

Until these decisions are made, readiness is **prepared but blocked**, not live-ready.
