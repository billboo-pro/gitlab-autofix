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

Still required before G6.1 can conclude:

1. Windows `tailscale version` and Windows build.
2. `tailscale status --json` — host identity, user/tag ownership, existing peers.
3. `tailscale serve status` / `tailscale funnel status` — existing node ingress.
4. WSL networking mode and `localhostForwarding` facts.
5. Owner/admin-console confirmation of Services plan/quota eligibility, host
   tag-ownership, effective two-person grants, and any existing Service/name/
   certificate conflict.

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
