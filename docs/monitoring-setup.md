# Local-by-default monitoring backend

The monitoring backend implements the 20 operations in
[the OpenAPI contract](v2-monitoring-openapi.json). It is **disabled by default**.
The dashboard frontend is a separate project. An optional validated production-bundle
adapter is prepared here; no remote dashboard ingress or activation is included.
Existing Funnel/webhook deployment remains unchanged.

**Current hold:** G1/G2 source evidence was accepted and the
[G3 source/offline seams](live-readiness-g3-spec.md) were approved, not operational
use. All setup/start/account commands below are future maintenance instructions,
not permission to execute them now. Store open is passive: incompatible/missing
state refuses rather than upgrading. See the [execution plan](live-readiness-execution-plan.md)
and [emergency/held recovery runbook](emergency-stop-recovery.md) for separate gates.

## Upgrade and account setup

After separate migration/startup approval, run these on the backend host with the service stopped:

```bash
sudo systemctl stop gitlab-autofix
uv sync --frozen
uv run autofix monitoring migrate
uv run autofix monitoring account-create --username operator
```

Account creation prompts twice for a new password (12–1024 characters), without
echoing it. There is no default password, password argument/environment variable,
signup, GitLab login or HTTP account-management route.

Monitoring schema v3 retains the v2 individual accounts/sessions and adds independent
security/access audit tables/indexes. Before an existing
database is upgraded, a mode-600 SQLite backup is written under `STATE_DIR/backups`.
Migration holds `service.lock` and refuses an active service. New installations need
no backup. Only explicit stopped-owner preparation upgrades state; ordinary Store/
Runtime construction and held startup never migrate or prune. Existing jobs,
reports, budgets and Pipeline Claims are preserved. Historical titles, phases,
receipt links and publication methods are not fabricated.

Review/edit your private `.env`:

```dotenv
MONITORING_ENABLED=true
MONITORING_PORT=5001
MONITORING_ORIGINS=http://localhost:5173,http://127.0.0.1:5173
```

Only under separate held-serving approval, start the identified service/release. One process
owns one automation Runtime and its separate HTTP applications. The webhook port remains
`HOST`/`PORT` (normally `127.0.0.1:5000`); monitoring binds **only `127.0.0.1`** on
its separate port. Missing/invalid account or origin configuration and bind failures
fail startup before serving begins. Every start enters Automation Hold, with no
queue claiming/recovery/execution or GitLab/LLM contact. Disabled monitoring needs no account
and opens no additional listener.

### Optional identified production dashboard — still not activated

The owner selected a production adapter in this same process. Setting
`MONITORING_FRONTEND_DIR` to an explicit approved release directory adds a loopback
dashboard listener on `MONITORING_DASHBOARD_PORT` (default 5173), distinct from webhook
5000 and API-only 5001. Empty directory configuration preserves API-only behavior.
Do not set operational values or start it during the hold.

The adapter directly dispatches `/api/v1` to the same monitoring application/store,
not through a second Runtime or Vite process. Before any bind/workers, it validates the
format-1 backend build, exact packaged contract fingerprint, build-ID recipe, configured
origins, file ownership and asset hashes. The default frontend declares both owner-local
origins above; they must both be explicitly permitted. A private build additionally
requires the exact approved `MONITORING_PRIVATE_ORIGIN` in its origin list.

Only known GET/HEAD assets/SPA routes and public `build-info.json` are served. Index
references must name verified assets. Symlinks, hardlinks, shared-writable files,
maps, traversal and arbitrary state/workspace files are refused. Validated bytes are
snapshotted: later file replacement is never served silently. Limits are 256 KiB
manifest, 8 MiB per asset, 32 MiB total assets and 512 inventory entries. Unlisted
files remain untouched and inaccessible. Paths are absolute or project-relative
without `..`; symlink-free Linux release directories are required.

