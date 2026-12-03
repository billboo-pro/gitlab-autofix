# Prepared execution runtime

`EXECUTION_RUNTIME_FILE` optionally selects an owner-prepared, private tool descriptor.
It lets the normal `Runtime` → `AgentRuns` → `Runner` / `RepairChecks` path use cached
Vitest and GitLab MCP dependencies without a custom execution factory or package-manager
bootstrap. It does not authorize work, enable automation, select a model, or certify checks.

With the setting absent, existing execution behavior and configuration identity are
unchanged. With it configured, missing, stale, unsafe or unsupported inputs fail closed;
there is no fallback to downloading packages. Configuration identity includes the descriptor
path and bytes. Readiness qualification rechecks its assets before enablement.

## Owner-prepared layout

The descriptor is a regular, single-link file owned by the local OS owner, with no
group/other permissions, in a similarly private directory. Sibling bundle directories
contain copied dependency files and declared relative links; no bundle may reference files
outside itself. Do not put credentials, operational state or fixture readiness approvals
in these bundles. Preparing/installing real bundles requires separate authorization.

```text
prepared/
  runtime.json
  unit-project/
    node_modules/vitest/package.json
    node_modules/vitest/vitest.mjs
    ...required runtime dependencies...
  gitlab/
    node_modules/@zereight/mcp-gitlab/package.json
    node_modules/@zereight/mcp-gitlab/build/index.js
    node_modules/pino/package.json
    ...required runtime dependencies...
```

The literal `node_modules` name matters for Node's bare package resolution. Virtual-store
layouts are supported through inventoried relative links that stay inside the bundle.
Source files must be private, regular, single-link copies rather than links into mutable
shared caches. Each toolchain/unit/MCP bundle is bounded to 65,536 files/links and
256 MiB; dependency bundles are bounded to 262,144 files/links and 2 GiB; the descriptor
is bounded to 64 MiB.

## Descriptor format

```json
{
  "format_version": 1,
  "projects": {
    "123": {
      "lock_sha256": "<SHA-256 of pnpm-lock.yaml>",
      "config_sha256": "<SHA-256 of vitest.config.ts>",
      "runtime": {
        "path": "unit-project",
        "version": "3.2.4",
        "files": {"node_modules/vitest/vitest.mjs": "<SHA-256>"},
        "links": {}
      }
    }
  },
  "gitlab_mcp": {
    "path": "gitlab",
    "version": "2.3.7",
    "files": {"node_modules/@zereight/mcp-gitlab/build/index.js": "<SHA-256>"},
    "links": {}
  }
}
```

This is a shape example, not usable evidence. `files` must enumerate **every** regular
bundle file, including package metadata and transitive dependencies, with real SHA-256
digests. `links` enumerates each link path and its relative target. Extra/missing files,
changed bytes, external links, incomplete mandatory dependencies, unknown projects and
wrong tool versions are refused. Supported initial cached coverage is approved `unit`
checks with Vitest 3.2.x and the pinned GitLab MCP 2.3.7 package. PG, browser and web-unit
requirements are not silently downgraded to this mode.

### Per-toolchain descriptors (Radar V1.1)

`format_version: 2` adds a `toolchains` map per configured project. A v2 project still
carries `lock_sha256`/`config_sha256`; it may also retain the optional vitest `runtime`.
Each toolchain names the pinned tool, its workspace lock/config inputs, its inventoried
offline cache and its preparation-only network allowlist:

```json
{
  "format_version": 2,
  "projects": {
    "7971": {
      "lock_sha256": "<project input digest>",
      "config_sha256": "<project input digest>",
      "toolchains": {
        "go": {
          "version": "1.25.3",
          "lock_sha256": "<SHA-256 of go.sum>",
          "config_sha256": "<SHA-256 of go.mod>",
          "lock_file": "go.sum",
          "config_file": "go.mod",
          "offline_cache": "cache/go",
          "network_allowlist": ["proxy.golang.org"],
          "runtime": {
            "path": "go-1.25",
            "version": "1.25.3",
            "files": {"bin/go": "<SHA-256>", "cache/go/pkg/mod.txt": "<SHA-256>"},
            "links": {}
          }
        }
      }
    }
  },
  "gitlab_mcp": {
    "path": "gitlab",
    "version": "2.3.7",
    "files": {"node_modules/@zereight/mcp-gitlab/build/index.js": "<SHA-256>"},
    "links": {}
  }
}
```

