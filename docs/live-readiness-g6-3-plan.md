# G6.3 — isolated native/HTTPS/browser qualification

**2026-11-07. Exact fixture scope approved; actual Safari method selected.**

G6.2 rc.2 is accepted for this next gate. Readiness/activation and the company
GitLab hold stay separate. Immutable rc.1/rc.2 tags and artifacts are untouched.

## Owner-approved scope

- Fresh protected disposable state, two synthetic dashboard accounts, owned
  example jobs/logs/artifacts; no operational `.env`, SQLite, account, queue or
  installed-unit changes.
- One isolated **rc.2 Runtime in Automation Hold**, using real
  `HTTPServing.for_runtime`/Waitress and the packaged backend-adapter bundle.
  Exact listeners: `127.0.0.1:5000`, `:5001`, `:5173`. Native checks are sequential;
  browser checks are serial. Stop on non-owned occupied ports or failed prerequisites.
- Use existing Service/Funnel only; the Funnel may briefly point to the held
  synthetic receiver. No ACL/ingress/firewall/trusted-peer change, service-unit
  start, company GitLab/LLM/agent/PG contact, push or activation.
- Temporary-account login/switch/revocation/recovery, CSP/cookie/audience/CSRF,
  lifecycle/bind/drain/restart and stale/log/blob/late-response cases over the real
  adapter, with fake dependencies and no execution adapters allowed to construct.
- Mobile geometry/targets and foreground refresh observation; polling versus
  webhook/manual refresh remains a decision, not an approved implementation.
- Owner Mac and invitee iPhone use the real private HTTPS Service for real
  two-person/browser checks. Local Chromium/WebKit results alone do not prove
  Windows/WSL peer/authority behavior or actual iOS Safari behavior.
- Existing pinned Chromium plus an approved download of Playwright **1.64.1**'s
  WebKit and required FFmpeg into a private directory. No npm/pnpm updates,
  global installs, sudo/apt or system-dependency changes were approved.

Protected qualification directory:
`/tmp/opencode/live-readiness-g6-3-rtmd_qqo/`.
`evidence/permission.json` records the exact approvals. The rc.2 wheel is extracted
into a fresh private inspection tree; it was not installed or deployed.

## Test seams and limits

The old `tests/test_serving.py` contains fake-Runtime/legacy-admission cases and
the existing frontend browser suite starts a Vite demo server and aborts real API
requests. Neither is substituted for qualification of held rc.2.

New owned qualification harnesses must use these actual public boundaries:

| Seam | Required observation |
| --- | --- |
| Packaged `Runtime` + `HTTPServing.for_runtime` over owned v3 state | Three real listeners, held/no-outbound/no-work startup, bind rollback, request drain, ownership release and held restart |
| Native HTTP and real Service HTTPS | Separate receiver/API/dashboard applications; original Host/Origin and observed IPv4-loopback peer; auth/audit/control-refusal behavior |
| Browser contexts + two disposable identities | Real cookies/CSP/CSRF, switching/revocation/recovery and data/log/blob/late-response fencing |
| iPhone 14 Pro Safari and supporting mobile browser lane | Usability, text sizing/targets/safe areas, route navigation and observed refresh behavior |

Keep credentials/cookies/raw captures protected; repository notes carry sanitized
results only. Never initialize operational state, enable automation, launch a real
worker/model, reuse another process/profile or stop an unowned process. Cleanup
applies only to explicitly owned qualification resources; retained evidence is
not deleted. Any product-source fix requires a new release identity, not repointing
rc.2.

## Prerequisite result — WebKit cannot launch

The official, version-matched WebKit/FFmpeg download completed. A blank-page
browser capability check then failed **before fixture Runtime/listeners were
started**: this WSL host lacks GTK4, GStreamer, libevent/opus and other browser
runtime libraries. `install-deps --dry-run webkit` identifies **195 missing
packages including transitive dependencies**. The dry run changed no system
packages; no sudo/apt installation was performed.

Raw results:

- `evidence/webkit-download.log`
- `evidence/browser-capability-preflight.log`
- `evidence/webkit-system-deps-dry-run.log`

G6.3 is **blocked on the explicit browser-capability decision**. The existing
permission required stopping and returning this decision if host libraries were
missing. No native serving, account provisioning, qualification browser session,
production operation or activation has proceeded. A Chromium-only run is not
silently reported as WebKit/iOS qualification.

