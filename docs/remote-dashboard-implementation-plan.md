# Private dashboard implementation plan — backend

**Status: B1–B5 core source preparation implemented offline; not authorized to run or deploy.** 2026-11-02.
The company GitLab hold and stopped/disabled service state remain in force.
The owner's subsequent backend implementation request authorized source changes
and the agreed temporary-SQLite/public-authentication/CLI/control/test-client seams.
It did not authorize agents, listeners, operational migration/accounts, ingress,
publication or restart. The subsequent frontend-handoff execution request and explicit
choice authorized B5 source/offline implementation. B0 release/audit and B6–B7 remain open.

Companion: [frontend plan](../../gitlab-autofix-frontend/docs/remote-dashboard-implementation-plan.md).
Design rationale/sources: [backend proposal](remote-access-backend-proposal.md).
Activation gates: [readiness checklist](go-live-readiness.md).
Implementation and offline evidence: [backend status](backend-implementation-status.md).

## Source implementation record

- **B1:** monitoring schema v2, private backup/lock, frozen-v1 preservation and
  atomic failure rollback fixtures; stable owner/hash/local-session preservation;
  durable principal ownership and safe migration ownership counts. Unattributable
  keys remain reserved and non-executable. Historical binaries are prohibited
  rollback targets; an operational rehearsal/release decision is still required.
- **B2 core:** individual accounts, equal controls/visibility, selected-account
  reset/disable/session revoke, safe account listing and account-scoped throttling.
  Every enabled account is validated before monitoring startup. Authentication/
  revocation event logging and confidential-read audit policy are still unfinished.
- **B3:** verified browser session proof and transactional reauthorization before
  replay/effect admission, including after dependency reads; global principal-owned
  keys, same-person re-login retries and wrong-principal audited refusals. Ownership
  survives action expiry and store reopen; shared guards/budgets are unchanged.
- **B4 policy:** optional exact private DNS HTTPS origin, explicit IPv4-loopback
  peer, original authority/Origin, Secure issuance/deletion and separate audiences.
  Tests use placeholder origins, not an approved hostname or proof of TLS/tailnet ingress.
- **B5 source:** selected one optional loopback 5173 dashboard adapter sharing the
  existing monitoring application/Runtime. Identified format-1 bundle, contract/origin/
  asset integrity, file/route/CSP isolation and constructor preflight tests pass offline.
  Both contract copies/types now agree. Native listener/browser lifecycle and B6–B7 rollout
  remain unrun. See [handoff execution](frontend-handoff-execution.md).

The agreed listener-free selection passes **281 tests, 2 deselected**. See the status
record for the exact command and limits. Existing frontend F0–F4 work was preserved;
approved contract/origin synchronization and its guarded 99-test/compiler lane pass.

## Decisions and preserved behavior

- Individual dashboard accounts are selected. Owner and trusted invitee have
  the same existing Operator Actions and visibility, not a viewer/admin UI split.
- Invitee setup: join the existing tailnet, receive a dashboard account, open
  the private URL. No SSH account, host filesystem or Tailscale administration.
- A private HTTPS hostname distinct from the public webhook hostname is the
  agreed security direction. Exact hostname, ingress mechanism and network
  policy remain unselected and unverified.
- Keep the existing Windows Tailscale client. No second WSL daemon is required
  or approved. Do not retag the host or modify Funnel to discover a solution.
- The owner's Mac loopback SSH forward may remain. It is an owner-only local
  origin, not the invitee transport. No SSH settings need reverting for this plan.
- Preserve public Funnel 443 -> webhook 5000, one automation Runtime, local-only
  defaults, no session timeouts, budgets, Pipeline Claims and all existing history.
- Existing source fixes remain prerequisites; planning does not deploy them.

## Work breakdown and dependency order

| ID | Work | Depends on | Completion evidence |
| --- | --- | --- | --- |
| B0 | Freeze shared contract and release compatibility | Owner approves design details | Reviewed contract/error/config matrix, migration policy and frontend agreement. |
| B1 | Versioned account/request migration | B0 | Temporary-SQLite upgrade/atomic-failure tests, backup and preservation inventory. |
| B2 | Accounts, sessions and revocation | B1 | Two-principal authentication and revoke-race tests without listeners. |
| B3 | Principal-owned controls/replays | B1–B2 | Original effect/results preserved; wrong-principal and concurrent retry tests. |
| B4 | Local/private-HTTPS request policy | B0 and approved ingress/origin | Exact-origin/audience/cookie tests and negative spoofing tests. |
| B5 | Identified production frontend serving | B4 and hosting decision | Static-route isolation, traversal, bundle identity and lifecycle tests. |
| B6 | Coordinated browser/migration verification | B1–B5, frontend F1–F4, owner permits test processes | Two-account/private-HTTPS evidence with no GitLab or coding agent. |
| B7 | Operational migration/ingress handoff | B6 and separate rollout approval | Private backup, approved access policy, rollback and reachability records. |

