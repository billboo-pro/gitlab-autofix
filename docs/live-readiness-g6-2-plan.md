# G6.2 — ingress/configuration change plan

**2026-11-06. Prepared; execution requires the owner's final tradeoff confirmation.**

This is the exact, reversible change set for binding the release identity to the
approved private origin. The owner executes admin-console/Windows steps; this agent
prepares configuration, rebuilds artifacts and verifies evidence. No step starts the
backend or enables automation.

## Decisions

- Service name: `svc:autofix-dashboard` → `https://autofix-dashboard.<tailnet>.ts.net`
- Host: `Winworks`, converted to tag `tag:autofix-host`
- Upstream: `127.0.0.1:5173` over HTTPS/443 (L7)
- Release: bump to **1.0.0-rc.2** because origins/config change
- Dashboard operators: a group, not `autogroup:member`

## Pre-checks (stop on any failure)

1. Read the current tailnet policy; save a private copy. Confirm there is no
   `src: ["*"]`, `autogroup:member → *`, or equivalent broad grant that would give
   the invitee more than the dashboard. If such rules exist, decide explicitly
   whether to narrow them before inviting.
2. Confirm Tailnet Lock is disabled (`tailscale lock status`). If enabled, tagging
   needs a signature; stop.
3. Capture on Windows: `tailscale version`, `tailscale status --json`,
   `tailscale serve status --json`, `tailscale funnel status`.
4. Confirm the dashboard Service definition exists (no host yet) and note its exact
   name; rename/recreate to `autofix-dashboard` if different.

## Policy change (apply and verify before tagging)

Merge, do not replace unrelated policy:

```json
{
  "tagOwners": {
    "tag:autofix-host": ["autogroup:admin"]
  },
  "nodeAttrs": [
    {
      "target": ["autogroup:member", "tag:autofix-host"],
      "attr": ["funnel"]
    }
  ],
  "autoApprovers": {
    "services": {
      "svc:autofix-dashboard": ["tag:autofix-host"]
    }
  },
  "groups": {
    "group:autofix-dashboard-operators": ["OWNER_EMAIL", "INVITEE_EMAIL"]
  },
  "grants": [
    {
      "src": ["group:autofix-dashboard-operators"],
      "dst": ["svc:autofix-dashboard"],
      "ip": ["443"]
    }
  ]
}
```

`autogroup:member` stays in the Funnel attribute so untagged devices keep working.
The tag must be added to `nodeAttrs` **before** it is applied to `Winworks`.

## ACL narrowing — corrected draft (2026-11-06)

The failed owner test proved a real over-grant: the invitee can currently reach
`Winworks:22` and `Winworks:5000` through a pre-existing broad rule. Because
Tailscale policy is an allow-list (default deny, rules only `accept`), the fix is to
**remove or narrow the broad rule**, not to add a deny rule.

