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
shared caches. Each bundle is bounded to 65,536 files/links and 256 MiB; the descriptor
is bounded to 8 MiB.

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
