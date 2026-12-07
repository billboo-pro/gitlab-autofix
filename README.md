# GitLab Autofix

A lightweight **Flask automation backend** that runs OpenCode to implement eligible
issues, repair failed/canceled MR pipelines, and report successful pipelines. Uses `uv`,
SQLite and short-lived agents. No Redis, Docker requirement, periodic GitLab polling,
reconciler or overall agent watchdog.

An opt-in, authenticated **local monitoring backend** runs on a separate loopback port.
It never adds dashboard routes to the public webhook listener. Its frontend is separate.
See [local monitoring setup and integration](docs/monitoring-setup.md).

**Source feature: fixing-model selection.** Settings saves one shared default;
fresh issue/MR queue forms can override it, while queued/continued jobs retain their
original model. Summarization stays separate. See
[implementation and rollout notes](docs/model-selection-implementation.md);
this source feature is not yet installed or activated live.

**Starts with `DRY_RUN=true`. No live fix is launched until you explicitly enable it.**
The neighboring reference scripts remain untouched.

## V1 behavior

### Pipeline events

1. Authenticate the webhook and check the configured project.
2. Require an open MR authored by the GitLab token owner. The pipeline triggerer is not
   assumed to be the MR creator.
3. Accept `success`, `failed` or `canceled`. Ignore other statuses/events and fork MRs.
4. Query individual pipeline jobs and bridges. If any are still running, skip without
   marking the pipeline ID as consumed.
5. **Atomically claim the pipeline ID** before an agent starts. The chart's `Completed`
   flag means claimed/consumed, not CI success. Automatic duplicates cannot run again,
   even if the execution failed; deliberate manual retries are explicit exceptions.
6. For success: run an agent **for reporting only**, with shell/edits/write tools denied.
   For failure/cancellation: allow a focused fix only for actionable code/config problems.
   Superseded/stale pipelines may be reported, never repaired against newer source code.
7. Save the structured report and immediately clean up all owned processes.

There are at most **three MR repair attempts total**, not three retries inside each run.
Reporting-only runs don't consume the budget. A pushed change is not a claim that new CI
passed: a new pipeline's webhook creates a separately checked job. Agents never wait for CI.

### Issue events

An issue must be open, assigned to you and labelled exactly `ready-for-agent`. Creation in
that state, or an `update` adding the required assignment/label, is a **became-ready** trigger.
Ordinary edits don't trigger jobs. Identical deliveries are deduplicated.

The agent implements the issue on `fix/issue-N` and creates an MR targeting the configured
default branch with `Closes #N`. One unambiguous eligible existing MR is reused, not duplicated.
Ambiguous/foreign MRs or an existing branch without an eligible MR require human review.
The initial new-issue run is separate from its MR's three-repair budget.

Source changes, withdrawn eligibility, no safe fix, partial work or exhausted budgets produce
reports rather than unsafe retries. Remove/re-add the ready label or use a deliberate local
manual run after reviewing the report. No force pushes, auto-merge or approvals.

**No missed-event recovery:** without polling, a missed webhook or a running-job skip is
reconsidered only when another webhook arrives or you explicitly run a job manually.

## Setup

Requirements: Linux/WSL2, Python 3.12+, `uv`, Git/SSH, OpenCode **V2**, Node/npx and the
target project's package manager. The existing global LiteLLM provider/key is reused;
only the GitLab MCP is needed. Git SSH authentication must work without a prompt.

```bash
cd ~/Projects/gitlab-autofix
uv sync
bash deploy/setup.sh
```

The wizard covers six manual stages: dedicated expiring GitLab `api` token and project;
Windows Tailscale sign-in/MagicDNS/HTTPS/Funnel; GitLab webhook; WSL RAM; Windows startup
task; systemd installation and dry-run checks. It opens browsers and asks for secrets;
the coding agent does not execute it or obtain your Windows/sudo passwords.

Use Windows Tailscale Funnel to expose `https://HOST.TAILNET.ts.net/gitlab-webhook` to GitLab.
Funnel is public; the secret token authenticates requests. Enable **Pipeline**, **Issues**
and **Confidential issues** events, leave SSL verification enabled, and disable other triggers.
Keep the app bound to `127.0.0.1`. Verify Windows localhost `/healthz`, the Funnel URL and
GitLab's webhook Test button before live operation.

