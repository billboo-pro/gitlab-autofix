# G6.5 — public V2 SDK/transport cost-bound research

**Historical research, not the current execution policy.** The owner superseded the
strict USD 10 ceiling with bounded execution and token/estimated-spend reporting in
the [current G6.5 plan](live-readiness-g6-5-plan.md#current-owner-approved-direction--estimated-spend-bounded-execution).
No capped-key or dollar-admission implementation is requested.

Date: 2026-11-08. Scope: public documentation and verified, pinned public source; review only.

## Verdict

**Plain `agents.<id>.steps` plus a watchdog is not an established dollar ceiling.** V2 has finite controls for particular local retry and generation paths, but these do not establish the maximum bill for all requests associated with an application-worker run. Auxiliary calls, recovery calls, gateway-side execution, output-cap semantics, and actual charging terms must also be bounded. No numerical bound demonstrating compliance with the US$10 allowance is established by this public review. This is an evidence gap, not a claim that actual spending must be infinite. [^agents] [^retry] [^compaction] [^request] [^litellm]

A conditional conservative bound could be constructed after the necessary evidence below is supplied. Neither documented token metadata, reported session cost, nor elapsed time is itself a provider-enforced monetary admission limit. No application-worker run/inference, provider/key mutation, or control implementation was performed or is authorized by this note. [^models] [^usage] [^providers]

## Task-supplied context — not independently rechecked

- Financial approval is **US$10 total application-worker inference only**. The current decision is conservative-bound review only, not permission to launch that worker.
- The existing key's own metadata reportedly has no total/model cap. This says nothing definitive about other user/team/organization limits. Separate US$5-key creation was refused with HTTP 403 and was not retried; no provider/key mutations are authorized.
- Selected application model: `litellm/tencent-kimi-k2.7-code`; observed application binary version: `2.2.5`.
- Runner arguments: `--standalone --auto --format json --agent build --model <selected> --title <explicit>`; `OPENCODE_DB=:memory:`; configured `warming=false`.
- Private rates/quotes, endpoints, configuration, credentials, state, and existing evidence were not read. No company content is reproduced. There are no pricing assumptions for the selected model in this file.

These are supplied review premises, not public-source findings. In particular, the model selector identifies a configured catalog reference, not proof of the runtime package, actual upstream deployment, accepted output-cap field, or invoice tariff. V2 allows custom provider IDs and separate `modelID` mappings. [^providers] [^models]

## Source and version discipline

The former URL family was checked using read-only public HTTP. All five URLs below returned current official documentation after redirects:

| Requested official URL | Observed final URL |
| --- | --- |
| `https://opencode.ai/v2/docs/providers` | <https://opencode.ai/docs/providers> |
| `https://opencode.ai/v2/docs/agents` | <https://opencode.ai/docs/agents> |
| `https://opencode.ai/v2/docs/models` | <https://opencode.ai/docs/models> |
| `https://opencode.ai/v2/docs/build/plugins` | <https://opencode.ai/docs/build/plugins> |
| `https://opencode.ai/v2/docs/cli` | <https://opencode.ai/docs/cli> |

Their content is demonstrably V2: native `providers`, `agents`, `mcp.servers`, and `Plugin.define`/`ctx.session.hook` are documented; the MCP page explicitly distinguishes V2's nested server configuration. The contradictory skill warning about `/docs/` therefore was not treated as evidence that these live pages are V1. No V1 configuration or plugin syntax is imported into the findings. Context7's explicitly versioned `/websites/opencode_ai/v2` collection was consulted, and relevant claims were checked against the official pages/source rather than accepting mixed snippets. [^providers] [^agents] [^mcp] [^plugins-overview] [^hooks-doc]

The official public `v2.2.5` tag was verified through GitHub's tag-ref endpoint as commit **`9bbb8ce18c80f099e0e448775f59d965ead40a21`**. Its official release was published on 2026-10-30. All implementation citations below use that commit, not a floating development branch. No repository clone, git fetch, installation, or release-binary download was needed. [^tag] [^release]

**Version uncertainty remains:** current docs are mutable and not a 2.2.5 contract; an observed version string does not prove the installed binary/packages match the public release. Two material discrepancies are recorded below: hook-option initialization and HTTP-hook/WebSocket coverage. Public source is supplemental implementation evidence, not a substitute for the documented V2 configuration contract or verification of the application's resolved runtime. [^hooks-doc] [^request] [^channel]

## Findings

### 1. Steps bound logical work, not all billable dispatches

- V2 `agents.<id>.steps` is a positive maximum number of model steps. The final step asks for a text summary without tools; **new user input resets the allowance**. It is a per-agent/turn control, not a lifetime/session/account dollar limit. [^agents]
- In 2.2.5, the final-step branch is reached at `step >= agent.steps`: that final summarizing call is inside the logical step allowance, but is still a real model request. Contrary to a literal reading of “removes tools,” the tagged runner retains tool definitions for caching and sets `toolChoice: "none"`; the execution guard rejects tool execution in that state. Retained instructions/history/tool schemas can still contribute input tokens. [^loop] [^step]
- Retries and certain recovery/continuation calls occur inside `runStep`, without advancing its logical step counter. The runner also resets the counter when new inbox input is promoted. Isolation must account for additional admissions and plugin-driven continuation, not just the first human prompt. [^loop] [^idle]
- An output-length finish is not necessarily terminal: the tagged runner can make two output-limit continuations before rejecting a third consecutive length-finished assistant response. At the final no-tools step, these can be additional calls within that same logical step. Thus neither `S` calls nor a simple `S × timeout-retries` expression follows from `steps=S`. [^loop] [^step]
- Subagents have separate child sessions and their own agent/model rules. A parent step allowance does not establish a cumulative child-session allowance. `build` has broad default access, and `--auto` approves permissions that are not explicitly denied; neither flag is a cost control. This review did not establish the application's effective child-agent/tool/plugin restrictions. [^agents] [^cli-commands]

### 2. Retry limits differ by path; “three retries” is not universal

For clarity, the counts here concern an audited **local retry sequence**, not every upstream billable execution or every network hop.

| Path | Public evidence | Consequence for a bound |
| --- | --- | --- |
| Ordinary model retry policy, 2.2.5 | `Schedule.recurs(10)`; initial attempt is 1. [^retry] | Up to ten retries / eleven attempts in that policy sequence. Do not apply a universal four-attempt multiplier. |
| Default timeout-only sequence | Docs say up to three timeout retries; tagged policy uses `MAX_TIMEOUT_RETRIES=3`. [^providers] [^retry] | Normally four attempts, including the initial one, before giving up on repeated timeouts. A session retry hook can change the proposed decision, subject to the general policy's maximum. [^session-retry] |
| Runner/compaction `retry` hook | Runs after classification, before retry scheduling; later hooks can change earlier decisions; initial attempt is 1, first retry is 2. [^hooks-doc] [^session-retry] | It can veto a retry, but is not a cumulative application request/billing counter. Context-overflow recovery is separate. |
| Transient `session.generate` | Tagged code uses `ModelRetry.retry`, not the prepared session `retry` callback. [^session-generate] | A session `retry` hook is not proven to govern every auxiliary retry. Native HTTP hooks are a separate boundary. |
| Stateless text/image/decision generation | Tagged `retryOneShot` allows up to three retries for failures classified as not run. [^retry] [^stateless] | A different policy, outside the normal agent loop. “Not run” classification is not an authoritative private-gateway billing statement. |

The tagged native HTTP executor has an `executeOnce` path and delegates the actual send after middleware. This supports counting its outer native dispatches, not assuming visibility into redirects, custom-runtime internal calls, gateway retries, or provider processing. [^executor]

Context-overflow compaction/replay, interrupted-stream continuation, and output-limit continuation are distinct runner outcomes. They must be inventoried separately from the ordinary retry policy before deriving a total request count. No complete numeric maximum across all these paths and application-level reruns was proved here. [^loop] [^step] [^compaction]

### 3. Warming off does not mean auxiliary inference off

- Warming is disabled by default and explicitly disabled by `warming=false`. When enabled, it sends genuine provider requests using session context, can incur cost, and discards the response rather than adding it to durable history. The supplied setting excludes the built-in warming mechanism only; it does not disable compaction or other generation APIs. [^warming] [^session-generate]
- Automatic compaction is on by default. Local summary compaction normally uses the session model; `agents.compaction.model` can select another, with fallback to the session model. A chosen main model therefore does not by itself establish the complete billed-model set. [^compaction]
- Compaction summarizes context and then the primary request resumes. Tagged summary generation can make an additional “nudge” request if the first summary does not meet its required structure. The shrinking/recovery loop has four reduction targets (`85%`, `70%`, `50%`, `35%`), a separate payload-size fallback, and the session retry policy for other failures. **One compaction event is not necessarily one provider completion.** [^compaction-source]
- Experimental background compaction is documented as off by default, but only warming's effective value was supplied for this application. If enabled, an unused speculative summary still costs tokens; background and primary activity can overlap. The setting and concurrency must be included in a proposed bound. [^compaction]
- `compaction.auto=false` disables new automatic compaction/overflow recovery, not manual compaction. Compaction cannot make oversized fixed instructions/tool schemas fit merely by summarizing history. Reducing a catalog window is not an input admission guarantee. [^compaction] [^compaction-sizing]
- Native provider compaction is a separate protocol/endpoint, not ordinary summary generation. The 2.2.5 standalone Responses compaction body does not automatically copy the ordinary semantic `maxTokens` output limit. Its function also invokes the executor directly, rather than the ordinary HTTP transport's timeout wrapper. Output and deadline enforcement on that path require separate evidence if it is relevant; support must not be assumed for the selected custom model. [^native-compaction] [^http-transport] [^compaction]

### 4. Title, summary, and other maintenance calls

- Official V2 docs list hidden `compaction`, `title`, and `summary` agents. Hidden is visibility, not a spending/security boundary. Their existence does not establish that all three automatically call a model in this particular CLI run. [^agents] [^hidden-agents]
- For a fresh, non-resumed session, the tagged CLI sets an explicit title **before** submitting the prompt. Automatic initial title generation in the runner requires a root session with the exact fallback “untitled” title. A non-fallback explicit title therefore suppresses that initial automatic title path; this is narrower than disabling all title generation. [^cli-title] [^loop] [^title]
- If title generation does occur, selection can use the title agent's model, a small model on the primary provider, or a lower reasoning variant, then fall back to the primary selection. The tagged title implementation can try the fallback model when its first selected model produces no usable title. A main-model price quote alone does not cover that behavior. [^title-selection] [^title]
- No separate automatic `summary`-agent model invocation was found in the inspected tagged CLI/runner path. This is a **limited negative finding**, not proof that installed plugins, other APIs, commands, or future paths cannot use it. The final step's text summary and compaction summaries are independently confirmed provider-generation paths that must be included in the cost review; their actual invoice charges remain subject to authoritative billing terms. [^loop] [^cli-title] [^hidden-agents]
- Other non-history generation paths exist: `session.generate` and stateless `ctx.experimental.generate.*`. Tagged idle hooks can continue work; for example, the built-in goal plugin calls `session.generate` when an active goal needs review. This establishes a possible maintenance path, **not that a goal is active here**. A complete inventory is needed before assigning zero cost to maintenance. [^hooks-doc] [^session-generate] [^stateless] [^idle]

### 5. Catalog limits versus actual wire limits

V2 documents `limit.context`, `limit.input`, and `limit.output` as model metadata. Custom-model fallback values are assumptions, not detected capabilities: 200,000 context tokens, 32,000 output tokens, and unspecified input limit. They must not be treated as measured properties of the selected deployment. [^providers] [^models]

The important distinction is not “all limits are metadata-only”:

- **Primary/local summary output:** unmodified 2.2.5 request preparation seeds semantic `maxTokens` from the positive catalog output limit, or a 32,000 fallback, capped at 256,000, then fits it to estimated remaining context. This is a real generation setting on that preparation path. Hooks may change/remove it, and subsequent raw body overlays may override the lowered value. It is not an immutable universal cap. [^output-limit] [^request] [^hooks-doc]
- **Title/transient generation output:** tagged preparation starts their generation options empty, deliberately retaining provider defaults rather than applying that catalog-derived cap. Thus `model.limit.output` alone does not prove their wire output ceiling. Stateless generation also constructs a request without a catalog-derived generation cap in the inspected function. Provider defaults or explicit body overlays may still impose limits, but they must be verified. [^request] [^stateless]
- **Input/context:** compaction uses provider-reported earlier usage plus estimates for new content; usable input considers input/context metadata. Those calculations manage context, rather than performing an exact, fail-closed rejection of every over-limit outgoing prompt. The tagged code even documents sending a compaction request that cannot be estimated to fit until a provider rejection proves it too large. [^compaction-sizing] [^compaction-source]
- **Wire mapping:** the native OpenAI-compatible Chat route reuses OpenAI Chat lowering. Semantic `maxTokens` becomes either `max_completion_tokens` or `max_tokens`, determined by `compatibility.maxTokensField` or provider/base-URL detection. A model name containing “Kimi” is not proof of the chosen field, gateway acceptance, or whether billable reasoning is inside that field's limit. [^compatible-chat] [^chat-lowering] [^models]
- **Active overlays:** documented provider → model → variant ordering merges nested body/settings objects, with later scalars/arrays replacing earlier ones. Raw body overlays apply after protocol lowering; the tagged HTTP transport implements that merge. A correctly accepted output-cap body field can therefore affect the actual request, but a more-specific overlay or later hook can change it. Other providers/models and native compaction may need different fields. [^providers] [^models] [^hooks-doc] [^http-transport]
- **Agent overlay trap:** the V2 agent guide explicitly says `agents.<id>.request` is preserved but not yet sent by the session runner. It is not a documented working route for an output-cap control. Active request settings belong to provider/model/variant configuration or the relevant request hooks. [^agents] [^hooks-doc]

**Documentation discrepancy:** current plugin docs say request-hook `options` starts empty for each call. Tagged 2.2.5 code instead seeds `maxTokens` for primary/compaction before those hooks, while title/generate remain empty. Do not derive exact defaults or override behavior from the prose alone; bind any proposed argument to the exact runtime and synthetic lowering evidence. [^hooks-doc] [^request]

### 6. HTTP hooks: useful pre-send boundary, not universal monetary enforcement

| Question | Finding and uncertainty |
| --- | --- |
| Which flows? | Docs distinguish `event.kind`: `primary`, `compaction`, `title`, `generate`. Tagged session request preparation installs HTTP middleware for those flows when a matching hook exists; compaction forwards it to summary/native requests. This is session traffic, not a promise about every network request made by OpenCode/plugins/tools. [^hooks-doc] [^request] [^compaction-source] |
| Per retry? | On the tagged native HTTP path, middleware surrounds each executor dispatch, so repeated native HTTP dispatches through that middleware re-enter `http.request`, including HTTP fallback. This is not an exactly-once accounting hook for upstream execution. [^request] [^executor] |
| Is `http.response` equally reliable as a counter? | No. In tagged code it runs only after `handler(sent)` returns a response. Header/transport failures can have a request hook but no response hook. The response body is still streamed; the hook is not confirmation of final usage, final billing, or completion. [^request] [^http-transport] |
| Can a synchronous throw stop the send? | **Yes on the inspected tagged native path, as an implementation-level failure:** the awaited request hook runs before `handler(sent)`, the Promise adapter evaluates/awaits the callback, and the hook dispatcher does not locally catch/ignore its failure. An uncaught throw/rejection prevents that path reaching its send delegate. This does not cancel already-sent or concurrent requests. No offline execution evidence was collected to certify deployment-wide fail-closed behavior. [^request] [^hook-dispatch] [^promise-adapter] |
| Is there a documented typed abort/budget-veto API? | The inspected HTTP hook type exposes mutable `request: Request`, not an `abort` or budget decision. Session hooks have no typed failure channel; throwing is not a documented monetary-admission contract. Replacing a request with an already-aborted `Request` was not established as a safe abort technique through the conversion/send layers. [^hook-types] [^hook-dispatch] [^request] |
| Can a response hook prevent that request's paid work? | It is after the send, so it cannot be the pre-admission check for that same request. Aborting its body cannot be assumed to undo provider work or charges. Charging/refund semantics were not established. [^request] [^providers] |
| What about streams and mutation order? | Bodies are one-shot streams; docs require cloning/replacement before reading. Hooks run in order, and later hooks see/change earlier results. A cap/check is not necessarily final if a later hook can increase the request or change the model. Request encoding also needs to be accounted for when examining actual bodies. [^hooks-doc] [^providers] |
| WebSocket coverage? | HTTP hooks do not observe WebSocket frames; separate experimental handshake/send/receive hooks exist. Current provider docs say provider plugins with HTTP hooks stay on HTTP, **but this is not a verified 2.2.5 property**: tagged preparation still binds WebSocket whenever that session transport is selected, and its Responses channel selects WebSocket without testing the HTTP middleware. Do not rely on automatic HTTP selection for a proposed 2.2.5 gate. [^providers] [^hooks-doc] [^request] [^channel] |
| Stateless/custom/runtime coverage? | Tagged stateless generation does not go through session request preparation. The compatibility bridge offers HTTP middleware through its supplied SDK fetch path, but arbitrary provider packages or plugin/tool-owned egress are not thereby proven covered. The effective package and complete egress inventory remain unknown. [^stateless] [^sdk-fetch] [^providers] |

The SDK opens no HTTP listener for its own in-process host; that architectural property does **not** mean provider inference is absent or free. Switching to SDK embedding would be a separate implementation decision, not an already-verified budget fix. The supplied Runner uses the CLI. [^sdk] [^cli-commands]

### 7. Timeouts, process isolation, and recorded cost

- Current provider docs specify five minutes for response headers and fifteen minutes between HTTP stream chunks; whole-request `settings.timeout` has no default. A stream can keep satisfying the inter-chunk timeout without providing a finite whole-request deadline. These are request/transport limits, not a total application dollar quota, and retries can start new timed attempts. [^providers] [^http-transport] [^retry]
- A watchdog can limit local elapsed work, but the reviewed docs/source do not supply a guarantee that a provider/gateway stops generation or waives charges when the client times out, disconnects, or dies. Conservatively, already-admitted/in-flight attempts need their full unconfirmed liability retained. The actual cancellation and charging terms are unresolved. [^providers] [^http-transport] [^litellm]
- `--standalone` provides a private server; `OPENCODE_DB=:memory:` is a database-path/storage choice. Neither is documented as monetary admission control. Memory-only session records cannot serve as a durable cumulative budget ledger across worker restarts/reruns. [^cli]
- Tagged usage accounting prefers endpoint-reported `Usage.cost`, otherwise estimates from catalog pricing and token categories. Missing usage is normalized to zero; absent matching pricing returns zero. An OpenCode zero/cost total is therefore not proof of an invoice ceiling. The source's own comments distinguish endpoint charges from catalog assumptions. [^usage]

### 8. The upstream boundary cannot be inferred from a client attempt

If the configured endpoint is LiteLLM, its public failover docs describe retries, model-group fallbacks, context/content-policy fallbacks, and order failover. They explicitly distinguish these operations: `num_retries=0` does not by itself disable order/cross-group failover. **No such deployment settings were inspected here.** The selector prefix alone is not proof of a particular gateway build or behavior. [^litellm] [^providers]

OpenCode's local counters/hooks do not establish:

1. Maximum upstream executions per admitted client request, including internal retries, fallback routes, hedged/parallel attempts, or lower-level SDK behavior.
2. Which actual model/deployment is billed after routing, and which prices/tier/cache/reasoning rules apply.
3. Whether output-limit fields are honored, transformed, rejected, or ignored on every route; what input rejection and cancellation cost.
4. Completeness/timing of usage reporting, billing after partial/failed streams, minimum charges/extras, or whether retries are refunded/deduplicated.

These are unresolved provider/gateway/accounting facts, not claims that those behaviors are enabled here. Public retry/fallback mechanisms and OpenCode's fallback accounting show why they cannot simply be assigned zero. Private authoritative terms belong to the parent review, not this document. [^litellm] [^usage]

## What an honest conservative bound would require

An engineering argument could define, for every request class `r`:

- `N_r`: a proved maximum number of logical/auxiliary invocations across **all application-worker jobs, continuations, children, restarts, and reruns** in scope;
- `A_r`: a proved maximum of client dispatches per invocation, including its actual retry/recovery/nudge behavior rather than a universal multiplier;
- `G_r`: a proved upper bound on billable upstream executions per client dispatch;
- `U_r`: an authoritative worst-case charge per upstream execution, covering bounded billable input, output/reasoning, cache categories, applicable price tiers and any other billed units.

Only after those terms and any fixed liabilities are established could an argument of the form

```text
total upper liability = sum_r(N_r × A_r × G_r × U_r) + other in-scope charges
```

be compared with US$10. This is a necessary analytical framework, **not an implemented OpenCode limit or a numerical claim**. The call graph, retry policies, auxiliary flows, metadata/overlays, and gateway behavior above explain why the missing terms matter. [^loop] [^retry] [^compaction-source] [^request] [^litellm]

A prospective pre-send controller would additionally need atomic reservation of worst-case liability before each covered send, shared accounting across concurrent/in-flight requests, durable aggregation outside a disposable session DB, fail-closed treatment of unknown routes, and no premature release of liability after missing usage/timeouts. Post-response cost observation alone cannot provide those properties. None was implemented, tested, or certified here. [^request] [^usage] [^cli]

### Necessary offline evidence — not actions performed

| Evidence needed before claiming a bound | Why it matters |
| --- | --- |
| Exact binary/public-release identity and resolved provider package/version/route | The version string and current docs do not prove tagged behavior; HTTP/WebSocket and cap mapping differ by path. [^release] [^request] [^providers] |
| Parent-supplied sanitized effective control inventory | Establish actual `steps`, all selected/auxiliary models, cap overlays/variants, compaction/background settings, warming, plugin order/lifecycle, child/tool access, and any configuration reload behavior without exposing credentials, endpoints, or company prompts. [^agents] [^models] [^hooks-doc] |
| Complete bounded application call graph | Include primary/final summaries, all retry and recovery outcomes, compaction nudges/shrinks, titles, transient/stateless generation, plugin idle work, child sessions, and worker-level retries. An inspected main loop alone is insufficient. [^loop] [^compaction-source] [^stateless] [^idle] |
| Synthetic request-lowering/body evidence for every allowed class | Show the exact accepted cap field and positive value after overlays/hooks, a justified input upper bound including schemas/instructions/media, reasoning-cap semantics, and exclusion or separate treatment of native compaction. No real provider call is required to inspect lowering. [^chat-lowering] [^http-transport] [^native-compaction] |
| Independently approved offline denial/coverage evidence | A proposed denial must produce zero send-delegate invocations, including synchronous/rejected-hook failure, registration failure, reload, missing/unknown routes, retry, fallback, and any allowed WebSocket/custom-runtime path. This review did not run a native/model/agent test or build such a harness. [^request] [^hook-dispatch] [^channel] [^sdk-fetch] |
| Fault-path counts and reservation invariants | Cover timeouts, rate/server errors, partial streams, overflow, payload rejection, output-length continuation, summary nudge, and concurrency; prove failures/restarts cannot reset or refund unconfirmed liability automatically. [^retry] [^loop] [^compaction-source] [^usage] |
| Authoritative sanitized upstream and financial terms, supplied to the parent | Establish actual model mapping, maximum retry/fallback expansion, cap enforcement, failed/cancelled-request accounting, bounded prices/tariffs, and complete usage reconciliation. Public catalog prices or a request count do not supply these facts. [^litellm] [^usage] |

Offline evidence collection or harness execution would still need to respect its own authorization; this list confers none. No private material should be copied into this public-source note.

## Options and present disposition

1. **Remain review-only — the current authorized choice.** No additional application-worker inference or provider/key mutation is initiated; the financial bound remains unestablished.
2. **Conditional analytical bound:** the parent could assemble the offline control/call-graph evidence and already-authorized authoritative financial terms, then evaluate the complete worst-case liability. This would be an argument under explicit assumptions, not a provider-enforced quota. [^loop] [^usage] [^litellm]
3. **Potential future client-side admission design:** a fully owned transport/egress gate or carefully scoped V2 hook integration could reserve liability before sending, but only after coverage, failure behavior, caps, upstream expansion and durable accounting are proved. The 2.2.5 discrepancies and bypass paths above preclude calling a simple HTTP-hook plugin an already-verified hard dollar cap. No implementation is proposed for execution here. [^hooks-doc] [^request] [^channel] [^stateless]
4. **Potential future provider-side enforcement:** only a separately authorized, verified admission/accounting arrangement could support a provider-enforced ceiling claim. The refused US$5-key creation is not evidence of such enforcement and is not to be retried or bypassed under this review.

**G6.5 public-doc conclusion:** retain steps/watchdog as work/exposure controls if independently validated, but do not represent them as guaranteeing the US$10 total. Await the missing offline and authoritative billing evidence rather than launching inference on an unverified cap assumption.

## Primary sources

All links were consulted read-only on the date above. Documentation URLs are current/mutable; implementation URLs are pinned to the verified 2.2.5 commit.

[^agents]: Official V2 [Agents](https://opencode.ai/docs/agents/), especially Steps, Modes, Built-ins, Request, and Hidden.
[^providers]: Official V2 [Providers](https://opencode.ai/docs/providers/), especially Custom, Requests, Timeouts, Models, Packages, and WebSockets.
[^models]: Official V2 [Models](https://opencode.ai/docs/models/), especially Options, Aliases, Compatibility, and Caveats.
[^mcp]: Official V2 [MCP servers — Config](https://opencode.ai/docs/mcp-servers/#config), explicitly documenting `mcp.servers`.
[^plugins-overview]: Official V2 [Plugin overview](https://opencode.ai/docs/build/plugins/).
[^hooks-doc]: Official V2 [Server plugins — Hooks](https://opencode.ai/docs/build/plugins/server/#hooks), including Model requests, Native HTTP, Native WebSocket, Retry policy, and Generate APIs.
[^compaction]: Official V2 [Compaction](https://opencode.ai/docs/compaction/), especially Settings, Model, Background compaction, Providers, and Limits.
[^warming]: Official V2 [Warming](https://opencode.ai/docs/warming/), especially Requests, Costs, and Disabling.
[^cli]: Official V2 [CLI intro](https://opencode.ai/docs/cli/), especially Background service and Paths/`OPENCODE_DB`.
[^cli-commands]: Official V2 [CLI commands — run](https://opencode.ai/docs/cli/commands/#run), including JSON output, agent/model selection, and `--auto`.
[^sdk]: Official V2 [SDK overview](https://opencode.ai/docs/build/sdk/), describing the embedded host and plugin customization.
[^tag]: Official public [GitHub tag-ref metadata for `v2.2.5`](https://api.github.com/repos/anomalyco/opencode/git/ref/tags/v2.2.5), resolving to commit `9bbb8ce18c80f099e0e448775f59d965ead40a21`.
[^release]: Official [OpenCode v2.2.5 release](https://github.com/anomalyco/opencode/releases/tag/v2.2.5) and [release metadata](https://api.github.com/repos/anomalyco/opencode/releases/tags/v2.2.5).
[^loop]: 2.2.5 [session runner, `drain`/`runStep`](https://github.com/anomalyco/opencode/blob/9bbb8ce18c80f099e0e448775f59d965ead40a21/packages/core/src/session/runner/llm.ts), especially promoted-input reset, final-step preparation, and retry/continuation/output-limit outcomes.
[^step]: 2.2.5 [session step execution](https://github.com/anomalyco/opencode/blob/9bbb8ce18c80f099e0e448775f59d965ead40a21/packages/core/src/session/runner/step.ts#L90-L100) and its later retry/output-limit settlement branches.
[^retry]: 2.2.5 [model retry policies](https://github.com/anomalyco/opencode/blob/9bbb8ce18c80f099e0e448775f59d965ead40a21/packages/core/src/model-retry.ts#L21-L104), including ten-retry schedule, timeout proposal limit, buffered retry, and one-shot policy.
[^session-retry]: 2.2.5 [session retry-hook policy](https://github.com/anomalyco/opencode/blob/9bbb8ce18c80f099e0e448775f59d965ead40a21/packages/core/src/session/runner/retry.ts), especially `policy`.
[^request]: 2.2.5 [session model request preparation](https://github.com/anomalyco/opencode/blob/9bbb8ce18c80f099e0e448775f59d965ead40a21/packages/core/src/session/model-request.ts#L249-L399), including initial per-kind generation options and HTTP/WebSocket middleware wiring.
[^output-limit]: 2.2.5 [output-limit constants and calculation](https://github.com/anomalyco/opencode/blob/9bbb8ce18c80f099e0e448775f59d965ead40a21/packages/core/src/session/model-request.ts#L49-L99).
[^compaction-source]: 2.2.5 [compaction implementation](https://github.com/anomalyco/opencode/blob/9bbb8ce18c80f099e0e448775f59d965ead40a21/packages/core/src/session/compaction.ts), particularly summary send/nudge at lines 480–524, native middleware forwarding at 544–579, and `deliver` retry/shrink logic at 582–677.
[^compaction-sizing]: 2.2.5 [compaction prompt estimation and sizing](https://github.com/anomalyco/opencode/blob/9bbb8ce18c80f099e0e448775f59d965ead40a21/packages/core/src/session/compaction.ts#L1099-L1205).
[^native-compaction]: 2.2.5 [standalone Responses compaction request](https://github.com/anomalyco/opencode/blob/9bbb8ce18c80f099e0e448775f59d965ead40a21/packages/ai/src/protocols/utils/responses-compaction.ts#L86-L134), including its distinct body and direct executor use.
[^http-transport]: 2.2.5 [native HTTP transport](https://github.com/anomalyco/opencode/blob/9bbb8ce18c80f099e0e448775f59d965ead40a21/packages/ai/src/route/transport/http.ts), including `bodyWithOverlay` and whole/header/chunk timeout handling.
[^executor]: 2.2.5 [native HTTP executor](https://github.com/anomalyco/opencode/blob/9bbb8ce18c80f099e0e448775f59d965ead40a21/packages/ai/src/route/executor.ts), especially `executeOnce` and middleware delegation.
[^title]: 2.2.5 [title generation](https://github.com/anomalyco/opencode/blob/9bbb8ce18c80f099e0e448775f59d965ead40a21/packages/core/src/session/title.ts), especially `isUntitled`, `attempt`, and fallback selection in `generate`.
[^title-selection]: 2.2.5 [title model selection](https://github.com/anomalyco/opencode/blob/9bbb8ce18c80f099e0e448775f59d965ead40a21/packages/core/src/session/context.ts#L94-L124).
[^cli-title]: 2.2.5 [CLI explicit title before prompt submission](https://github.com/anomalyco/opencode/blob/9bbb8ce18c80f099e0e448775f59d965ead40a21/packages/cli/src/run/run.ts#L130-L153).
[^hidden-agents]: 2.2.5 [hidden maintenance-agent definitions](https://github.com/anomalyco/opencode/blob/9bbb8ce18c80f099e0e448775f59d965ead40a21/packages/core/src/plugin/agent.ts#L96-L116).
[^session-generate]: 2.2.5 [transient session generation](https://github.com/anomalyco/opencode/blob/9bbb8ce18c80f099e0e448775f59d965ead40a21/packages/core/src/session/generate.ts), including preparation and `ModelRetry.retry`.
[^stateless]: 2.2.5 [stateless text generation](https://github.com/anomalyco/opencode/blob/9bbb8ce18c80f099e0e448775f59d965ead40a21/packages/core/src/generate.ts#L92-L127).
[^idle]: 2.2.5 [session idle-hook contract](https://github.com/anomalyco/opencode/blob/9bbb8ce18c80f099e0e448775f59d965ead40a21/packages/plugin/src/effect/session.ts#L168-L198) and [active-goal auxiliary generation/continuation](https://github.com/anomalyco/opencode/blob/9bbb8ce18c80f099e0e448775f59d965ead40a21/packages/core/src/plugin/goal.ts#L123-L216).
[^compatible-chat]: 2.2.5 [OpenAI-compatible Chat route](https://github.com/anomalyco/opencode/blob/9bbb8ce18c80f099e0e448775f59d965ead40a21/packages/ai/src/protocols/openai-compatible-chat.ts#L7-L20).
[^chat-lowering]: 2.2.5 [OpenAI Chat output-field detection and lowering](https://github.com/anomalyco/opencode/blob/9bbb8ce18c80f099e0e448775f59d965ead40a21/packages/ai/src/protocols/openai-chat.ts#L769-L922).
[^hook-dispatch]: 2.2.5 [hook failure-channel declarations and awaited dispatcher](https://github.com/anomalyco/opencode/blob/9bbb8ce18c80f099e0e448775f59d965ead40a21/packages/core/src/plugin/hooks.ts), especially lines 21–29 and 88–94.
[^promise-adapter]: 2.2.5 [Promise session-hook adapter](https://github.com/anomalyco/opencode/blob/9bbb8ce18c80f099e0e448775f59d965ead40a21/packages/plugin/src/promise/adapter.ts#L622-L626).
[^hook-types]: 2.2.5 [session request/response hook types](https://github.com/anomalyco/opencode/blob/9bbb8ce18c80f099e0e448775f59d965ead40a21/packages/plugin/src/effect/session.ts#L63-L92).
[^channel]: 2.2.5 [Responses HTTP/WebSocket channel selection and HTTP fallback](https://github.com/anomalyco/opencode/blob/9bbb8ce18c80f099e0e448775f59d965ead40a21/packages/ai/src/protocols/open-responses-channel.ts#L146-L222).
[^sdk-fetch]: 2.2.5 [compatibility SDK fetch/middleware bridge](https://github.com/anomalyco/opencode/blob/9bbb8ce18c80f099e0e448775f59d965ead40a21/packages/core/src/aisdk.ts#L125-L224) and its `streamLanguage` path at lines 711–735.
[^usage]: 2.2.5 [usage normalization and cost calculation](https://github.com/anomalyco/opencode/blob/9bbb8ce18c80f099e0e448775f59d965ead40a21/packages/core/src/session/usage.ts#L8-L50).
[^litellm]: Official [LiteLLM Fallbacks / Provider Failover](https://docs.litellm.ai/docs/proxy/reliability), especially Fallbacks + Retries + Timeouts, Context error fallback precedence, and the distinction between sibling retry, order failover, and cross-group fallback. This is public capability documentation, not evidence about the private endpoint's configuration/version or prices.
