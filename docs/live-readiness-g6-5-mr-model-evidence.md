# MR-only selected model — metadata checkpoint

**2026-11-20. Read-only catalog/application-config checkpoint, not native worker
qualification, permission to spend, release build or activation.**

**Latest owner decision:** perform one final bounded local-only check, then stop
standalone model validation and proceed to paired-release preparation using the
selected model as an **explicitly accepted compatibility assumption**. Do not
rewrite missing native/tool evidence as a pass. Actual MR qualification still must
observe worker output, meaningful checks, controlled delivery and current-head CI.

The owner asked to proceed with the next MR-only model-validation step. The exact
proposal remains `litellm/tencent-kimi-k3.1-pro`; no highspeed variant or alternative
was selected. The [MR-only plan](live-readiness-g6-5-mr-only-plan.md) remains governing.

## Observed so far

- One filtered OpenCode model-catalog tool call found the exact model **active**.
  Its advertised USD-per-million-token estimate is **2 input / 10 output /
  approximately 0.20 cache read / 2 cache write**. These are catalog quotes, not
  authenticated worker-route prices, an invoice, a dollar cap or proof of inference.
- Narrow private inspection of the selected application model/config fields found
  **no `litellm` provider definition in the selected app config**. The current
  operational model selection differs from the proposal and was not changed.
- The session catalog is not a substitute for the worker's actual provider mapping,
  endpoint/credential source or tool-calling capability. No inherited/global provider
  configuration, auth/key file or provider account/budget/invoice inventory was read.
- **Zero direct provider GETs and zero inference requests.** No company GitLab request,
  Runtime/Store construction, agent, service, release build, key/config mutation,
  commit/tag/push or production activation occurred.

## Separately approved inherited-provider read — stopped before HTTP

The owner selected **Approve provider reads**: inspect only inherited global
`litellm`/selected-model settings and at most two metadata GETs, bounded by
90 seconds / 2 MiB total / 512 KiB per response. Existing inline or explicitly
named environment credentials may be used privately in HTTP Authorization only;
auth/key files, other accounts/models, retries, alternate endpoints, mutations and
inference remain excluded. Ten fake-transport/parser safety cases passed first.

The inherited provider entry exists, but the exact selected model mapping is not
present/enabled in its static model map. The one-shot reader stopped with
`selected_model_mapping_absent_or_disabled` **before either HTTP request**. No
credential fallback, global/app configuration change or paid probe followed. This
does not contradict the session catalog's advertised model, and it does not establish
that the gateway itself lacks that model.

Next proposed decision: explicitly permit the same two gateway metadata reads using
the **literal owner-selected model name**, without requiring an existing static alias
entry and without adding one or guessing another model. Presence, nonzero pricing
and advertised tool support must come from the existing gateway response. Absent or
ambiguous credential/endpoint, a negative result or any request failure still stops.
An isolated provider/model definition for a later bounded native probe needs its
own approval; no production config edit or inference is implied.

## Approved literal-name gateway pass — model accessible, pricing read bounded out

The owner selected **Query exact model**, explicitly allowing literal-name metadata
reads without an existing static alias. The new reader and receipts are separate
from the earlier zero-HTTP stopped pass. Three owned offline scope/parser checks
passed before network access; no real config/key was modified for those checks.

Two GETs returned HTTP 200. `/v1/models` confirmed the exact selected name is accessible
to the existing key. The attempted `/model/info?model=...` pricing query reached the
**512-KiB per-response bound**, after **532,511 combined bytes** read, and stopped with
`metadata_response_budget`. No raw provider body, upstream credential/route/account
data or unrelated model fields were retained. There was no retry, inference or
configuration change. Gateway pricing/tool support is still not verified.

