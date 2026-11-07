# G6.2 — ingress/configuration change plan

**2026-11-07. G6.2 ingress/configuration accepted; local rc.2 built and validated.**
Owner reports the expected Mac/phone 502 and passing invitee policy assertions.
Admin-console tests are accepted for configured port restrictions at this stage;
independent native/browser verification remains G6.3. No activation is implied.
Release identities and artifact checks are in [the rc.2 ledger](live-readiness-g6-2-evidence.md).
The execution log distinguishes completed owner actions from pending evidence.
No backend start, installed-unit replacement or activation is authorized here.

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

### 2026-11-07 — phone selected; mobile P0 source verification complete

Owner selects **option A**, an **iPhone 14 Pro** running Tailscale as its only VPN.
Laptop/Pritunl configuration is not changed. The owner reports 2-second polling
does not work on the phone; webhook-driven updates versus manual refresh is a
G6.3 decision, not part of this presentation-only implementation.

Owner-requested mobile P0 is implemented in the frontend through the plan's
guarded listener-free seams: 16 px mobile form text, dynamic viewport height with
fallback, one bottom navigation, one job-card/table representation, 44 px coarse
targets and safe areas. **98 selected frontend tests passed**, with TypeScript,
ESLint and diff checks. No dependency or monitoring contract change. See
`../gitlab-autofix-frontend/docs/mobile-dashboard-plan.md` relative to the backend
repository root for the execution record. Raw evidence is retained under
`/tmp/opencode/live-readiness-g6-mobile-p0-vw1zcgns/`; repository notes are sanitized.

At this source-work checkpoint, the following remained **open**, not inferred
from the ingress status or UI tests (see the later Mac result below):

1. Owner Mac's exact HTTP status at the Service `/healthz` URL (502 expected while
   the upstream is stopped).
2. Explicit invitee policy-test **deny** on host 22/5000 and **accept** on the
   dashboard Service 443. A policy save without an evaluated test is insufficient.
3. Invitee reachability from her iPhone, signed into her own tailnet identity:
   Service reachable; direct host 22/5000 excluded. Browser errors on port 22 and
   refused connections to a stopped 5000 upstream are not independently sufficient
   proof of ACL denial; keep policy and device observations distinct.

The owner subsequently approved the exact read-only owner-Mac/admin-console/
invitee-iPhone evidence pass and the **local rc.2 release operation conditional on
closing all three verification gaps first**. The release permission covers new
`release/1.0.0-rc.2` branches, version/origin-binding updates, local commits and
annotated `v1.0.0-rc.2` tags in both repositories, frozen/offline primary + held
fallback builds and the paired manifest in fresh protected output bound to
`https://autofix-dashboard.taila1cbb8.ts.net`. No dependency updates, remote
creation/push, unit/state changes, service start or activation are authorized.

Permission is recorded in protected `permissions.json`. The ephemeral
`g6-2-owner-checks.sh` capture helper in that same evidence directory is for the
owner's Mac: one verified HTTPS GET, read-only saved-policy/test inspection, and
invitee phone witness/TCP-only observations. It writes only a fresh protected
`/tmp/opencode/g6-2-owner-capture.*` directory. It never modifies policy/config,
installs tools, starts services, logs into SSH, or runs release commands. Its
prepared instructions do not constitute device evidence. If the phone has no
suitable existing TCP-only probe, or a result is merely connection-refused, the
gap stays open; no new app or listener is implied.

At that checkpoint no fresh owner/device results had been supplied; the
conditional rc.2 operation has **not executed**. No branches/versions/commits/tags/
release artifacts have been created. rc.1 tags and the 150-file protected
artifact/evidence inventory remain unchanged.

Installed-unit replacement stays solely in **G6.6**: a dedicated release venv and
direct-interpreter unit, with separate maintenance/held-serving approval. No unit,
operational configuration/state, service lifecycle, company GitLab or remote push
was touched by the mobile source work.

### 2026-11-07 — owner Mac reports expected Service HTTP 502

