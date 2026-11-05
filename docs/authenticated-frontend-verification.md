# Authenticated frontend/backend verification

Verified on 2026-11-02 against the current backend source and neighboring
`gitlab-autofix-frontend` source. This closes the fixture-only authentication gap,
not operational deployment or supervised-pilot authorization.

## Isolation and repeatability

From the **frontend** directory, with its locked development dependencies and
Chromium installed, and the backend's `.venv` prepared:

```bash
pnpm exec playwright test --config=../gitlab-autofix/tests/frontend/playwright.config.mjs
```

For a different frontend checkout, set `AUTOFIX_FRONTEND_ROOT` to its absolute path.
The runner still requires the documented `http://localhost:5173` browser origin.
Keep port 5173 free; an occupied port is refused, never reused or replaced.

The lane builds a production **backend-adapter** frontend bundle into an owned
temporary directory. Its preview uses the real frontend configuration, replacing
only the `/api` upstream with an owned ephemeral loopback listener. Host, Origin,
paths, cookies, CSRF and idempotency behavior remain unchanged. Configuration is
checked before binding. Unexpected browser destinations are blocked.

The backend uses the production Flask/Waitress `HTTPServing` stack and real scrypt
authentication, browser cookies and SQLite sessions. `NoWorkerRuntime` deliberately
creates no automation workers, agents or GitLab clients. All jobs, accounts, receipts,
health metrics and actions are synthetic data under an owned `/tmp/opencode` directory.
Restart checks reopen that SQLite store and recreate the HTTP/authentication stack;
they do not claim to restart the automation Runtime or an operational deployment.

No operational `.env`, account, private state, service or ports 5000/5001 are used or
changed. Generated passwords are passed privately through stdin; request observations
contain header presence/digests and timings, never credential values or raw bodies.
Traces are disabled. Temporary servers, state and builds are cleaned up after each case.

## Checks

Four scenarios run in desktop/light and mobile/dark Chromium, giving **8 checks**:

1. Anonymous operational reads are denied; login rotates a real HttpOnly,
   SameSite=Strict, `/api/v1` cookie. Cookies are not readable by JavaScript and
   authentication material is not stored in local/session storage. Missing CSRF is
   rejected without work. All primary screens and native JSON evidence load;
   reload and HTTP/store restart preserve login. Logout removes operational views,
   does not cancel work and does not revoke an independent browser session.
2. Normal polling uses approximately two-second, serial reads. A held response
   triggers the five-second freshness watchdog, retains visibly stale snapshots
   and pauses controls without overlapping requests. An actual listener outage
   retains authenticated data rather than synthesizing logout. Recovery shows
   new work within five seconds. HTTP-200 degraded health is not disconnection.
   Incremental logs use real opaque cursors without duplicate output; password
   reset revokes the session and removes operational views/logs.
3. A real committed queue response is intentionally lost. No control is
   automatically retried. Revocation/relogin preserves the uncertain intent;
   its deliberate retry uses the same key with new CSRF material and produces
   one durable action/job, not another effect. No worker starts.
4. A session read is held **inside the backend after its actual Cookie header
   arrives**, then released after login. This catches cookie-header races that
   fixture DTOs and browser-route continuation can miss. Protected reads and
   reload must remain authenticated with the rotated cookie.

Polling elapsed-time assertions use monotonic clocks, not adjustable wall time.
The polling/outage scenario also passed three consecutive isolated repeats.

## Defect found and fixed

The frontend previously guarded obsolete session **response bodies** with a revision,
but did not coordinate session reads with login/logout. A delayed anonymous read
arriving after login could legitimately create another anonymous cookie, whose
`Set-Cookie` header replaced the newly authenticated cookie. Ignoring its DTO did
not prevent silent logout. The native-cookie regression reproduced this deterministically.

`../gitlab-autofix-frontend/src/api/client.ts` now serializes authentication changes,
cancels outstanding session reads before them, and waits before issuing new session
reads. Superseded reads re-bootstrap only after the change settles. Cancellation is
preserved even during JSON decoding, and failed login releases waiting reads without
granting authentication. Five focused regression cases were added in
`../gitlab-autofix-frontend/src/api/client.test.ts`.

The frontend directory currently has no Git metadata; these two source changes are
outside this backend repository's Git diff. Include them separately in the frontend
release. Originals were preserved under `/tmp/opencode/frontend-auth-original-a8jqkrwb`.

## Results and remaining gate

| Verification | Result |
| --- | --- |
| Authenticated production-bundle browser lane | **8 passed** |
| Separate fixture-mode browser/accessibility lane | **2 passed** |
| Frontend unit/HTTP/time/contract suite, serial workers | **57 passed**, 15 files |
| Frontend typecheck and lint | Passed |
| Backend regression suite | **328 passed** |
| Backend lint/format and OpenAPI validation | Passed |

The existing fixture-mode browser lane remains separate from this real-cookie lane.
Do not infer live credentials, live GitLab behavior, production rollout, complete issue
acceptance or a verified repair from these synthetic scenarios. Target-specific Repair
Profiles/Required Checks and explicit authorization for a supervised live pilot remain
the next gate; general automation has not been enabled.
