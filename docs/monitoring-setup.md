# Local monitoring backend

The monitoring backend implements the 19 operations in
[the OpenAPI contract](v2-monitoring-openapi.json). It is **disabled by default**.
The dashboard frontend is a separate project; no frontend or remote dashboard
ingress is included here. Existing Funnel/webhook deployment remains unchanged.

## Upgrade and account setup

Run these commands yourself on the backend host with the service stopped:

```bash
sudo systemctl stop gitlab-autofix
uv sync --frozen
uv run autofix monitoring migrate
uv run autofix monitoring account-create --username operator
```

Account creation prompts twice for a new password (12–1024 characters), without
echoing it. There is no default password, password argument/environment variable,
signup, GitLab login or HTTP account-management route.

The existing operational SQLite database is extended additively. Before an existing
database is upgraded, a mode-600 SQLite backup is written under `STATE_DIR/backups`.
Migration holds `service.lock` and refuses an active service. New installations need
no backup. Store initialization also performs this offline check, including when
monitoring is disabled, because observation is always collected. Existing jobs,
reports, budgets and Pipeline Claims are preserved. Historical titles, phases,
receipt links and publication methods are not fabricated.

Review/edit your private `.env`:

```dotenv
MONITORING_ENABLED=true
MONITORING_PORT=5001
MONITORING_ORIGINS=http://localhost:5173
```

Then start the existing service, or run `uv run autofix serve` locally. One process
owns one automation Runtime and both HTTP listeners. The webhook port remains
`HOST`/`PORT` (normally `127.0.0.1:5000`); monitoring binds **only `127.0.0.1`** on
its separate port. Missing/invalid account or origin configuration and bind failures
fail startup before automation workers launch. Disabled monitoring needs no account
and opens no additional listener.

Do **not** forward port 5001 or the frontend proxy through Funnel, Serve, LAN/public
ingress or a remote dashboard tunnel. Do not add `/api` routes to the public webhook
upstream. Remote access/TLS setup is deferred.

### Password recovery

```bash
uv run autofix monitoring password-reset
```

This local command replaces the password and revokes every browser session,
including anonymous bootstrap sessions. Logout revokes only its current session.
Neither operation cancels previously admitted automation work.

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

For direct local debugging, explicitly add `http://127.0.0.1:5001` to
`MONITORING_ORIGINS`. The browser then uses that same local origin for every request.
Origins must be exact local HTTP origins (`localhost`, `127.0.0.1` or `[::1]`), with
no path, wildcard, credentials or webhook-port origin. Frontend configuration is
not implemented in this repository.

## Browser flow and examples

The cookie is opaque, HttpOnly, host-only, SameSite=Strict and scoped to `/api/v1`.
It has no permanent-sign-in expiry. Server-backed sessions survive reloads and
backend restarts with **no idle or absolute timeout**. Browser closing may clear
the browser-session cookie. Cookie digests and scrypt password hashes live only in
the private operational store. Login throttling is global to the local account;
changing bootstrap cookies does not bypass it.

Illustrative frontend calls (not frontend implementation):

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
- Effects and Action Results commit together. Restart interrupts unfinished controls
  rather than executing them again. Already committed queued jobs retain normal v1
  restart behavior; interrupted agents are not automatically resumed.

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

Housekeeping performs bounded pruning. Active files are protected regardless of mtime;
retained metadata describes expiry. No recursive workspace/state deletion, budget reset
or Pipeline Claim deletion occurs. Backups and unrelated files are not purged; these
settings are not secure erasure of backups or user copies. Sessions have no time-based
expiry and are not pruned by these periods.

One Waitress I/O loop owns distinct restricted applications and dispatchers. Both ports
bind before workers start. Shutdown closes HTTP admission/listeners, drains admitted
WSGI mutations and dispatcher threads, then finalizes automation before releasing
`service.lock`. Closing a listener alone is not treated as quiescence. Unexpected I/O
failure stops the coordinated serving process; there is no automatic recovery or
fallback to an insecure/half-working listener. Waitress 3.0.2 is pinned because these
embedding hooks are explicitly tested; rerun lifecycle/exposure tests before upgrading it.

## Development verification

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
