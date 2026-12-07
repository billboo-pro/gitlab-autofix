# Model Selection: Shared Default and Immutable Per-Job Fixing Model

- **Date:** 2026-12-07
- **Status:** Final development plan; implementation and live rollout have not started.
- **Baseline:** Backend and frontend `v1.0.0-rc.25`.
- **Priority:** This feature replaces the next development priority. The four next steps in `/tmp/opencode/handoff-gitlab-autofix-cost-efficiency-20261207.md` remain deferred, not canceled.

## 1. Agreed product decisions

1. Users can select the fixing model separately for each fresh issue or MR job.
2. The initial default remains `litellm/tencent-kimi-k3.1-pro`.
3. There is one shared application default for both Dashboard Operators, persisted on the backend.
4. A dedicated **Settings** page edits that default.
5. The Issues and Owned MRs pages have a searchable **Fixing model** dropdown beside each **Queue fix** button.
6. The Overview manual-start form uses the same selection behavior.
7. A job's fixing model is resolved and persisted at queue admission, before any Agent Run starts.
8. Queued, interrupted, or continued work cannot change its fixing model. A continuation inherits the original selection even when it creates a new Automation Job record.
9. A genuinely fresh, independent job for the same issue/MR can select a different model, subject to the existing eligibility, busy-resource, and attempt-budget checks.
10. The existing compaction configuration remains unchanged: `agents.compaction.model = "litellm/tencent-minimax-m3.1-flash"` and automatic compaction stays enabled. The dropdown controls the fixing Agent Run, not summarization.
11. Model choices come from the configured **LiteLLM (proxy)** catalog, provider ID `litellm`, rather than a hand-written list.
12. Future webhook work should use the same shared default-resolution path. This feature does **not** enable webhooks or expand their current admission scope.

## 2. Verified starting point

| Area | Observed state |
| --- | --- |
| Backend worktree | `/home/hrywi/Projects/gitlab-autofix-radar`, clean `feature/radar-7971`, `a016533`, rc.25 |
| Frontend worktree | `/home/hrywi/Projects/gitlab-autofix-frontend-radar`, clean `feature/radar-7971`, `d8d651d`, rc.25 |
| Live installed backend | `1.0.0rc25`; all 54 Python source files match the backend worktree |
| Live dashboard | rc.25; build identity matches the sealed primary bundle |
| Monitoring contract | Byte-identical across both worktrees; SHA-256 `a5a82bc95954563dd3675a116e2095902f45b57f8196d0ce39e0291a5379fd6e` |
| Live user service | Running and healthy; unit automatic startup is disabled |
| Application automation | Enabled; no queued/running jobs at verification |
| Latest job | #116, `needs_human`, Radar MR !864; no newer records |
| Recovery evidence | #115 replayed #114 and passed all four worker checks before publishing !864 |
| Model inventory | Current interactive OpenCode catalog reports 55 `litellm` chat models; the worker config explicitly defines only two |

The 55-model observation is a catalog snapshot, not proof that the worker credential can execute every route or that each model has successfully repaired a real issue. Test-suite results from the handoff have not been rerun during this planning task.

The live deployment checkout is not the development source: it remains on an older release branch and contains existing untracked files. Do not switch it, clean it, or use its checkout version to infer the installed package version.

## 3. Behavior contract

| Operation | Required behavior |
| --- | --- |
| Fresh queue request without `model` | Atomically resolve the saved default and bind that exact model to the new job |
| Fresh queue request with `model` | Validate the exact catalog reference and bind it to the job |
| Default changes after a job is queued | No change to that job, its eventual launch, or its continuation |
| Same request/key is retried | Return the original recorded action/job; do not resolve a new default or create another job |
| Same request/key is reused with a different model | Reject as an idempotency conflict |
| Resume request without `model` | Inherit the source job's model; do not consult today's default |
| Resume request includes `model` | Reject the override, including a redundant same-model override, so the interface cannot imply editability |
| Candidate replay | Keep source-model attribution, launch no fixing model, and retain independent checks/publication requirements |
| Assigned model is unavailable at fixing launch/resume | Stop with a clear Human-Required Outcome; preserve evidence/work and never substitute another model |
| Source model is unavailable during zero-LLM replay | Do not require an inference route solely for attribution; replay still needs all normal candidate/verification/authority checks |
| New independent job on the same resource | May choose another model; does not reset attempts or bypass existing active-work checks |
| Settings save while Automation Hold/Pipeline Off is active | May save a future-work preference; cannot activate automation, launch, resume, or release held work |
| Unknown historical model | Display `Not recorded`; do not invent a selection from today's environment/default |

