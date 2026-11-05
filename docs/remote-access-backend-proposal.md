# Private remote dashboard: backend change proposal

**Status: proposal, not implementation or rollout approval.** Prepared 2026-11-02
from the frontend's [requirements handoff](../../gitlab-autofix-frontend/docs/remote-access-plan.md).
The company GitLab hold remains in force. Services stay stopped/disabled; no
repair agents, test listeners, migrations, account changes or ingress changes
are authorized by this document. See the [readiness checklist](go-live-readiness.md).

Executable work breakdown (still planning-only): [backend implementation plan](remote-dashboard-implementation-plan.md)
and [frontend implementation plan](../../gitlab-autofix-frontend/docs/remote-dashboard-implementation-plan.md).

## Confirmed scope

- Two individually identifiable, individually revocable Dashboard Operators:
  the owner and one trusted invitee. Both have the existing controls and can
  read all dashboard data, including confidential logs and screenshots.
- No shared password, viewer role, per-project isolation, signup, invitee shell
  access or access to unrelated host services.
- Reuse the Windows/WSL host and existing tailnet. No new paid hosting or domain.
- Preserve the public webhook URL and Windows Funnel 443 -> webhook 5000 route.
  Never expose monitoring through that public route.
- Keep one automation Runtime, existing budgets/claims/history and control guards.
  Network or dashboard readiness never authorizes general automation.

## Selected identity and open transport choices

**Identity selected by the owner: individual dashboard accounts.** This reuses
the password/session interface and gives explicit application revocation without
making forwarded identity headers an authentication dependency. Verified tailnet
identity is not the selected application authentication method.

The owner has accepted private HTTPS on a hostname distinct from the public
Funnel hostname as the security direction. It is not a requirement imposed by
Tailscale or an approved implementation topology. A different hostname does not
mean another physical machine, a purchased domain or a required second WSL daemon.

The owner's existing Mac SSH local forward binds `127.0.0.1:5173` on the Mac
and forwards to the remote host's loopback 5173. It does not conflict with this
direction and does not require SSH settings to be reverted. Keep it owner-only;
the invitee path remains Tailscale plus the person's dashboard account.

The intended invitee workflow is simply: install Tailscale, join the owner's
tailnet with permitted dashboard connectivity, and sign in with an individually
provisioned dashboard account. The remaining work is one-time host/application
configuration: expose the loopback dashboard privately, permit its exact browser
origin and restrict the endpoint without granting unrelated host access. Installing
the client alone does not expose a localhost-only application on the host.

| Decision | Recommendation / remaining question |
| --- | --- |
| Identity | **Selected:** individual dashboard accounts; owner-only local account administration. Administrative commands/recovery details still need design. |
| Private hostname | Distinct private HTTPS hostname; the mechanism, exact origin and client/plan support remain unverified. |
| Network access | Only selected people/devices -> dashboard endpoint. Inspect effective policy, including existing broad grants, before changing it. |
| Startup | Manual initially. No automatic frontend/backend startup or reboot changes during this hold. |
| Session compatibility | Preserve attributable existing-owner sessions and retries. Explicitly resolve ambiguous legacy bindings before migration. |

### Transport facts that constrain the choice

