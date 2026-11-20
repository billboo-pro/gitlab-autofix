# G6.5 — local rc.3 MCP remediation release

**2026-11-09 checkpoint. Built and validated locally; not deployed, pushed or activated.**

**Protected-record availability changed — 2026-11-20:** the temporary rc.3 packages
and G6.5 detailed state/evidence referenced below were lost. Both source tags still
resolve to the recorded commits. This ledger is a historical sanitized summary,
not a replacement for missing artifacts/check receipts. Current recovery and its
permission boundary are in [the recovery ledger](live-readiness-g6-5-recovery-evidence.md).

The owner approved the narrow worker-MCP fixes, guarded regressions, coordinated
local rc.3 release and fresh artifact-bound requalification of the existing fixtures.
The [execution plan](live-readiness-execution-plan.md) and
[G6.5 scope](live-readiness-g6-5-plan.md) remain governing. This release does not close
G6.5 or waive mandatory project-resource coverage.

## Immutable source and artifacts

Both repositories use local branch `release/1.0.0-rc.3` and annotated tag
`v1.0.0-rc.3`:

| Project | Tagged commit | Change/remote disposition |
| --- | --- | --- |
| Backend | `cd1a943999cf5f3355aea89b5862919d21dfd975` | Narrow MCP/caller fixes, guarded tests, version metadata and sanitized readiness history; existing origin retained, not pushed |
| Frontend | `a4dec9b55892d627d3fdd8a2050a4e6e5582287b` | Package-version metadata only; no remote |

Versions are `1.0.0rc3` and `1.0.0-rc.3`. Backend dependency resolutions and the
frontend lockfile are unchanged. The contract, policy schema, prompts and supported
state schema `v3` match rc.2. UI, polling, origins and HTTP behavior were not changed.

Protected release directory:
`/tmp/opencode/live-readiness-g6-5-rc3-4ew1hex6/`.
Both backend builds use tagged source; the held fallback changes only the packaged
release-kind marker. Both frontend modes use the same tagged source and unchanged
approved private origin `https://autofix-dashboard.taila1cbb8.ts.net`, plus the two
previously approved local origins. Builds used cached tooling/dependencies offline,
serially under 600-second/2-GiB bounds; no install/sync or package upgrade.

| Identity | SHA-256 / build ID |
| --- | --- |
| Coordinated manifest | `c8a505530e940ff68e71ae91573d68241f7a96255bd98d84ec0d8ee076e4d246` |
| Primary backend wheel | `a0f9668cc939dc0e855ff74cbe28132bfbc67e027804294247b47279cfd3a57f` |
| Held-fallback backend wheel | `efcf732e73355a2ffe3c457f5f15928c560a905dda00c18f537940f1d79b42bb` |
| Primary frontend build | `sha256-01301d954daf44e84580c79607a67aa035f311e8d02a1caaf494781f231a5325` |
| Held-fallback frontend build | `sha256-099a5eb6e45ee5fa73164db352a11a4ddd7e853f1dbd6643b599e1afcaffb798` |

The manifest binds 20 artifact files, both source identities, dependency locks,
toolchain, exact origins and packaged resources; activation/publication are false.
Fresh `package/` and `fallback-package/` extractions match the new wheels. No older
release extraction or historical repository `dist` output was replaced.

## Fix and validation

- rc.2 queried a nonexistent MR IID `"None"` for issue-new. rc.3 propagates the
  originating issue IID explicitly and verifies worker identity, issue/project/
  eligibility and pinned target base through the actual issue/branch read tools.
  Existing/reused-MR strict checks remain; source absence still belongs to the
  backend resolver/publisher, not an inferred MCP error.
- Managed/report-only profiles use pinned MCP 2.3.7's supported most-restrictive
  read-only mode, instead of its rejected/ignored negative-lookahead filter.
  Report-only shell/edit denial and worker-owned publication remain intact.
- **206 guarded G2 cases** and **56 guarded G5 cases** passed; no binding errors,
  owned temporary roots removed. Frontend **98 tests in 13 files**, TypeScript,
  ESLint, changed-source Ruff, offline lock and contract/diff checks passed.