**There is no new pause/resume UI or lifecycle state in this feature.** Apply model inheritance to the existing bounded continuation/replay paths and any existing recovery behavior; do not introduce automatic recovery.

### Default precedence

- The persisted shared setting is authoritative after initialization.
- Existing `OPENCODE_MODEL` supplies the bootstrap default when initializing new model-selection state; its current/default value is Kimi K3.1 Pro.
- Once the shared setting exists, changing the environment must not silently overwrite it or alter jobs.
- An absent or unusable saved default produces a clear error. Do not let OpenCode choose a different available default behind the operator's back.

### Confirmation and concurrent changes

- The dashboard freezes the currently displayed concrete model into the queue intent when **Queue fix** opens its confirmation dialog.
- Changing the shared default while a confirmation is open cannot change the model shown in that dialog or its submitted payload.
- A direct/legacy caller that omits `model` receives the default that is current when its first successful queue admission commits.
- Settings updates include the observed settings revision. A stale save is rejected with the current setting available for reload, rather than silently overwriting the other operator's change.

## 4. Implementation design

### 4.1 One model-selection module

Introduce a small backend module, provisionally `src/autofix/model_selection.py`, owning:

- Safe catalog ingestion and exact model-reference validation.
- Shared-default reads and revision-checked writes.
- Resolution of a fresh job's selection and inheritance for a continuation.
- Durable model metadata used by monitoring and worker launch.

Keep discovery, persistence, and policy details behind this module's interface. Queue callers should not each implement their own fallback/default logic. Do not introduce a new database, daemon, framework, or autonomous coding subagent.

### 4.2 Catalog discovery and worker portability

- Use OpenCode V2's effective model catalog through a metadata-only discovery adapter, scoped to a trusted configured source and filtered by exact provider ID `litellm`.
- Include enabled, available chat models, including older model versions. Do not copy the developer tool's default newest-family-only filtering.
- Do not hard-code the observed count of 55 or restrict options to the worker's existing two definitions.
- Non-chat models are not fixing-model choices. Entries explicitly lacking necessary tool/text capabilities should have an explained unsupported state rather than be advertised as usable coding routes.
- Verify that discovered references and upstream `modelID` mappings are usable through the approved worker provider connection. Interactive availability in another Location is not enough.
- Reuse the existing worker credential/connection. Do not copy global credentials, unrelated providers, plugins, instructions, MCP servers, or permissions into a job.
- Persist the last complete validated catalog locally with revision and observation time. A failed refresh must not replace it with an empty/partial inventory.
- Provide an explicit local-owner catalog refresh operation. Dashboard reads consume the local snapshot; they do not run discovery per row, per poll, or during job admission.
- Refresh is metadata-only: no prompt, Agent Run, model benchmark, GitLab mutation, or forced shared-server restart. Do not introduce a permanent OpenCode catalog server for this feature. If the trusted source is unavailable, report it and retain the last complete snapshot.
- During deployment preparation, populate the full catalog and verify its portability before allowing queue selection. Do not deploy a dropdown that advertises models the isolated worker cannot resolve.

The discovery adapter must normalize only the metadata necessary for routing, capabilities, context limits, pricing, and approved compatibility behavior. Provider credentials, arbitrary headers/body overrides, and executable/package changes are not browser input or automatic catalog-import permissions. Unknown metadata remains unknown; do not manufacture pricing or apply Kimi's limits to other models.

The two existing worker definitions remain authoritative overrides for their references. In particular, importing the broader catalog must not overwrite the existing compaction model definition or its settings.

### 4.3 Durable state

Add versioned model-selection state to the existing operational SQLite database, using the repository's explicit stopped-owner migration/backup process:

| State | Content |
| --- | --- |
| Shared model settings | Singleton default reference, revision, update time, updating principal |
| Catalog snapshot | Validated catalog entries, revision/provenance/observation time, last refresh result |
| Job model selection | Job ID, exact model reference, display name, source (`default`, `explicit`, `inherited`, or recorded historical provenance), source job ID when applicable, selection time, catalog revision, private normalized launch metadata/digest |

