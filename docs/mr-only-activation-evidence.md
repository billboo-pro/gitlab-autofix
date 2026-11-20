# MR-only activation evidence

The MR-only source implementation reads owner-reviewed evidence; it does not
generate a pass, approve itself or enable a process at startup. Source tests use
disposable evidence and fake dependencies. **Never install those fixtures as live
readiness records.** The model, real MR qualification, release build and production
maintenance still need their separate approvals.

## Installed layout and identity

`RELEASE_MANIFEST_FILE` selects a private coordinated `manifest.json` with sibling
`primary/backend`, `primary/frontend`, `fallback/backend`, and `fallback/frontend`
directories. The primary frontend setting must select that exact primary bundle.
The reader verifies paired source/tag identities, origins, schema compatibility,
artifact inventories, packaged resources and installed backend files against the
primary wheel. An uncommitted source tree is not an installed release.

The Runtime's `release_id` is the **SHA-256 of manifest.json**, not its human version
label. The policy identity is the current private Standing Automation Policy set's
digest. Configuration identity excludes credentials but includes execution controls
and the selected manifest path. All three are available in the held automation
snapshot once installation is prepared. Missing preparation leaves identities
unknown and activation refused.

Initial activation requires live mode, one agent, `SYSTEMD_SCOPE=on`, 4,096-MB agent
memory and one independent test worker. Unsupported systemd capability refuses
execution-adapter construction. These resource controls are not an adversarial
sandbox or a strict dollar ceiling. The selected model is
`litellm/tencent-kimi-k3.1-pro`; its availability is not established by this guide.

## Protected owner records

Records belong under the existing state directory's `readiness/` directory:
directory mode 0700, regular single-link files mode 0600, owned by the local OS owner.
Create/install them only under separately approved maintenance. Held construction
does not create, migrate or provision them. References are simple non-sensitive
names: `approved` selects `readiness/approved.json`. Attachments are flat filenames
with declared SHA-256 digests; traversal, symlinks and oversized files are refused.

Every record has these common fields:

| Field | Meaning |
| --- | --- |
| `format_version` | Integer `1` |
| `release_id` | Coordinated manifest SHA-256 |
| `config_digest` | Exact current execution configuration identity |
| `policy_digest` | Exact Standing Automation Policy set identity |
| `automation_owner_id` | Configured, pinned GitLab Automation Owner ID |
| `model` | Exact qualified worker model identifier |

### Readiness approval

The owner-selected readiness reference names a record with
`kind: "mr-only-readiness"`, `approved: true`, and integer `approved_by_uid` matching
the local OS owner. It contains:

- `cases`: one `{path, sha256}` attachment per qualified project/rule;
- `model_evidence`: one `{path, sha256}` model attachment;
- `safety_evidence`: one `{path, sha256}` safety attachment.

Only MR-repair rules with explicit checks, non-force worker delivery and both
webhook/manual coverage qualify. Issue/report rules or outstanding human gates
cannot be admitted as unattended MR-only coverage.

### Real MR case attachment

`kind: "mr-pipeline-qualification"` binds `project_id`, `policy_id`, `rule_id`,
`mr_iid`, source/target branch and the pre-repair source/candidate SHAs. It records
different pre-/post-delivery pipeline IDs, `pipeline_status_before: "failed"`,
`pipeline_status_after: "success"`, and `trigger_transport: "gitlab-webhook"`.
`pipeline_current_after: true` and `pipeline_source_sha_after` must independently
bind that successful CI to `candidate_sha`, not an unrelated green revision.
Actual worker-controlled publication and teardown must establish
`worker_controlled`, `publication_verified`, and `cleanup_verified` as true.

`checks` must match every Required Check's kind/path with a candidate-bound
`revision`, observed positive `cases` meeting the policy minimum, `skipped: 0`,
`exit_code: 0`, and `passed: true`. Counts alone are not approval to invent test
assertions. `failure_jobs` contains the exact CI job names qualified as code-repair
coverage; the worker rejects absent, foreign-revision, failed-bridge and unmapped
failure observations before spending an attempt or launching an agent. It repeats
current pipeline authority/failure coverage before publication.