The subsequent public-source check corrected the query assumption: the documented
`/model/info` endpoint accepts a deployment `litellm_model_id`, not a model-name
filter, and otherwise returns deployment inventory. The smaller documented endpoint
is **`GET /model_group/info?model_group=tencent-kimi-k3.1-pro`**, returning group-level
prices, limits and advertised tool support. See the primary
[LiteLLM route source](https://github.com/BerriAI/litellm/blob/main/litellm/proxy/proxy_server.py).
The installed gateway version is not inferred from that public source.

Next proposed scope: exactly one GET to that selected group on the same existing
gateway/identity, **30 seconds / 128 KiB**, no retry/alternate route or credential,
no inventory expansion and no inference. It requires its own approval after the
preceding request budget was exhausted. A negative/unsupported response stops;
the old ledgers remain intact. Native compatibility remains a later tiny paid probe.

## Next narrowly scoped read

Verify only the existing inherited `litellm` provider/model settings and then at
most two authenticated selected-model metadata GETs, using an existing inline
credential in memory and HTTP Authorization only. Do not print/copy/hash credentials,
follow auth/key files, inspect unrelated accounts/routes/models, retry a failure,
switch endpoints/identities or perform inference. The inherited provider/config
read was separately approved but stopped at the missing static model map, as recorded
above. The literal-name query was then approved and confirmed accessibility but
bounded out on the pricing response. The selected group read is now the pending
decision, not an automatic retry or a broader deployment-inventory download.

Model presence/pricing/tool support advertised by that gateway would justify proposing
one separately bounded tiny native worker probe, not launching it automatically.
No provider write or production configuration change follows from model selection.

## Approved compact selected-group read — passed

The owner selected **Approve one group GET**. Exactly one GET to the documented
selected-group endpoint returned HTTP 200 with **1,279 bytes**, within the approved
30-second / 128-KiB limits. Four owned offline selected-group/secret-exclusion cases
passed first. The response uniquely identified `tencent-kimi-k3.1-pro`, advertised
function calling and nonzero prices of **USD 2/M input / USD 10/M output**, matching
the catalog quote. Selected prices, limits and support booleans only are retained.

The gateway advertises **1,000,000 input and output tokens**. These are metadata,
not permission or a safe output budget for a probe; native verification must use
small explicit output/step/time/memory limits. This read establishes advertised
metadata/accessibility, not native tool-call execution, invoice terms or a hard cap.

Totals across the separately approved direct-provider passes: **three GETs /
533,790 response bytes**, including the preserved bounded-out deployment response.
There have been **zero inference requests**, zero provider/key/config changes and no
company GitLab or production operation.

**Next proposed scope:** one synthetic, isolated native worker/tool-calling preflight
for this exact model, one launch, 180 seconds / four model steps / 2-GiB process
memory, bounded output, only one owned read-only fixture tool. Prepare the selected
model definition only in temporary private config, with credential environment
binding and no shared/global/app config edit. No GitLab/MCP, project/company content,
repair/coding publication, shell/edit/subagent tools, package downloads/upgrades,
production Runtime/state or service start. Verify local binary/cap/headroom support
before paid inference; failures stop without a rerun. Report actual tokens and
estimated spend under the already accepted non-strict-cap policy. This still needs
specific process/resource/inference approval and is not authorized by the metadata pass.

## Native probe approved — pre-inference isolation clarification

The owner selected **Approve one tiny probe**, approving one synthetic selected-model
launch with a 180-second watchdog, four model steps, 2-GiB process cap, small output
limit, isolated temporary model definition and one owned read-only fixture. Shared/
global/app config edits, project/company content, GitLab/MCP, shell/edit/subagents,
downloads/upgrades, production operations and automatic probe reruns remain excluded.

Local metadata checks found **OpenCode v2.3.2**, binary SHA-256
`e6543f6e5c39c40971ba38afd1819ac852c29ac735b5a89065d3d148d47f27ad`, a reachable
systemd user manager and **7,128 MB** available memory at the preflight snapshot.
The initial version parser did not recognize the `opencode v...` output prefix;
the corrected metadata diagnostic verified the version without an agent/model launch.
Existing SDK-package searches found only a legacy **1.19.3 network client**, not
the matching listener-free V2 embedded SDK. It was not substituted or installed.

Public source for the exact `v2.3.2` tag shows that CLI `--standalone` starts an
owned `serve --stdio --port 0` child with a random authentication lease. It is
**not a listener-free embedded probe**. See the
[standalone implementation](https://github.com/anomalyco/opencode/blob/v2.3.2/packages/cli/src/services/standalone.ts).
No standalone child, model session, HTTP listener or paid inference was started.

Next decision: permit one explicitly owned, authenticated **ephemeral IPv4-loopback
OpenCode listener** as part of this same one-launch probe, under the same total
watchdog/cgroup/tool/output/cleanup limits, without starting the shared OpenCode or
Autofix service. Verify loopback identity and cap before submitting the prompt;
any failure stops without an agent rerun. No package installation or production
listener/ingress change is proposed.

## Approved private-listener probe — stopped before model launch

The owner separately selected **Approve private loopback**, permitting one temporary
authenticated IPv4-loopback server inside the same probe cgroup/watchdog, not a shared
service or Autofix listener. Eight offline controller/input/privacy checks passed.

The one owned preflight verified **MemoryMax 2,147,483,648 bytes** and its private
loopback listener, then refused with `effective_four_step_agent_unverified` before
creating a model session/CLI run. Peak cgroup memory was **418 MB**. The server exited
0, all owned children/scope were cleaned up, the port was released and temporary
state removed. **Model launches and inference requests remain zero.** The failure
and permission receipts are preserved; no automatic rerun occurred.

Diagnosis uses the saved red result and exact-version primary source, not another
listener/model attempt. The public `Agent.Info` schema does expose `steps`; the
built-in `opencode.config.agent` plugin copies the configured limit into that field.
The probe's blanket `plugin.use: * deny` also denies that config plugin, which explains
why its effective-agent check could not prove the four-step setting. The native read
tool is likewise registered as `opencode.tool.read`. References:
[agent schema](https://github.com/anomalyco/opencode/blob/v2.3.2/packages/schema/src/agent.ts),
[agent config plugin](https://github.com/anomalyco/opencode/blob/v2.3.2/packages/core/src/config/plugin/agent.ts),
[read plugin](https://github.com/anomalyco/opencode/blob/v2.3.2/packages/core/src/tool/plugin/read.ts).
This diagnosis still requires confirmation by a fresh corrected effective-config check.

Next proposed decision: one reviewed corrected preflight/probe with exceptions only
for trusted `opencode.config.*` built-ins and `opencode.tool.read`, retaining explicit
provider/integration/tool/permission denial of other work. Keep all original limits,
the private loopback verification and no shared config/service changes. Preserve the
first failed pass; do not reset evidence or assume native compatibility. No further
listener or paid launch is authorized until the owner approves that corrected scope.

## Reviewed corrected startup — same pre-inference refusal

The owner selected **Approve corrected probe**. Its private records are under
`native-probe/corrected/`, and the first failed pass remains unchanged. Offline
policy checks confirmed the intended built-in exceptions and unchanged resource/
model limits before the new owned startup.

The corrected pass again verified the cgroup and loopback listener but stopped with
`effective_four_step_agent_unverified` before any model CLI launch. Peak cgroup memory
was **238 MB**. Server exit 0, owned scope/children teardown, released port and removed
temporary state were recorded. **Total native model launches/inference are still zero**;
both separately reviewed server startups are preserved, not reset or called passes.

The built-in-plugin exception alone did not establish the hypothesized fix. The prior
plugin explanation is therefore **unconfirmed**, not a proven root cause. Exact-version
primary source confirms `Agent.Info.steps` and a `data`-wrapped list response, so the
next useful observation is sanitized effective-config/source/agent metadata, not
another speculative paid attempt. No subsequent listener/model startup is authorized.

Proposed next permission: one **metadata-only** authenticated private local server
diagnostic, 60 seconds / 2-GiB scope, capture only selected config/agent field shapes,
configured/effective step values and whether config sources lie inside the owned
sandbox. No prompt/model session, inference, provider request, secret body retention,
company/MCP, shared configuration change, package operation or production service.
Retain the exact signal before owned teardown; stop without automatically rerunning.

## Approved metadata-only config diagnostic — precise blocker captured

The owner selected **Approve local diagnostic**, authorizing one 60-second / 2-GiB
authenticated local server observation and no model/provider requests. No real
provider credential/endpoint was used; provider/integration use was denied. Records
are separate under `native-probe/config-diagnostic/`.

The local check completed successfully and captured:

- The agent endpoint returns the documented `data`-wrapped list; seven agents are
  present and exactly one matches Build. Its effective `steps` value is **absent**.
- The config endpoint exposes three entries: two document entries with configured
  Build **`steps: 4`** and a selected provider definition, plus one directory entry.
  **Every reported source path is inside the owned sandbox.** Config parsing/source
  discovery therefore succeeded, but the setting was not reflected in the effective
  agent metadata before a model launch.
- The 2-GiB cap and IPv4-loopback binding were verified; the owned server exited,
  port was released, scope teardown verified and temporary state removed.
- **Zero model launches, zero inference and zero provider requests** in this local
  diagnostic. No full config/agent bodies, credentials, unrelated state or raw
  system prompts were retained; the earlier failures remain preserved.

This falsifies the missing-field/wrong-response-shape explanation. The blanket-plugin
hypothesis has not been established as the cause: its exceptions did not fix the
observed configuration-to-agent application gap. Do not bypass the check, claim native
compatibility from gateway metadata, or submit a paid prompt without a verified cap.

**Current next step:** isolate the OpenCode v2.3.2 config-to-agent activation issue
with a newly bounded local-only diagnostic scope before approving a fresh tiny native
model/tool probe. No diagnostic batch, server restart, model rerun, package change or
production alteration follows automatically from this checkpoint. The selected model
itself is advertised/accessible with verified gateway prices; native application
compatibility and release/model evidence binding are still pending.

## Final owner-approved local check — standalone validation closed as an assumption

The owner explicitly limited further investigation to one final local-only check
and directed progression afterward. That 60-second / 2-GiB private diagnostic
removed the blanket plugin-use restrictions while retaining provider/integration/
tool denials, no real provider credential, no external plugin sources, no prompt
and no inference. It completed, verified its loopback/cgroup, cleaned up its owned
scope/server, released the port and removed temporary state.

The final agent list was empty under those diagnostic denials; the same owned
config documents still reported configured Build `steps: 4`. This does **not**
establish native worker compatibility or the effective cap, nor prove the earlier
plugin hypothesis. No further standalone startup/probe is authorized or requested.
All prior results remain preserved and model launches/inference remain **zero**.

For release preparation, `litellm/tencent-kimi-k3.1-pro` compatibility is now the
owner's **accepted assumption**, alongside genuinely observed gateway access,
advertised function calling and prices. There is no synthetic `native_verified`
or `tool_calling_verified` pass to install in production. Obtain real worker/model/
usage evidence from the separately approved designated MR qualification rather than
running more standalone probes. This planning change does not bypass held startup,
resource controls, required repair checks, publication authority or unknown-effect
reconciliation. Next is the coordinated MR-only release candidate.

## Durable record

Owner-only directory:

`/home/hrywi/.local/state/gitlab-autofix-qualification/mr-model-metadata-20261120T104528Z-355741b1/`

`catalog-checkpoint.json` contains only selected-model quotes and safe configuration
booleans. `provider-read-permission.json`, `reader-offline-checks.json`, and
`provider-metadata-summary.json` record the separately approved stopped read.
`literal-model-query/` records the next approval, binding and two-GET/bounded-response
ledger with fresh `provider-metadata-summary.json`; the earlier receipts are unchanged.
`selected-group-query/permission.json`, `read-ledger.json`, `selected-group-safe.json`
and `summary.json` record the successful compact read separately.
`native-probe/permission.json`, `initial-local-preflight.json`,
`version-diagnostic.json` and `local-preflight.json` record native approval and
pre-inference checks; model launch count remains zero.
The same protected `native-probe/` directory also preserves the separately approved
listener scope, cap/listener checks, controller logs and `final-summary.json` recording
the stopped-before-model outcome and completed teardown.
`native-probe/corrected/` preserves the second reviewed refused preflight;
`native-probe/config-diagnostic/final-summary.json` preserves the successful local-only
observation of configured versus effective step values and cleanup. None contains
genuine live-readiness approval or permission to enable production.
`native-probe/final-local-check/` preserves the owner's final-check/assumption
direction and completed local-only result. The current checkpoint remains metadata
verified/native unproven, with compatibility accepted for progression rather than
reported as a successful actual-worker run.
Raw provider responses/credentials and unrelated configuration were not
retained. The earlier model/key/cost findings in the broad G6.5 proposal are historical
and do not qualify this different selected model.