- Keep the selection separate from the original trigger/Execution Target and from observed usage. A selected model is not proof that inference ran.
- Persist the job and its model selection in the same admission transaction; no queued job may be committed without a valid selection on the new path.
- Rehydrate the selection when Store returns a Job. Never make the runner infer it from the mutable shared default.
- Expose no model-update operation for an existing job.
- Preserve selection through report expiry, cancellation/finalization, service restart, and fresh workspace materialization.
- Preserve catalog metadata needed by already-selected jobs. A catalog refresh cannot silently remap a queued reference or replace its launch definition.
- Handle legacy records conservatively: retained observed usage or unambiguous retained provenance can identify a historical model, but must not invent a queue-selection timestamp. Unknown fixing continuations require review/new independent work, not a guessed model.
- Zero-LLM legacy replay may retain unknown attribution without inventing usage or introducing an unnecessary inference requirement.

### 4.4 Proposed monitoring interface

All new routes belong to the authenticated monitoring/dashboard listener, never the public webhook listener.

| Method/path | Purpose |
| --- | --- |
| `GET /api/v1/models` | Safe fixing-model inventory, revision, observation time and availability/refresh status |
| `GET /api/v1/settings` | Shared default fixing model and settings revision |
| `PUT /api/v1/settings/default-model` | Audited, idempotent, revision-checked change of the future-work default |
| Existing `POST /api/v1/jobs` | Add optional `model` to fresh-job input; retain `resume_from_job_id` with no model override allowed |

- Add safe `model_selection` data to `JobSummary` (and therefore Job Detail, inventory-associated jobs, and overview/history projections).
- Extend Operator Action kinds/results for `set_default_model`, including safe before/after information. No job is launched by this action.
- Preserve current authentication, origin/CSRF checks, principal ownership, audit durability, request-size limits, and uncertain-response/idempotency behavior.
- Suggested stable new errors: `model_not_available`, `model_catalog_unavailable`, `job_model_locked`, `source_model_not_recorded`, and `settings_revision_conflict`. Document their status and retry behavior in the contract rather than relying on message text.

### 4.5 Execution authorization

The current `configuration_digest()` and readiness/reconciliation records bind `settings.model`. Simply mutating shared Settings per job would violate that design and risk cross-job model leakage.

- Make provider-constrained per-job model selection an explicitly qualified capability of the new release.
- Bind the approved provider connection, catalog-ingestion/launch rules, and unchanged execution safeguards into the release/configuration identity; bind the concrete fixing selection/launch metadata to each job.
- Treat the saved default as a future queue preference, not an instruction to rewrite active Runtime identity.
- Ordinary default changes do not restart the service or invalidate existing jobs. Changes to provider connection, safety policy, or the approved selection mechanism still require the existing owner qualification process.
- Update readiness/qualification formats and tests deliberately. Old single-model rc.25 evidence must not be silently treated as approval for the broadened model-selection capability.
- Preserve mode-specific qualification obligations; do not bypass existing evidence gates merely to accept another model.
- New qualification must state what was actually checked. Catalog availability and offline launch wiring are not proof that every model has successfully fixed production work.

## 5. Step-by-step development sequence

Work sequentially, using vertical red-before-green slices. The test seams in Section 6 must be approved before writing implementation tests. Each slice adds the smallest behavior needed for its failing test; do not write the whole test inventory before implementing anything.

### Step 1 — Establish the working baseline

1. Recheck both worktrees and the live service/job state before starting implementation; other work may have arrived since this document.
2. Start a dedicated `feature/model-selection` branch from each verified rc.25 tip in development worktrees, without changing the live checkout or overwriting unrelated work.
3. Record the existing backend failure set and frontend baseline using the commands in Section 7.
4. Confirm the test seams and preserve the existing worker compaction/provider controls as a comparison fixture.

**Exit:** Known baseline and agreed seams; no live changes or unintended worktree edits.

### Step 2 — Prove and implement catalog ingestion

1. Confirm the installed OpenCode V2 metadata interface and trusted Location/configuration source; do not parse a JSONC configuration as strict JSON or guess a CLI command.
2. Implement the metadata-only discovery adapter and normalized catalog validation.
3. Import all usable `litellm` chat references, retaining distinct aliases and exact casing.
4. Verify routing portability to the approved worker connection and preserve the two existing worker overrides.
5. Implement the discovery/refresh interface returning a complete validated snapshot or an explicit error; add fixture-adapter coverage for partial and unavailable discovery.
6. Keep this first slice independent of schema changes. Durable snapshot storage and the local-owner refresh command are wired in Step 3; no inference or per-dashboard-poll subprocess launches are introduced.

