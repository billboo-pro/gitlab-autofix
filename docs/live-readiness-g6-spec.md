# Live readiness G6 — staged final live verification

**2026-11-07. G0–G5 accepted; G6.1 conditionally closed; G6.2 ingress configured.**
The stage scopes below remain separate permissions, not a blanket G6 approval.

The owner accepted [G5 evidence](live-readiness-g5-evidence.md). G6 cannot run as
one blanket approval: the
[execution plan](live-readiness-execution-plan.md) requires **separately approved
permissions per sub-gate**, and the company GitLab hold must be lifted separately
for the read-only capability stage. This document fixes the permission surface and
the original stage-1 discovery scope. Subsequent discovery and owner ingress
actions are recorded in [G6.1](live-readiness-g6-1-discovery.md) and
[G6.2](live-readiness-g6-2-plan.md). Nothing here grants a new operational change.

## Gate state

| Stage | Purpose | Current permission |
| --- | --- | --- |
| G6.1 | Read-only discovery and ingress eligibility | Conditionally closed with owner-accepted assumptions; installed-unit work deferred to G6.6 |
| G6.2 | Owner selects ingress/config; bind release identity; rebuild primary + fallback for the real origin | Owner-accepted ingress/config evidence; local tagged rc.2 primary/fallback built and validated; no independent phone/native pass claimed |
| G6.3 | Disposable-state native/TLS/browser qualification | Combined native/Chromium/private-traffic cases passed; owner and invitee Safari confirmed; both private identities audited; fixture stopped/ports released; see G6.3 ledger |
| G6.4 | Read-only company GitLab/worker capability checks | Scoped app/project GET + actual worker MCP 2.3.7 read capability/tool/memory checks passed; owner-approved non-eligible MR capability probe only; live eligible authority deferred to designated G6.5 targets |
| G6.5 | Narrow end-to-end general-path qualification | Exact bounded disposable batch approved; dependency/model/transport prerequisites pass; rc.2 MCP blockers stopped jobs before coding; narrow fixes/source checks pass; conditional local rc.3 release and fresh artifact-bound requalification approved, not yet completed |
| G6.6 | Maintenance and production validation while held | Blocked on separate stopped-service/migration/unit/ingress approvals |
| G6.7 | Readiness review and go/no-go | Blocked until every preceding requirement passes |

Passing one stage never authorizes the next. Any unmet prerequisite keeps Live
Readiness blocked; no scope reduction, CI-oracle weakening, retagging, paid-plan
change or additional host is implied.

## G6.1 — exact proposed read-only discovery

Goal: determine whether the already-researched native Windows Tailscale Services
route is actually eligible, without changing anything. Source research is not
deployment evidence.

### A. WSL/backend host reads (no writes, no service start)

- `tailscale version` — installed client version on the backend host, if present.
- `systemctl cat gitlab-autofix.service`, `systemctl is-enabled`, `systemctl is-active`
  for that exact unit — installed unit policy and current state only. This is the
  first inspection of the **installed** unit; the repository template is not proof.
- `systemd-analyze verify` is **not** proposed (may execute parsers); no reload,
  restart, start, daemon-reload or unit write.
- `uname -a`-class OS/kernel and WSL networking mode are read from approved system
  files; no `/proc` sweep, no environment dump, no `.env` read.

### B. Windows host reads (owner-run or explicitly approved remote read)

- `tailscale version`
- `tailscale status --json` — node identity, user/tag ownership, peers, endpoints.
- `tailscale serve status` and `tailscale funnel status` — existing node ingress
  only; no `--bg`, `--set-path`, `funnel on`, `serve on` or config write.
- `tailscale debug prefs` only if needed to confirm hostname/tags and no existing
  Services/HTTPS name conflict; no `tailscale up/down`, no reauth, no tag change.
- Windows build and WSL `localhostForwarding`/mirrored-mode facts from OS settings.

### C. Owner/admin-console evidence (not readable from the CLI)

The owner must supply or confirm, from the tailnet admin console or billing view:

- plan/commercial eligibility for Services and the required quota;
- whether the intended Windows host is **tag-owned** (vs user-owned);
- effective additive grants/ACL for the two permitted people to the intended
  dashboard endpoint only;
- any existing Service/certificate/name conflict.

These are account/plan facts, not backend probes. If they cannot be confirmed,
Stage 1 stops with "eligibility unproven".

### Hard stop conditions for G6.1

