# G6.5 — conservative worker cost-bound review

**Historical review.** The owner subsequently superseded the strict USD 10 ceiling
with bounded execution and estimated-spend reporting; see the
[current G6.5 plan](live-readiness-g6-5-plan.md#current-owner-approved-direction--estimated-spend-bounded-execution).
Do not restart capped-key or dollar-guard work from this earlier checkpoint.

**2026-11-08. Read-only review complete; no application-worker inference,
key/provider changes or execution.**

The owner approved USD 10 total worker inference **financially only**. The existing
key's own metadata has no total/model cap or additional windows; inherited limits
are not inferred. The explicitly approved separate-key POST was refused with 403
and was not retried. The owner then chose **Review bound instead**, not an admin
wizard, identity switch or provider/key mutation.

## Current verdict

**The present evidence does not substantiate a strict USD 10 total bound.** A model
step limit, watchdog, RAM cap or small example reply is not sufficient by itself.
Conditional calculations identify a possible smaller request envelope, not an
already applied or proven control. No paid probe follows from this review.

The completed [SDK research](live-readiness-g6-5-sdk-cost-research.md) also rules
out treating four transport attempts as universal: public OpenCode 2.2.5 source
allows ten ordinary retries/eleven attempts, while timeout-only defaults are
narrower. Output-limit continuation and compaction can add calls inside logical
steps. A pre-send guard is a potential engineering route, not a verified ceiling.

## What the application actually controls

- `Runner._config()` binds the app's GitLab MCP identity/project and normal
  read/prepare/publication restrictions. It does **not** install an aggregate
  model-dollar guard, reserve worst-case billing, or independently validate every
  outgoing model request. [Application source](../src/autofix/runner.py#L308-L376)
- `Runner.run()` uses the explicit model/title, standalone CLI and in-memory
  session DB. It supplies heap/test-worker settings, but no application-owned
  monetary counter or wire token/call ceiling. Inherited SDK configuration may
  impose other settings; their existence/effect cannot be assumed.
  [Application source](../src/autofix/runner.py#L378-L485)
- `Supervisor` accounts for memory, bounded retained output and cancellation/
  owned-process cleanup, not provider billing. Cancellation cannot be reported
  as proof that already-sent remote work was unbilled.
  [Supervisor source](../src/autofix/processes.py#L139-L326)

## Conditional quote arithmetic

The retained, authenticated selected-model metadata supplies two advertised
input/output price and token-limit rows. Their rates/routing/credentials are not
copied here. Arithmetic is saved privately in
`planning/cost-bound-arithmetic-review.json` under the G6.5 protected directory.

1. The earlier four-jobs × 24-steps × four-attempts example (384 attempts) was
   conditional, not a universal limit. Verified public 2.2.5 source uses
   `Schedule.recurs(10)` for the ordinary sequence: **eleven attempts**, giving
   **1,056 attempts for that simple 96-step example**, still before other recovery/
   continuation/maintenance/gateway paths. The timeout-only allowance is three
   retries and does not justify the smaller multiplier for every failure.
   [Pinned retry policy](https://github.com/anomalyco/opencode/blob/9bbb8ce18c80f099e0e448775f59d965ead40a21/packages/core/src/model-retry.ts)
2. With the full advertised input/output token envelope, the calculated total
   already exceeds USD 10 before those omitted costs.
3. The **hypothetical hard 16,384-input / 2,048-output token ceiling** nominally
   fit the earlier four-attempt example, but **does not fit USD 10 for the ordinary
   eleven-attempt example**, even before other costs. A one-step example with
   64 output tokens remains nominally below USD 10, but that is not actual
   SDK/wire enforcement, a complete request count or authoritative billing proof.

The calculation conservatively takes the maximum quoted tier/rate, includes a
cache-creation reserve and independent input/output maxima. It is an advertised
token-price envelope, not an invoice/contract or an executed measurement. The
current config/SDK does not acquire those hypothetical caps by being described.
`planning/cost-bound-arithmetic-reviewed-v2.json` preserves the corrected
conditional comparison without rewriting the earlier evidence.

## Gateway behavior is another layer

- The current LiteLLM docs distinguish the router's `num_retries` from provider
  SDK `max_retries`; a calling client's retry count alone does not describe the
  whole upstream attempt path. [Router retries](https://docs.litellm.ai/docs/routing)
- Current docs rank `x-litellm-num-retries` above body, deployment and global
  values and permit zero for a request. This is a possible **request-level**
  control, not a setting observed/applied on the actual deployment.
  [Request headers](https://docs.litellm.ai/docs/proxy/request_headers)
- Current docs describe request `disable_fallbacks: true`, including pre-first-
  chunk stream fallback. Deployment ordering and configured routing also need
  to be accounted for, not assumed absent from two advertised rows.
  [Reliability](https://docs.litellm.ai/docs/proxy/reliability),
  [ordering/retries](https://docs.litellm.ai/docs/routing)
- Budget enforcement depends on the actual datastore/accounting/fail-closed
  configuration. Those server settings/version were not inspected and are not
  changed by this review. [Budgets](https://docs.litellm.ai/docs/proxy/users)

These are current public contracts, not proof the deployed gateway implements
or honors every control. Failed/partial/in-flight work, fallback pricing and
accounting delay cannot be dropped to make an attractive dollar calculation.

## Requirements for a reviewed no-key-change route

Before any paid request, a proposed controller would need evidence for all of:

1. Exact selected model/route pricing and billing assumptions, with no unbounded
   fallback or unaccounted server retry path.
2. A finite input/output/call envelope for **every** billable request, including
   SDK retries, warm/compaction/title/summary/background/maintenance requests.
   Declared model limits cannot silently be treated as proven wire caps.
3. A fail-closed pre-send admission/reservation seam covering the actual SDK and
   transport, not a after-output estimate or source-side step suggestion. It must
   stop unknown model/route/size/cost and reserve failed/partial/in-flight effects.
4. Offline tests of that seam using owned fake transports/fixtures, including
   retry/maintenance/cancellation/race/budget-exhaustion negatives. No live model,
   provider account change or new proxy/topology is implied by suggesting tests.
5. Exact later owner process/resource/credential/prompt/output/attempt approval
   for any tiny worker probe. General coding/CI/fixture/delivery permissions and
   mandatory project-resource coverage stay separate.

## Completed SDK findings and next decision

The [public SDK research](live-readiness-g6-5-sdk-cost-research.md) verifies the
public 2.2.5 tag/commit and cites each finding. Key consequences:

- Logical steps do not bound all retries, output-length continuations, compaction
  nudges/shrinks, transient/stateless/idle/child generation. Actual effective
  configuration and permitted egress need an explicit inventory.
- Some catalog output limits seed primary/summary wire generation settings, but
  title/transient paths start differently; body overlays/later hooks can alter
  lowered fields. Context/input accounting is estimated, not a universal exact
  fail-closed wire admission. Do not label every catalog limit ineffective or
  assume it covers every request.
- On the inspected tagged native HTTP path, an awaited failing request hook
  prevents the send delegate. That is an implementation-level candidate seam,
  **not yet an executed denial proof or documented monetary veto**. WebSocket,
  stateless/custom-runtime egress, later hooks and response-only accounting are
  not thereby covered. Source/docs behavior also differs by version/path.
- Current docs and a version string do not prove the installed runtime matches
  the pinned public source. Native HTTP-only route and exact package identity
  need qualification before relying on that candidate seam.

**Recommended next scope, not authorized by this review:** prepare and qualify a
fail-closed client-side admission design over owned fake transports/offline
fixtures, with atomic worst-case reservation, complete retry/maintenance coverage,
wire field/cap/route checks and zero-send denials. No new key/gateway mutation,
external request, live model, proxy/topology change or source-release modification
is implied. Its exact implementation/process/test seams require owner approval.
Deployed gateway retry/fallback and billing assumptions must also be established;
an offline client test cannot waive that independent boundary.

Until those prerequisites are reviewed, keep the US$10 allowance **financially
approved but not certified as an enforceable total**, and keep all paid probes,
fixture writes/delivery and production work held.

## Protected evidence and scope

Directory: `/tmp/opencode/live-readiness-g6-5-g7diptfj/`.
Key records: `evidence/cost-bound-review-permission.json`,
`gateway-cost-bound-public-research.json`, `cost-bound-arithmetic-sanitized-summary.json`,
`cost-bound-reviewed-v2-sanitized-summary.json`, `planning/cost-bound-arithmetic-review.json`,
`planning/cost-bound-arithmetic-reviewed-v2.json` and the earlier safe price/key results.

No additional provider/GitLab API request, key/gateway change, application-worker
inference/PG/browser/serving process, source commit/tag/push, operational mutation or production
startup/activation was performed for the review. The refused creation intent and
all newer evidence are retained; no retry, deletion or older-state restoration.
The research skill used one background documentation agent, not the application
worker or a private-provider inference probe.