Supported v2 toolchains are `go` (1.25.x), `node` (22.x) and `python` (3.12.x). `node`
bundles expose `bin/node`, `bin/jest` and `bin/playwright`; Go bundles expose `bin/go`.
`python` is validated and inventoried but not yet selectable by a check kind. The
offline-cache path must be covered by the bundle inventory. Verification remains
network-denying: `GOPROXY=off`, `NPM_CONFIG_OFFLINE=true`, and the existing Node network
guard; a recorded attempt still blocks certification. A non-empty `network_allowlist`
describes permitted preparation egress only and never authorizes check-time access.

Go (`go-vet`, `go-build`, `go-test`), Jest (`jest`) and Playwright `*.spec.ts`
(`playwright`) checks require matching prepared toolchains when `EXECUTION_RUNTIME_FILE`
is configured, and fail closed on missing, stale or mismatched inputs. Python/uv/pytest,
Expo/tsc and buildah remain deferred and are not silently substituted.

## Preparation tool and the first real bundle

`scripts/prepare_toolchains.py` is an owner-run, credential-free preparation tool. It
downloads official Go/Node archives, verifies their published SHA-256 digests, prunes
non-runtime files, installs `jest@29.7.0`, `@playwright/test@1.56.1` and
`@zereight/mcp-gitlab@2.3.7`, inventories every file/link, and writes a private
`format_version: 2` descriptor. It does not enable automation, grant a project or start a
model.

The first measured artifact (2026-11-24) is:

```text
~/.local/state/gitlab-autofix-qualification/radar-toolchains-20261124T112722Z-9f7ad67a/
  runtime.json
  go/        Go 1.25.14, 11,070 files, 189,412,089 bytes
  node/      Node 22.23.5 + Jest/Playwright CLIs, 6,555 files, 168,446,409 bytes
  gitlab/    @zereight/mcp-gitlab 2.3.7, 5,092 files, 31,352,534 bytes
```

Descriptor SHA-256:
`d48ae1c11b7318c4ee2a5246714c087b92ee0150c70f82f46211ce7a8c0e5d3e`.
A real end-to-end run through `VerificationRuntimes.prepare()` and `RepairChecks` produced
`go-vet`, `go-build`, `go-test` (Go 1.25.14) and Jest (29.7.0) evidence with
`network_policy: deny_all_during_verification`.

This artifact is bound to a disposable fixture workspace, not Radar's real lockfiles.
Re-binding it to project 7971 requires the approved read of Radar's `go.sum`/`go.mod` and
`package-lock.json`/`package.json`. Playwright browsers are **not** installed; the CLI and
version are present, but real browser execution needs a separate browser-cache approval.

### Radar 7971 binding (2026-11-24)

`format_version: 2` now accepts monorepo input paths, so a toolchain can name its real
subdirectory lock/config files. Using the local Radar clone at `~/Projects/radar`:

```text
~/.local/state/gitlab-autofix-qualification/radar-toolchains-7971-20261124T124203Z-aebb7582/
  runtime.json
  go/       Go 1.25.14
  node/     Node 22.23.5 + Jest 29.7.0 / Playwright 1.56.1 CLIs
  gitlab/   MCP 2.3.7
```

Descriptor SHA-256:
`4b8d5fd325a85061aad47db55c462cafb785d51ffe537ce8a6f8c9bc7c5ca408`.

Bound inputs (cross-checked against the preserved read-only Radar discovery):

| Toolchain | Lock | Config |
| --- | --- | --- |
| `go` | `backend/go.sum` | `backend/go.mod` (`38d7f412…`) |
| `node` | `frontend/package-lock.json` | `frontend/package.json` (`27ef9418…`) |

`VerificationRuntimes.validate()` and `prepare()` both succeed against the real clone.
Actual Radar check execution is still blocked on **project dependency caches**: the Go
module cache is empty (`GOPROXY=off`) and `frontend/node_modules` is absent, so Jest cannot
resolve `ts-jest`/`jsdom` and Go cannot resolve external modules. A per-project dependency
bundle (or an explicitly approved larger cache) and a check-level working directory for the
`frontend/` Node project are the remaining wiring steps.