- Host is user-owned and would need retagging, or plan/quota/commercial terms change.
- Installed client is below the documented patched baseline (v1.94.1+ functional,
  and at least the v1.98.9 advisory fixes; latest stable context v1.104.4).
- An upgrade, new host, new proxy, paid-plan change, firewall/trusted-peer change or
  second WSL daemon would be required.
- Existing Funnel/webhook or owner SSH behavior would change.
- Installed unit differs from the repository policy in a way that cannot be
  reconciled without a separate maintenance decision.

Any stop returns the decision to the owner; no fallback topology is implemented.

### Evidence and privacy

Record client/unit versions, booleans (tag ownership, eligibility, grants present),
non-sensitive host/Service identifiers and command exit status in protected operator
storage. Do not copy auth keys, node keys, tailnet ACL bodies, account/billing IDs,
cookies, `.env`, operational state or company content into this repository.
Repository notes carry sanitized results and references only.

## Later stages — permission dependencies

- **G6.2** needs the owner-selected non-sensitive HTTPS name, Service/certificate
  lifecycle, exact two-person access, and approval to rebuild/re-hash primary and
  fallback bundles with that origin. No Host/Origin/wildcard-CORS workaround.
- **G6.3** needs explicit approval for the real production adapter/held-start path,
  loopback listeners/ports, two disposable accounts, and owned fixture processes.
  No GitLab, model/agent or operational queue.
- **G6.4** needs the company GitLab hold lifted **for read-only checks only**, plus
  the dedicated application identity/project scope and permission for worker-MCP
  reads. PG/model/provider checks need their own resource permission.
- **G6.5** needs named test projects/branches/issues/MRs, exact checks, one-agent
  serial limit, attempt/resource/cost limits and publication targets. Operational
  backlog/claims/budgets stay preserved and unreleased.
- **G6.6** needs individual approvals for stopped-service backup/migration, account
  provisioning/recovery, unit/config/ingress changes, historical dispositions and
  explicitly held serving. Auth/audit writes are newer effects and do not license
  restoring a pre-maintenance backup.
- **G6.7** binds all evidence to the exact release/config/policy/schema and scope;
  only then can the owner decide go/no-go. Activation remains a separate decision.

## Current next steps

The owner accepts the reported Mac/phone 502 and evaluated invitee TCP policy tests
as stage-appropriate G6.2 ingress/configuration evidence. The approved local rc.2
version/commit/tag/offline paired-build operation completed; see
[the rc.2 ledger](live-readiness-g6-2-evidence.md). No more Inspector/TCP capture
is required at G6.2. The exact disposable-state G6.3 scope is now approved, but
the owner selected actual Safari plus existing Chromium rather than installing
WebKit's missing WSL host libraries. Combined qualification is closed out in
[the G6.3 ledger](live-readiness-g6-3-evidence.md); fixtures stopped normally.
The approved G6.4 read-only checks are complete; see
[the G6.4 ledger](live-readiness-g6-4-evidence.md). Bounded same-project G6.5 planning
reads are approved and recorded in [the G6.5 proposal](live-readiness-g6-5-plan.md).
Bounded same-project CI child reads and exact tag→branch namespace resolution are
approved/completed; selected-provider metadata reads also passed. See
[the G6.5 planning ledger](live-readiness-g6-5-planning-evidence.md). The owner has
superseded the strict USD 10 ceiling with token/estimated-spend reporting and exact
attempt/step/time/memory/serial bounds; no further key/dollar-guard work is requested.
The corrected native preflight, dedicated identity/SSH/clone and frozen dependency
materialization passed. Owned unit fixtures and one repair-seed push are preserved.

rc.2 then failed actual issue-new MCP preflight before coding; a source replay also
confirmed its rejected managed read-only regex. The owner authorizes narrow backend
fixes and, after guarded validation, new local coordinated rc.3 branches/commits/tags,
offline primary/held-fallback builds and fresh artifact-bound requalification. Source
checks passed; the immutable rc.3 release and live requalification are the next steps.
Existing jobs/history/effects, rc.1/rc.2 and the G6.3 extraction stay unchanged; no
automatic failed-job rerun, reset/refund, source remote push or extra resources.
The unit-backed batch does not waive mandatory PG/browser/other coverage or settled
current-head CI. Mobile P0 and the accepted combined browser qualification remain
recorded; frontend rc.3 is metadata-only and polling is unchanged. G6.6 production
serving/unit/state/account/backlog maintenance and activation remain separate approvals.
