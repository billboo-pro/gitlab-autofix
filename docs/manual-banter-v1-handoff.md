# Manual Banter V1 — implementation plan and new-session handoff

Read this guide when continuing the owner's **manual, Banter-only V1**. It supersedes
the unattended MR-only rollout and the two-project V1 proposal **for future V1 work**.
Historical evidence and consumed allowances remain valid and preserved.

## Start here: scope, status and authority

**Status:** the manual V1 implementation and production deployment have not started.
Existing queue/MR/monitoring functionality can be reused; manual-only admission and
the ready-issue dashboard still need implementation. The current instruction
authorizes this documentation, not source implementation, paid execution or deployment.

### Confirmed V1 decisions

| Item | Decision |
| --- | --- |
| Automation Owner | GitLab user **2611** |
| Project | **7718**, `devops/scripts/banter`, default target branch `main` |
| Issues | Open, assigned to 2611, labelled `ready-for-agent` |
| MRs | Open, authored by 2611; display all observed pipeline statuses |
| MR fixing | Only an eligible current failed MR pipeline |
| Trigger | Authenticated user confirms **Queue fix**; webhook/label/pipeline events never enqueue V1 work |
| Queue | One persistent FIFO queue, one agent at a time |
| Delivery | Worker-controlled non-force publication after Required Checks pass |
| Missing/failing checks | Preserve candidate; show **Needs review**; publication stays blocked |
| Dashboard | Existing private origin, individual operator accounts |
| Step 6 | **Minimum existing-check/runtime gate in V1**; expanded verification work deferred |
| Deferred | Project **7971/Radar** entirely to V1.1; unattended execution, automatic job retry, budget UI, priorities/bulk work, auto-merge/issue closure/deployment |

The Automation Owner determines issue assignment/MR authorship eligibility. A Dashboard
Operator is the authenticated human choosing work; these identities are not interchangeable.
Use `GLOSSARY.md` for the remaining domain terms.

### Approval matrix

| Action | Authority at this checkpoint |
| --- | --- |
| Read this guide and existing local source/evidence | Preparation only; preserve protected content |
| Manual V1 source changes and owned no-model tests | **Requires implementation/test-scope approval** |
| New company/provider metadata reads, dependency preparation or native fixture starts | Requires a bounded scope when not already included in implementation approval |
| Real model launch, fix target, branch/MR creation or repair push | **Requires exact live qualification/execution approval** |
| Operational state copy/migration, accounts, configuration or unit changes | **Requires maintenance approval** |
| Production serving or manual-service enablement | **Requires separate start/enablement approval** |

A planned publication feature is not permission to publish now. An instruction to
read/continue this guide is not a blanket grant for all later stages. If approval is
missing, report the next bounded checkpoint and ask for that scope.

## Resume procedure

1. Read applicable repository instructions and inspect the current directory, branch
   and working changes. Preserve unfamiliar/user changes.
2. Confirm that the task is still this V1 scope; retain already-confirmed choices rather
   than reopening them without a real blocker.
3. Report which implementation/fixture/live/maintenance scope is actually approved.
4. Inspect the relevant source modules listed below, then work only on the approved
   stage. Update the handoff with observed progress, not anticipated passes.

**Resume completion:** current worktree, approved stage, unchanged V1 scope and next
small checkpoint are explicit. No runtime/model/publication is started merely to inspect status.

## Implementation steps

### 1. Freeze the Banter-only contract

- Permit project 7718 server-side. Project 7971 remains outside the V1 allowlist, even
  if a request supplies its ID; keep its discovery evidence for V1.1.
- Use owner 2611 for issue assignee/MR author filtering; keep operator authentication separate.
- Recheck issue readiness and current failed-MR authority at admission and execution.
- Show green/running/canceled/unknown MR pipelines without granting repair permission.
- Retain human review for ambiguous targets, unsupported requirements and unsafe changes.

**Complete when:** source tests prove that UI selection cannot bypass project, owner,
readiness, pipeline/revision or target restrictions.

### 2. Implement genuine manual-only admission

Reuse the Automation/Operator Controls/Runtime interfaces, but introduce an explicit
manual-only capability/mode. **Pipeline Off is not this mode:** current Off also blocks
manual runs. The existing MR-only qualification reader requires both webhook/manual
coverage and does not admit issue delivery; simply bypassing it is not an implementation.

- Only an authenticated, idempotent **Queue fix** Operator Action admits new work.
- The backend chooses fresh authority; the browser supplies resource identifiers,
  not an overriding branch/SHA/prompt/test command.
- Authenticate/acknowledge webhook deliveries as ignored, with no V1 job/claim/launch.
  Preserve the existing hook and ingress configuration.
