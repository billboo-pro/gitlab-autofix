# Fixing-model selection: implementation and rollout notes

**2026-12-07 — Source implementation on `feature/model-selection` in both development repositories. Not installed or activated live.**

The [development plan](model-selection-plan.md) remains the acceptance reference. The previous cost-efficiency next steps remain deferred.

## Implemented behavior

- One backend-persisted shared default, bootstrapped from `OPENCODE_MODEL` (normally `litellm/tencent-kimi-k3.1-pro`). Later catalog refreshes do not overwrite it.
- Dedicated Settings page with explicit, authenticated, audited, revision-checked save. Saving works while automation is held/off but never activates or queues work.
- Searchable fixing-model controls beside issue/MR Queue fix, and on Overview manual start. Confirmation freezes a concrete model, including untouched default choices.
- The job and its model/launch snapshot commit together. Worker launch and usage attribution use the persisted selection, not mutable application defaults.
- Continuations inherit the source model. Model overrides are refused. Known historical usage can establish a model reference without inventing an old selection timestamp; unknown source models require review.
- Zero-LLM replay retains attribution and still runs independent verification. It does not require a working inference route solely for historical attribution.
- Job details/history show the selection independently of usage or narrative expiry. Default changes have before/after information in action history.
- The monitoring contract now has 27 operations and is byte-identical across backend/frontend; generated frontend types and dashboard build fixtures were updated.

## Catalog discovery

The owner refreshes a complete inventory explicitly; dashboard polling only reads the local snapshot. Failed discovery preserves the last complete catalog and reports a cached/unavailable state.

The preferred adapter reads the existing OpenCode V2 `/api/provider/litellm` and `/api/model` metadata interfaces. It uses the already-configured service credential only when the selected URL matches that service, or an explicitly supplied `OPENCODE_PASSWORD`. Credentials are not printed, persisted in the catalog, or passed in command arguments. Requests are bounded, authenticated, loopback-only, non-redirecting, and do not use ambient HTTP proxies.

Read-only verification discovered **55 chat references and 55 worker-portable launch definitions** from the current effective catalog. This was not an inference campaign and does not prove every model's real repair quality, tariff, or worker-key permission. The live application catalog/database/configuration were not modified.

The current global configuration contains legacy/provider-plugin inputs; its raw model map is not the effective 55-model inventory. Use the API adapter for that setup. The alternative `--config-source` adapter is for a complete owned **native JSON/JSONC inventory**, such as an explicitly prepared metadata export; it does not evaluate file/environment substitutions or import plugins/credentials.

For an already-prepared development/rehearsal state:

```sh
.venv/bin/python -m autofix.cli --root /path/to/owned-root models refresh \
  --server http://127.0.0.1:49374 --directory /path/to/trusted-catalog-location
.venv/bin/python -m autofix.cli --root /path/to/owned-root models list
```

These are instructions, not authorization to run the new CLI against the live rc.25 installation. That installation still needs the separately approved coordinated upgrade and offline state migration.

## Two required portability details

1. **Responses models:** some current GPT routes use the built-in `@opencode/ai/providers/openai/responses` protocol. The implementation allows that and the existing OpenAI-compatible protocol, not arbitrary executable/provider packages. Responses fixing definitions explicitly retain summary compaction rather than selecting native compaction.
2. **Selecting MiniMax for fixing:** the existing MiniMax summarizer definition intentionally has tools disabled. Its definition and `agents.compaction.model` are left untouched. A private, per-run fixing alias points to the same selected upstream model with the catalog's fixing capabilities. Public job selection/usage attribution retain the original `litellm/*` reference. The alias is not a model switch or an additional agent.

## State and qualification

- Monitoring schema advances from `schema:monitoring:3` to `schema:monitoring:4`, adding shared settings, catalog state, and immutable job selections.
- Passive startup does not migrate. Explicit stopped-owner upgrade uses the existing private backup and atomic migration process.
- Copy-only state rehearsal recognizes and preserves the new tables. An older binary may refuse the new schema; reinstalling the old wheel alone is not a rollback plan.
- Configuration/readiness identity now includes `model_selection_policy`: the approved provider digest, built-in protocol set, immutable-job requirement, and unchanged compaction identity. Mutable default values/catalog revisions are deliberately not runtime-identity inputs.
- New readiness/reconciliation evidence must explicitly bind this capability. rc.25 single-model evidence cannot silently authorize it. Existing MR-only evidence obligations, target authority, checks, teardown, and publication gates remain in force.

## Verification

- Re-established backend baseline: **1001 passed, 16 failures, 61 skipped**.
- Final backend source regression: **1037 passed, the exact same 16 failures, 61 skipped**. Failure-identity comparison found zero new or missing baseline failures.
- Frontend baseline: **161 tests passed**, production build green.
- Final frontend regression: **173 tests passed across 36 files**. Model/client, shared-query, Settings, queue, history, and account/retry checks were exercised incrementally.
- Backend Ruff and frontend lint/typecheck/build were checked during development.
- Disposable browser preview exercised Settings save/confirmation, the issue Queue fix layout, a 55-option keyboard/search list, and a 390px Settings layout. Keyboard navigation was corrected to keep the active option visible. Preview controls used only the in-memory fixture adapter; the temporary preview entrypoints/server were removed/stopped.

## Still gated before live use

1. Review the source diff and coordinate the next backend/frontend release version.
2. Build/seal a new primary/fallback pair and qualify schema-aware fallback; never overwrite existing sealed bundles.
3. Obtain approval for hold/drain/stop, backup/migration, wheel install, restart, and new owner activation.
4. Refresh the full catalog and produce new capability-bound readiness/reconciliation evidence in approved rehearsal/live state.
5. Obtain separate approval for a small real default/alternative/continuation smoke campaign. No Radar !864 retry, model bake-off, webhook enablement, or paid job was performed for this implementation.
