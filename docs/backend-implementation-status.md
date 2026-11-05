# Backend preparation implementation status

**2026-11-02: B1–B5 core preparation is implemented offline, not deployed.**
Implementation is in the working source only. Services remain stopped/disabled.
No operational migration/account operation, GitLab request, repair agent, HTTP
listener, Tailscale change or frontend runtime change was performed.

## Implemented offline

- Individual accounts with stable IDs, separate sessions, account-scoped login
  throttling plus a bounded global backstop, selected-account reset/disable/revoke
  and safe local account-list administration. All enabled accounts are validated
  before monitoring startup. No account-management HTTP routes.
- Monitoring schema v2 migration with a private backup, owner/hash/session and
  operational-history preservation. Known legacy actors are attributed; unknown
  request owners remain reserved, non-executable and require compatibility review.
  The migration CLI reports ownership counts without keys/responses. Frozen-v1
  fixtures preserve every operational table/binding, and a real SQLite write failure
  rolls back schema/data while retaining the private pre-upgrade backup.
- Verified browser principal proof is reauthorized inside control transactions,
  including after bounded dependency work. Durable keys remain global but are
  principal-owned; another principal cannot silently replay or create another effect.
- Optional exact private DNS HTTPS-origin policy, IPv4-loopback ingress checks,
  matching Secure cookie deletion/issuance and isolated local/private audiences.
  Local/owner SSH behavior stays supported; no automatic session expiry added.
- Newer monitoring schema versions are refused by this implementation. Unmodified
  historical binaries cannot be assumed to understand future versions or rollback.
- The owner-approved B5 adapter serves an identified production bundle plus the
  existing monitoring application on optional loopback 5173. Webhook 5000/API-only
  5001 remain isolated; one Runtime/serving lifecycle is shared. Contract copies/types
  and manifest/origin/asset validation now agree. See [handoff execution](frontend-handoff-execution.md).

## Offline verification

**281 passed, 2 deselected.** Temporary state only, under `/tmp/opencode`; Flask
`test_client` opens no listener. The excluded `restart_interrupts` and `once_cli`
cases would start Runtime/job execution and were not run. No full serving/browser/
agent suite was run during the hold. Dashboard tests also exercise constructor-only
offline Runtime/serving preflight; neither startup method is called.

```bash
TMPDIR=/tmp/opencode .venv/bin/python -m pytest \
  tests/test_dashboard_hosting.py \
  tests/test_monitoring_accounts.py tests/test_monitoring_remote_policy.py \
  tests/test_monitoring_auth.py tests/test_monitoring_storage.py \
  tests/test_operator_controls.py tests/test_cli.py \
  tests/test_monitoring_controls_http.py tests/test_monitoring_retention.py \
  tests/test_monitoring_artifacts.py tests/test_monitoring_logs.py \
  tests/test_monitoring_queries.py tests/test_monitoring_receipts.py \
  tests/test_monitoring_contract.py tests/test_app.py tests/test_rules.py \
  tests/test_store.py tests/test_migration.py \
  -k 'not restart_interrupts and not once_cli' --tb=short
```

Coverage includes both operators' existing controls, selected-account revocation of
reads/downloads/replays/new controls, password/control revocation races, same-person
re-login, retained key ownership and two-way audience isolation. Secure cookie
issuance/deletion, spoofed authority/origin/identity headers and loopback HTTP
upstream policy are checked in-process, not through real HTTPS.
The guarded frontend suite passes 99 tests; typecheck/lint, fresh production output
and extracted-wheel compatibility checks pass. The old frontend `dist` was not replaced.

Ruff lint/format, OpenAPI validation (19 operations, 273 references, 10 examples)
and `git diff --check` pass. Passive checks show the unit inactive/dead, MainPID 0,
disabled, with ports 5000/5001/5173 unbound. No commit or push was performed.

## Remaining gates/work

- Authentication/revocation event logging, confidential-read auditing policy and
  real HTTPS/tailnet/browser/native-listener verification remain unfinished. Operator
  Action results/refusals are recorded; that is not a complete authentication/read audit.
- The companion frontend's existing F0–F4 work was preserved. The subsequent approved
  handoff updated its contract/generated declarations and origin checks and verified its
  guarded offline suite/compiler output. Versioned coordinated release remains open.
- Exact private hostname/ingress, compatibility acceptance of reserved unattributable
  keys and supported rollback/release identity must be approved before operational use.
- The singleton operational database has not been upgraded. Do not start an old
  binary against an upgraded database or restore a backup over newer effects.
  Even `status`/`report` from this source initialize Store and can trigger migration;
  do not use them on operational state during the hold.
- Previously passing real-browser/serving checks are historical; they were not
  rerun under this hold. Only the agreed in-process/temporary-database seams ran.

## Shared-contract handoff

Session/control DTO fields and `/api/v1` routes are unchanged. Both OpenAPI copies and
generated declarations are synchronized; descriptive account/cookie/retry semantics
and the loopback-only listener extension were corrected without wire-field changes.
The optional private origin is backend-only `MONITORING_PRIVATE_ORIGIN`; the frontend
handoff names build-time `AUTOFIX_PUBLIC_ORIGIN`. No operational origin configuration
was changed by this slice.

| Prepared code | Status / scope |
| --- | --- |
| `idempotency_actor_conflict` | HTTP 409: verified principal does not own the globally reserved key; separately audited refusal. |
| `idempotency_owner_unavailable` | HTTP 409: legacy ownership could not be attributed; key remains non-executable. |
| `authentication_required` | Existing HTTP 401 semantics for revoked/disabled/wrong-audience operational access. |
| `ingress_not_allowed` | HTTP 403: configured private authority arrived from an untrusted peer/scheme. |
| `account_required` | Local authentication-module 422 refusal for an ambiguous password-reset subject; not a new HTTP administration route. |

Technical B0/B4/B5 agreement is implemented. Finalize versioned release identity,
auditing, actual ingress and live verification before operational use.

See [backend plan](remote-dashboard-implementation-plan.md),
[frontend plan](../../gitlab-autofix-frontend/docs/remote-dashboard-implementation-plan.md)
and [activation gates](go-live-readiness.md).