- Read-only inventory refresh may update views, never enqueue fixes.
- Retain explicit owner enablement, held startup and cancellation/cleanup protections.
  Scope any manual-mode qualification to its actual behavior; do not install fake approvals.

**Complete when:** manual actions admit exactly one eligible job, webhook events admit
none, and the new mode is enforced by the backend rather than hidden UI controls.

### 3. Add the Issues view and simplify the MR view

Reuse existing authenticated views, polling and Operator Action handling.

- **Issues:** IID/title, assigned owner, readiness, related/latest job, GitLab link,
  Queue fix and associated Cancel affordances.
- **MRs:** IID/title, source-to-target branch, latest observed CI, related/latest job,
  GitLab link, Queue fix only when eligible, and associated Cancel.
- Use a fixed Banter label instead of an unnecessary multi-project/owner picker.
- Add a bounded shared ready-issue snapshot module alongside the owned-MR snapshot
  module; keep pagination, stale/unavailable data and request/error limits explicit.
- Reuse two-second job polling and the shared bounded metadata cache. An MR list
  response may omit pipeline details; obtain required status through the backend's
  bounded reads, not a fabricated status or per-tab request explosion.

**Complete when:** issues/MRs display truthful metadata and eligibility; both operators
use the same owner/project scope; stale responses and duplicate clicks remain fenced.

### 4. Reuse a persistent serial queue

```text
Confirmed Queue fix -> validated queued job -> one worker claim
-> prepare -> analyze/fix -> independent checks -> publication -> final report
-> next already-confirmed queued job
```

- Use one worker globally; wait for finalization/owned cleanup before the next job.
- Preserve durable idempotency, busy-resource/branch coordination and associated issue/MR conflicts.
- Allow canceling queued/running jobs; preserve reports, claims, attempts and candidate work.
- **Proposed safety default to confirm with implementation approval:** retain queued
  work paused after restart; mark interrupted active work for review. Resume only
  through an explicit operator decision and fresh authority, never replay uncertain effects.
- Interpret “no auto retry” as no automatic new fix job after a failure. A later
  deliberate user choice is new work, not a resumed agent or refunded history.

**Complete when:** several manually selected fixture jobs execute one at a time;
duplicates, cancellation and restart cannot create unexpected execution/publication.

### 5. Wire MR and issue fixing through the normal worker

**Failed MR:** resolve fresh owner/project/pipeline/source authority; inspect failure
evidence; prepare an owned checkout; run the selected model for a local candidate;
perform Step 6; worker non-force pushes only the intended existing source branch and
independently verifies delivery. Report infrastructure/permission problems for review.

**Ready issue:** resolve fresh assignment/readiness and requirements; reuse one
unambiguous eligible associated MR, or prepare one new issue branch/MR; produce a
candidate and relevant verification; perform Step 6; publish and return the MR link.
An ambiguous/existing unowned branch is a review-required outcome, not overwrite permission.

The model's GitLab access remains read-only. Keep real CI/settings/secrets changes,
direct default-branch pushes, merges, automatic issue closure and deployment outside
the default fix scope unless separately authorized.

**Complete when:** both interfaces produce either verified intended delivery or an
honest review-required result, with source/target authority and candidate history preserved.

### 6. Minimum Required Checks and runtime gate — stays in V1

**Reuse existing Banter verification. Do not build an advanced checking framework for V1.**

1. Identify the approved Required Checks relevant to the selected change. Look up
   current Banter scripts/configuration rather than caching stale commands in this guide.
   The prior eight-case fixture is not a universal test for arbitrary issues.
2. Prepare the required tools/dependencies through the existing owned, validated path.
   Keep missing capabilities visible; avoid unreviewed package-manager bootstrap or
   changing CI/configuration to make a check pass.
3. After verified agent teardown, have the worker independently run those checks
   against the final clean candidate. Agent “tests passed” text is not Verification Evidence.
4. Bind results to that exact revision. Missing, failed, canceled, timed-out or stale
   Required Checks block publication; retain work and show **Needs review**.
5. Keep functioning private provider configuration/redaction, owned process cleanup,
   one-agent concurrency, basic memory/time limits, read-only model-side GitLab access
   and worker-only non-force publication in the normal packaged path.

Known runtime follow-ups to verify, not assume solved:

- The trial used private model configuration and a redaction subclass. Normal
  `Settings.secrets` explicitly includes GitLab/webhook/PG secrets, not a selected
  provider credential. Prove correct selected-provider handling/redaction with fake secrets.
- The trial's model watchdog was external. A model-step setting is not a wall-clock
  limit; rc.6 has no dedicated model-timeout setting. Choose/prove supported normal-path
  enforcement if retaining the proposed timeout, instead of inventing an environment option.
