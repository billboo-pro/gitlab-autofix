# G5 — local paired release candidate and held fallback

**2026-11-05. Ready for owner acceptance; not deployed, published or activated.**

The owner approved the [G5 specification](live-readiness-g5-spec.md). This ledger
records the coordinated **1.0.0-rc.1** local release candidate, its primary and
packaged held-fallback artifacts, and the offline checks binding them. No remote was
pushed, no service/ingress was changed and no automation was enabled.

## Local source identities

| Project | Branch | Commit | Tag | Remote |
| --- | --- | --- | --- | --- |
| Backend | `release/1.0.0-rc.1` | `e9c30f625a28cc267575fd4e6e3c92ab687cb180` | annotated `v1.0.0-rc.1` | existing `origin` recorded; **not pushed**, no upstream on release branch |
| Frontend | `release/1.0.0-rc.1` | `f55a4f8e1911a359fe03daba1014cfac5917d60b` | annotated `v1.0.0-rc.1` | **none** (local-only repository) |

Backend work was committed onto a dedicated local release branch from
`60a0d8d…`; the existing `main`/`origin/main` position was not rewritten. Frontend
source was preserved in an owner-private pre-versioning archive at
`/tmp/opencode/live-readiness-g5-frontend-before-versioning/` (126 files, archive
SHA-256 `bceb150bdf65806a18b71ee03b19ca8a5523a555812c022f91eb6cbab34d9793`)
before a local repository was initialized. Its historical `dist`, `node_modules`
and test output remain ignored and untouched. The backend's existing ignored `dist`
was not replaced.

Both repositories were clean at release time. Package versions are
`1.0.0rc1` (backend) and `1.0.0-rc.1` (frontend). `uv.lock` was updated offline only
for the project version. No dependency version, lockfile resolution, source origin
or global tool was changed.

The manifest and tags bind the release commits above. This evidence ledger and the
G5 specification are documentation-only edits made **after** tagging; they are not
part of the built artifact identity and do not repoint either tag. The backend
sdist was built from the tagged release tree, before these final ledger edits.

## Toolchain and build

- Python 3.12.3; uv 0.13.4; hatchling 1.33.0 reused from the local uv cache
  (`uv pip install --offline hatchling` into the existing `.venv`; no network and
  no project/lockfile dependency addition).
- Node v24.22.0; pnpm 11.8.0 reported by the pinned tool; Vite/TypeScript as locked.
- Backend: `uv build --offline --python .venv/bin/python` from clean source.
- Frontend primary: Vite production build, explicit local origins only.
- Frontend fallback: same source/contract, `held-fallback` build mode.
- Held-fallback backend: built from `git archive v1.0.0-rc.1` with only
  `release/release.json` changed to `{"version":"1.0.0rc1","kind":"held-fallback"}`.
  The packaged runtime refuses every owner enable request with `held_fallback`
  before constructing execution adapters, even when a qualifying fixture is supplied.

No private HTTPS hostname was guessed. G6 must rebuild/re-sign the exact bundle
after the real origin/configuration is approved.

## Artifacts and manifest

Protected release directory:
`/tmp/opencode/live-readiness-g5-owner-review-evidence/`.

- `primary/backend/` — wheel + sdist for the primary release.
- `primary/frontend/` — production bundle with `build-info.json`.
- `fallback/backend/` — separately named held-fallback wheel + sdist.
- `fallback/frontend/` — held-fallback bundle with `build-info.json`.
- `manifest.json` — canonical coordinated manifest.
- `evidence/` — inspection, installed-import, test/regression, lint/typecheck and
  git-identity outputs.

Manifest SHA-256:
`733b78b6c7abab17cfdaa6fdb0a2eb3eaa9bb5389af774de6104f0e41c2d166d`.
It binds both commits/tags, toolchain, 8 primary + 8 fallback artifact
paths/hashes/sizes, the contract/policy/prompt resources and `activation: false`,
`remote_publication: false`.

