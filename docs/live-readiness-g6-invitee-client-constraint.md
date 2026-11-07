# G6 — invitee client access constraint (Pritunl coexistence)

**2026-11-07. Option A selected: iPhone 14 Pro. Device evidence remains pending.**
Mobile P0 source tests passed; this does not yet close G6.2 invitee reachability or
G6.3 two-principal HTTPS/browser qualification.

The second Dashboard Operator uses Pritunl VPN and reports it **must be on** and
**cannot run simultaneously with Tailscale**. She has no Pritunl server/dashboard
access, so she cannot change split-tunnel, routes or DNS policy herself. Tailscale
was installed successfully on the owner's Mac, so the tailnet side is working; the
problem is client-side coexistence.

## Why this is a product question, not just a test detail

G6.3 requires two separate accounts operating through the **real** production
adapter over real HTTPS. If the invitee cannot reach
`https://autofix-dashboard.taila1cbb8.ts.net` during her normal working hours, then
the dashboard is not actually usable by the second operator—regardless of whether
the ACLs and Service are correct.

Relevant accepted constraints that remove shortcuts:

- **No public dashboard exposure.** The plan explicitly excludes public dashboard
  reachability; Funnel stays webhook-only. Exposing 5173 publicly is not an option.
- **Exact Host/Origin is enforced.** Browsing to the Service TailVIP by IP would
  produce a Host/Origin mismatch and is correctly refused. "Just use the IP" does
  not work, and must not be enabled by widening cookie/origin policy.
- **No second WSL daemon, no new host/proxy without owner approval.** Alternatives
  such as a new ingress node are separate decisions.

## Diagnose the actual conflict first (5 minutes, read-only)

With **both** Tailscale and Pritunl connected on her Mac:

| Check | Command | What it tells you |
| --- | --- | --- |
| DNS ownership | `scutil --dns \| grep -E "resolver|nameserver"` | Whether Pritunl replaced DNS so MagicDNS cannot resolve the Service name |
| Route capture | `netstat -rn \| grep -E "^default\|100\.64"` | Whether Pritunl's default route shadows the Tailscale CGNAT range |
| Service name | `dig @100.100.100.100 autofix-dashboard.taila1cbb8.ts.net` | Whether Tailscale DNS answers at all while Pritunl is up |
| Client state | `tailscale status \| head -3` | Whether tailscaled is connected or was forced down |

Three outcomes, three different fixes:

1. **DNS only** (Tailscale connected, `dig @100.100.100.100` works, system resolver
   does not) → a DNS-priority problem, not a tunnel conflict.
2. **Routes** (Tailscale connected, 100.64/10 routed into the Pritunl tunnel) →
   route/DNS split needed on one side.
3. **Client exclusivity** (macOS or the Pritunl client forces Tailscale down) → no
   configuration fix on her machine without admin help.

Do not change anything until this is identified; the options below have very
different costs.

## Options, honestly ranked

### A. Use a second device for the dashboard (recommended first attempt)

She keeps Pritunl on the laptop and opens the dashboard on a **phone or tablet**
running Tailscale, signed into her own account.

- No server, Pritunl-admin or policy change.
- Real browser, real HTTPS, real cookie/CSRF/audience behavior — valid G6.3
  evidence, provided the session, revocation and recovery cases are exercised
  there.
- Caveat: iOS/Android also allow only one VPN at a time, so Tailscale must be the
  only VPN on that device. That is usually fine on a personal phone.
- Caveat: the dashboard is a monitoring UI; verify the responsive layout is usable
  at phone width before adopting it as the operating norm.

### B. Tailscale userspace mode + SOCKS5 on her Mac

Documented by Tailscale as the official coexistence workaround for conflicting
VPNs. `tailscaled --tun=userspace-networking --socks5-server=localhost:1055`, then
point the browser at the SOCKS5 proxy.

- Works alongside Pritunl because Tailscale creates no tunnel interface and takes
  over no routes or DNS.
- Requires the **open-source CLI `tailscaled` variant** on macOS (no GUI), which
  cannot coexist with the GUI app; it is CLI-managed and Tailscale describes it as
  suited to experienced administrators.
- Browser SOCKS configuration is per-browser and fragile for a non-technical
  operator; corporate DNS still resolves through Pritunl, so the SOCKS proxy must
  handle name resolution remotely.
- Realistic only with hands-on setup support, and heavier than option A.

### C. Pritunl-side split tunnel or DNS exemption

The cleanest long-term fix: the Pritunl administrator excludes `100.64.0.0/10`
from the tunnel (and lets Tailscale DNS handle `*.ts.net`), or stops forcing DNS.

- Requires the **Pritunl server admin**, not the invitee. That is a third party and
  an organizational change.
- Also weakens a corporate VPN control; may not be permitted.
- Would need its own recorded approval and verification.

### D. Accept that the dashboard is unavailable while Pritunl is connected

Treat the dashboard as usable only when she disconnects Pritunl.

- No technical work.
- But then the second operator cannot use the dashboard during normal work, which
  makes "two-person monitoring" largely nominal. This is a readiness blocker in
  substance, not a formality.

## Recommendation

Try **A** for G6.3 qualification: it is fast, requires no third party, and produces
genuine two-principal HTTPS/browser evidence. In parallel, run the four read-only
diagnostics so we know whether a durable fix (B or C) is required for actual
operation.

Do not choose B or C merely to make the test pass if the real operating reality is
D—that would be evidence of readiness without usable operation.

## Stop conditions

- Any proposal to expose the dashboard publicly through Funnel or a broad ingress.
- Any proposal to relax exact Host/Origin, cookie domain, or CORS to make an IP-based
  URL work.
- Any Pritunl or corporate-network change without the owning administrator's
  explicit approval.
- Any "temporary" second WSL daemon or new ingress host.

## Decision recorded — option A

The owner selected **A**, using the invitee's **iPhone 14 Pro** with Tailscale as
its only VPN, while her laptop keeps Pritunl unchanged. No userspace daemon,
Pritunl-admin change, public dashboard or alternate ingress is selected.

The frontend P0 work and its offline evidence are recorded in
`../gitlab-autofix-frontend/docs/mobile-dashboard-plan.md` relative to the backend
repository root. The current source/tests pass, but real phone reachability,
layout/focus/safe-area behavior and the full session/revocation/recovery cases
still require fresh G6.2/G6.3 evidence and their applicable permissions.

The owner reports that 2-second polling is not working on the phone. Decide
webhook-driven updates versus deliberate manual refresh during G6.3; neither is
silently implemented, and no refresh success is claimed from offline tests.