### Project dependency bundles (Radar V1.1)

A v2 project may declare optional `dependencies`, materialized beside the toolchains and
wired into the check environment:

```json
{
  "dependencies": {
    "go-modules": {"kind": "go-modules", "version": "v1", "runtime": {"path": "go-modules", "version": "v1", "files": {}, "links": {}}},
    "node-modules": {"kind": "node-modules", "version": "v1", "runtime": {"path": "node-modules", "version": "v1", "files": {}, "links": {}}
  }
}
```

- `go-modules` is a GOMODCACHE tree; `GOMODCACHE` points at the materialized copy.
- `node-modules` is a project `node_modules` tree; it is attached into the Node project
  directory (`workspace/<node_dir>/node_modules`) and the worker keeps a fresh copy exactly
  like the unit flow (the agent view is retained under the clone's `.git/`).
- Dependency bundles use a larger cap than toolchains: 262,144 members and 2 GiB each
  (the descriptor cap is 64 MiB).
- Node checks run from the toolchain's declared project directory (the parent of
  `config_file`), and check paths are rewritten relative to it, e.g. `frontend/src/app.test.tsx`
  runs as `cd frontend && bin/jest --runTestsByPath ./src/app.test.tsx`.
- Verification stays offline: `GOPROXY=off`, `GOFLAGS=-mod=readonly`, `GOTOOLCHAIN=local`,
  and the Node network guard.

The measured Radar artifact with a real Go module cache (2026-11-24) is:

```text
~/.local/state/gitlab-autofix-qualification/radar-toolchains-7971-deps-20261124T130846Z-4d1c0f11/
  runtime.json
  go/          Go 1.25.14
  node/        Node 22.23.5 + Jest/Playwright CLIs
  gitlab/      MCP 2.3.7
  go-modules/  GOMODCACHE, 23,851 files, 603,977,431 bytes
```

Descriptor SHA-256:
`f4cd34b97bf270059d88cfb2710006251fa1ae319d37b815b664ff485b39bf9c`.

A real offline `go-build` of Radar's `backend/` through `RepairChecks` passed with this
cache (`GOPROXY=off`). The Node dependency bundle is **not** built: Radar's
`frontend/.npmrc` requires a private `@devops` registry token (`MA_KIT_TOKEN`), which the
application deliberately strips and denies. Wiring frontend dependencies requires a
separate approved private-registry credential decision; until then Radar Jest/Playwright
checks remain unavailable.

### Scoped frontend registry preparation

The preparation tool now supports building the Node dependency bundle from the real
frontend project with one scoped credential:

```bash
AUTOFIX_FRONTEND_REGISTRY_TOKEN=<scoped-token> \
  uv run python scripts/prepare_toolchains.py \
    --output <private-dir> --project-id 7971 --project-path devops/scripts/radar \
    --workspace ~/Projects/radar --go-dir backend --node-dir frontend \
    --node-install-dir ~/Projects/radar/frontend \
    --node-registry-host gitrepo.xlaxiata.id --node-registry-project 8219
```