**Exit:** The catalog is dynamic, safe, and complete for the trusted source; every advertised selectable entry has a resolvable worker definition. Compaction is unchanged.

### Step 3 — Add shared-default and job-selection persistence

1. Add the versioned schema installation and compatibility checks for settings, catalog snapshots, and job selections.
2. Connect catalog discovery to atomic snapshot storage and a local-owner refresh command; retain last-good inventory and refresh-error information.
3. Initialize the shared default from the bootstrap setting, retaining Kimi as the standard initial value.
4. Implement public reads, revision-checked saves, and job-selection persistence/rehydration.
5. Make selection and enqueue atomic; preserve settings and jobs across reopen/restart.
6. Add conservative legacy handling and report-retention coverage; never backfill unknown history with today's default.
7. Verify migrations on disposable rc.25-compatible state before any live migration.

**Exit:** A job's model is durable and immutable independently of its report, catalog refresh, and current default.

### Step 4 — Extend queue/default controls and the contract

1. Accept optional `model` on fresh starts; validate membership in the safe catalog, not just a `litellm/` prefix.
2. Freeze the default only once in the first successful omitted-model admission.
3. Preserve principal-owned idempotency; conflicting model payloads cannot reuse an action key.
4. Add the non-executing `set_default_model` action with revision checks and durable safe audit information.
5. Explicitly allow this preference save while held/off without opening any execution-control bypass.
6. Add catalog/settings routes and job-model projections to OpenAPI and monitoring responses.
7. Copy the contract to frontend byte-identically, regenerate types, and update hosting/build-info fixtures as described in Section 7. Repeat this synchronization whenever the contract changes.

**Exit:** Backend interfaces resolve explicit/default models consistently, and contract/auth/audit/idempotency tests pass.

### Step 5 — Pin the fixing model at worker launch

1. Carry the stored selection through Job loading, target resolution, prompt adaptation, and Agent Run creation.
2. Assemble each private runtime config from the approved worker base plus the selected normalized model definition; retain all existing restrictions and compaction settings.
3. Pass the stored reference to OpenCode's explicit `--model` argument and use it for the fixing model's usage attribution.
4. Do not mutate `self.settings.model`, a shared Runner, or the shared worker config per job.
5. Validate the selected route before fixing launch; missing/disabled/incompatible selections fail clearly without a substitute model.
6. Preserve existing cost telemetry, including missing/unpriced status. Selecting a model is not evidence of tokens/cost.
7. Test two jobs with different selections to detect cross-job leakage.
8. Complete the new release-qualification identity changes; preserve all existing admission and publication obligations.

**Exit:** The launch argument, job record, and fixing-model attribution agree. No safety controls, runtime/step budgets, or summarization setup changed.

### Step 6 — Preserve selection through continuation and replay

1. Resolve a bounded continuation's model from its source job, never the shared default.
2. Reject any supplied model override on a continuation before enqueue/launch.
3. Preserve selection/source-job lineage across multiple continuation generations.
4. Retain the existing 60-step continuation bound and candidate/resource/source-revision checks.
5. Keep zero-LLM replay independent of fixing-model availability while preserving source attribution and all Required Checks.
6. Confirm CLI queue starts use the same default resolver and existing `--resume-from-job` inherits the source selection. A new CLI per-job override flag is not required for this UI feature.
7. Do not enable automatic resume on restart or create new pause controls.

**Exit:** Changing defaults cannot change continued work; replay still launches no fixing Agent Run.

### Step 7 — Add the shared frontend model/default data path

1. Add validated catalog/settings reads to `src/api/client.ts` and extend fixture transport responses.
2. Add one shared model/default query module/provider inside the authenticated dashboard tree, rather than a fetch per issue/MR row.
3. Extend `src/api/intents.ts` so freezing a start intent preserves its concrete model. The current implementation rebuilds only the three resource fields and would otherwise strip it.
4. Add `set_default_model` intent/submission support to the existing control flow; preserve account-switch, same-person reauthentication, and uncertain-response handling.
5. Keep browser state as an unsaved selection/intent only. Do not use local storage as the shared-default authority or carry another account's local intent across sign-in changes.