- Actual cached stdio catalog testing exposed 73 read-only tools, then 76 after
  discovery. Explicit write enablement/direct calls were refused without network
  activity; the API escape hatch was not exposed. The first offline harness's
  incorrect tool-error assumption and the corrected JSON-RPC-refusal proof are
  both retained.
- Extracted-wheel authority regressions passed. Primary/fallback Runtime and matched
  static-adapter checks stayed held, constructed zero execution adapters and opened
  no native listeners. Fallback enablement with matching identities was refused
  `held_fallback`. An earlier helper's hard-coded source-fixture release ID was
  correctly refused; that failure remains separate from the corrected artifact-bound
  fallback pass.
- All 36 old rc.1/rc.2 artifact files, four annotated tags and both rc.2 branch
  pointers were verified unchanged. These notes follow tagging and do not repoint
  the release.

## Fresh worker qualification — separate from release validation

The original 40-read CI-planning budget was exhausted. The owner separately approved
exactly three metadata-only GETs (identity and the two frozen mutable CI branches),
100 KiB/90 seconds, without retry or repinning. All passed, retaining 3,690 response
bytes; the old ledger is unchanged. Fresh actual rc.3 worker MCP authority then
passed for the existing owned issue and unchanged frozen target base.

The one explicitly reviewed rc.3 admission preserved refused jobs #1/#2 exactly and
produced disposable job **#3**: agent claim `prepared`, independently observed fixed
**10-case** pass, verified non-force worker delivery and one owned worker-created MR.
The disposable Runtime stopped normally and is held again. The 15-minute CI waiter
then reached its bound, without a settled pipeline. One subsequent read-only snapshot
confirmed the same delivered head/owner/source, with **17 successful jobs, six created
and one running**, no failed jobs or bridges. This is not CI success or complete issue
acceptance. No retry, cancellation, manual job play, runner/config change or further
coding occurred; the remaining batch is held pending the bounded-observation decision.

One coding application-agent launch used 22 of 24 configured steps, peak 1,101 MB
under the 4-GiB cap, with no repetition/context anomaly. Observed usage: 54,304 input,
634,368 cache-read, 2,617 output and 3,129 reasoning tokens. OpenCode reported an
estimated **USD 0.19510272**; the conservative quote pricing cached tokens at the full
input rate is **USD 0.6772224**. Neither is an invoice or strict dollar ceiling.
The earlier tiny preflight and its evidence remain separate; failed/partial application
launches count against the original three-coding/one-report bound, without refunds.

### Later read-only recovery observation — 2026-11-20

The owner separately approved reconciliation after the protected checkpoint was
lost and the existing issue/MRs were found closed. The retained issue-new source
head matches its worker MR candidate marker and now has a settled head-bound
pipeline with **24 successful jobs and zero bridges**. The seed's recovered current
head has 17 successful/one failed/six skipped jobs, zero bridges and no active jobs;
the failure cause and lost original seed head pin remain unverified. Collections
were complete. No coding was resumed or missing local check evidence recreated.
See [the recovery ledger](live-readiness-g6-5-recovery-evidence.md) for exact scopes,
durable receipts and the separate preparation/requalification decisions now needed.

## Records and remaining gates

Release receipts: `evidence/release-validation.json`, `local-release-identity.json`,
`preservation-preflight.json`, source/build/check logs and the canonical manifest in
the protected rc.3 directory. Private fixture IDs, credentials, code/CI responses and
worker reports remain in `/tmp/opencode/live-readiness-g6-5-g7diptfj/`; repository notes
contain only sanitized results.

Issue-existing, separate repair, reporting and settled current-head CI remain to be
qualified within the approved scope. PG/browser/other mandatory coverage remains
unqualified; the initial unit-backed batch alone cannot establish General Automation
readiness. Teardown is owned close-only, retaining branches/candidates/jobs/claims/
history/evidence. G6.6 installed-unit/venv/state/account/backlog/production serving and
activation remain separately gated. Tailscale/Funnel/SSH and laptop Pritunl are unchanged.