For a 16 GB Windows laptop, the agreed starting WSL settings are:

```ini
[wsl2]
memory=10GB
swap=4GB
networkingMode=mirrored
dnsTunneling=true
autoProxy=true
```

Preserve other settings and close unused apps/Docker. Apply `wsl --shutdown` only after
the wizard ends. `deploy/Install-WslStartup.ps1` registers a Windows boot task keeping
`wsl.exe ... sleep infinity` open, without Windows auto-login. Run it yourself in elevated
PowerShell as the distro owner; it needs your account password, not your PIN. Account
policies can restrict this—verify operation after a reboot.

`bash deploy/install-service.sh` installs only `gitlab-autofix.service`, enables the
user manager for per-job memory scopes, and asks for sudo. No monitoring service is installed.

Manual configuration instead:

```bash
cp .env.example .env
chmod 600 .env
cp config/projects.example.toml config/projects.toml
# Edit both, then:
uv run autofix doctor
uv run autofix serve
```

The software/deployment requires no paid infrastructure. Free-tier terms still apply to
the tunnel, and **LLM inference is not inherently free**: existing authorized/covered
LiteLLM access is assumed. No GitHub account or remote is selected automatically.

## Operation and reports

**Current operational/company hold:** commands here are future instructions, not
permission to execute them. Every start/restart enters Automation Hold. Source-only
G3 work does not authorize installed-unit/state/account changes or live verification.
Use the [execution plan](docs/live-readiness-execution-plan.md) and
[owner emergency/held recovery runbook](docs/emergency-stop-recovery.md).

```bash
uv run autofix status
uv run autofix report JOB_ID
uv run autofix cancel JOB_ID
uv run autofix run issue 123
uv run autofix run mr 45
uv run autofix run mr 45 --once --project 123
uv run autofix reset-attempts 45
journalctl -u gitlab-autofix -f
sudo systemctl restart gitlab-autofix
```

Queue-only manual `run` requires the service to be running and still rechecks eligibility/budgets.
It may reconsider a claimed pipeline only because you explicitly requested it. Add
`--project ID` when several projects are configured. Use `autofix --root /path/to/project`
if invoking outside the repository. Configuration changes require a service restart.

`run mr IID --once` is not a prepare-only or hold-bypass command; a new Runtime is
held and refuses execution without its qualified owner permission. No start/restart
drains older jobs, recovers work or resets attempts. General coding requires standing
authorization, independent checks/teardown/fresh authority and worker publication;
the production qualification adapter still fails closed pending Live Readiness.
See [supervised repair readiness](docs/mr-repair-readiness.md) for profile, evidence,
browser-fixture and human-acceptance requirements.

Reports are JSON in the operational job record and `STATE_DIR/reports/job-ID.json`. They
contain the diagnosis, discussions, solutions actually attempted, checks/limitations,
source/event IDs, verified branch/commit/MR details, previous execution evidence and outcome.
`published` means the push/MR was verified, not that subsequent CI passed; `reported` means
a reporting run finished. `needs_human`, `skipped`, `canceled` and `dry_run` are distinct.

`publication.verified` requires both `push.verified` and `merge_request.verified`, including
fresh ownership, branch, revision and issue-eligibility evidence. A pushed commit with a
missing/closed/changed MR is `needs_human`, not a verified Publication. Reports retain the
original webhook under `event` and the authoritative branch/MR under `execution_target`;
reused issue-MR work shares the MR's repair history without rewriting its original trigger.

Known credentials are redacted. Private logs are capped/pruned; structured report artifacts
remain available. A missing/invalid agent result becomes a human-required report, not success.
Canceled/interrupted runs retain partial work. Existing queue/attempt records survive upgrades;
old rich execution summaries are moved to job results while the retired delivery table is removed.

`DRY_RUN=false`, a valid policy or a restart does not activate automation. Readiness
and owner-local enablement are separate; older work requires reviewed individual
dispositions. Live fixes/end-to-end deployment are not part of source verification.

## Resource and security boundaries

- Two configurable agent slots. SQLite serializes the same issue/MR/known source branch.
- Low available memory pauses new agents. A systemd scope optionally enforces a per-job
  memory cap; logs include peak memory. Vitest workers are capped. No database/Docker stack
  is started by default; an operator can opt into an isolated native PostgreSQL test lane.
  Coding prompts require meaningful local checks before
  publication; unavailable/skipped required checks produce a human-required result instead
  of an unverified push. [Local verification plan](docs/local-verification.md).