**Exit:** A selected model survives confirmation/submission/retry unchanged and reaches the backend exactly once.

### Step 8 — Add the dedicated Settings page

1. Add `src/screens/Settings.tsx` and `/settings` navigation for desktop and mobile.
2. Display a searchable **Default fixing model** field, current saved value, and **Save default** button.
3. Explain that the setting is shared and affects new jobs only; compaction is managed separately and not editable here.
4. Selecting an option is not a save. Use explicit save/confirmation and the observed settings revision.
5. Show loading, empty/unavailable catalog, stale/session-disabled controls, save pending/success/refusal, and revision-conflict recovery.
6. Preserve an unsaved user's choice when other data refreshes; after a successful save, refresh the shared setting used by queue forms.
7. Add `/settings` to the backend dashboard route allowlist in `src/autofix/dashboard.py`; test direct navigation and reload, not only client-side routing.

**Exit:** Both users observe the same saved default, which persists after browser/service restart. Saving never queues work.

### Step 9 — Add fixing-model selection to queue forms

1. Add a reusable, accessible model-selector module using existing UI patterns; avoid a new dependency unless the existing controls cannot satisfy the requirements.
2. Place it beside each issue/MR **Queue fix** button; stack on narrow screens and constrain long model names/IDs.
3. Initialize untouched selections from the shared default. Updating the shared default refreshes untouched controls, not explicit per-row choices or already-open confirmations.
4. Show the friendly model name and exact reference so proxy aliases remain distinguishable.
5. Include the concrete chosen reference in the existing confirmation text and frozen start intent.
6. Preserve all existing eligibility, blocker, stale-data, Automation Hold, busy-control, and auth restrictions. A model choice never makes an ineligible resource runnable.
7. Apply the same behavior to the Overview manual-start form.
8. When a selected entry becomes unavailable, explain the problem and require a deliberate new selection; never silently choose another entry.

**Exit:** Direct clicks use the default, overrides affect only that job, and each submitted model matches its confirmation.

### Step 10 — Expose selection in job/action views

1. Show **Fixing model** on Job Detail for queued, running, finished, canceled, and continued work independently of usage.
2. Show source/default/explicit/inherited information and the source-job link when useful.
3. Add a compact fixing-model indication to JobsTable and resource-associated job displays, with readable mobile layouts.
4. Distinguish original model attribution on replay from a claim that a model ran during replay.
5. Keep unknown historical values honest and keep observed usage separate.
6. Make the default-change action understandable in Actions/Action Detail, including before/after values and the fact that no job was started.

**Exit:** Operators can identify what is assigned to work before inference starts and after narrative expiry.

### Step 11 — Complete offline and disposable end-to-end verification

1. Execute the behavior matrix in Section 6, incrementally during development and again as a final regression gate.
2. Run both repository suites/builds and compare the backend failure identities, not only the total count.
3. Validate the final OpenAPI/generated client/build-info/hosting pairing.
4. Rehearse migration and authenticated dashboard flows against an owned disposable database and fake model/GitLab adapters.
5. Check keyboard search/selection, confirmation focus, desktop/mobile navigation, direct `/settings` reload, long IDs, and stale/offline errors.
6. Review the diff for secret exposure, mutable model leakage, false historical data, and any weakening of repair/publication authority.

**Exit:** Zero new backend failures; frontend suite/build green; critical workflows verified without real inference/publication.

### Step 12 — Prepare a separately approved release and rollout

1. Coordinate backend/frontend versions, provisionally the next rc.26 if no intervening release exists.
2. Build and seal a **new** primary/fallback qualification bundle; never overwrite rc.21–rc.25 bundles.
3. Qualify fallback/schema compatibility explicitly. An older binary may refuse the newer schema; never assume wheel reinstall alone is a rollback plan.
4. Verify the complete catalog, default bootstrap, new selection-policy identity, package/contract parity, and evidence formats in rehearsal.
5. Before live installation, obtain approval for hold/drain/stop, migration, install, restart, and any paid/real job validation. Approval of this document does not perform those operations.
6. At approved cutover: recheck active jobs, retain exclusive stopped-owner maintenance, take the standard private backup, migrate, and install the coordinated artifacts using the live-root restrictions in Section 7.
7. Restart into the repository's required Automation Hold; verify health/dashboard/settings/catalog/compaction controls before new owner activation. Do not automatically resume historical jobs.
8. After separate approval, run a small feature-specific smoke campaign: untouched default selection, one alternative model, and a continuation whose default changes in between. Choose eligible owned test work, not Radar !864 automatically.
9. Record actual model/cost/publication/verification evidence. This is feature validation, not the deferred model bake-off or a claim that all catalog models are production-benchmarked.