B1–B5 core behavior has been developed at the approved offline seams; company GitLab
or a live ingress was not needed. Placeholder private origins are test-only, and
deployment configuration remains blocked.

### B0 — shared contract

Files: `docs/v2-monitoring-openapi.json`, `docs/monitoring-setup.md`,
`src/autofix/config.py`, `src/autofix/cli.py`; synchronize the frontend contract copy.

- Preserve `/api/v1`, relative browser requests, session/login/logout DTO shape,
  stable opaque `operator.id`, existing control payloads and structured errors.
- No new HTTP account-administration/signup/recovery endpoints. Local OS-owner
  CLI account administration is separate from both operators' equal dashboard rights.
- Prepared local operations: `account-list`, `account-create --username`,
  `password-reset --username`, `account-disable --username` and
  `session-revoke --username`. Password reset without a username is compatible only
  when exactly one account exists; otherwise the CLI refuses before prompting.
  The authentication module uses `account_required` for the ambiguous subject.
- Disabled/invalid sessions use the existing authentication-required semantics.
  Define one safe structured wrong-principal idempotency conflict with no original
  credential/key disclosure. Do not rely on frontend checks for authorization.
- Username matching remains exact/case-sensitive, without new trimming or case folding
  of retained identities. Final account privacy/audit retention agreement remains open.
- Source supports a `local` audience and optional `MONITORING_PRIVATE_ORIGIN` HTTPS
  audience/cookie policy. The setting is empty by default and operational configuration
  remains unapproved. Contract copies/generated types and format-1 build policy are
  synchronized; versioned release and real-ingress agreement remain required.

### B1 — real, preservation-first migration

Files: `src/autofix/monitoring_storage.py`, `src/autofix/store.py`,
`tests/test_monitoring_storage.py`, `tests/test_monitoring_retention.py`.

- Replace the singleton account model with stable-ID accounts containing username,
  password hash, enabled state and credential/session generation. Preserve owner UUID
  and existing password hash; migrate attributable sessions to their local audience.
- Add principal kind/ID to durable request ownership, independently of the prunable
  action view. Preserve the global key reservation and historical response/status.
- Use the existing service lock, mode-600 SQLite backup and transactional/versioned
  migration. Never run it on operational state during this hold.
- Attribute legacy requests only from trustworthy retained actor records. Preserve
  unattributable keys as non-executable tombstones; report counts for an explicit
  owner compatibility decision before cutover. Never turn an old key into new work.
- Assert exact preservation of jobs, reports, attempts, claims, action results,
  issue-delivery bindings, receipts, attention and artifact metadata.
- Define the rollback release before migration. Arbitrary old binaries do not have
  future-schema awareness: add/test a supported-version refusal guard in the
  supported pre-migration release, or prohibit that binary as a rollback target.
  Do not restore a backup over effects committed after it was created.

### B2 — authentication module

Files: `src/autofix/browser_auth.py`, `src/autofix/monitoring_app.py`,
`src/autofix/cli.py`, `tests/test_monitoring_auth.py`.

- Keep credential/session verification and revocation inside the authentication
  module's interface. Return a verified principal/session proof, not a caller actor dict.
- Each account gets distinct scrypt credentials and server-backed session ownership.
  Reset/disable A invalidates A, not B; logout revokes only its session.
- Recheck enabled state and generation for every operational read/download, and
  inside each control transaction. Account revocation does not cancel admitted jobs.
- Preserve CSRF/cookie rotation, opaque HttpOnly cookies and no idle/absolute timeout.
  Reject stale/duplicate cookies, malformed credential input and invalid sessions safely.
- Scope login throttling so account A cannot casually lock out B; retain a bounded
  global ingress backstop and generic credential errors. Do not trust arbitrary client IP headers.
- Ignore Tailscale identity headers as application authentication. Tailnet access
  and dashboard login are separate requirements under the selected design.
- Log bounded authentication/revocation metadata, never credentials, CSRF or raw cookies.
  Decide confidential-read auditing explicitly rather than claiming complete audit coverage.

### B3 — controls module

Files: `src/autofix/controls.py`, `src/autofix/monitoring_types.py`,
`tests/test_operator_controls.py`, `tests/test_monitoring_controls_http.py`.

- Authenticate and reauthorize before both replay and new effects, atomically with
  effect admission. A revoke winning the transaction race blocks the request.
- Same principal/key/intent returns its historical result before current busy guards,
  without selecting another pipeline or repeating an effect.
- Same key with another principal is refused and audited. Keep keys globally reserved
  for this migration; no implicit per-principal namespace that duplicates old work.
- Keep verified local-CLI principal kind/ID distinct from dashboard accounts.
- Interrupted/pending requests never resume automatically. Action expiry never removes
  request ownership, fingerprints or committed effect/result bindings.
