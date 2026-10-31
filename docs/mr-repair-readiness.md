# Supervised MR repair readiness

Do not reset a repair budget merely to obtain another blind attempt. Establish the
current source revision, approved issue scope, prior failures and required evidence
first. Keep private project/security briefings and artifacts in protected local state,
not in this repository or the target application's tracked files.

## Receiver-off pilot

`autofix run mr IID --once --project ID` executes exactly the explicitly requested
manual MR job. It holds the receiver's exclusive `STATE_DIR/service.lock`, applies
normal eligibility, cancellation, repair-budget and memory checks, and starts neither
the webhook receiver nor queue-draining threads. Older queued jobs remain queued.
Existing running records are a blocker, not permission to recover unrelated jobs.
No automatic counter reset is performed.

Live supervised repairs require an operator Repair Profile. Missing/stale profiles,
unavailable worker MCP access or required PG capability stop before the coding agent
and do not consume a repair attempt. Dry-run remains a non-executing preview, not proof
of live capability. A pipeline event can still be claimed before preparation under
ADR-0001; another run requires explicit operator action, not automatic repetition.

Keep the background service stopped after the command returns. Review the execution
report and, after any publication, CI at the new MR head. `published` establishes
delivery, not a Verified Repair or complete issue acceptance.

## Current CI review reference

Configure the trusted commenter's numeric GitLab user ID per project with
`reviewer_user_ids = [42]` in `config/projects.toml`. A CI job name or the Automation
Owner's identity does not identify the CI Reviewer. Missing configuration is reported
as unavailable review evidence, not a clean review.

For a current `mr_fix` job, the worker reads the selected pipeline and at most two
100-note pages, ordered newest-updated first. It selects the trusted commenter's final
`ai-review-memory/v1` aggregate summary for that pipeline, independently checks the
pipeline covers the pinned source revision (including merged-results pipelines), and
checks the summary's abbreviated commit against that binding. Timestamps and inline
position SHAs alone are not relevance evidence.

Only aggregate CRITICAL/HIGH findings and bounded details enter the repair briefing;
MEDIUM/LOW counts remain warnings. Nested reviewer-role opinions do not override the
final summary. Raw encoded memory and MR history are not added to the prompt. The
selected reference and acquisition status are retained in the existing execution report.

The review module finalizes one Review Briefing after redaction and delimiter escaping.
Its bounded payload supplies both the Execution Report evidence and the Agent Run text;
Runner inserts that text without making another availability decision. The final payload
limit is 16,000 characters. An oversized briefing becomes unavailable with no partial
finding list, retaining established target/note provenance and reliable finding/warning
counts. Malformed or unbound reviews do not acquire guessed counts.

A missing, conflicting, malformed or over-limit current review is an evidence gap.
The agent must not substitute an older review or invent an AI-review repair. Diagnosis
of other failed jobs remains unchanged, as do repair budgets, verification, publication
and human gates. Review references are fetched once per job; a push does not start a
watcher or another history fetch.

## Explicit private repair profile

Create a mode-600 `STATE_DIR/repair-profiles/PROJECT_ID-MR_IID.json`. The profile is an
operator-owned authority input, not data scraped from a discussion or an AI approval.
The branch, target branch and base SHA must match the current resolved target.

```json
{
  "version": 1,
  "project_id": 123,
  "mr_iid": 45,
  "branch": "fix/example",
  "target_branch": "main",
  "base_sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "scope": "Complete approved issue scope; no staged delivery is approved.",
  "allowed_changes": ["apps/api/src/routes/messages*", "apps/web/src/pwa/*"],
  "checks": [
    {"kind": "pg", "path": "apps/api/src/routes/messages.pg.test.ts", "minimum_cases": 1},
    {"kind": "web-unit", "path": "apps/web/src/pwa/controller.test.ts", "minimum_cases": 1},
    {"kind": "browser", "path": "apps/web/e2e-native/preview.spec.cjs", "minimum_cases": 1}
  ],
  "human_gates": ["Required operator/device acceptance evidence has not been supplied"]
}
```

Allowed check kinds are `pg`, `unit`, `web-unit` and `browser`. Select explicit files,
not broad discovery or an agent-provided verification string. Minimum counts do not
replace correct regression seams or prove every requirement. Add relevant checks;
an existing passing test that only asserts old behavior is not new acceptance evidence.
Non-PG profiles do not acquire a PG lease merely because the project has PG enabled.