**Exit:** Coordinated release, explicitly approved activation, and observed feature behavior. The old cost-efficiency next steps remain on hold.

## 6. Test seams and acceptance matrix

### Proposed public seams (confirm before implementation tests)

| Seam | Catches | Does not establish |
| --- | --- | --- |
| Model-selection module interface with disposable state and fixture catalog adapter | Validation, default revisions, immutable resolution, last-good refresh behavior | Real gateway availability or repair quality |
| Authenticated monitoring/control HTTP interface | Payloads, principal/CSRF/audit/idempotency fences, preferences vs execution | Actual external inference/publication |
| Worker/Runner execution interface with injected fake Supervisor/provider adapter | Stored-model launch, runtime-config isolation, unchanged compaction, no replay inference | A real provider's capability/pricing correctness |
| Explicit Store upgrade/open and monitoring query interfaces | Schema compatibility, durable reopen/retention and honest legacy projection | Successful production migration |
| Rendered dashboard + MonitoringClient transport | Human selection/save/confirmation, request payloads, auth changes, responsive accessibility | Production listener/network correctness |
| Disposable packaged dashboard rehearsal | Direct `/settings`, contract pairing, authenticated end-to-end wiring | Live release activation or a Verified Repair |

New tests should observe these interfaces rather than SQL/private helper structure. Schema tests may inspect their published schema-compatibility contract; ordinary behavior tests must not depend on a table layout.

### Required scenarios

- [ ] Both issue and MR default clicks queue Kimi before any setting is changed.
- [ ] Explicit model A queues A; the next untouched resource still uses the shared default.
- [ ] Operator 1 saves B; Operator 2 observes B; stale conflicting saves are refused.
- [ ] Selection in a Settings dropdown does not save until the explicit action is confirmed.
- [ ] Default persists through database reopen, service restart, logout/login, and browser reload.
- [ ] A queued A job still launches A after default becomes B and after a catalog refresh.
- [ ] Open confirmation for A still submits A after shared default becomes B.
- [ ] An omitted-model API retry returns its original job/model after default becomes B.
- [ ] Same action key with a different model conflicts; cross-principal key reuse remains refused.
- [ ] Two jobs selecting A/B cannot influence each other's launch arguments/configs/usage attribution.
- [ ] Continuation and continuation-of-continuation retain A while default is B.
- [ ] Any continuation `model` override is rejected with no new job/model launch.
- [ ] Missing source-model evidence never becomes today's default by inference.
- [ ] Zero-LLM replay preserves source attribution, requires independent checks, and never launches a fixing model.
- [ ] Unavailable fixing model produces a clear blocker and no silent substitution.
- [ ] Empty/malformed/partial discovery retains a last-good catalog or reports unavailable; no bogus default is selected.
- [ ] Catalog supports more than 20 entries and does not collapse distinct older/alias models.
- [ ] Non-`litellm` references, arbitrary IDs, malformed input, and browser-supplied provider configuration are refused.
- [ ] Catalog/public settings/job/action data contain no credentials, provider headers, private file paths, or raw config.
- [ ] No catalog discovery, model request, or GitLab call occurs as a side effect of held monitoring reads.
- [ ] Saving the default while held/off never admits work or changes Runtime ownership/enablement.
- [ ] New qualification cannot reuse rc.25 single-model evidence as broadened approval.
- [ ] Original worker compaction reference, definition, auto setting, and safety restrictions remain unchanged.
- [ ] Selected model is visible before usage exists and remains visible after narrative expiry.
- [ ] New `/settings` direct navigation/reload works in the packaged dashboard.
- [ ] Existing issue blockers, review admission, attempts, cancellation, Current Review, independent checks, and publication tests remain unchanged in behavior.
- [ ] Existing webhook manual-only/off/hold behavior remains intact; admitted fixture paths with no override use shared queue resolution without enabling live webhook work.

## 7. Guardrails and verification commands

### Repository gates

Backend worktree: `/home/hrywi/Projects/gitlab-autofix-radar`

```sh
TMPDIR=/tmp/opencode ./scripts/test.sh
```