An earlier draft of this plan used `"src": ["autogroup:self"]`. That is invalid:
per the [targets/selectors reference](https://tailscale.com/docs/reference/targets-and-selectors),
`autogroup:self` is **destination-only**, and only when the source is an individual
user, group, or role-based autogroup such as `autogroup:member`.

Correct shape:

```json
"grants": [
  {
    "src": ["group:autofix-dashboard-operators"],
    "dst": ["svc:autofix-dashboard"],
    "ip": ["443"]
  },
  {
    "src": ["autogroup:member"],
    "dst": ["autogroup:self"],
    "ip": ["*"]
  },
  {
    "src": ["OWNER_EMAIL"],
    "dst": ["tag:autofix-host"],
    "ip": ["22", "5000", "5173"]
  }
]
```

Notes:

- `autogroup:self` (member → own devices) is normal and keeps personal devices
  working, but it does **not** cover `Winworks`: tag-owned devices have no user
  owner, so the owner needs the explicit third rule to keep direct access.
- Keep the owner rule as narrow as the owner's real needs; `22/5000/5173` are shown
  for direct management and diagnostics, not dashboard operation.
- Team-wide tailnet access other than `autogroup:self` must be re-added deliberately
  per device/tag; do not leave `src: ["*"]` or `autogroup:member → *:*`.
- Test before saving:

```json
"tests": [
  { "src": "INVITEE_EMAIL", "deny": ["100.108.16.80:22", "100.108.16.80:5000"] },
  { "src": "INVITEE_EMAIL", "accept": ["svc:autofix-dashboard:443"] }
]
```

## Policy tests — corrected syntax and hard limit

An earlier draft of this guidance was wrong: it used
`{"src": "tag:autofix-host", "accept": ["autogroup:self"]}`. Per the
[policy-file reference](https://tailscale.com/docs/reference/syntax/policy-file),
`src` is a **single string** and `accept`/`deny` take **`host:port` destinations**.
`autogroup:self` is not a valid destination in a test.

**More important:** `tests` evaluates ACL/grant reachability only. It does **not**
inspect `nodeAttrs`, so no test can prove the Funnel or Service auto-approval
attributes. Those are proven only by observing real behaviour after saving.

Temporary check, inserted before saving (replace `OWNER_EMAIL`, then remove after
the policy is accepted):

```json
"tests": [
  {
    "src": "OWNER_EMAIL",
    "accept": ["svc:autofix-dashboard:443"],
    "deny": ["svc:autofix-dashboard:80"]
  }
],
```

Rules for using it:

- Owner/admin emails may be full-access; if so, `deny` cannot be asserted—drop that
  key rather than weakening a real rule.
- If the editor rejects `svc:` in `tests`, remove the block and use the visual
  access tester; do not substitute a different host to force a pass.
- A failing test rejects the policy save. Treat that as a stop, not something to
  edit around.

Remaining unprovable-by-test items, verified directly:

- tag receives `funnel` (public webhook still works after retagging);
- `autoApprovers.services` auto-approves the host;
- certificate issuance for the Service name;
- Windows→WSL peer/Host/Origin behaviour (G6.3).

## Retag and Funnel preservation

1. Admin console → Machines → `Winworks` → Edit tags → `tag:autofix-host` → Save.
2. Immediately verify:
   - `tailscale status` shows the tag and no user owner;
   - `tailscale funnel status` still shows `https://<node>.<tailnet>.ts.net` → 5000;
   - public webhook `/healthz` still responds from outside the tailnet.
3. If Funnel was lost, re-add the same mapping
   (`tailscale funnel --bg 5000`) and re-verify before continuing. Record the
   interruption.
4. Confirm key expiry is disabled/discretionary for the tagged device.

## Service advertisement

On Windows:

```text
tailscale serve --service=svc:autofix-dashboard --https=443 127.0.0.1:5173
tailscale serve status --json
```

Auto-approval should activate the host. If it shows pending, approve it in the
Services page—do not add `do-not-validate` or broaden access.

At this point the Service is `Connected` but the backend is not listening, so HTTPS
requests will fail. That is expected; TLS/browser behavior is G6.3.

## Release rebuild (rc.2)

- Backend config: `MONITORING_PRIVATE_ORIGIN=https://autofix-dashboard.<tailnet>.ts.net`
  (exact, no trailing slash/port), plus the exact local origins.
- Frontend build: `AUTOFIX_PUBLIC_ORIGIN=https://autofix-dashboard.<tailnet>.ts.net`.
- Commit/tag rc.2 locally in both repositories; rebuild primary and held-fallback
  backend wheels/sdists and frontend bundles; regenerate the manifest.
- No Host/Origin rewrite, cookie-domain widening or broader CORS.

## Verification and evidence

- Service DNS resolves; certificate is issued for the Service name.
- Console shows the host approved/Connected.
- Public Funnel/webhook unchanged.
- Manifest/artifacts bound to rc.2 and the exact origin.
- No dashboard success claim until G6.3 measures peer/Host/Origin/cookies.

## Rollback

- `tailscale serve --service=svc:autofix-dashboard --https=443 off`, then
  `tailscale serve clear svc:autofix-dashboard` if needed.
- Remove the device tag (or re-authenticate) only with the Funnel attribute still
  covering members; verify public webhook immediately after.
- Revert policy edits from the saved copy; re-verify Funnel.
- Revert to rc.1 artifacts; they are local-only and unaffected.

## Stop conditions

- Any wildcard/member-wide grant that cannot be narrowed.
- Tailnet Lock signature unavailable.
- Funnel unavailable after retag and not restored by the same mapping.
- Service quota/creation failure (no plan change).
- Any need for Host/Origin rewriting or non-loopback peer.

## Execution log

### 2026-11-06 — Funnel preservation observed, tag identity unconfirmed

Owner-supplied after the tag change:

```text
100.108.16.80  winworks  winworks.taila1cbb8.ts.net  windows  -

# Funnel on:
#     - https://winworks.taila1cbb8.ts.net

https://winworks.taila1cbb8.ts.net (Funnel on)
|-- / proxy http://127.0.0.1:5000
```

External `/healthz` from a phone returned HTTP 200 (owner-reported, not captured).

Confirmed: existing public Funnel mapping survived the device change and the
webhook remains reachable from outside the tailnet.

**Not confirmed:** that the device is actually tag-owned. The documented third
`tailscale status` column is the owner's email address; this row shows the device
DNS name instead, which is not a definitive tag indicator. `tailscale status`
does not display tags. Required proof is `tailscale whois 100.108.16.80`
(tagged devices return a `Tags:` block instead of `User:`) or
`tailscale status --json` with `.Self.Tags` non-empty and `.Self.UserID` absent
or zero.

Because Funnel surviving is consistent with either a still-user-owned node or a
successfully tagged node whose `nodeAttrs` grant worked, this observation does not
by itself prove the Funnel attribute reached the tag.

Also outstanding: the invitee is already a `Member`. The dashboard-only grant and
the review of pre-existing broad grants remain undone, so her current reachability
is governed by the prior policy.

### 2026-11-06 — tag confirmed; webhook health not confirmed; ACL safety unproven

**Tag identity: confirmed.** `tailscale whois 100.108.16.80` returns a `Tags:` block
for `Winworks`. The node is tag-owned, and its Funnel configuration survived the
change. This is the first direct evidence that the tag-scoped `funnel` `nodeAttrs`
grant is in effect.

**Webhook health: not confirmed.** External request from the owner's Mac:

```text
curl -i https://winworks.taila1cbb8.ts.net/healthz   -> HTTP 502
```

This is consistent with Funnel still terminating TLS and proxying to
`127.0.0.1:5000`, while the backend is intentionally stopped/inactive under the
operational hold. A 502 therefore demonstrates Funnel *routing* survived; it does
**not** demonstrate a healthy webhook. The earlier owner-reported "phone returned
200" is contradicted by this result and is not treated as evidence (cached page or
different network).

No service start is authorized to make `/healthz` return 200. That belongs to G6.6
held-serving approval.

**Invitee ACL safety: unproven.** The owner's policy test errored rather than
evaluating:

```text
Error: test(s) failed
test(s) failed for user: hrywinda@gmail.com
[acl test error]: user or host is invalid: unknown user or host: "winworks"
```

This is a bad reference, not an access result. Policy-file `tests` destinations need
an IP, FQDN, or tag with a port; a bare short hostname is not resolvable there. No
conclusion about the invitee's reachability may be drawn from this run.

**Service advertisement: not performed.**

### 2026-11-06 — ACL narrowing applied; Service advertisement pending

Owner reports the narrowed policy saved with no editor error:

- Owner principal keeps broad access: `src: OWNER_EMAIL`, `dst: ["*"]`,
  `ip: ["*"]`. This is owner-only and preserves direct access to the now
  tag-owned host; it is not a member-wide grant.
- `group:autofix-dashboard-operators` contains **only the invitee**. The owner does
  not need group membership because the owner rule above already covers
  `svc:autofix-dashboard`.
- The invitee is therefore expected to reach only the dashboard Service on 443,
  with direct host ports 22/5000/5173 denied by absence of any granting rule.

Not yet independently evidenced: whether the `deny`/`accept` policy tests were
retained and actually passed in this save. "No error shown" is consistent with
both a passing test run and with tests having been removed. The deny result must be
confirmed explicitly before G6.3 invites the operator to connect.

### 2026-11-06 — Service advertised and connected; DNS resolution fails on owner Mac

`tailscale serve --service=svc:autofix-dashboard --https=443 127.0.0.1:5173`
reported admin approval required, but the admin console shows the Service
**Connected (1 host online)**, so auto-approval or manual approval succeeded.

Observed serve configuration (sanitized):

```json
"Services": {
  "svc:autofix-dashboard": {
    "TCP": {"443": {"HTTPS": true}},
    "Web": {"autofix-dashboard.taila1cbb8.ts.net:443":
      {"Handlers": {"/": {"Proxy": "http://127.0.0.1:5173"}}}}
  }
},
"Web": {"winworks.taila1cbb8.ts.net:443":
  {"Handlers": {"/": {"Proxy": "http://127.0.0.1:5000"}}}},
"AllowFunnel": {"winworks.taila1cbb8.ts.net:443": true}
```

Node Funnel on 5000 and the Service on 443 coexist in separate endpoint namespaces,
as the source research predicted.

From the owner's Mac:

```text
curl -i https://autofix-dashboard.taila1cbb8.ts.net/healthz
curl: (6) Could not resolve host: autofix-dashboard.taila1cbb8.ts.net
```

The same Mac earlier resolved `winworks.taila1cbb8.ts.net`, so MagicDNS for node
names works; only the **Service** name fails. Per Services documentation, clients
v1.94+ no longer need `--accept-routes` to discover Service routes, while older
clients do. The Mac's Tailscale version is therefore the first thing to check;
the Windows host version (1.104.4) says nothing about the Mac.

Invitee reachability remains untested. No dashboard success claim is made.

### 2026-11-06 — DNS root cause: owner Mac had no Tailscale client

The owner installed Tailscale on the Mac; `autofix-dashboard.taila1cbb8.ts.net` now
resolves and the request reaches the Service.

Root cause: the Mac previously had no Tailscale client. The node name
`winworks.taila1cbb8.ts.net` resolved anyway because Funnel publishes a **public**
DNS record for the node, which is unrelated to MagicDNS. The Service name has no
public record by design, so it resolves only through a tailnet client and the
Service TailVIP route. No service-side misconfiguration existed.

Consequence for the invitee: she must have Tailscale installed, be signed in as the
invited `Member`, and have a client version that discovers Service routes
(v1.94+ automatic; older Linux needs `--accept-routes`). Without a client she will
see the same NXDOMAIN, not a permission error.

G6.2 exit items still open:

1. Record the exact HTTP status now returned by the owner's Mac for
   `https://autofix-dashboard.taila1cbb8.ts.net/healthz`. A 502 is the expected
   proof of DNS + TLS + Service routing with the backend intentionally stopped.
2. Confirm the invitee deny/accept policy-test result explicitly.
3. Invitee reachability from her own machine: Service reachable, host ports 22/5000
   not reachable.