1. Serve is tailnet-private; Funnel is public. On a device, ordinary Serve and
   Funnel cannot share a port: the most recent configuration determines whether
   that port is private or public. Do not experiment on the existing 443 route
   ([Serve](https://tailscale.com/docs/features/tailscale-serve)).
2. A private 8443 endpoint on the same hostname does **not** isolate cookies
   from public 443. Cookies are not port-scoped; changing the cookie name or
   Path is not a substitute for hostname isolation
   ([RFC 6265 §§4.1.2.4, 8.5](https://www.rfc-editor.org/rfc/rfc6265#section-8.5)).
3. Tailscale Services can provide a distinct service hostname. Current docs
   require client >=1.86, a tagged service host and administrative approval.
   Feasibility on the existing Windows node, plan eligibility, certificate
   handling and coexistence with Funnel are **not established**. Retagging that
   node can change existing network rights; do not do it without review
   ([Services](https://tailscale.com/docs/features/tailscale-services)).
4. Do not default to installing another Tailscale daemon inside WSL. Official
   guidance warns that simultaneous Windows/WSL clients can break nested
   encrypted traffic and recommends the Windows client only
   ([WSL guidance](https://tailscale.com/docs/install/windows/wsl2)).
5. A distinct ingress/node or userspace design remains an alternative to assess,
   not an approved extra process. Do not offer conventional SSH forwarding as
   a shortcut to granting invitees operating-system access.
6. HTTPS certificate names appear in certificate-transparency records. Use a
   non-sensitive hostname; private reachability does not make its name secret
   ([HTTPS certificates](https://tailscale.com/docs/how-to/set-up-https-certificates)).

No ingress command or example policy here is authorization to apply it. The
existing effective tailnet policy and Windows-to-WSL reachability remain unknown.

## Observed code gaps

| Current implementation | Required change |
| --- | --- |
| [`src/autofix/monitoring_storage.py`](../src/autofix/monitoring_storage.py): singleton account and login-throttle tables | Versioned multi-account migration and scoped throttling. |
| [`src/autofix/browser_auth.py`](../src/autofix/browser_auth.py): provision refuses a second account; password reset revokes all sessions | Per-account disable/reset/revoke, with current authorization checked on every operational request. |
| [`src/autofix/config.py`](../src/autofix/config.py) and [`src/autofix/monitoring_app.py`](../src/autofix/monitoring_app.py): loopback HTTP origins only; cookie explicitly non-Secure | Explicit local/private-HTTPS origin and cookie policy, without blanket forwarded-header trust. |
| [`src/autofix/controls.py`](../src/autofix/controls.py): durable request lookup uses only the global key hash; fingerprint omits actor | Durable principal ownership, including authorization before historical replay. |
| [`src/autofix/store.py`](../src/autofix/store.py): offline additive migration/backup mechanism | Use that mechanism; preserve operational records and original account identity. |
| Frontend [`src/main.tsx`](../../gitlab-autofix-frontend/src/main.tsx) and [`src/controls/controller.ts`](../../gitlab-autofix-frontend/src/controls/controller.ts): exact localhost origin; controller survives relogin without principal ownership | Explicit approved origins and principal-bound intents/response handling. |

These observations come from the current source, not from a newly running deployment.

## Backend work packages

### 1. Deep authentication module and individual revocation

Keep session verification, credential verification, account enablement and
revocation behind the authentication module's small interface. Callers should
receive a verified principal/session proof, not interpret usernames or headers.
Do not introduce interchangeable identity adapters until the identity choice is approved.

For the selected account option:

- Add accounts with stable opaque IDs, unique bounded usernames, existing scrypt
  hashes, credential/revocation generation and enabled state. Both accounts are
  operators; application grants do not come from tailnet membership alone.
- Add owner-only local CLI listing, creation, password reset, disable and session
  revocation. Command names and compatibility behavior need design before release;
  no new HTTP signup/recovery/account-management routes are proposed.
- Reset/disable A invalidates A's sessions, not B's. Logout affects one session.
  Reads, evidence downloads, new effects and historical replays require current
  authorization. Revocation does not cancel already admitted work or erase history.
- Recheck account/session authorization in the same SQLite transaction that
  admits/replays a control, closing a revoke-versus-effect race after HTTP admission.
- Retain opaque cookies, in-memory CSRF, rotation on login and no idle/absolute
  session timeout. Scope throttling by account plus a bounded ingress backstop;
  avoid making one person's mistakes lock out the other or exposing account existence.

Do not use Serve identity headers to authenticate under the selected account
design. They could support a future, separately approved design, but direct
callers can forge them if the backend is reachable; they are absent for tagged
clients and Funnel traffic. Ignore them as application authority here
([identity headers](https://tailscale.com/docs/features/tailscale-serve#identity-headers)).

### 2. Explicit private-HTTPS request policy

- Retain local-only mode as the default. A proposed private mode must name one
  approved external HTTPS origin, trusted ingress and dedicated loopback upstream.
  Configuration names below are design concepts, not implemented settings.
- Match authority and Origin against that configured origin, retaining mutation
  Origin/CSRF checks, no-store, inert evidence and request-size limits. Browser
  requests remain relative and same-origin: no wildcard origins or CORS workaround.
- Do not derive trust from arbitrary `Forwarded`, `X-Forwarded-*`, Host or identity
  headers. TLS termination over local HTTP needs explicit ingress/audience policy,
  not unconditional `ProxyFix` or rewriting the browser's Origin to localhost.
- HTTPS cookies must be Secure, HttpOnly, Strict and host-only, with the existing
  `/api/v1` scope and no Domain widening. Issuance and deletion must use matching
  attributes. Bind sessions to their approved origin/audience; do not silently
  reuse a local-HTTP session as a remote session. Specify legacy local-audience
  migration explicitly.
- Public webhook 5000 still has no monitoring, assets or authentication routes.
  A private gateway must never route `/api` to 5000. Reject static-file traversal
  and serve only an identified production bundle, never a development server.

### 3. Principal-owned durable retries

The controls module should own actor verification, idempotency and transactional
effects for both HTTP and CLI callers. Audit-view retention must not own replay authority.

- Persist the verified principal kind/ID with each durable request binding,
  independently of `operator_actions`. Never accept caller-supplied actor identity.
- Keep keys globally reserved initially: same principal + same intent replays;
  different intent conflicts; another principal using that key is refused without
  an effect or pretending to be its owner. This avoids changing a historical key
  into a second effect during namespace migration.
- Authenticate/authorize before replay, then preserve replay-before-busy-guard
  behavior for the rightful actor. Re-login under the same principal can retry with
  fresh CSRF. Disabled/revoked principals cannot replay.
- Preserve applied, refused and interrupted historical results; pending requests
  are never resumed automatically. Do not add actor identity only to a fingerprint
  and treat mismatches as permission to create fresh work.
- Preserve separate CLI principal identity. A later per-principal key namespace
  would require a separate compatibility decision, not a silent change here.

### 4. Real migration, conservative legacy attribution

Use the stopped-service lock, private SQLite backup and transactional/versioned
migration in `store.py`; changing `CREATE TABLE IF NOT EXISTS` is insufficient.

- Preserve the existing account UUID, password hash and applicable sessions.
  Copy principal ownership from trustworthy retained action records where present.
- Retention can delete the action view while retaining a request whose response
  contains no actor. Do not invent an owner for such a binding. Preserve its key,
  response and effect tombstone; block re-execution and treat its replay attribution
  as an explicit migration/owner decision. Do not promise complete legacy replay
  compatibility until this inventory and decision are complete.
- Keep budgets, Pipeline Claims, jobs, issue delivery bindings, reports, attention
  and artifacts unchanged. Account revocation is not history deletion.
- Test upgrades from real schema-shaped fixtures, including expired action views,
  rollback and migration failure. Never run migrations on operational state during
  this hold. An old binary must refuse an incompatible upgraded schema; rollback
  cannot silently restore a backup over newer committed effects.

### 5. Audit and contract/frontend coordination

- Preserve original action actor IDs/labels; record a replaying principal separately
  if needed. Add bounded, redacted authentication/revocation audit metadata.
  Decide confidential read/download auditing and retention explicitly; do not claim
  the existing action feed is a comprehensive access log.
- Keep current resource/control payloads. Update OpenAPI's single-operator/local
  assumptions, errors and cookie/security declarations; prefer preserving session
  DTO shape with stable `operator.id`. Confirm CLI compatibility before changing it.
- Frontend accepts only configured origins and keeps same-origin fetch. Bind each
  intent and in-flight control response to its principal/generation. Same-person
  relogin may preserve uncertainty; a different person cannot inherit or replay
  it. Clear old operational views, logs and blob URLs on identity change; explain
  that clearing a local intent does not undo a committed effect.
- Preserve the fixed login-cookie race protection. A TLS origin and two principals
  need new tests; the previous single-account local checks do not establish them.
- Decide production bundle serving separately. Prefer a narrowly scoped static
  adapter/gateway and the existing monitoring module, not another worker Runtime
  or a production dependency on Vite development/preview.

## Test and implementation order after design approval

1. Specify actor/replay invariants and migration compatibility using temporary
   SQLite, direct module calls and Flask test clients; no listener is necessary.
2. Implement accounts/revocation and durable actor ownership together. Prove A/B
   identity, wrong-actor retry refusal, revoke races, same-actor re-login, legacy
   tombstones and unchanged shared resource-busy guards.
3. Implement request-policy and frontend principal isolation after origin/ingress
   selection. Negative tests cover spoofed Host, forwarded and identity headers,
   cross-origin changes, non-Secure remote cookies and wrong session audience.
4. Only after the hold is lifted and test listeners are explicitly authorized,
   run a private-HTTPS browser lane: two operators, reload, stale/recovery,
   password reset/disable, actor switches, confidential artifacts and safe retries.
   Retest public/private route isolation and unchanged public webhooks separately.
5. Rehearse migration/rollback on a private copy, validate effective tailnet grants
   and Windows/WSL reachability, then request separate rollout approval. Remote
   dashboard readiness and a coding pilot remain independent gates.

Broad tailnet grants are additive; adding a narrow dashboard rule does not cancel
an existing allow-all rule. No invitee should gain TCP 22, 5000/5001, PostgreSQL,
Tailscale administration or unrelated host access merely through this rollout
([grants example and warning](https://tailscale.com/docs/solutions/host-private-server-docker)).

## Approval packet needed next

- Individual dashboard accounts are selected; approve the detailed local
  administration/recovery and migration design before implementation.
- Choose/verify the distinct private hostname mechanism without altering Funnel;
  agree exact origin, production frontend serving and local-mode compatibility.
- Name the two approved people and administrative revocation workflow privately.
- Approve migration behavior for existing sessions and unattributable legacy keys.
- Approve access-audit scope/retention and eventual maintenance/rollback procedure.

No host names, credentials, private GitLab findings or access-policy membership
lists should be added to this proposal. Documentation was checked directly against
the linked first-party sources; no research/repair agent or host service was started.