The owner ran the directly supplied Terminal curl check (OpenCode is not required
on the Mac) and reports **HTTP 502 as expected** at
`https://autofix-dashboard.taila1cbb8.ts.net/healthz`. The instructed command uses
default TLS verification, bypasses curlrc/proxies and does not follow redirects
or start a service. Windows/WSL remains the server and coding environment; the
Mac and iPhone are clients. The earlier Bash capture helper is optional and was
not required or reported as run.

**Owner-Mac HTTP-status gap: closed as owner-reported evidence.** The expected
response supports DNS/TLS/Service routing with the upstream intentionally stopped;
it is not evidence of healthy dashboard/webhook serving. No independent command
transcript, separate curl exit status or TLS trace was supplied, and no forwarded
peer/Host/Origin, cookie or session behavior is inferred. Those remain G6.3 cases.

The verbatim report, instructed command and qualification limits are retained in
protected storage:
`/tmp/opencode/live-readiness-g6-mobile-p0-vw1zcgns/evidence/g6-2-owner-mac-http-502-report.json`
(0600; owner-private parent directory).

Remaining G6.2 checks, already approved read-only:

1. Evaluated **invitee** policy result: accept dashboard Service 443; deny direct
   host 22/5000. Do not substitute the broadly permitted owner or an error-free
   policy save, and do not edit/save policy under this read-only permission.
2. Invitee iPhone reachability under her own identity: Service reachable; direct
   host ports excluded with qualified evidence, not Safari's blocked-port error
   or a stopped listener's refusal.

rc.2 remains authorized **only after both remaining checks close**, and has not
run. No additional permission is needed for the already-approved read-only checks;
service start, app installation, policy edits, company GitLab, pushes, G6.6
maintenance and activation remain excluded.

### 2026-11-07 — policy result clarified: save only, assertions unconfirmed

The owner initially reported success without an error, then explicitly clarified
that **only the policy save succeeded**. The saved policy's invitee test assertions
and their results have not been confirmed. The invitee policy-test gap therefore
remains **open**; neither tests being absent nor any access denial is inferred.
The report and clarification are retained in protected
`evidence/g6-2-policy-save-only-report.json` alongside the Mac result.