Page CSP permits only the compiled self-hosted scripts/styles/API and blob PNG previews;
API no-store/default-src-none protections stay separate. All adapters share strict
authority/Origin/fetch-site checks; forwarded or Tailscale identity headers grant no login.
The source preserves the existing coordinated lifecycle, but actual three-listener,
browser and HTTPS verification was not performed. See [handoff execution](frontend-handoff-execution.md).

Do **not** forward port 5001 or the frontend proxy through Funnel, Serve, LAN/public
ingress or a remote dashboard tunnel. Do not add `/api` routes to the public webhook
upstream. Remote access/TLS setup is deferred.

### Password recovery

```bash
uv run autofix monitoring password-reset
```

With one account, the username can be omitted for compatibility. With several
accounts, select the subject explicitly:

```bash
uv run autofix monitoring account-list
uv run autofix monitoring account-create --username invitee
uv run autofix monitoring password-reset --username operator
uv run autofix monitoring session-revoke --username invitee
uv run autofix monitoring account-disable --username invitee
```

These are local OS-owner operations, not HTTP account-management routes. Creation
and reset prompt for passwords without echoing or accepting them as arguments.
Reset, disable and session revocation affect only the selected account; logout
affects only its current session. Neither operation cancels admitted work, clears
budgets or removes history. Disabled usernames/IDs remain reserved. A password
reset does not silently re-enable a disabled account.

Explicit recovery of a selected disabled identity is separate:

```text
autofix monitoring account-recover --username EXACT_DISABLED_USERNAME
```

The OS owner supplies a new password through two hidden matching prompts. Recovery
atomically re-enables the same ID/username, rotates password/version, revokes that
account's local/private sessions, clears only its account throttle and records typed
audit metadata. Failure/concurrent administration refuses without partial recovery;
other accounts, the global abuse backstop and admitted work remain unchanged.
An enabled account uses password reset. No HTTP/signup/recovery/admin route exists.

**Current hold:** do not run these commands on operational state yet. The multi-account
schema upgrade is real and requires a stopped service plus the normal private backup.
Retained legacy action actors are copied into durable request ownership; unattributable
legacy keys stay reserved and refuse replay with `idempotency_owner_unavailable`.
The migration CLI reports principal-owned and owner-unavailable counts, never keys.
Rehearse and review that inventory on an approved copy before operational cutover.
Arbitrary old binaries are not a supported rollback target for the upgraded account schema.

## Frontend proxy requirements

The separate frontend HTTP server must:

- Bind locally and proxy `/api` unchanged to `http://127.0.0.1:5001`, preserving paths
  and query strings. Do not strip `/api` or `/api/v1`.
- Preserve the browser's original **Host** and **Origin**, as well as Cookie,
  Set-Cookie, `X-CSRF-Token` and `Idempotency-Key`. Do not rewrite Host to the backend
  authority. Both Host (including port) and Origin must match the explicitly permitted
  frontend origin. No forwarded-header trust or CORS workaround is enabled.
- Keep all requests same-origin in the browser. A permitted second local origin is
  not permission for credentialed cross-origin requests.
- Treat titles, narratives, logs and native evidence as untrusted, confidential data.
  Render text as text, never active HTML. PNGs are confidential and are not guaranteed
  to have text/credential content redacted.

For the separate development frontend/proxy (not the production adapter), these
requirements remain unchanged. For direct local debugging, explicitly add `http://127.0.0.1:5001` to
`MONITORING_ORIGINS`. The browser then uses that same local origin for every request.
Origins must be exact local HTTP origins (`localhost`, `127.0.0.1` or `[::1]`), with
no path, wildcard, credentials or webhook-port origin. Frontend configuration is
not implemented in this repository.

## Browser flow and examples

The cookie is opaque, HttpOnly, host-only, SameSite=Strict and scoped to `/api/v1`.
It has no permanent-sign-in expiry. Server-backed sessions survive reloads and
backend restarts with **no idle or absolute timeout**. Browser closing may clear
the browser-session cookie. Cookie digests and scrypt password hashes live only in
the private operational store. Login throttling follows the exact account username
across bootstrap cookies, with a separate bounded global abuse backstop. One account's
ordinary failed attempts do not lock out another. No idle/absolute timeout was added.
Usernames are unique exact/case-sensitive strings; retained usernames are not normalized.
The account threshold is five attempts per minute; the global backstop is 100 attempts
per minute, with at most 1024 username-throttle records. Successful login clears only
that account's counter, not the global backstop.