- Workspace-local `file:` tarball dependencies referenced by `package.json` or
  `package-lock.json` (for example Radar's `../rum-sdk/*.tgz`) are validated to stay inside
  `--workspace` without symlinks and staged at their workspace-relative paths.
- Before downloading toolchains or running `npm ci`, the tool preflights the private
  registry tarball endpoint in `package-lock.json` and fails closed immediately on HTTP
  401/403 without creating files in `--output`.
- The token is read only from the named environment variable; it is never written to the
  descriptor, bundle, report or logs, and is redacted from preparation errors.
- A temporary npmrc is generated with mode 600 and deleted afterwards. The install
  environment strips host credentials (`MA_KIT_TOKEN`, `NPM_TOKEN`, `CI_JOB_TOKEN`,
  GitLab/webhook secrets, `TEST_PG_*`) rather than inheriting them.
- The bundle is refused if it contains any `.npmrc`, so credentials cannot be captured as
  package bytes.
- The node toolchain records `registry.npmjs.org` and the configured private host in its
  **preparation-only** `network_allowlist`. Verification remains offline and
  network-denying; this allowlist never authorizes check-time egress.
- Optional `--downloads-dir` and `--npm-cache` flags let retries reuse cached archives and
  npm tarballs while still verifying SHA-256 sums and lockfile integrity.
- A missing/empty token fails closed before any install.

The completed full Radar 7971 artifact (2026-11-26) is:

```text
~/.local/state/gitlab-autofix-qualification/radar-toolchains-7971-full-20261126T104904Z/
  runtime.json   24 MiB
  go/            Go 1.25.14, 11,070 files, 189,412,089 bytes
  node/          Node 22.23.5 + Jest/Playwright CLIs, 6,555 files, 168,447,269 bytes
  gitlab/        MCP 2.3.7, 5,098 files, 31,676,449 bytes
  go-modules/    GOMODCACHE, 23,851 files, 603,977,431 bytes
  node-modules/  frontend node_modules, 128,701 files, 87 links, 1,426,294,823 bytes
```

Descriptor SHA-256:
`acaa045fbab231931a7b698d007097385fd0b26f65e1a4f56d2d5b485f67ad15`.

Refreshed on 2026-12-03 against Radar `origin/main` (`5a870435a828`, which added
`github.com/VictoriaMetrics/metricsql v0.87.6` to `backend/go.mod`/`backend/go.sum`;
`frontend/package.json` and `frontend/package-lock.json` unchanged):

```text
~/.local/state/gitlab-autofix-qualification/radar-toolchains-7971-full-20261203T071123Z/
  runtime.json
  go-modules/    GOMODCACHE, 23,965 files, 604,529,055 bytes
  node-modules/  frontend node_modules, 128,701 files, 87 links, 1,426,294,823 bytes
```

Descriptor SHA-256:
`9bd2c9e0e439a42498051c4c1f278786f4441317a9dee412814128a6dda32b50`.
`VerificationRuntimes.prepare()` is per-project opt-in, so `EXECUTION_RUNTIME_FILE` can
point at this Radar descriptor while Banter `7718` continues using its native `rc.20` path.

`VerificationRuntimes.validate()`, `prepare()`, and real offline worker `RepairChecks`
passed against Radar's backend and Next.js frontend (`go-vet` + 382 `go-test` cases on
`backend/services/radar/evaluator`, plus `jest` 29.7.0 `next/jest` + `jsdom` on
`frontend/test/components/radar/shell/radar-shell-utils.test.ts` and
`frontend/test/hooks/useListFilters.test.tsx`) with zero network attempts, fresh worker
`node_modules` replacement, and retained agent view under `.git/`. Playwright browser
binaries remain uninstalled unless separately approved.





The project ID/path/default branch must match configuration. The clone's lockfile and
root test configuration must match the descriptor both before model preparation and
before independent verification. An update to dependencies/configuration requires a new
owner-reviewed runtime descriptor, not a relaxed check or counter reset.

## Owned lifecycle

After existing execution authorization and workspace preparation, the app validates and
copies the bundles into the run's private `state/runtime/<marker>-execution/` directory.
The agent receives a cached unit-tool view and focused direct-Node command guidance.
Its GitLab MCP command uses the prepared package directly; scoped credentials and
read-only/publication policies remain applied by the existing Runner.

After verified agent teardown, the worker retains the agent's `node_modules` view under
the owned clone's `.git/` directory and creates a **fresh** worker view from validated
source bundles. Independent unit checks use direct cached Vitest with one fork, no
file parallelism, and the normal structured-result/candidate/publication guards.
Real network operations are denied for these checks; literal `localhost` lookup is
resolved in memory without querying DNS. Any recorded network attempt blocks certification.

Runtime assets are rechecked before/after verification. Closing a lease does not delete
candidate work or retained runtime artifacts. Claims, attempts, history and publication
remain owned by the existing automation modules. A restart still begins held/Off.

## Qualification boundary

Focused offline tests use disposable files and fake external transports. They are not
live qualification, prepared production assets or permission to start a service. A new
packaged release, native tool/model verification, genuine webhook case, owner-reviewed
readiness records and held production maintenance retain their separate approvals.
