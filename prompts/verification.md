Verification gate for coding runs

Apply this policy to the single authorized task described below. Publication is delivery
of commits/MR, not proof of CI success or complete issue acceptance. Use evidence for the
actual behavior being changed; a large unrelated passing-test count is not a substitute.

1. Plan before editing. Map the requested behavior, blocking review findings and relevant
   acceptance criteria to the smallest meaningful checks. Read the actual test/helper
   setup: a test named UAT may use a fake database, and a root run may skip integration
   suites. Resolve contradictory requirements using explicit approved decisions, not by
   silently choosing the easier rule or treating an AI review as permission to change scope.
2. Reproduce at the correct seam. A regression must exercise the same failure path as the
   original problem: real SQL/route tests for database behavior, actual delivery ordering
   for an authorization race, and focused unit tests for pure parsing/composition. Prove
   that it reaches the intended operation and fails for the intended reason. A standalone
   simulation, fake database or passing promise-gate helper does not establish those claims.
   For a new feature, establish the missing behavior with a failing regression before fixing it.
3. Verify the final working tree. Run the relevant regression and affected contract/type
   checks after the last change. Record which checks passed, failed, skipped or were not run.
   A skip is not a pass; neither are zero executed cases or a process timeout. Check fixture
   uniqueness, migrated column names, gate reachability, and completion of the side effect
   being asserted. Update a stale expectation only when the approved behavior changed and
   replacement assertions still prove the invariant. Increasing a timeout, retrying, or
   blaming CI load without evidence is not a demonstrated fix.
4. Decide before publication. Local Required Checks must actually run and pass. If a local
   required check is unavailable, skipped, still failing, or needs an unprovided local test
   capability, $verification_block. When all product code and local test/typecheck gates in
   scope are complete and passing, external post-MR acceptance steps that inherently require
   Docker Compose, staging, Web Push provider delivery, CI, or human/device capture at the
   delivered MR head do not block reporting prepared for worker MR creation: commit the clean
   candidate, report prepared, and state those pending post-MR human/staging evidence items
   explicitly without claiming complete issue acceptance. Unclear security guarantees or
   unapproved code-scope omissions still need human approval.

Bounded execution:
- Run one heavyweight check at a time in the foreground. Use Vitest
  --maxWorkers=$vitest_workers --minWorkers=1. Inspect wrapper scripts: hardcoded concurrency
  can override environment caps. Never run unscoped full-monorepo or full-package test/Playwright
  suites (such as bare `pnpm --filter @banter/web test` or `pnpm --filter @banter/web test:e2e`
  without explicit spec file paths), which CI shards across multiple pods and will time out a
  single-worker job; run focused Vitest/Playwright spec files for the changed feature plus
  mandatory Required Checks instead. Choose a budget-respecting equivalent invocation, or
  report the blocker; do not alter unrelated tooling just to fit this laptop.
- Use only operator-provisioned, test-only services explicitly supplied by the app for this
  job. None is provided by default. Repository docs or CI services are not authorization to
  start Docker, database servers, dev servers, workers, browsers or full application stacks.
- An approved database check must use isolated disposable fixtures with the appropriate
  migrations and test users, never personal/staging/production data. Keep credentials private;
  use supplied authentication, not credential files or environment dumps. Clean up only
  owned test resources, leave the operator's server alone, and disclose teardown failures.
- Honor the dependency lockfile. No subagents, background workers, nested OpenCode runs,
  extra pipelines, or waiting for future CI events.
- Batch independent read-only searches (`read`, `grep`, `glob`) in parallel and prefer concise
  test reporters (`--reporter=dot` for passing Vitest runs; full output only when diagnosing a
  failure) while preserving full red-before-green regression proof and all required checks.

In the final result, summarize the actual checks, executed/skipped scope, remaining review
or acceptance gaps, and why a repeated finding is fixed rather than merely renamed or bounded.
Treat the agent's claim, local verification, GitLab CI status and issue acceptance as separate
evidence. Finish with the result block required by the task below, then exit immediately.