## Private-origin backend preparation

The backend now has optional `MONITORING_PRIVATE_ORIGIN` policy support, empty by
default. It must be one canonical exact DNS HTTPS origin, without wildcard, IP address,
path, credentials, uppercase authority, explicit `:443` or zero-padded ports.
Do not set it to a guessed hostname or enable ingress during the hold.

For that configured authority, only the explicit IPv4 loopback peer is accepted.
The original browser HTTPS Origin must survive TLS termination over the local HTTP
upstream; arbitrary forwarded/identity headers do not establish authority. Private
cookies are Secure/HttpOnly/Strict/host-only and use a private-origin session audience.
Local owner/SSH-forward sessions retain their local audience and cannot be borrowed
for the private origin. Cookie deletion preserves the issuance attributes.

Request policy and the optional production adapter are source-prepared only. No
Tailscale configuration, certificate, actual private origin, live listener or HTTPS
browser proof is included. Host/public-Funnel reachability still needs its separately
approved deployment design and fresh verification.

### Illustrative browser calls

These are examples, not frontend implementation:

```javascript
const session = await fetch('/api/v1/auth/session', {
  credentials: 'same-origin', cache: 'no-store'
}).then(response => response.json());

// Username/password come from the human's login form, never source constants.
const login = await fetch('/api/v1/auth/login', {
  method: 'POST', credentials: 'same-origin',
  headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': session.csrf_token },
  body: JSON.stringify({ username, password })
}).then(response => response.json());

// Keep rotated CSRF material in memory. Never use local-storage access tokens.
const requestKey = crypto.randomUUID();
const response = await fetch('/api/v1/jobs', {
  method: 'POST', credentials: 'same-origin',
  headers: {
    'Content-Type': 'application/json',
    'X-CSRF-Token': login.csrf_token,
    'Idempotency-Key': requestKey
  },
  body: JSON.stringify({ project_id: 123, resource_type: 'issue', resource_iid: 45 })
});
// Reuse requestKey only when retrying this exact intent after a transport failure.
// Check response.ok; errors are structured and can contain a linked action_id.
```

Changes require Origin and session-bound CSRF credentials; login rotates session
identity and CSRF material. All operational reads require authentication. Only
anonymous `/auth/session` bootstrap is allowed without login and reveals no operational
data. JSON requests are limited to 16 KiB. Start/cancel/reset/acknowledge require an
`Idempotency-Key`; cancel/reset/acknowledge also require an empty JSON object `{}`.
Duplicate fields, non-finite numbers and invalid Unicode are rejected with `400`;
invalid field types return `422`, without reserving a control request or starting work.

Poll overview/active jobs about every two seconds and follow the linked action/job.
Normal connected status freshness is at most five seconds. Failed requests mean the
frontend's last snapshot is stale/disconnected, not current. Refresh the first history
page for new records. Pages default to 50, cap at 100, sort newest created/queued time
first and use filter-bound opaque cursors. UTC ranges include their start and exclude
their end. Receipt/action ranges use receipt/request time respectively.

For logs, default reads return the latest tail. Use `?position=beginning` without a
cursor to read from the start, then pass `cursor=next_cursor` for continuation. Each
read returns at most 64 KiB of UTF-8 redacted text. A very small byte limit unable to
fit a Unicode character is rejected. Capped capture is explicit; rotation/rewrite
returns `409 log_generation_changed`, requiring a new initial position. Display logs
are separate from private raw OpenCode logs: tool/reasoning events are not exposed.

## Controls and evidence semantics

Ordinary CLI and HTTP requests cross the same control module:

```bash
uv run autofix run issue 45 --project 123 --idempotency-key NEW_KEY
uv run autofix cancel JOB_ID --idempotency-key NEW_KEY
uv run autofix acknowledge JOB_ID --idempotency-key NEW_KEY
uv run autofix reset-attempts MR_IID --project 123 --idempotency-key NEW_KEY
```

Omitting the CLI key creates a fresh intent. Queue-only starts require the existing
service; they do not start another Runtime or worker pool. Independent starts on
known busy resources return `409 target_busy`. Matching committed retries replay
their historical result before busy guards or pipeline selection. Different operation,
subject or input with a bound key conflicts and is audited without another effect.
Keys are globally reserved but principal-owned. Another operator receives
`409 idempotency_actor_conflict`, with a separately audited refusal, not the original
receipt or another job. The original principal can re-login and deliberately replay
the same intent with fresh CSRF. Revoked authority is checked inside control admission,
including after dependency reads; revocation never cancels already admitted jobs.

Supervised `run mr IID --once` also uses shared admission/auditing, holds exclusive
ownership, executes only its selected job and preserves the existing mandatory live
Repair Profile policy. It does not start listeners, drain older jobs or support a
queue-only transport-retry flag.

- Start and cancel return 202: queued/requested is not agent launch or completed work.
  MR starts select the latest returned pipeline using normal backend policy; absent or
  nonterminal pipelines are refused. Successful/stale work can be reporting-only.
  There are no pipeline/branch/revision/profile/prompt/force overrides.
- Cancel is not rollback. New cancellation of terminal work is refused; independently
  observed publication remains visible even when the final outcome is canceled.
- Budget reset atomically checks original MR jobs and issue jobs already bound to it.
  Unrelated unresolved issue work is not guessed into the guard. A later binding/charge
  uses the post-reset counter. History and Pipeline Claims are not reset; no run starts.
- Acknowledgment marks a finished human-required item seen, retaining its first seen
  time. It does not resolve a blocker or change outcome/budget/evidence.
- Effects, Action Results and their new audit metadata commit together. Restart enters
  hold and preserves unfinished controls/receipts/jobs without interruption/recovery
  or replay. Selected recovery and historical disposition need explicit OS-owner
  maintenance; activation never bulk-resumes older queued work.

Lifecycle, execution outcome, unverified agent claims, worker verification and
publication are separate. Passing checks or verified publication never establishes
full originating-issue acceptance. `publication.method` distinguishes directly observed
worker-managed and legacy agent publication paths; old/unobserved values are `unknown`.
The execution target is the observed resolution snapshot, not an identity retroactively
rewritten by a new issue's delivered MR. Progress phases/output timestamps are observed
milestones, not percentages, thoughts, model-ready signals or automatic hung verdicts.

Artifacts are producer-registered job-owned text, sanitized JSON or validated PNG,
not a directory listing. Native check evidence appears after credential discovery and
sanitization, including failure/cancellation. Configuration, credential/lease files,
raw agent streams, arbitrary paths, symlinks and multiply-linked files are not downloadable.
Content is integrity checked and returned with attachment/nosniff/no-store protections.
Unknown IDs return 404, expired content 410, and other unavailable content 409. Missing,
withheld or expired files do not turn recorded passing checks into failures. Old missing
context/evidence stays explicitly unavailable; reads never fetch current GitLab data
as historical observations.

Webhook Receipts cover only deliveries reaching and passing application webhook
authentication, including ignored, invalid and duplicate decisions. Safe IDs/reasons
and immutable observed job links are retained, not raw bodies/headers/secrets. This is
not a total traffic or attack-history feed; authentication failures go to security logs.

## Retention and lifecycle

| Variable | Default | Behavior |
| --- | --- | --- |
| `RECEIPT_RETENTION_DAYS` | 30 | Completed receipt feed entries |
| `LOG_RETENTION_DAYS` | 14 | Owned agent/check logs and browser evidence, from job finish |
| `REPORT_RETENTION_DAYS` | 0 | Indefinite rich narratives; optional expiry keeps compact verification/publication/attention claims |
| `ACTION_RETENTION_DAYS` | 0 | Indefinite action view; request/effect/result bindings always remain durable |
| `AUDIT_RETENTION_DAYS` | 30 | Independent typed security/access metadata; applicable longer policy is a durable floor |