- Every run uses `opencode run --standalone --auto --format json`. Normal exit, failure,
  cancellation and shutdown clean up process groups, detached job-tagged processes and
  private scopes. The interactive OpenCode server is left alone.
- Each standalone run also uses `OPENCODE_DB=:memory:`. A private server alone still
  shares OpenCode's default database; in-memory session storage prevents its later
  automatic recovery from continuing a finished/interrupted automation job. Agent
  conversations are not saved in interactive OpenCode history. Autofix's private logs,
  structured reports and code workspaces remain on disk; existing provider configuration
  and config-supplied API keys are still used.
- **No overall duration timer.** A hung agent can hold a slot indefinitely; use local
  `cancel`. HTTP/Git/MCP/control-call timeouts remain. Interrupted runs require review,
  not an automatic agent restart; already accepted queued work remains durable.
- The repository unit disables automatic restart and waits for quiescent normal
  shutdown without a deadline. Its direct interpreter/main-process SIGTERM and
  `KillMode=mixed` must be qualified against the actual installed unit under G6.
  Emergency escalation and reconciliation require separate owner approval.
- Private app-owned clones live under `WORKSPACE_DIR`; personal checkouts are not switched.
  Dirty/unpublished work or ownership mismatches stop reuse rather than being discarded.
- TLS verification stays enabled. Tokens are loaded from a mode-600 `.env`, never committed.
  `/healthz` exposes only ok/degraded; no public operator, report or monitoring APIs exist.

V1 intentionally runs as your Linux user: **soft guardrails, not a sandbox**. Agents can run
shell/test scripts with that user's authority. Read-only reporting forbids shell, edits and
MCP writes; repair profiles deny questions, extra agents, force pushes, sensitive file reads,
merges/approvals/deletes and raw API/GraphQL bypass tools. The app's GitLab config replaces
the global MCP entry, limits project IDs, and uses the dedicated token. Default branches
must remain protected. A hard boundary would require a separate user or real sandbox.

## Configuration

`.env` supplies defaults; exported variables override it. No shell sourcing/interpolation.
Project TOML entries contain `id`, `path`, `default_branch`, optional `clone_url`,
trusted project-specific `instructions` and optional `automation_owner_id`/`issue_label`
overrides. Clone URLs must match the configured host/project. Real private project
configuration is gitignored; public examples use placeholders.

| Variable | Default / purpose |
| --- | --- |
| `GITLAB_URL`, `GITLAB_TOKEN` | HTTPS instance and dedicated expiring `api` token |
| `GITLAB_USER_ID` | Optional token-owner pin |
| `WEBHOOK_SECRET` | Required random value, at least 32 characters |
| `PROJECTS_FILE`, `DRY_RUN` | `config/projects.toml`, `true` |
| `OPENCODE_MODEL` | `litellm/tencent-kimi-k3.1-pro` |
| `MODEL_PROVIDER_SECRET` | Unset; selected provider credential declared only for log/report redaction (provider config is inherited) |
| `MANUAL_BANTER_V1` | `false`; manual-only Banter admission (issues + failed MRs; webhook deliveries ignored) |
| `REVIEW_REMEDIATION` | `false`; allow manual admission of review-gate failures when `reviewer_user_ids` are configured (external re-review remains pending after delivery) |
| `OPENCODE_BIN`, `OPENCODE_CONFIG_FILE` | `opencode`, `config/opencode.json` |
| `EXECUTION_RUNTIME_FILE` | Unset; optional private [prepared execution runtime](docs/prepared-execution-runtime.md) |
| `MAX_AGENTS`, `MAX_MR_ATTEMPTS` | `1`, `3` |
| `MIN_AVAILABLE_MB`, `AGENT_MEMORY_MB` | `4096` admission floor, `4096` agent scope cap (0 disables cap) |
| `CHECK_MEMORY_MB` | `4096` independent check-worker scope cap (0 disables); also raises the check Node heap |
| `AGENT_RUNTIME_SECONDS` | `5400` (90 min) wall-clock cap on the model/agent run; a timeout stops the owned process, reports needs_human and never auto-retries |
| `SYSTEMD_SCOPE`, `VITEST_WORKERS` | `auto` (`on`/`off` available), `1` |
| `WORKSPACE_DIR`, `STATE_DIR` | `~/agent-workspaces`, `~/.local/state/gitlab-autofix` |
| `HOST`, `PORT`, `MAX_BODY_BYTES` | `127.0.0.1`, `5000`, `1048576` |
| `LOG_MAX_BYTES`, `LOG_RETENTION_DAYS` | `20971520`, `14` |
| `TEST_PG_PROJECT_IDS` | Empty/disabled; comma-separated configured project IDs |
| `TEST_PG_HOST`, `TEST_PG_PORT` | Explicit loopback `127.0.0.1`, separate test port `55432` |
| `TEST_PG_ADMIN_USER`, `TEST_PG_ADMIN_PASSWORD`, `TEST_PG_INSTANCE_ID` | Dedicated controller login, private new secret and verified test-server UUID |
| `TEST_PG_PSQL_BIN`, `TEST_PG_MEMORY_MB` | `/usr/bin/psql`, `512` server-cap/admission reserve |

