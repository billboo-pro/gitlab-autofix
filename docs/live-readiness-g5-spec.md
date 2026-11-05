# Live readiness G5 — versioned paired release specification

**2026-11-05. Owner approved G5; local release candidate built and inspected.**

The owner accepted [the G4 evidence](live-readiness-g4-evidence.md) and requested
G5. This document proposes the exact versioning/build/manifest/artifact surfaces
and local repository operations required under
[the execution plan](live-readiness-execution-plan.md). The owner then selected
**Approve G5 as specified**, authorizing the local commits/tags and offline builds
recorded in [the G5 evidence ledger](live-readiness-g5-evidence.md). No remote push,
deployment, origin binding or activation occurred.

## Current source facts

- Backend is Git-backed at `main`/HEAD `60a0d8d501d99bd98e57c6d63567f9b090dea83e`
  with **44 modified + 60 untracked** owner/agent paths (104 entries); HEAD does not
  contain G0–G4 source. Existing origin is
  `https://github.com/billboo-pro/gitlab-autofix.git`; no push is proposed.
- Frontend has **no Git metadata** and an existing historical `dist`. Its own
  `GLOSSARY.md`/README/source/tests/config/lockfile are unversioned work that must be
  preserved. `node_modules` (293M) and `dist` are ignored candidate inputs, not source.
- Backend/package versions are `0.1.0`; frontend package is `0.0.0` with
  `packageManager: pnpm@11.8.0`, Node `>=22.12.0`, installed Node v24.22.0.
  Backend Python is 3.12.3; `.python-version` is `3.12`; `uv.lock` pins dependency
  resolutions; `waitress` remains application-pinned 3.0.2.
- Shared monitoring contract is byte-identical at SHA-256
  `88feb7703fcd9569f4d2c08944bee6ae3a5ea926f31a7f0085b1a0dc3ea89fbf`.
  Existing frontend `dist` remains stale and must not be the release.
- G4 proved source/schema compatibility on protected copies. It did **not** build a
  primary/fallback wheel/sdist/bundle, test an installed artifact, define an origin
  binding for release, or prove native startup.

## Proposed release identity and versioning

- Use one coordinated semantic version **`1.0.0-rc.1`** as the candidate identity for
  both projects and all packaged metadata. A G6 change to origins/config/source
  requires a new version (for example `1.0.0-rc.2`), hashes and manifest; do not mutate
  `rc.1` in place. The owner may choose another version string before commits/builds.
- Give each project its own local Git repository/history rather than merging them.
  Backend: preserve the existing repository/origin and all current uncommitted work.
  Frontend: initialize a **local-only** repository (no remote) after preserving its
  unversioned originals and excluding generated `node_modules`/`dist`/test output.
- Commit owner/agent source deliberately on a local release branch/tag, not via
  reset, squash-away or checkout of other work. Prefer annotated/signed tags only if
  the owner's configured signing capability is available; never silently invent
  signature/provenance. A local tag is not a remote publication.
- Use a **policy manifest** for owner-approved Standing Automation Policy v1 files,
  not operational project/policy contents. If policies are absent/unapproved, record
  exact absence; do not install or invent them.
- Bind release ID, Git commit/tag identities, package versions, dependencies/toolchain,
  contract/schema/prompt/frontend source sets and evidence references in one immutable
  release manifest. `HEAD`, a dirty tree, temporary `/tmp` build output, an existing
  historical `dist` or an uncommitted archive is not a release.

## Proposed build inputs and boundaries

Offline builds may use installed/resolved tooling but must not update dependencies or
fetch new packages:

- Backend: `uv build --frozen` (or equivalent hatch build) from committed source with
  `.python-version`, `uv.lock`, `pyproject.toml`, packaged prompts/contract/schema.
  Build into fresh owner-private output; never overwrite the repository `dist`.
- Frontend: `pnpm install --frozen-lockfile` only if the existing store is
  insufficient, using the committed `pnpm-lock.yaml`; otherwise reuse the verified
  installed dependency tree without resolution/lockfile changes. Run `tsc -b`, Vite
  production build with explicit non-secret public origins, and package the resulting
  bundle. No dev/preview/browser/native listener.
- Origin binding: build the **release candidate with recorded non-sensitive local
  origins only** (`http://localhost:5173`, `http://127.0.0.1:5173`) for G5 artifact
  compatibility. Do not guess a private HTTPS hostname. G6 rebuilds/re-signs the exact
  primary/fallback bundle after owner approves the real origin/config.
