# Frontend handoff execution — 2026-11-02

**Source/offline implementation completed; operational hold unchanged.**
Input: [frontend contract](../../gitlab-autofix-frontend/docs/remote-dashboard-frontend-contract.md).
The owner selected the opt-in dashboard adapter in the existing Runtime and approved
temporary bundles/SQLite, in-process HTTP/configuration checks and guarded frontend
tests/compiler output. No Runtime/HTTPServing startup or live verification was authorized.

## Analysis and decisions

- The existing backend already implements the handoff's stable accounts, session DTOs,
  individual revocation, principal-owned controls and cookie audiences. These remain intact.
- The contract copies and existing frontend `dist` fingerprint were stale. Synchronizing
  the copies and regenerating declarations changes documentation, not DTO fields/routes.
- Browser-origin agreement needed canonical HTTPS DNS validation: no IP, wildcard,
  credentials/path, uppercase authority or noncanonical/default port spelling.
- B5 hosting was still unselected. The owner explicitly chose one optional loopback
  5173 dashboard adapter, sharing the existing monitoring application/Runtime, not Vite
  or another daemon. Webhook 5000 and API-only 5001 remain separate applications.

## Executed source changes

- Synchronized OpenAPI copies, documented the actual account/retry/cookie semantics
  and safe refusal codes, and regenerated `src/api/schema.d.ts`. `/api/v1`, relative
  requests and wire DTO shapes are unchanged; reason codes remain forward-compatible.
- Aligned backend/private and frontend/build origin validation. No actual private
  hostname or operational environment configuration was chosen or changed.
- Added `src/autofix/dashboard.py`: format-1/app/backend-mode identity validation,
  the frontend's ordered JSON build-ID recipe, exact backend contract fingerprint,
  configured-origin agreement and asset SHA-256 checks. The wheel carries the exact
  contract; editable source uses the repository copy.
- Bundle files must be owned, regular, single-linked and not shared-writable. Every
  directory is opened without following symlinks. Manifest: 256 KiB; asset: 8 MiB;
  complete asset snapshot: 32 MiB; inventory: at most 512 declared HTML/JS/CSS files.
  Fixture builds, maps, arbitrary files, traversal and incomplete index references refuse.
- Verified bytes are frozen before serving. Only GET/HEAD for declared assets, public
  `build-info.json` and known SPA routes are available. Unlisted files are preserved,
  not served. Responses carry no-store/nosniff/no-referrer and `X-Autofix-Build-ID`.
- HTML gets a self-only script/style/connect CSP with blob PNG support; API responses
  retain their original restrictive CSP. `/api` dispatch preserves the original WSGI
  environment and never falls back to HTML. Both adapters share exact request policy;
  forwarded/tailnet identity headers grant no authentication.
- `HTTPServing.for_runtime` validates the account/bundle before binding. Optional
  dashboard serving uses the existing all-listeners-before-workers, shared admission,
  draining and shutdown implementation. Native three-listener lifecycle checks are deferred.

## Offline evidence

| Check | Result |
| --- | --- |
| Selected backend tests | **281 passed, 2 deselected**; includes 106 dashboard tests. No Runtime/HTTPServing start. |
| Guarded frontend offline suite | **99 passed**, 21 files; proxy/browser lanes excluded. |
| Frontend typecheck/lint/generated declarations | Passed; declarations exactly match local regeneration. |
| Backend lint/format/OpenAPI/diff checks | Passed; 19 operations, 273 references, 10 examples. |
| Fresh production compiler output | Passed with the listener-blocking preload; existing `dist` untouched. |
| Compiled bundle adapter preflight | Accepted all declared assets, SPA reload, anonymous bootstrap and authenticated-access refusal in-process. |
| Fixture-password/adapter-chunk exclusion | Passed on the fresh compiled output. |
| Offline wheel/resource check | Passed; extracted wheel accepted the compiled frontend with no repository-doc dependency. |

Shared contract SHA-256:
`234e497f61080dbaf64722956003128e883443695cf0e0862df8ef7c45f30720`.
Fresh local-only build:
`sha256-6501195a5de1f2b16c2c2b1f92a9b27ce468bd2df2970f05ba303b94262f9a09`.
Source SHA-256:
`2d38ff518f3ba2b765fc06155dc25c9bd65846612bf2ae43978d23658cb55325`.

Owned compiler output: `/tmp/opencode/dashboard-handoff-build-vb9lrujs`.
Owned wheel output: `/tmp/opencode/dashboard-handoff-wheel-s9zwbifw`.
Unversioned frontend originals: `/tmp/opencode/frontend-handoff-original-7hduyd3l`.
The old frontend `dist` remains historical and must not be deployed with this contract.

## Future configuration and remaining gates

`MONITORING_FRONTEND_DIR` is empty by default: existing API-only behavior remains.
Setting it requires enabled monitoring, a distinct `MONITORING_DASHBOARD_PORT`
(default 5173), a real symlink-free release directory and a matching backend bundle.
Paths may be project-relative without `..`, or explicit absolute release paths.
All bundle origins must be explicitly permitted by backend policy; configured private
HTTPS must be present in the build. Backend-only debugging origins need not be in the UI.

This is not deployment, signing/provenance approval or proof of tailnet/TLS reachability.
Exact private hostname/ingress/grants, release versioning, authentication/read auditing,
operational migration/rollback, real-cookie browser behavior and native startup/shutdown
verification remain gated. No services/listeners/agents were started; no operational
state/accounts, ingress, public Funnel or SSH settings were changed. No GitLab calls,
commits or pushes occurred. See [activation gates](go-live-readiness.md).