| Artifact | SHA-256 |
| --- | --- |
| Primary backend wheel | `58873b680436e3865f9c00ae02e5f00972263cbf25068247751ae4b12a544bf6` |
| Primary backend sdist | `5ef3de868af64096…` (full hash in manifest) |
| Fallback backend wheel | `ff81a1ace64af08f8e87c4a9e4e2394234fd65601e5c60b81dc71558f8ffac83` |
| Fallback backend sdist | `dfc7e2e8cd235621…` (full hash in manifest) |
| Primary frontend build ID | `sha256-43d395d72f9d07190aa4535a503aa14e006d7cd89d3d69e0b7c7dd0c5943577a` |
| Fallback frontend build ID | `sha256-572608085f3bc90724df6c9e9a84f636fed61a3fa9ca2fcbeab2ddf6fa0eea75` |

Primary and fallback share the monitoring contract SHA-256
`88feb7703fcd9569f4d2c08944bee6ae3a5ea926f31a7f0085b1a0dc3ea89fbf`, policy schema
SHA-256 `223bfabdd96f6c66d8679882d76416a92acbe4b0c087467562e4306c53b221b0`,
identical prompt hashes and schema `v3`. Their artifact hashes differ by design
(release kind and frontend build mode). Both were accepted by
`inspect_pair()`/`inspect_packaged_pair()`: exact packaged contract/policy/prompts,
no tests/maps/secrets, exact frontend asset hashes/build IDs, matching local origins,
and manifest inventories agreeing with bytes on disk.

Installed-import checks used extracted wheel trees only:

- primary identity → `{"kind":"primary","source":"packaged"}`;
- fallback identity → `{"kind":"held-fallback","source":"packaged"}`;
- fallback Runtime start stayed held; an owner enable request was rejected
  `held_fallback`; zero execution adapters were constructed; no job was queued.

## Fresh selected evidence

| Check | Result |
| --- | --- |
| G5 releases/build/fallback plus accepted G4/G3/G1 seams | **129 passed**, all setup/call/teardown phases; ledger SHA-256 `e4d2730f76f16daa49bc6576dfb2cf2bd12abac3e401ccb47d5e822c3a7a1459` |
| G2 six-file regression | **129 passed**, ledger SHA-256 `adf517df0df45d1d7d89e25a4538b1dd2e68c89a34391167dcc67e002910176a` |
| Guarded frontend five-file selection | **34 passed** (5 files), serial jsdom/fixture transport |
| Backend Ruff lint/format, contract validation, `git diff --check` | Passed (55 files formatted; 20 operations, 283 references, 10 examples) |
| Frontend TypeScript/ESLint/diff checks | Passed |
| Release manifest + primary/fallback artifact inspection | Passed; 16 artifacts / 2,296,684 bytes bound |

Both backend ledgers report zero binding errors, no source changes during their
runs and removed owned temporary roots. Only the confirmed selections were run; no
broad/native/browser/PG/agent suite was substituted. The G5 lane uses owned local
Git fixtures; actual release commits/tags are local operator actions recorded above.

## Disposition and remaining blockers

**Recommended: accept the G5 local release candidate.** This is not a deployment,
publication, packaged-origin binding or Live Readiness claim.

- Remote creation/push, PyPI/npm/GitLab package publication, signing/provenance
  approval and deployment remain unauthorized.
- Actual private origin/ingress, native three-listener/HTTPS/browser behavior,
  installed unit/main-PID/cgroup policy, real company GitLab/worker capability,
  meaningful live checks and end-to-end general-path qualification are G6 work.
- The current primary/fallback artifacts are bound to local origins and must be
  rebuilt after the owner approves the real origin/configuration. Unknown-effect
  reconciliation and historical backlog release remain separate.
- G4's actual-state inventory found no queued/running work; no disposition was
  applied. Production qualification still fails closed; no queue was activated.

Protected artifacts may contain operational source but no operational state,
credentials or target content. Retain or delete them only under a separate owner
decision; repository notes carry sanitized hashes/counts/references only.

## Subsequent owner decision — 2026-11-05

The owner reviewed and accepted this G5 local release-candidate evidence. G6 is the
next gate, but it is **staged with separately approved permissions**; accepting G5
does not authorize any live inspection, ingress change, company GitLab access,
maintenance or activation. The proposed permission surface and exact first-stage
read-only checks are recorded in
[the G6 specification](live-readiness-g6-spec.md). Stage 1 requires its own
confirmation before any host/tailnet/systemd/company fact is inspected.