The current [policy-file reference](https://tailscale.com/docs/reference/syntax/policy-file)
confirms that `tests` assertions run on policy changes and a failing assertion
rejects the update. Services are valid test destinations. Thus a successful save
is relevant only after confirming that the exact invitee accept/deny assertions
were included in the saved policy—not just syntax-valid grants.

Prefer read-only inspection of existing saved assertions. If the named assertions
are missing, appending them and saving is a **test-only policy-file change**, not
covered by the current no-policy-edit permission. Its exact scope must be approved
separately: preserve all grants/ACLs/tags/attributes/auto-approvers and unrelated
tests; add only invitee TCP accept Service 443 and deny host 22/5000; stop on any
failure rather than changing access rules or deleting a failing assertion.

The Mac case remains closed, the policy and phone cases remain open, and rc.2 has
not run. No policy change, service start, company GitLab access or push was made
by the agent.

### 2026-11-07 — owner approves conditional test-only policy update

The owner approved inspecting existing saved tests first and, **only if the scoped
assertions are missing**, adding the invitee's TCP Service-443 accept and host
22/5000 deny assertions, then saving to evaluate them. This is the sole exception
to the prior no-policy-edit scope: every access grant/ACL/group/tag/attribute/
auto-approver and unrelated test stays unchanged. Any failure stops the gate; it
does not authorize changing access rules or deleting a failing assertion.

Permission is retained in protected
`evidence/g6-2-policy-test-only-permission.json` and `permissions.json`. No policy
write/API call was performed by the agent; evaluated results remain pending.

Owner-run steps (no script or OpenCode installation on the Mac):

1. Open **Access controls** in the Tailscale admin console and inspect the current
   saved `tests` section. Use the invitee's real account privately, not the owner.
2. If the complete scoped case is already present, leave it unchanged and verify
   its successful evaluated/saved result. If missing, merge this case into the
   existing `tests` array; if no array exists, add the top-level section. Do not
   replace unrelated tests or any access rules. `INVITEE_EMAIL` is a placeholder
   to replace privately in the console, not a value to send to the agent:

   ```json
   "tests": [
     {
       "src": "INVITEE_EMAIL",
       "proto": "tcp",
       "accept": ["svc:autofix-dashboard:443"],
       "deny": ["100.108.16.80:22", "100.108.16.80:5000"]
     }
   ]
   ```

3. Save only that test addition. Tailscale evaluates the assertions and rejects
   the update if any fails. Record whether all three named invitee assertions
   passed; raw output stays protected, and no full policy/email is needed in
   repository notes. Stop on any failure, including syntax/unknown-principal/
   unknown-destination errors; do not work around it by relaxing a test or rule.

The policy and iPhone gaps remain open until their actual results are supplied.
rc.2 stays conditional; no service start, app install, company GitLab access,
remote push, installed-unit work or activation follows from this permission.

### 2026-11-07 — scoped invitee policy tests pass (owner report)

Following the approved test-only update and the supplied complete invitee TCP
test case, the owner reports that the policy saved successfully and the tests
passed. Unlike the earlier save-only response, this result is tied to the named
assertions: **accept `svc:autofix-dashboard:443`**, **deny `100.108.16.80:22`** and
**deny `100.108.16.80:5000`**, using the invitee rather than the broadly permitted
owner as source. Tailscale rejects the update if any included assertion fails.

**Invitee policy-test gap: closed as owner-reported evaluated evidence.** No full
policy, actual email or independent test transcript was supplied or copied into
the repository. The verbatim report, assertion binding and qualification limits
are retained in protected
`evidence/g6-2-invitee-policy-tests-pass-report.json` (0600) under the existing
`/tmp/opencode/live-readiness-g6-mobile-p0-vw1zcgns/` directory.

This is policy evaluation, not proof of phone TCP/HTTPS behavior or of
`nodeAttrs`/Funnel/Service auto-approval. No grant/ACL/tag/group/attribute changes
were authorized; no policy API call/write was performed by the agent.

**Only the invitee iPhone reachability gap remains before rc.2 can run:**

- Her iPhone 14 Pro must use her own already-connected Tailscale identity, with
  Tailscale as its only VPN; her laptop's Pritunl remains unchanged.
- Open a fresh Safari page at
  `https://autofix-dashboard.taila1cbb8.ts.net/healthz`. A Bad Gateway/502 response
  is expected while the upstream is stopped. No OpenCode or dashboard sign-in is
  needed for this ingress check, and no TLS warning may be bypassed.
- Direct host 22/5000 exclusion requires qualified observations from that phone.
  Safari's blocked-port error on 22 is not a TCP test, and a refused 5000
  connection can just reflect the stopped backend. Use only an existing qualified
  TCP-only method, at most one bounded attempt per named port; do not install apps
  or start listeners/services under the current permission. Missing/inconclusive
  observations stay open.

The conditional rc.2 operation has not executed. G6.3 native/browser qualification,
G6.6 installed-unit replacement, company GitLab access, remote pushes and
activation remain separately gated and unperformed.

### 2026-11-07 — blank Safari page; status capture permission approved

The owner reports a blank white Safari page after the requested phone check.
**No HTTP status is known from that observation**, and the actual device/tailnet
identity was not separately confirmed. Do not infer HTTP 502, HTTPS reachability
or a mobile-UI bug from a blank page. The upstream is intentionally stopped; no
code fix, service start or new listener is authorized to make the page appear.
The verbatim observation is retained in protected
`evidence/g6-2-safari-blank-page-report.json`.

The owner approved a narrowly scoped **temporary client-side inspection**:
enable iPhone Safari Web Inspector and Mac Safari developer features as needed;
use only her existing trusted USB/Mac connection; inspect the phone's Service
`/healthz` HTTP status, then restore the original settings. Stop if a new pairing
or Trust This Computer prompt appears. No app install, policy change, server
start, unrelated page inspection, cookie/credential inspection or full HAR export
is covered. Permission is retained in protected
`evidence/g6-2-phone-inspector-permission.json` and `permissions.json`.

Supported steps from the current
[WebKit enablement](https://webkit.org/web-inspector/enabling-web-inspector) and
[Network tab](https://webkit.org/web-inspector/network-tab) references:

1. Keep Tailscale connected on her iPhone under her invitee identity. Note the
   original diagnostic toggle settings so only changes made for this check are
   reverted afterward. Her Mac can keep Pritunl running; it need not join the
   tailnet because the inspected request comes from the phone.
2. In iPhone Settings, find **Safari → Advanced → Web Inspector** and enable it
   if needed (newer iOS places Safari under **Apps**). Keep the phone unlocked and
   the named Service page open in Safari.
3. Connect to her already-trusted Mac by USB. Do not approve a new trust/pairing
   prompt. On Mac Safari, enable **Settings → Advanced → Show features for web
   developers** if needed.
4. On Mac Safari, choose **Develop → her iPhone → the Service page**, not the
   Mac's own tab. Open the inspector's **Network** tab, then reload the page on
   the phone so the new request is logged.
5. Find the exact `/healthz` request. If the HTTP status column is hidden,
   right-click a Network table column heading and enable **Status**. Record only
   that response code or the fact that no HTTP response was received. No TLS
   warning may be bypassed, and no cookies/full headers/HAR need to be shared.
6. Restore the diagnostic settings to their original values. Store any raw
   capture only in protected `/tmp/opencode` storage; repository notes carry only
   sanitized status/identity-confirmation results and references.

This is observation collection, not a reproduced or diagnosed bug. The agent has
no authorized device connection or runnable on-device feedback loop; no theory
or code change is justified yet. Even an observed phone HTTP 502 covers only the
Service reachability portion: qualified host 22/5000 exclusions remain required.
rc.2 stays blocked until the complete phone case is closed. G6.3/native serving,
G6.6 maintenance, company GitLab access, pushes and activation remain excluded.

### 2026-11-07 — owner accepts stage-appropriate evidence; proceed with rc.2

The owner explicitly accepts the reported/expected phone HTTP 502 and passing
admin-console assertions as sufficient **G6.2 ingress/configuration evidence**.
No further Inspector or on-phone TCP probe is required before the origin-bound
release build. This supersedes the extra device-capture requirement above; it
does not assert that those probes happened or waive G6.3 native/browser cases.

The phone result is owner-reported/accepted, not independently captured. Configured
TCP exclusions are backed by the evaluated invitee deny-22/deny-5000 and accept-
Service-443 tests. G6.3 still owns actual transport/peer/Host/Origin/cookie/session
behavior and effective-access/native exclusion qualification. Live Readiness is
not declared and the company/operational hold remains active.

The existing conditional rc.2 permission can now execute: local new branches,
version/origin-binding updates, commits and annotated tags, frozen/offline primary
and compatible held-fallback artifacts plus their manifest. Fresh protected output:
`/tmp/opencode/live-readiness-g6-2-rc2-67ex6gsu/`. The owner acceptance is retained in
`evidence/g6-2-owner-acceptance.json`; no new live probe is performed by the agent.
rc.1 tags/artifacts remain immutable. No service, unit, operational state/config,
company GitLab, remote push or activation operation is authorized by this step.

### 2026-11-07 — local rc.2 primary and held fallback built

The approved local operation completed from clean committed/tagged source in both
repositories. Backend release commit `a78d438d5f9838f20a9f785eca63369235d07c53` and
frontend release commit `8395a0924f67b4860236cae3c34f88c8d57f33fd` are bound by
annotated `v1.0.0-rc.2` tags, exact approved origins, primary/fallback artifacts
and an immutable manifest. No tag was repointed and nothing was pushed.

Fresh checks: 43 guarded backend cases, 98 guarded frontend cases, lint/typecheck,
offline lock/contract validation and paired artifact checks passed. Extracted
wheel checks (no installation/listener) prove held startup over owned fake state,
zero execution adapters and packaged fallback refusal of owner enablement. Full
identities, hashes and scope limits are in
[the rc.2 evidence ledger](live-readiness-g6-2-evidence.md).

G6.2 is ready for G6.3 under the owner's accepted configuration-evidence scope.
No more device evidence is requested here. G6.3 native/browser qualification,
G6.6 unit/config/state maintenance, company GitLab access and activation remain
separate gates; no operational service start or deployment occurred.