`human_gates` are unresolved mandatory criteria. Only the operator may clear them after
reviewing the required evidence; an agent cannot silently turn them into follow-ups.
Pending gates block publication even when local checks pass. This profile does not
authorize provider activation, external delivery, personal accounts or real devices.

An optional `handoff` object carries an already demonstrated candidate:

```json
{
  "patch": "/protected/operator-state/verified-repair.patch",
  "sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "base_sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "files": ["apps/api/src/routes/messages.pg.test.ts"],
  "summary": "Pinned red/green observations and their acceptance limits."
}
```

The worker checks the patch hash/base and declared tracked-file scope, applies a private
copy to its fresh owned clone, and preserves the original artifact. The next prompt gets
the bounded summary/hash, approved scope and redacted prior reports—including recurring
discussion findings—not unrestricted access to private audits. Historical passes do not
verify the final edited candidate.

## Worker-owned publication gate

1. Resolve current ownership/eligibility and allocate a fresh clone. Leave dirty and
   unpublished older workspaces alone; linked Git worktrees are not assumed compatible.
2. Read identity and the pinned MR through the private worker GitLab MCP server profile,
   not the interactive MCP token. Identifier normalization accommodates the pinned MCP
   schema; fork eligibility remains independently checked by the backend. This probe does
   not claim isolation from every possible higher-precedence OpenCode configuration.
3. Supply explicit test capabilities and prior evidence. The managed agent's GitLab tools
   are read-only and normal push commands are denied; origin's push URL is disabled.
   The agent may prepare local commits, never remote commits or publication.
4. Stop agent processes. Close their PG fixture and acquire a fresh verification fixture,
   rather than treating the agent's database contents as independent evidence.
5. Run approved checks serially with one worker, per-command bounds, generated fixture
   credentials and capped private logs. Reject failures, skips/todos, empty results,
   wrong-file/case coverage and source/profile changes. Preserve redacted failure evidence.
6. Bind the observations to job/project/MR/branch, authorized base, candidate commit/tree,
   complete diff and profile hashes. Verify fixture teardown and pending human gates.
7. Recheck the same candidate and current remote/MR authority, then perform one non-force
   push to the authorized ref. Independently verify branch and MR delivery afterward.

Receipts and retained diagnostics live under `STATE_DIR/check-evidence`. Their presence
alone is not authorization or correctness proof. Reports separate `agent_claim`,
`worker_mcp_access`, `worker_verification` and `publication`. Gate failures preserve the
candidate and end `needs_human`/`canceled`; they do not publish or reset the budget.

This is a normal-workflow safeguard, not hostile same-user isolation. Required-check
selection, sound test assertions, complete review coverage and external acceptance
remain obligations. New issue implementations without profiles retain the legacy flow.

## One browser interface, bounded native fixture

The browser kind uses the target project's Playwright **1.52.0**, not the global CLI's
different runtime. Install its Chromium headless shell only when authorized, preserving
other cache revisions (`PLAYWRIGHT_SKIP_BROWSER_GC=1`). No extra MCP is required.

The supplied helper builds API dependencies and the real SPA, migrates/uses only the
generated test database, seeds S0/S2, calls `buildServer({ agents: false })`, and serves
the API/static SPA plus a protected fixture-session bootstrap on owned loopback ports.
It supplies a fresh PG-backed web session per test; the SPA uses the real refresh and
preference routes. Native specs import `process.env.AUTOFIX_BROWSER_TEST_FIXTURE` for
`test`, `expect` and `bootstrapSession`, with seeded `admin`, `member`, `creator` and
`tenant-b` identities. Do not intercept/mock API requests.

The lane owns process shutdown and rejects skipped/retried/empty browser evidence.
Evidence stays outside the clone. Provider credentials, live OIDC, agent dispatch,
external telemetry and unrelated services are not forwarded or activated. Object-storage
readiness/file operations are not proved. The session bootstrap bypasses password/MFA
issuance: it is not composed-login proof, physical-device/OS-alert proof or real-provider
delivery. Keep those required criteria as explicit human gates instead of claiming
complete acceptance from a harmless browser smoke.