- Proposed starting resource limits are one agent, 4,096 MiB agent memory, one independent
  check worker up to 2,048 MiB and a bounded job runtime. Confirm them in the implementation scope.
- Budget UI/new financial-cap machinery is deferred. Preserve existing history/counts;
  do not treat this as authorization for new paid requests or a strict dollar ceiling.

Defer expanded coverage, automatic test selection, additional runners, Radar Jest/Go
support and nonessential runtime refactoring to V1.1. Existing mandatory checks are
not waived by deferring that expansion.

**Complete when:** passing checks certify only their exact candidate; every failed/missing
check blocks the worker push; private runtime/cleanup safeguards work without the trial controller.

### 7. Show honest activity and outcomes

| Display | Required meaning |
| --- | --- |
| Queued/Pending | Waiting for the single worker |
| Running | Preparing, analyzing/fixing, checking or publishing; observed phase/last output |
| Canceled | Cancellation finalized with known owned cleanup; retained delivery still visible |
| Done | Required Checks passed and worker Publication was verified |
| Needs review/Failed | Missing checks/capability, authority change, failed verification or other blocker |

Reuse safe logs, check results, changed-file summaries and publication links. Keep
GitLab CI and complete issue acceptance separate from Job Lifecycle/Publication.
A new failed pipeline never auto-queues V1 work. Raw tool/reasoning streams, budget
panels and a new streaming architecture are not V1 requirements.

**Complete when:** UI reflects backend observations, never “agent exited = fix succeeded,”
and cancellation is not reported as publication rollback.

### 8. Validate no-model fixtures, then exact approved live cases

Under the approved fixture scope, test manual-only admission, issue/MR eligibility,
project-7971 rejection, duplicate clicks, one-worker FIFO, associated-target conflicts,
queued/active cancellation with owned native children, restart preservation, check
failure/missing-result blocking, stale-head refusal and operator/auth/session isolation.
Use synthetic external authority/credentials and owned temporary state for unsafe negatives.

Only after those pass, obtain approval for representative existing Banter ready-issue
and eligible failed-MR cases: exact IDs, fresh heads/base, requirements/checks, allowed
changes, model/time/memory limits and branch/MR/push effects. Use the actual dashboard
and normal packaged manual path. Nothing in discovery automatically selects a live target.

**Complete when:** recorded fixture results pass and separately authorized live cases
demonstrate normal manual admission, independent verification, intended delivery and cleanup.
Missing approval/eligibility stops the stage, not a speculative reseed or automatic retry.

### 9. Package and install the private manual-only candidate

After launch-critical edits settle, create an identified coordinated candidate under
release approval. Preserve historical tags/artifacts/dist; changed source gets a new
identity, not a moved rc.6 tag or relabeled old pass.

Under separately approved maintenance, preserve/rehearse actual operational state,
install the paired candidate/configuration/tools, keep individual accounts and the
existing private origin, and start only in the approved paused/held manual mode.
Verify private HTTPS/account/audience/peer/cookie/CSRF behavior, cancellation/restart,
manual-only admission and truthful metadata. Keep newer auth/audit effects; rollback
uses a compatible held fallback, not an older database overwrite.

Obtain explicit final manual-service enablement. Future paid work starts only from
authorized user selections; publishing the feature or installing the app alone is
not consent to arbitrary jobs. Keep startup/autostart policy exactly as approved.

**Complete when:** the installed candidate matches its approved identity, private
operators can safely queue supported Banter work, original state/history remain intact,
and webhook/restart events cause no unexpected agent or publication.

## Current source seams to inspect

All bare backend filenames in this list are under `src/autofix/`.

- Manual admission/idempotency/cancel: `src/autofix/controls.py`, `monitoring_app.py`, `automation.py`.
- Issue/MR selection: `targets.py`, `rules.py`, `gitlab.py`, `owned_merge_requests.py`.
- Serial execution/history: `runtime.py`, `store.py`, `worker.py`, `agent_runs.py`.
- Minimum checks/publication/cleanup: `repair_checks.py`, `publication.py`, `processes.py`,
  `verification_runtimes.py`, `runner.py`, `config.py`.
- Dashboard: frontend `src/screens/MergeRequests.tsx`, job/detail views, control/auth modules
  and matching OpenAPI/types. Inspect the selected frontend worktree before editing.
- Manual-mode authorization: inspect `release_qualification.py`; preserve the old
  unattended reader's behavior and add/adjust the correct explicitly manual contract.

Use the same small interfaces for callers and tests. Reuse deep modules rather than
adding pass-through layers or replacing normal worker verification with a trial adapter.

## Evidence and worktree reference — load only when needed

### When locating source/release work

