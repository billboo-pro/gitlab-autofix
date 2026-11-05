# G2 policy and run-authority slice — source-only evidence

**2026-11-04. Completeness review in progress; not G2 exit or activation.**

The owner read the G2 checkpoint and authorized continuation of the next source
step. The [confirmed G2 seams](live-readiness-g2-spec.md) and
[execution plan](live-readiness-execution-plan.md) continue to govern. This slice
used only private disposable policy/profile data, SQLite, owned local Git and fake
dependencies. No operational policy, state, account or backlog was inspected or changed.

## Red → green corrections

- **Reviewed bounds:** exact check files now reject dot/empty path aliases, DEL
  characters and paths over 512 characters. Changed-file constraints reject DEL
  and overlong values; Automation Owner IDs obey the reviewed positive-ID bounds.
- **Fresh supplemental authority:** adding, removing, making public or symlinking
  a supplemental profile invalidates the prior authorization. Reloading preserves
  fixed-head validation rather than relying only on a cached byte hash.
- **Standing scope remains authoritative:** supplemental handoff manifests cannot
  authorize files outside standing scope. Independent checks cover all newly
  reachable history from the original base, even before a handoff scope base.
  A supplemental scope exclusion requires its bound reviewed integration tree.
- **Unsupported scope refuses early:** web-unit files outside the supported
  `apps/web` layout and deliverable checks outside allowed changed-file scope are
  refused during policy loading. No replacement check or implicit permission is added.
- **Qualified rule binding:** project/rule coverage cannot exceed the grant's
  declared intake/event/target classes. Worker, Agent Run and publication admission
  bind the exact standing policy/rule snapshot, set fingerprint and Automation Owner
  to qualified coverage; matching selectors alone are insufficient.
- **Request ownership:** a job ID/event cannot be reused under a substituted
  request key to change execution or Pipeline Claim semantics.

## Additional observed cases

| Confirmed seam | Added cases | Result |
| --- | --- | --- |
| Standing policy load/current binding | 17 | Unsafe paths/IDs, changed supplemental presence/privacy, expanded handoff files and unsupported runner/create scope refuse |
| Activation/worker authority | 7 | Over-broad coverage, mismatched policy/rule/fingerprint and substituted request key refuse without charging or claiming |
| Worker checks over owned Git history | 2 | Standing and supplemental scope cannot be bypassed with a handoff scope-base argument; candidate work is retained |

All **26** added cases passed. Original fresh-target, meaningful reporter parsing,
lifecycle, publication and G1/account/auth regression selections remain passing.
The history fixtures use owned ordinary commits; no merge, arbitrary helper, agent,
browser, PG client/server or model process was executed. A metadata-only handoff
fixture was not applied as a patch or presented as a meaningful implementation.

## Fresh results and source checkpoint

- **167 selected tests passed:** 105 G2 cases and 62 approved G1/auth/account
  regressions. Only the confirmed selections ran; no broad/native suite.
- Focused Ruff lint passed; **22 files** passed format checking.
- `git diff --check` passed. Frontend source, contract declarations and bundles
  were unchanged in this slice.
- Protected source/result checkpoint:
  `/tmp/opencode/live-readiness-g2-policy-evidence-xTqeOX3f/`.
  `selected-tests.txt`, `ruff-check.txt`, `ruff-format.txt`, `diff-check.txt` and
  `source-identities.json` retain sanitized output and source/toolchain hashes.
  Case bindings were asserted before disposable fixture cleanup; the final G2
  per-case evidence ledger remains pending.
- Backend HEAD remains `60a0d8d501d99bd98e57c6d63567f9b090dea83e`. The source is
  uncommitted and includes preserved owner work; neither HEAD nor this checkpoint
  establishes a release. Earlier checkpoints remain historical, not current identities.
- The guarded runner cleaned its owned state/clones/reports after preservation
  assertions. No source-repository commit/tag/push, operational maintenance or
  activation occurred.

## Remaining source work

Continue from [the G2 checkpoint](live-readiness-g2-checkpoint.md): finish runner
version/capability support, Git fixture process guards and package/source compatibility,
then close remaining confirmed-matrix gaps and bind the complete sanitized ledger.
Actual installed runners, project rights, native teardown and meaningful live oracles
remain unqualified and gated; unsupported mandatory coverage stays blocked.

Owner review of complete G2 evidence is still required. G3 onward, live/operational
access, source versioning and activation remain held; no new permission is inferred.
