# G6.2 — origin-bound rc.2 paired release

**2026-11-07. Built and validated locally; not deployed, pushed or activated.**

The owner accepts the reported/expected Mac and phone HTTP 502 plus the evaluated
invitee TCP policy tests as sufficient **G6.2 ingress/configuration evidence**.
No further Inspector/on-phone TCP capture was performed or is claimed at this
stage. Real native/TLS/browser/access behavior remains G6.3, not waived evidence
for final Live Readiness. Company GitLab and operational activation remain held.

## Immutable release source

Both repositories use local branch `release/1.0.0-rc.2` and annotated tag
`v1.0.0-rc.2`:

| Project | Tagged release commit | Remote disposition |
| --- | --- | --- |
| Backend | `a78d438d5f9838f20a9f785eca63369235d07c53` | Existing origin retained, not pushed |
| Frontend | `8395a0924f67b4860236cae3c34f88c8d57f33fd` | No remote |

Package versions are `1.0.0rc2` and `1.0.0-rc.2`. Only the backend project version
changed in `uv.lock`; dependency resolutions and the frontend lockfile were not
updated. Release artifact inspectors now require the explicit expected version
and origin; mismatches, aliases and a version-mismatched tag name fail closed.
Runtime origin/CORS/cookie rules and the monitoring contract are unchanged.

The release includes the six mobile P0 fixes. Polling remains unchanged; webhook
versus manual refresh is still a G6.3 decision. P1/P2/device usability are not
claimed complete.

## Origin and artifacts

Exact private origin:
`https://autofix-dashboard.taila1cbb8.ts.net`.
The same release retains only the two approved local origins
`http://localhost:5173` and `http://127.0.0.1:5173` alongside that private origin.

Protected coordinated release directory:
`/tmp/opencode/live-readiness-g6-2-rc2-67ex6gsu/`.

- `primary/backend/` and `fallback/backend/`: wheel and sdist each.
- `primary/frontend/` and `fallback/frontend/`: matching backend-adapter bundles.
- Each release has non-secret `origin-configuration.json` inputs for later
  approved maintenance, not an operational `.env` write.
- `manifest.json` binds the 20 artifact files, source commits/tags, toolchain,
  dependency-lock hashes, exact origins, contract/policy/prompts and frontend
  source/build identities. Activation and remote publication are false.
- `evidence/` retains source checks, build output and package inspection results.

Manifest SHA-256:
`92b813862a2ee1462f416158a81c38e494c0f5552c49dfaf8f0444d575ab1c1a`.

| Artifact identity | SHA-256 / build ID |
| --- | --- |
| Primary backend wheel | `9a32d7f4a652d85fd2bc48291fdc3b7ccbb7d2975281e1be326f979d0eba4e3b` |
| Held-fallback backend wheel | `170b1955171bdb0d545c122ce262f905fd8a8de5eed22444783b5d17ac3a380e` |
| Primary frontend build | `sha256-5e373bdacc05d8427989344d24cf961def6c8b891595ed871117bb3f43cb5fa7` |
| Held-fallback frontend build | `sha256-348eac20de5370ff737619d7fa91b55a64cf73e8a15c0c9175a72ead8ca26db1` |

The paired OpenAPI fingerprint remains
`88feb7703fcd9569f4d2c08944bee6ae3a5ea926f31a7f0085b1a0dc3ea89fbf`;
policy schema, prompts and supported state schema `v3` agree across both builds.
The frontend source fingerprint is identical across primary/fallback; build
identities differ intentionally by mode. Fallback backend source comes from the
same tag with only the packaged release-kind marker changed to `held-fallback`.

## Offline checks

| Check | Result |
| --- | --- |
| Selected guarded backend release/held/state-rehearsal seams | **43 passed**, zero binding errors; owned temporary state removed |
| Selected guarded frontend/mobile/auth/control/build/accessibility seams | **98 passed**, 13 files |
| TypeScript, ESLint, backend Ruff, offline lock check, OpenAPI validation, diff checks | Passed |
| Primary + fallback packaged versions/resources/origins/assets/manifest | Passed |
| Extracted-wheel identity and matched frontend adapter | Both passed without installation or native listeners |
| Extracted primary/fallback Runtime over owned temp state and fake adapters | Both stayed held; zero execution adapters constructed |
| Packaged held fallback owner-enable request | Refused `held_fallback`; no jobs created |

The static adapter checks returned 200 **in process**, with exact build identity
and CSP. This is not a live Service/dashboard-health or browser-cookie claim.
No network, model, agent, company GitLab, operational state or installed unit was
used for these checks. Builds reused installed Python 3.12.3, uv 0.13.4,
Hatchling 1.33.0, Node v24.22.0, Vite 8.3.5 and TypeScript 5.9.3. PNPM 11.8.0 is
the committed package-manager pin; no install/sync or package fetch was invoked.

## Boundary and next gate

rc.1 tags and their protected artifact/evidence inventory are unchanged. The
repositories' historical `dist` outputs were not replaced. This ledger and the
final status notes are documentation-only follow-ups after tagging; they do not
repoint rc.2 or change its artifact identity.

**Ready for the separately approved G6.3 disposable-state/native/HTTPS/browser
stage, not Live Readiness or activation.** Its process/port/account/browser scope
still needs approval. G6.6 alone owns the dedicated release venv and installed
direct-interpreter unit replacement; the installed service remains untouched.