Security audit excludes account names/labels, credentials/hashes, session/cookie/CSRF
material, request keys/digests, headers/IPs, query/cursors, filenames/paths and content.
Routine actor/resource/audience/outcome polling aggregates into UTC 60-second windows;
deliberate downloads/auth/admin/control events remain individual. Recorded response
release is not proof of client receipt. Revocation winning content preparation blocks
release. Audit failure withholds ordinary effects/content; a writable-store safety hold
still fences execution, returns unavailable and preserves a missing-evidence marker.

Access/audit writes prune at most 500 expired audit rows, never other tables/content.
Constructor/held startup does not prune. `SecurityAudit.prune()` is an explicit
stopped-OS-owner audit-only maintenance interface, not a broad retention bypass.
Unexpired mandatory events are not evicted to claim a storage-size bound. No session
timeout, operational-history reset, backup erasure or automatic vacuum was added.

Operational content retention is separate and not a held-start exception. Active files are protected regardless of mtime;
retained metadata describes expiry. No recursive workspace/state deletion, budget reset
or Pipeline Claim deletion occurs. Backups and unrelated files are not purged; these
settings are not secure erasure of backups or user copies. Sessions have no time-based
expiry and are not pruned by these periods.
Logical content expiry is separate from physical deletion. Failed safe deletions remain
eligible for bounded retries, including after restart; already-missing files complete
cleanup. A failed deletion never makes expired evidence or report narratives readable
again. Symlinks, multiply-linked files and unrelated files remain untouched.

One Waitress I/O loop owns distinct restricted applications and dispatchers. All required
ports bind before Runtime startup/HTTP admission. Shutdown closes HTTP admission,
establishes the execution hold before draining, closes listeners, drains admitted
WSGI work/iterable close and actual dispatcher exit, then finalizes automation before releasing
`service.lock`. Closing a listener alone is not treated as quiescence. Unexpected I/O
failure stops the coordinated serving process; there is no automatic recovery or
fallback to an insecure/half-working listener. Waitress 3.0.2 is pinned because these
embedding hooks have historical tests. Fresh native lifecycle/exposure qualification
of this changed release remains G6; fake-transport G3 tests are not a substitute.

The repository unit now uses the direct release interpreter, `Restart=no`,
`TimeoutStopSec=infinity`, main-process SIGTERM and `KillMode=mixed`. It is a source
policy, not an observation/change of the installed unit. Mixed mode can kill residual
cgroup processes after main exit; infinity is not protection against emergency kills,
OOM or reboot. Follow the [owner runbook](emergency-stop-recovery.md), never blind
restart after uncertain effects.

## Development verification

During the hold, use only the explicitly approved selections in
[the G3 specification](live-readiness-g3-spec.md) and the guarded source-stage runner.
The broad commands
below include process/listener lanes and are deferred until separately authorized:

```bash
uv run python scripts/validate_monitoring_contract.py
uv run ruff check .
uv run ruff format --check .
uv run pytest
uv build
```

Contract validation rejects duplicate keys/external references and validates OpenAPI,
Draft 2020-12 schemas, examples, operation identities and security declarations. Tests
use real temporary SQLite, real local HTTP ports, fake GitLab/agents and harmless local
check/process fixtures. They cover route exposure, lifecycle/ownership, login/revocation,
retry/reset races and rollback/restart, safe evidence/log access, retention and legacy
projections alongside v1 regressions. No frontend, live GitLab mutation or deployment
activation is required or performed by this implementation.

For the separate production-bundle browser lane against an owned, temporary backend,
see [authenticated frontend verification](authenticated-frontend-verification.md).
It checks real cookies, authenticated polling, stale/recovery and retry/relogin without
using operational accounts/state, starting workers or authorizing a live pilot.