The handoff records 16 known environment/harness-fence baseline failures. Re-establish their exact identities before implementation and require **zero new failures**. If the count stays 16 but the failing identities change, that is not a passing regression gate.

Frontend worktree: `/home/hrywi/Projects/gitlab-autofix-frontend-radar`

```sh
npm test
npm run build
```

Both must be green. Use existing targeted typecheck/lint/contract/accessibility checks where applicable; do not install a new toolchain merely for this feature.

Whenever `docs/v2-monitoring-openapi.json` changes:

1. Copy it byte-identically from backend to frontend.
2. In the frontend worktree run `npm run generate:api`.
3. Update backend `tests/fixtures/dashboard-build-info-v1.json` and `tests/test_dashboard_hosting.py` for the new contract/build identity and `/settings` route.
4. Update affected frontend fixtures/contract assertions and validate the paired package build.

### Safety and scope

- No hard USD cap or dollar-admission block.
- Do not shrink `AGENT_RUNTIME_SECONDS`, the standard 135-step setting, or the existing 60-step continuation bound.
- Do not weaken red-before-green requirements, `repair_context`, Current Review, independent RepairChecks, teardown, fresh source/target authority, or worker-controlled publication.
- No coding subagents; retain the laptop's RAM/slot/memory admission controls.
- No new webhook enablement, model bake-off, context-window reduction, verification-bundle hashing optimization, auto-retry workflow, or pause/resume UI.
- No user-editable compaction model, provider URL/key, prompt, model variant, raw request settings, tools, runtime, or force override.
- Never print or commit `.env`, `opencode-worker.json`, credentials, or secret-bearing model metadata. Store any needed private catalog artifacts in owned private operational state, not source fixtures.
- Do not overwrite existing sealed qualification bundles.
- Do not fix the service's disabled automatic-startup state as part of this feature.
- Do not run `uv sync` or `uv run` in `/home/hrywi/Projects/gitlab-autofix`. Approved live commands use its `.venv/bin/python` directly; wheel installation uses `uv pip install --python ... --offline --no-deps --force-reinstall` only during the separately approved rollout.
- Do not run a real queue/replay/continuation or spend on models during source-only verification without explicit approval.

## 8. Definition of done

The feature is ready for release when:

1. Every selectable model comes from the validated LiteLLM catalog and is portable to the isolated worker.
2. Both operators share a durable default initialized to Kimi K3.1 Pro and editable only through explicit Settings save.
3. All fresh manual queue forms show/select/confirm the same model the backend binds to the job.
4. Queued and continued work retains its original fixing model through default/catalog changes and restart; no mid-job editing or silent fallback exists.
5. Replay remains zero-LLM and independent verification remains mandatory.
6. Selection is visible without requiring usage telemetry, and unknown historical data stays honest.
7. The existing summarization setup and all execution/publication safeguards are unchanged.
8. Contract/generated types/fixtures/dashboard routes and offline suites pass the agreed regression gates.
9. Qualification explicitly covers per-job selection and rollout is rehearsed with schema-aware fallback.
10. Any live validation/activation is separately approved and recorded; deferred cost-efficiency work has not been resumed incidentally.

## 9. References

- Last-state handoff: `/tmp/opencode/handoff-gitlab-autofix-cost-efficiency-20261207.md`.
- Domain language: [`GLOSSARY.md`](../GLOSSARY.md).
- Publication decisions: [scoped repairs](adr/0002-worker-controlled-publication-for-scoped-mr-repairs.md), [General Automation](adr/0003-worker-controlled-publication-for-general-automation.md).
- OpenCode V2: [model selection/catalog/metadata](https://opencode.ai/docs/models), [providers](https://opencode.ai/docs/providers), [model API](https://opencode.ai/docs/api), [compaction](https://opencode.ai/docs/compaction).
- Existing implementation seams: `models.py`, `store.py`, `controls.py`, `runner.py`, `agent_runs.py`, `candidate_replay.py`, `automation.py`, `release_qualification.py`, `monitoring.py`, `monitoring_app.py`, and `dashboard.py` under `src/autofix/`.
- Frontend seams: `src/api/{client,intents}.ts`, `src/controls/controller.ts`, `src/controls/ManualStart.tsx`, `src/screens/{Overview,Issues,MergeRequests,JobDetail}.tsx`, `src/ui/JobsTable.tsx`, and `src/App.tsx` in the frontend worktree.