- Preserve resource-busy, terminal cancel, budget reset and first-acknowledgment rules.
  Both operators share these guards and budgets; there is no new override or bulk action.

### B4 — request policy

Files: `src/autofix/config.py`, `src/autofix/monitoring_app.py`,
`tests/test_monitoring_auth.py`, `tests/test_serving.py`.

- Local mode stays loopback HTTP and supports the owner's localhost SSH-forward origin.
  Private mode requires an approved exact HTTPS origin and trusted loopback ingress.
- Preserve original authority/Origin. Resolve allowed audience from configured policy,
  not arbitrary forwarded headers; test TLS termination over a local HTTP upstream.
- Private cookies are Secure, HttpOnly, Strict, host-only and scoped to `/api/v1`.
  Issuance/deletion use matching attributes; local and private audiences cannot borrow sessions.
- Retain strict mutation Origin/CSRF validation, fetch-site defenses, no-store and
  safe evidence/error handling. No wildcard origin, broad CORS or Domain rewrite.
- Fail startup before workers if private configuration is incomplete or listener/bundle
  validation fails. Private configuration must not weaken the public webhook application.

### B5 — production frontend hosting

Files: `src/autofix/serving.py`, a small static/dashboard adapter if selected,
`tests/test_serving.py`, frontend build configuration.

Owner-selected for source/offline implementation: one process's private loopback dashboard listener
on 5173 serves an identified production bundle and dispatches `/api/v1` through
the existing monitoring application. The API-only 5001 listener and public webhook
5000 remain separate. It shares one Runtime/store; no second worker pool or Vite
development/preview process is required for production. Keep the optional local
listener compatible with the owner's existing SSH forward.

- This serving choice was explicitly approved before B5 coding. No extra daemon,
  actual binding, production deployment or ingress activation was authorized.
- Serve only GET/HEAD for known assets and safe SPA routes; no directory listings,
  path traversal, arbitrary state/workspace files, source maps/secrets or fixture bundle.
- API authentication/errors never fall back to SPA HTML. API CSP/no-store protections
  remain intact; use a separately scoped restrictive page CSP that permits the actual
  compiled frontend instead of applying API `default-src 'none'` to its HTML.
- Expose no dashboard assets/API on webhook 5000. Bind all required listeners before
  workers and retain existing coordinated admission/shutdown/ownership semantics.
- No hardcoded production hostname is committed. The public frontend configuration
  must contain only approved origins/build identity, never accounts or backend credentials.

## Shared acceptance cases

| Case | Required observation |
| --- | --- |
| A1 | A and B have distinct stable IDs/credentials but identical dashboard capabilities. |
| A2 | Reset/disable A rejects A's reads, downloads, replays and new effects; B stays usable. |
| A3 | Revocation during password verification/control admission cannot commit stale authority. |
| R1 | Same-person re-login changes CSRF, not intent/key/effect identity. |
| R2 | B cannot replay or inherit A's key/intent; no second effect/job occurs. The refusal is separately audited without changing A's action ownership. |
| R3 | Actor ownership survives action retention, restart and migration. Ambiguous legacy keys never execute again. |
| O1 | Approved local/private origins succeed; spoofed authority/forwarded/identity headers and wrong audiences fail. |
| O2 | Real HTTPS produces correctly scoped Secure cookies and protects against the fixed late-cookie login race. |
| S1 | Webhook routes/URL unchanged; dashboard never reachable through public app 5000/Funnel. |
| U1 | Account switches invalidate obsolete responses, controls, logs and blob URLs; no automatic control retry. |
| U2 | Serial polling, five-second stale display, recovery and incremental logs retain current behavior. |
| M1 | Upgrade/rollback fixtures preserve existing owner identity and every durable operational binding. |

Use in-process fixtures/test clients first. Real listeners, HTTPS browser tests,
PostgreSQL capabilities and operational rehearsals stay deferred until individually
authorized. Do not run the existing full-suite commands blindly during the hold.

## Before the owner can authorize rollout

- [x] Approve the single-Runtime B5 source serving design and its offline seams.
- [ ] Finalize B0 release/audit and operational legacy-key compatibility acceptance.
- [ ] Verify a distinct private hostname mechanism on the existing Windows client,
      without Funnel changes, unsafe retagging or a second WSL daemon.
- [ ] Approve exact origin, effective tailnet grants, two people and owner recovery privately.
- [ ] Backend/frontend contract and source changes are versioned and reproducibly built.
- [ ] Offline cases pass; owner then explicitly permits isolated listener/browser verification.
- [ ] Migration/rollback and private reachability are rehearsed and reviewed.
- [ ] Company GitLab hold is lifted and the owner separately approves deployment/startup.

Remote access completion does not approve a repair pilot or general automation.