Possible next permissions: approve the reviewed WSL browser-system dependency
installation, or explicitly replace supporting Linux WebKit automation with
existing Chromium plus actual Mac/iPhone Safari checks. The latter preserves all
mandatory native/security/mobile cases and records the unavailable Linux engine;
neither choice waives final Live Readiness evidence or permits activation.

## Owner decision — use actual Safari, no WSL package installation

The owner selected **Real Safari**: use installed Chromium for automated checks
and actual Mac/iPhone Safari for Apple-browser cases instead of supporting Linux
WebKit automation. This is an explicit method change, not a WebKit pass or a
waiver of any mandatory native/security/mobile case. Those cases remain open until
covered. No WSL library installation is authorized or performed.

Permission is retained in `evidence/browser-method-permission.json`. The downloaded
WebKit capability failure remains recorded; its protected files/caches are retained.
Proceed only after Chromium and the exact three ports pass prerequisite checks;
the production service, accounts/state and rc.2 artifacts remain untouched.

## Current execution — native/local browser pass; operator HTTPS checks pending

- Chromium capability check passed; no WSL system libraries were installed.
- The exact three approved ports passed bind-only availability checks.
- Two disposable accounts and three explicitly synthetic historical jobs were
  prepared only under the protected fixture directory. A first attempt using
  held admission/claim was correctly refused; preparation resumed without
  resetting the existing temporary accounts, using explicit synthetic seeding.
- **Six native checks passed** on the real packaged Runtime/Waitress path:
  three-listener separation/held startup, authenticated held refusal/wrong Origin,
  shutdown release, held restart/history preservation, admitted-request drain
  retaining ownership, and owned API-port bind-failure rollback. A harness-only
  non-reuse rebind probe initially encountered TCP TIME_WAIT; normal server
  `SO_REUSEADDR` semantics and actual restart verified no leaked listener.
- **Four local Chromium viewport cases passed** (1440×1000, 393×852, 320×568,
  852×393), covering real backend login/switch, held controls, navigation/layout,
  mobile form text/tab targets, real local cookie properties and selected-account
  revocation/disable/recovery. No external page request or page error occurred.
  These are not real TLS or Safari passes.

Raw local results are retained in `evidence/native-checks.json` and
`evidence/browser-local-checks.json`. The real adapter ran as an **owned, temporary
held fixture**, not the installed service, for the authorized operator Mac/iPhone
HTTPS window. The first window closed normally; the owner explicitly requested
reopening, and the second window subsequently closed normally. A third window is
now serving after the owner's explicit request on 2026-11-08. The harness has a
one-hour watchdog and private stop request.

Current fixture usernames are `g63-owner` and `g63-invitee`. Their disposable
passwords live only in protected `fixture/credentials.json`; read/share them
privately through the existing trusted owner channel, never repository notes or
chat. Do not use production dashboard credentials.

Open the actual Service root (not `/healthz`) in owner-Mac Safari and invitee-iPhone
Safari, with each person's own Tailscale identity. Confirm sign-in, expected
synthetic data, held/refused controls, navigation and foreground refresh behavior;
leave both temporary sessions available for the scoped revocation/recovery cases.
The server records only sanitized original Host/Origin/IPv4 peer and cookie
attribute metadata, not cookie values, bodies, passwords or CSRF tokens.

**G6.3 is not complete.** Real Service/Windows-WSL authority and TLS-cookie behavior,
two-principal actual Safari/device lifecycle, log/blob/late-response cases and
the mobile refresh decision remain to be covered. No final readiness, native
Apple-browser pass, company-hold lift, production serving or activation is claimed.

## Fixture window closed normally

The owned fixture process exited with status 0. Its stop record confirms closed
listeners; normal server-semantics rebind probes confirmed ports 5000/5001/5173
released without starting a new listener. No operator Safari result has been
reported, and no request/cookie-attribute variant for the exact private Service
authority was captured during this window. Do not count the HTTPS/device cases
as passed or infer that the private route was exercised.

The fixture accounts, their latest credentials, synthetic history and protected
evidence are retained for continuation; no earlier state is restored over auth/
audit effects. Closure is recorded in `evidence/fixture-window-closure.json`.
No automatic reopening or production-service start was performed. Reopen only
the owned held fixture when the operators are ready; G6.3 remains incomplete.

## Second fixture window — explicitly reopened by the owner

The owner requested reopening the temporary fixture. Exact-port preflight passed;
the same two enabled disposable accounts, latest passwords and three synthetic
jobs were preserved without reset or restoring old effects. Only the owned rc.2
fixture restarted, held, with a fresh Runtime identity and a one-hour watchdog.
The local adapter returns HTTP 200 with the exact released build ID. This is not
an operator Service/HTTPS/Safari pass; those observations remain pending.