Guide/source worktree:
`/home/hrywi/.local/state/gitlab-autofix-qualification/runtime-integration-source-20261121T055510Z-0e298cab/source/`.

Frontend rc.6 metadata worktree:
`/home/hrywi/.local/state/gitlab-autofix-qualification/runtime-integration-source-20261121T055510Z-0e298cab/gitlab-autofix-frontend/`.

At the pre-guide snapshot, backend was clean on local `release/1.0.0-rc.6`, commit
`93d613844a88a70efb828e92097043afadfb1b84`; frontend tag commit was
`0c73eba7c919c13e5e3c79f16d20b5eac9d2aa0b`. Original project worktrees remain separate.
This guide is a documentation change; inspect actual worktree state before using it.

### When auditing the earlier live case

Completed rc.6 webhook-to-CI confirmation:
`/home/hrywi/.local/state/gitlab-autofix-qualification/mr1372-rc6-ci-confirmation-20261121T185117Z-b1a9fadb/evidence.md`.

It proves Job #4, actual webhook pipeline 850740, one native selected-model launch,
8/8 independent checks, worker commit `f5b5460cf1120b102663cd94eba2c3178651bb6a`
and later owner-approved CI confirmation 850747 with 24 successful jobs. Original
timeout/pending receipts are preserved. It is not a manual V1 implementation/pass.

MR !1372 is an open/unmerged qualification fixture; its retained attempt count is 2.
The extra model launch and seed/repair pushes are consumed. Preserve Jobs #1–4 and
claims; keep this fixture unmerged and obtain any new execution scope explicitly.

### When reusing cached tooling or readiness findings

Read `docs/prepared-execution-runtime.md` for descriptor/ownership/inventory/lifecycle
rules and unit-only limitations. The current descriptor hash is
`58770aa001671a448819062d57a7a682cf1ef2ea75f80342e1891a881eb7d0ae`; literal
MCP `node_modules` matters. Preparing/installing new real bundles requires approval.

Canonical rc.6 release directory:
`/home/hrywi/.local/state/gitlab-autofix-qualification/mr-only-rc6-20261121T095438Z-83d6a72f/`.
Manifest hash:
`fd0ac7fd9f3c3a111bd316b1c1c2e8a3847a5df180632485575a5a69ac9ce975`.
All 18 artifacts were reverified; these identities stay historical if V1 source changes.

Prior read-only readiness review:
`/home/hrywi/.local/state/gitlab-autofix-qualification/rc6-readiness-review-20261121T191413Z-5f29bf38/readiness-review.md`.
Its unattended coverage requirements are not automatically the manual V1 contract;
its evidence/production-binding/preservation warnings still matter.

### When refreshing metadata or planning V1.1

Dated read-only Banter/Radar discovery:
`/home/hrywi/.local/state/gitlab-autofix-qualification/manual-v1-discovery-20261121T214335Z-be08c012/evidence/discovery.json`.
Banter had two ready issues and three owned open MRs in that snapshot; MR list
responses omitted pipeline detail. This does not freeze a currently eligible repair target.

Radar's corrected, separately approved remaining config reads are retained under
`/home/hrywi/.local/state/gitlab-autofix-qualification/manual-v1-radar-checks-continued-20261121T222035Z-9ca7b758/`.
Use them only for V1.1; Radar frontend is Jest/Playwright and backend is Go. The initial
reader failure and cumulative read budgets remain preserved, not refunded/retried.

### Preservation guardrails

Use existing credentials privately only in an approved scope; keep original auth/key
inventories and secret-bearing output outside the work. Preserve GitLab/Banter CI and
ingress configuration, historical releases and the original untracked document:
`/home/hrywi/Projects/gitlab-autofix/docs/live-readiness-g6-5-rc4-evidence.md`.
Keep that document unchanged and uncommitted. Record any new evidence separately.

## Handoff completion and deadline handling

Target small checkpoints: manual gate/list views; dummy serial queue/cancel; minimum
checks/publication; authorized live cases; paired private install/smoke checks. Report
changed files, actual results, preserved effects, blockers and the next required approval.

The owner wants a usable V1 quickly. Banter-only removes Radar's runner work; do not
silently remove Required Checks, issue fixing or private-access safety to claim a deadline.
Record a working candidate versus production-ready/enabled status distinctly. No fixed
same-day guarantee has been made.

Suggested new-session prompt:

> Read `docs/manual-banter-v1-handoff.md`. Confirm the current worktree and approval
> matrix first. Continue only the explicitly approved stage for manual Banter V1,
> keeping Step 6 minimal and project 7971 for V1.1. Reuse preserved evidence; report
> the next small checkpoint before any new paid, publication or production operation.