### Optional native PostgreSQL tests

Run the five-stage wizard yourself in WSL; sudo and hidden password entry stay in your terminal:

```bash
bash deploy/setup-test-postgres.sh
```

It installs PostgreSQL 17 tooling, creates only a separate loopback test cluster with a
configurable RAM cap, smoke-tests restricted job roles/disposable databases and teardown,
then atomically enables selected projects. Existing clusters/data are preserved. Capability
activation requires one agent and at most two test workers. Administrative credentials are
not passed to agents; native tests use generated fixture users, not personal app accounts.
The stock project PG prover's four-worker override is avoided by the owned runner.

After setup, inspect without queuing an agent:

```bash
uv run autofix test-pg check
uv run autofix test-pg smoke --project PROJECT_ID
```

The cluster uses manual startup by default. After a WSL reboot, start this test cluster when
needed with `sudo systemctl start postgresql@17-autofix.service`; optional test-server outages
do not kill the webhook receiver. Read [the lifecycle and safety details](docs/local-verification.md)
before enabling or reconfiguring it. No MR attempt reset or automatic retry is part of setup.

## Design and development

[Architecture/version boundary](docs/architecture.md) · [Domain glossary](GLOSSARY.md) ·
[Verification policy](prompts/verification.md)

V2 work here is the dashboard monitoring API/backend; its frontend is a separate project.
See the [monitoring requirements plan](docs/v2-monitoring-api-plan.md),
[validated OpenAPI contract](docs/v2-monitoring-openapi.json) and
[implemented local backend/setup guide](docs/monitoring-setup.md).
Monitoring is disabled unless explicitly enabled. An optional validated frontend-bundle
adapter is source-prepared; no ingress or remote activation is included.
Individual accounts, principal-owned retries, private-origin policy and production hosting are
prepared offline; [backend status](docs/backend-implementation-status.md) records the
implemented slice, safe test selection and outstanding hosting/rollout gates.
The [frontend handoff execution](docs/frontend-handoff-execution.md) records coordinated
contract/build validation and the single-Runtime 5173 adapter without service startup.

Preparation-only documents: [activation gates](docs/go-live-readiness.md) and
[private remote-access proposal](docs/remote-access-backend-proposal.md).
They are not authorization to start services, run a pilot or change ingress.
Coordinated implementation plans: [backend](docs/remote-dashboard-implementation-plan.md)
and [frontend](../gitlab-autofix-frontend/docs/remote-dashboard-implementation-plan.md).

```bash
uv run ruff check .
uv run ruff format --check .
uv run python scripts/validate_monitoring_contract.py
uv run pytest
uv build
```

These broad/native/build commands remain deferred during the current hold. Use
only the exact [G3 offline selections](docs/live-readiness-g3-spec.md); no release
artifact, native serving/browser/model process or operational queue is implied.

Focused tests use fake GitLab/OpenCode and harmless local child processes. No real CI,
fix, LLM or GitLab mutation runs in the test suite. When OpenCode V2 is installed, an
optional crash/restart test also exercises the real binary in a throwaway home with
providers and integrations denied; it never uses the personal shared service. Offline
receiver exercises require a separate scratch `STATE_DIR`, a valid endpoint secret and
`autofix serve --offline --user-id 7`.