The request and result are retained in protected `evidence/reopen-request-2.json`
and `evidence/reopened-window-2.json`. No installed-service start, production
state/config/unit change, system-package installation or activation occurred.

## Website accepted for now; security/lifecycle continuation

The owner reports checking the website and considers it good for now. Record that
as current UI acceptance, not as a blanket security or two-device pass. No UI,
polling, webhook, release-source or deployment change was requested or performed.

Captured actual Service requests show the exact configured Host and Origin with
observed peer `127.0.0.1`. Private bootstrap/login responses emit **Secure,
HttpOnly, SameSite=Strict, host-only** cookie attributes. Cookie values, passwords
and CSRF tokens are not logged. The private audit presently identifies only
`g63-owner`; an invitee private/Safari account case is not inferred.

Further local Chromium/native cases passed:

- Selected-account revocation preserves the independent owner's browser session.
- Real API log/JSON artifact reading, deliberate PNG consent and native blob-URL
  cleanup; delayed artifact data cannot cross logout/account switching.
- Stale connection pauses controls, retained data is labelled, and explicit online
  refresh recovers the view.
- A capturing synthetic log on the owned historical running job changes generation
  without joining stale bytes. Terminal logs intentionally stop at EOF until a
  new read; earlier harness attempts incorrectly assumed a finished job would
  continue polling. No product change or old-state restoration was made.
- During each real native login/logout transition, cookie-mutating session polling
  stays serialized; the authenticated/anonymous cookie-bound state remains current.

These **six lifecycle cases plus two authentication-transition cases** are local
Chromium observations, not actual Safari passes. Results are protected in
`evidence/browser-lifecycle-checks.json`, `evidence/auth-transition-checks.json`,
`evidence/private-transport-summary.json` and
`evidence/private-account-audit-summary.json`.

Automation-host direct private-Service/public-Funnel probes cannot connect from
this WSL network context. No DNS/Host/Origin alias, TLS bypass, proxy, ACL or route
change was attempted. Native public-listener separation already passed, but an
external Funnel observation is not falsely recorded as passed.

**G6.3 remains open** for the actual invitee private/iPhone Safari account/device
case and any still-uncovered private Safari lifecycle/public-ingress cases. The
owner's website acceptance does not lift the company hold or authorize G6.4,
production serving, migration/unit replacement, pushes or activation. Use the
already-approved operator check scope, without repeating intrusive Inspector/TCP
collection merely for presentation. The refresh implementation decision remains
explicit; current polling is unchanged.

## Second window closed; continuation retained

The second owned fixture window exited with status 0. Its stopped PID matches
that window's ready record, and normal rebind probes confirm ports 5000/5001/5173
released. No new listener or automatic reopen was started. Closure is retained in
protected `evidence/fixture-window-2-closure.json`.

Current temporary state/credentials and all pass/failure records are retained,
not reset or restored. The final private audit still identifies only `g63-owner`;
the invitee actual private/Safari case remains open. Owner UI acceptance and
captured authority/cookie attributes are preserved as observations, not expanded
into unperformed two-person checks. Company GitLab, production serving, unit/
state maintenance, pushes and activation remain held.

## Third fixture window — 2026-11-08

The owner's request to "activate fixture" is interpreted as reopening only the
same owned G6.3 fixture **in Automation Hold**, not enabling General Automation
or starting production. Exact-port preflight passed, the same two enabled
temporary accounts/current passwords and three synthetic jobs were preserved,
and the real rc.2 adapter responds locally with HTTP 200 and its released build ID.

The third window has a fresh Runtime/PID and a one-hour watchdog. Protected
`evidence/reopen-request-3.json` and `evidence/reopened-window-3.json` retain the
request, scope and result. Actual operator/remaining G6.3 observations stay open.
No system/package/policy/operational configuration or state change, production
service start, company GitLab access or automation enablement occurred.

## Closeout — owner confirms invitee

The owner confirms the invitee's actual Safari/private check and asks to proceed.
Both disposable identities now have actual private-audience audit records. Seven
additional native public-receiver exclusions return 404. The owned final fixture
was stopped normally and all three ports released; latest auth/audit/history
effects and evidence are retained. See
[the G6.3 qualification ledger](live-readiness-g6-3-evidence.md) for the combined
case matrix and explicit evidence limits. G6.4 remains blocked on its own scoped
company-read permission; no GitLab request or activation was performed.