### Model and safety attachments

`kind: "mr-model-qualification"` records verified selected-model metadata, native
worker and tool-calling compatibility and observed usage via `metadata_verified`,
`native_verified`, `tool_calling_verified`, and `usage_recorded`. Selected-route
`input_price`/`output_price` must be finite positive numbers, with their pricing
basis retained privately. Missing/zero configuration prices are not evidence of
free inference. Model selection alone authorizes no paid request.

`kind: "mr-safety-qualification"` records `excluded_events_refused`,
`duplicate_refused`, `hold_restart_verified`, `manual_retry_budget_preserved`, and
`cancel_verified`, plus `pipeline_switch_verified`, `off_stops_work`, and
`on_does_not_resume`. Use approved owned fixtures for unsafe negatives; these flags
must summarize actual captured checks, not replace them.

### Reconciliation approval

The reconciliation reference names a separately owner-reviewed record with
`kind: "mr-reconciliation"`, `approved: true`, matching `approved_by_uid`,
`unresolved_effects: false`, and `historical_work_kept_held: true`.
The live Store also independently refuses pending/uncertain effects, audit gaps,
active draining work and unreviewed historical queue entries. A JSON approval does
not override those guards or release the backlog.

## Operator behaviour

Each start/restart remains held. Global enablement is an explicit local owner
request bound to the current Runtime and the three identities plus both references.
Evidence is rechecked after adapter preparation before committing enablement;
held fallback can never enable.

### Pipeline On/Off after owner activation

Owner activation prepares the qualified Runtime but leaves pipeline automation **Off**.
The dashboard switch is a separately confirmed, authenticated Operator Action through
`POST /api/v1/automation/pipeline-switch`. Input names the observed `runtime_id`,
nonnegative `epoch`, and boolean `enabled`; normal CSRF/idempotency/account protections
apply. `Health.pipeline_automation` exposes the state and current affordances. A stale
revision cannot arm a new activation, and a matching action replay has no new effect.

**On** only arms future eligible failed-pipeline work. **Off** immediately fences
webhook/manual admission, job claims, agent launches and new publication admission,
cancels current queued MR jobs, and requests cancellation/owned-process termination
for running MR jobs. Native stop effects remain recorded separately from job results:
finishing a report is not proof that the agent has stopped. **Stopping** persists
until finalization and native cleanup complete; remaining processes or unknown effects
block On and require reconciliation. An already-in-flight push may still complete;
prior publication, history and consumed attempts are preserved.

The webhook listener/address is **not closed** or removed from GitLab. Authenticated
deliveries while the feature is Off are acknowledged as ignored without jobs/claims
or any automatic replay. Global Hold retains its separate refusal/cached-only rules.
Restart clears feature permission and returns globally held/Off; subsequent On never
resumes canceled jobs, stopped agents or a queue admitted under an earlier switch or
owner activation. This switch is not permission to start a service or bypass readiness.

The dashboard's **Run / Retry Autofix** creates a new deliberate MR job using fresh
backend-selected failed-pipeline authority and existing budgets. It neither resumes
an old agent nor resets history/attempts or releases global hold. **Cancel job**
requests cancellation of local Autofix work, not GitLab CI or publication rollback.

Owned-MR metadata is refreshed only through already-enabled adapters: ten rows per
page, bounded requests/bytes/time, a shared 30-second cache and no automatic network
retry. Held views show stale cached or unavailable data. Job snapshots continue
normal two-second polling; fresh local job cancellation does not require fresh
GitLab inventory. Authentication, stale-response and backend action guards remain
authoritative. Feature Off keeps this read-only inventory refresh available inside
the owner-activated Runtime; manual repair and other state-changing controls are
disabled. The global Hold still blocks outbound inventory refresh.
