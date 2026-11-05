# G2 runner, Git guard and package slice — source-only evidence

**2026-11-04. Source checkpoint; not G2 exit, a release or Live Readiness.**

The owner read the policy evidence and approved continuation within the confirmed
[G2 seams](live-readiness-g2-spec.md). Source-only limits and the
[execution plan](live-readiness-execution-plan.md) remain governing.

## Runner support

- Worker-owned checks now observe runner versions through their injected execution
  adapter, before requesting the relevant tests/helper. Version commands have owned
  logs and verified teardown; each check retains its runner-version observation.
- The current Vitest CLI adapter supports **3.2.x**, not arbitrary major versions.
  Vitest 4 removed `minWorkers`, used by the existing bounded command. Wrong major/
  minor, prerelease, missing output and failed version probes refuse publication;
  a nominally passing report cannot override missing compatible-runner proof.
- The existing native browser helper's **Playwright 1.52.0** pin is now independently
  version-checked before requesting the helper. An incompatible version stops there.
- The version fixtures are in-process producers. No real pnpm, Vitest, Playwright,
  browser, PG server/client or model process ran. Compatibility support is not
  current security-patch approval, meaningful project oracles or installed capability.
  Required unsupported versions remain a blocker, not a silently substituted command.

## Git process permissions

Non-launching red → green probes exposed requests that could reach the launch
boundary for helper overrides, arbitrary hook settings, executable overrides,
output escapes and unowned remotes. A second conditional Python audit fence stopped
every such request **before native Popen execution**. No forbidden helper or escaped
repository was actually executed/read/written. The fence's failure diagnostics were
adjusted to avoid retaining the ambient environment in its exception frame.

The guarded G2 lane now:

- Allows only reviewed command-specific Git flags and bounded fixture configuration.
- Resolves explicit/local `origin` transports and clone destinations inside the
  runner-owned root; refuses includes, filters, helper configuration and path escapes.
- Constructs an isolated child environment instead of copying ambient variables;
  system/global config and non-file transports remain disabled.
- Disables ordinary hooks, filesystem-monitor helpers and signing. The only hook
  override permitted is the exact worker-created, privately owned code and bound
  remote/candidate/ref, checked again for changed bytes.
- Refuses alternate executables, pre-exec callbacks and passed file descriptors.
  G1's default process/network prohibition remains separate and unchanged.

These are trusted-fixture/same-user soft guards, not adversarial containment. The
worker also rechecks its generated hook before ordinary non-force delivery. The
absence guard negative now uses the exact candidate against an already-created ref,
rather than relying on a backwards/non-fast-forward candidate to obtain refusal.

## Added selected cases

| Cases | Observed result |
| --- | --- |
| Unsupported/missing Vitest version proof (5) | No test request or publication; work and charged budget retained |
| Incompatible Playwright version (1) | No browser-helper request; owned fake leases cleaned |
| Forbidden Git option/config/executable/hook/path requests (8) | Rejected by the primary guard before launch |
| `origin` resolving outside owned state (1) | Refused before transport/launch |
| Worker hook changed after creation (1) | Changed code is not an approved process |

All **16** added cases passed, alongside the existing permitted Git and worker
publication cases. Positive worker fixtures retain the observed fake Vitest version
and meaningful file/case-count assertions; version output alone is not verification.

## Source package and contract compatibility

- Added the reviewed v1 policy schema to the existing Hatchling wheel resource
  declarations, preserving prompt and monitoring-contract mappings.
- Read-only source checks found **3 required resource mappings and 6 required modules**;
  all declared source paths exist and the policy JSON Schema is valid.
- Offline monitoring contract validation passed: **20 operations, 283 references,
  10 examples**. No public frontend declaration or production bundle changed.
- No dependency installation/update, wheel/package/release build, extraction of an
  installed release, source commit/tag/push or deployment occurred. These declaration
  checks do not establish G5 artifact compatibility or a versioned release.

## Fresh results and checkpoint

- **183 selected tests passed:** 121 G2 cases plus 62 approved G1/auth/account
  regressions. Focused lint passed and **22 files** passed format checking.
- `git diff --check`, source package declarations and offline contract checks passed.
- Protected source/result checkpoint:
  `/tmp/opencode/live-readiness-g2-runner-guard-evidence-byOPrIr9/`.
  Source/toolchain hashes and sanitized output are retained; source remains uncommitted
  with preserved owner work at baseline HEAD
  `60a0d8d501d99bd98e57c6d63567f9b090dea83e`.
- Owned fixtures were cleaned after assertions. Operational state/accounts/backlog,
  installed services and company GitLab remained untouched in this slice.

Primary source references: [Vitest 3.2.4 reporters](https://github.com/vitest-dev/vitest/blob/v3.2.4/docs/guide/reporters.md),
[Vitest 4 migration](https://vitest.dev/guide/migration),
[Hatch forced inclusion](https://hatch.pypa.io/latest/config/build/#forced-inclusion).

## Remaining G2 work

Perform the final confirmed-matrix completeness review and bind per-case identities
to the complete sanitized ledger before requesting owner acceptance. Any uncovered
mandatory case stays blocked. Actual installed/security/project/transport facts and
native cleanup remain deferred to separately authorized later gates. G3 onward,
live/operational work, source versioning and activation remain held.
