# G2 publication slice — source-only evidence

**2026-11-04. Publication slice checkpoint; not G2 exit or Live Readiness.**

The owner reaffirmed G2 approval. Work remains within the confirmed
[G2 interfaces/test seams](live-readiness-g2-spec.md) and
[execution plan](live-readiness-execution-plan.md). No additional owner action or
live access was needed. Final G2 acceptance and later-stage permissions are separate.

## Source corrections and observed red → green behavior

- Reused-issue delivery previously ignored a competing MR appearing after checks
  or branch delivery. The publisher now requires the original unique association
  before pushing and when verifying delivery; it does not retarget or duplicate.
- Fresh MR identity/head and Automation Owner checks previously permitted stale
  authority. They now bind the observed MR and revision to the original target.
- Absent issue branches lacked a protection-rule observation. A narrowly typed
  read now checks complete protected-branch names/patterns, including inherited
  rules, while malformed/unsupported observations refuse publication.
- New-MR verification previously discarded the creation response and filtered
  foreign competing MRs out of its uniqueness decision. It now binds the returned
  IID and verifies uniqueness across branch and related-issue observations.
- New-MR creation now rechecks target base, owner, default branch and protection
  after branch delivery. Changed authority preserves the branch and stops MR creation.
- A candidate changed during delivery could replace the independently checked
  revision in the conclusion. The publisher now revalidates the candidate after
  acknowledging branch delivery, retaining the checked revision and partial effects.
- Malformed post-write observations previously escaped the publisher and hid known
  delivery in a default report. They now produce an unverified, Human-Required
  conclusion retaining known partial observations.
- The MR sender inherited the shared GET session's retry configuration. It now
  uses its own bounded, redirect-disabled session with `max_retries=0`.
  Stubbed HTTP tests cover success, read timeout, conflict and invalid JSON, with
  one write attempt and bounded worker-owned non-closing metadata.

## Selected publication matrix

All **34** cases in `tests/test_general_automation_publication.py` passed:

| Cases | Observed behavior |
| --- | --- |
| Original guard cases (2) | Exact advertised head and one new non-force ref |
| Competing reused MR after checks (1) | No push, target switch or new MR |
| Competing issue MR after push (2) | Partial branch retained, no duplicate creation, reconciliation required |
| Changed owner after checks (1) | Passing checks do not authorize the old owner's publication |
| Branch appearing after absence read (1) | Actual pre-push guard refuses an otherwise possible fast-forward |
| Source advancing after head read (2) | Actual guard refuses the intermediate ancestor; no silent repinning |
| Creation-response IID mismatch (1) | Another observed MR cannot replace the admitted creation identity |
| Foreign/competing branch or issue MR (2) | Uniqueness cannot be manufactured by filtering foreign records away |
| Unknown creation responses (2) | Branch/effects retained, one attempt, no replay or retry |
| Unavailable MR observation after creation (1) | Branch/MR retained, incomplete evidence held |
| New-branch protection/unknown authority (2) | No branch or MR delivery |
| Target advancing after branch delivery (1) | Branch retained; no MR against a repinned base |
| Owner/default/protection changing after branch delivery (3) | Branch retained; new MR write refused |
| Lost push response, all coding classes (3) | Real local Git effects retained; unacknowledged result held without retry/refund |
| MR head/IID changing before push (4) | Original MR and revision remain bound; no delivery |
| Candidate replacement during delivery (1) | Untested replacement is not certified; no rollback of observed effects |
| Worker HTTP sender outcomes (4) | Zero-retry configuration, one attempt, safe non-closing metadata |
| Malformed post-write observation (1) | Known partial delivery retained, no speculative pass |

Tests use real worker checks/revision observation over owned temporary Git, fake
candidate/check/GitLab dependencies and the approved pre-push guard. The HTTP
sender tests stub Requests at its external request interface; no HTTP connection
or company GitLab operation occurred. Fixture ref setup models competing writers;
it is not a source-repository operation or permission for force publication.

The actual Git cases establish advertised expected-head/absence refusal. They do
not establish a live transport, remote receive-pack installation, company rights,
native model/MCP capability, meaningful project tests, CI or complete issue acceptance.
Source review must still account for unsupported coverage and transport assumptions.

## Fresh results and checkpoint identity

- **141 selected tests passed:** 79 current G2 cases plus 62 approved G1/auth/account
  regressions. No broad/native suite was run.
- Focused Ruff lint passed and **22 files** passed format checking.
- `git diff --check` passed. No frontend source or bundle changed in this slice.
- Backend HEAD remains `60a0d8d501d99bd98e57c6d63567f9b090dea83e`; source remains
  uncommitted and includes preserved owner work. HEAD is not a release/content identity.
- Protected result/source checkpoint:
  `/tmp/opencode/live-readiness-g2-publication-evidence-aPxUDuhZ/`.
  `selected-tests.txt`, `ruff-check.txt`, `ruff-format.txt`, `diff-check.txt` and
  `source-identities.json` retain sanitized output and source/toolchain hashes.
  Case bindings were asserted before disposable fixture cleanup; the final per-case
  G2 ledger is still pending. The earlier lifecycle checkpoint remains historical.
- Owned temporary clones, state and reports were cleaned after preservation
  assertions by the guarded runner. No operational state, accounts, backlog,
  service, source-repository commit/tag/push or activation was performed.

Primary references consulted for source semantics, not live capability:
[GitLab protected branches](https://docs.gitlab.com/api/protected_branches/),
[GitLab MR creation and asynchronous fields](https://docs.gitlab.com/api/merge_requests/),
[Requests sessions/retries](https://requests.readthedocs.io/en/latest/user/advanced/).

## Next authorized work

Use the [G2 checkpoint](live-readiness-g2-checkpoint.md) to continue source
policy/coverage/runner/guard/package compatibility review and close any remaining
confirmed-matrix gaps. Bind the complete sanitized ledger before requesting owner
G2 acceptance. G3 onward, operational/live work, source versioning and activation
remain held; no further permission is inferred from this slice.