- The backend wheel carries the exact contract/policy-schema/prompt resources. The
  frontend bundle carries `build-info.json` with content hashes/build ID and exact
  contract fingerprint. The paired manifest binds both by SHA-256.

No source files outside the two projects, no lockfile regeneration, no dependency
upgrade, no global install, no external package publication and no operational
`dist`/unit/state mutation are part of G5.

## Primary and compatible held fallback

Produce two independently named artifacts for each project identity, both under a
fresh owner-private release directory:

- **Primary** for the accepted v3 monitoring/audit schema and current interfaces.
- **Held fallback** built from the same released source/policy/contract identity but
  capable of opening/preserving the immediately prior supported state without running
  agents. It must start held, make no migration/admission/claim/call, and refuse
  incompatible future state. Its artifacts, source identity and compatibility matrix
  must be separately recorded; G4's source-only fallback is not a packaged fallback.
- If no fully compatible packaged fallback can be built from the released source and
  supported prior schema without inventing a downgrade, **stop and return the gap**.
  Do not silently ship only a primary or introduce an older arbitrary binary/backup
  restore as a substitute.
- Both artifacts are local only; no signing key, remote registry, GitLab package,
  PyPI/npm publication or deployment is implied.

## Exact seams proposed for confirmation

| Seam | Required proof | Not established |
| --- | --- | --- |
| `scripts/release_manifest.py` + `tests/test_release_manifest.py` | Deterministic canonical manifest/version/tag/source/dependency/contract/schema/prompt/frontend/asset/evidence hashes; aliases/path/symlink/size/schema/hash/unknown-input refusals; release identity independent of dirty HEAD or temp path | Git hosting, remote authenticity, signing trust or deployment |
| `tests/test_release_artifacts.py` (source/deterministic temp build seam) | Fresh backend wheel/sdist and frontend production bundle contain exact packaged contract/policy/prompt/resources; no secrets/fixtures/maps; frontend build-info assets/hash/origin agree; primary/fallback manifest compatibility | Native serving, real HTTPS/browser, installed-unit or production process |
| Existing listener-free seams | Selected G3/G4 and G1 held-source regression plus guarded frontend selection, contract validation, lint/typecheck/format/diff and release-manifest policy checks | Broad suite, agents/models, GitLab or publication |

An actual local **release build/commit/tag run** additionally requires confirmation of:
backend commit/tag on a dedicated local release branch; backend origin left unpushed;
frontend local repo initialization/commit/tag with no remote; installed-tool reuse
without dependency updates; output under `/tmp/opencode`; and retention/cleanup of
release artifacts/evidence until owner review.

## Manifest and evidence contents

The manifest must include at minimum:

- release ID/version, build timestamp (UTC, non-authoritative), primary/fallback kind;
- backend source commit/tag and frontend commit/tag; both local only;
- Python/uv/Node/pnpm/Vite/TypeScript/Waitress versions and lockfile hashes;
- source-tree/source-archive hashes, build commands, environment/build flags;
- packaged contract/policy-schema/prompt hashes and frontend `build-info`/asset hashes;
- wheel/sdist/bundle artifact paths/hashes/sizes and schema compatibility;
- baseline/fallback compatibility labels, installation prerequisites and runbook refs;
- selected G1–G4/test/evidence references and known unsupported/live items.

No secrets, raw operational state, account rows, cookies, request keys, target content,
absolute private paths beyond approved evidence references, or confidential logs enter
the manifest. Generated artifacts and evidence are owner-private; repository notes
contain sanitized hashes/counts/references only.

## Confirmation and exit

Confirm:

1. coordinated version `1.0.0-rc.1` (or designated replacement);
2. separate local repositories/history with backend commit/tag and frontend
   initialization/commit/tag, **no remote creation/push**;
3. frozen dependency/toolchain policy and fresh isolated build outputs;
4. primary plus schema-compatible held fallback requirement;
5. exact manifest/test seams and local artifact/evidence retention.

Work in vertical red → green slices, then run the selected offline checks and one
approved local release build/commit/tag sequence. Stop on dependency/tool/source drift,
missing/unsupported fallback compatibility, secret/fixture detection or any failed
manifest/artifact check.

G5 exit needs owner-reviewed immutable backend/frontend source identities and local
primary/fallback artifacts with manifest and evidence. It does not authorize remote
push/creation, ingress/origin changes, native/live checks or activation. G6 remains
separate and must rebuild/verify the exact release against the approved actual origin.

Primary references: [execution plan](live-readiness-execution-plan.md),
[G4 evidence](live-readiness-g4-evidence.md),
[frontend handoff](frontend-handoff-execution.md) and
[backend status](backend-implementation-status.md).
