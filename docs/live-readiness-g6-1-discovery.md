# G6.1 — read-only discovery checkpoint

**2026-11-05. Partial discovery only; no G6.2+ permission and no activation.**

The owner authorized G6.1 read-only discovery under
[the G6 specification](live-readiness-g6-spec.md). Protected raw output:
`/tmp/opencode/live-readiness-g6-1-discovery-bDty8a/`. This note contains sanitized
results only; no credentials, `.env`, operational state, company content or tailnet
ACLs were inspected.

## Completed WSL/backend reads

| Check | Observed |
| --- | --- |
| Backend OS | Ubuntu 24.04.5 LTS on WSL2 kernel `6.18.54.1-microsoft-standard-WSL2` |
| Backend Tailscale CLI | **Not installed in WSL** (the Windows client is expected; no second WSL daemon was added) |
| Installed unit | Present at the system unit path; `systemctl is-enabled` → **disabled**; `systemctl is-active` → **inactive** |

## Blocking finding: installed unit differs from the release policy

The installed unit uses a `uv run … autofix serve` startup wrapper and the old
restart/stop policy:

```text
Restart=on-failure
RestartSec=5
TimeoutStopSec=30
KillMode=control-group
```

The G3/G5 source release policy is a direct pinned interpreter with `Restart=no`,
`TimeoutStopSec=infinity`, `KillSignal=SIGTERM`, `KillMode=mixed`. Per G6.1's stop
conditions, this is a **maintenance decision**, not something to change during
discovery. It remains disabled/inactive, so no held-start validation of the
release has been attempted and none is implied.

G6.2+ stays blocked until the owner separately authorizes the exact unit
replacement/reconciliation (or explicitly decides otherwise). G6.1 discovery may
still complete the Windows/tailnet eligibility facts in parallel, because those
are read-only.

## Pending Windows/admin-console facts

Owner-supplied on 2026-11-05 (sanitized):

| Fact | Observed |
| --- | --- |
| Windows client | Tailscale **1.104.4** (patched baseline; Go 1.27.3) |
| Windows build | 10.0.26300.9711 |
| Host identity | `Winworks`, Windows, **user-owned** (`UserID` present, no tags reported) |
| Existing ingress | Funnel on node hostname → `/` → `http://127.0.0.1:5000` (public webhook unchanged) |
| WSL networking | `networkingMode=mirrored`, DNS tunneling/auto-proxy on, 10 GB memory cap |
| Plan/Services | Personal (Free); Services page present; **no Service defined**; no upgrade reported; quota not shown in console |
| MagicDNS / HTTPS certs | Enabled |
| Conflicts | None known |
| Invitee | Not yet invited; will be `Member` (no admin console) |

Still required before G6.1 can conclude:

1. Windows `tailscale version` and Windows build.
2. `tailscale status --json` — host identity, user/tag ownership, existing peers.
3. `tailscale serve status` / `tailscale funnel status` — existing node ingress.
4. WSL networking mode and `localhostForwarding` facts.
5. Owner/admin-console confirmation of Services plan/quota eligibility, host
   tag-ownership, effective two-person grants, and any existing Service/name/
   certificate conflict.

### Owner decisions recorded

- Installed unit: fix under **G6.6**, not during discovery.
- Host ownership: owner selected **retagging to tag-owned** for the Services route.

### Critical retagging consequence (must be handled before retagging)

Funnel authorization is a `nodeAttrs` policy, normally granted to
`autogroup:member`. Retagging removes the device's user identity, so a member-scoped
Funnel attribute no longer applies and the **existing public webhook Funnel can stop
working immediately**. The tag must be granted `funnel` (and, if used, Service
auto-approval) **before** the tag is applied. A Service is not a shareable node:
node-sharing strips tags and does not expose `svc:` destinations, so the invitee
must be a tailnet Member restricted by grants to `svc:<name>` on 443—not a
shared-node-only user.

Retagging also changes the node identity/key, removes user ownership, and makes the
device a non-human host; it is a topology/trust change requiring the exact G6.2
approval before any console change.

No Windows command was run from WSL; no elevation, retagging, upgrade, Service
creation, Serve/Funnel edit, rebuild or service start occurred.

## Stop conditions still active

- User-owned host requiring retagging.
- Client below documented patched baseline, or an upgrade needed.
- Paid-plan/quota change, additional host/proxy, firewall/trusted-peer change or
  second WSL daemon.
- Any change to existing public Funnel/webhook or owner SSH behavior.
- Installed-unit reconciliation without separate approval (already triggered).

Source research remains conditional feasibility, not deployment evidence.

## G6.1 closure — conditionally complete (2026-11-06)

Owner decisions recorded:

- **Installed unit:** reconcile under G6.6 (release venv + rendered unit). Not a
  G6.2 change.
- **Ingress route:** native Windows Tailscale Service, conditional on retagging.
- **Retag timing:** approved, but only after the tag receives the `funnel`
  `nodeAttrs` attribute and the policy is saved/verified.
- **Invitee:** will be invited as `Member`; ACL grants to be added later.
- **Services quota:** owner accepts the documented 10-Service assumption and
  confirmed a Service definition without a host is accepted. Not independently
  console-verified; if Service creation fails later, stop—do not change plans.
- **Service name:** `autofix-dashboard` (chosen here; appears in certificate
  transparency logs; non-sensitive).

Accepted residual risks:

1. Tagging `Winworks` converts a user workstation into a non-human node. Outbound
   tailnet traffic from that machine becomes sourced as the tag; member-only source
   rules will no longer apply to it. SSH **from** Winworks to user-owned devices is
   disallowed by Tailscale's tag model.
2. Funnel authorization depends on the tag being present in `nodeAttrs` before
   tagging; otherwise the public webhook Funnel goes offline.
3. Tailnet Lock status and existing wildcard/`autogroup:member` grants are still
   unknown and must be checked before tagging/inviting.
4. Windows→WSL peer/Host/Origin behavior remains unmeasured until G6.3.

G6.1 therefore closes as **eligible with owner-accepted assumptions**, not as a
verified deployment. Exact G6.2 changes and rollback are in
[the G6.2 change plan](live-readiness-g6-2-plan.md).

## Progress — 2026-11-06

- Owner saved a tailnet policy containing the `tag:autofix-host` Funnel
  `nodeAttrs` and Service auto-approval entries; the policy editor's test block
  passed. The test proves ACL/grant syntax only, **not** the `nodeAttrs`
  attributes; those remain unproven until observed after retagging.
- Owner invited the second person, who now has the `Member` role (no admin
  console access). This deliberately happened **before** the dashboard-only
  operator grants were written; until those grants exist the invitee is governed
  by pre-existing tailnet ACLs. Narrowing must be checked before she connects.
- Retagging `Winworks` to `tag:autofix-host` is the next step and has not been
  performed.
