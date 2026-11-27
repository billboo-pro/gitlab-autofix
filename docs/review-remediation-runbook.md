# Operator runbook — Banter AI review-finding remediation

Operational guide for running manual Banter code repairs and V1.1 AI review-gate
remediations (`REVIEW_REMEDIATION=true`). See `docs/v1.1-review-remediation-plan.md` for
the architecture and approvals.

## 1. Prerequisites check

Run in WSL from the autofix repository root before starting or enabling the service:

```bash
# 1. Verify isolated PostgreSQL 17 cluster is online (start after a WSL reboot if needed)
sudo systemctl start postgresql@17-autofix.service
uv run autofix test-pg check

# 2. Verify GitLab token owner (must match GITLAB_USER_ID=2611) and project 7718
uv run autofix doctor
```

Required `.env` settings for manual Banter + review remediation:

| Setting | Value | Notes |
| --- | --- | --- |
| `GITLAB_USER_ID` | `2611` | Automation Owner identity |
| `MANUAL_BANTER_V1` | `true` | Manual-only intake; webhooks are acknowledged and ignored |
| `REVIEW_REMEDIATION` | `true` | Permits manual admission when `failure_classification == review_failure` |
| `DRY_RUN` | `false` | Required for live qualification/enablement |
| `SYSTEMD_SCOPE` | `on` | Enforced per-job cgroup memory caps |
| `MAX_AGENTS` / `VITEST_WORKERS` | `1` / `1` | Single-worker serial queue |
| `AGENT_MEMORY_MB` / `CHECK_MEMORY_MB` | `4096` / `4096` | 3072 MiB Node heaps |
| `AGENT_RUNTIME_SECONDS` | `5400` | 90-minute model wall-clock safety cap |
| `TEST_PG_PROJECT_IDS` | `"7718"` | Enables disposable per-job PostgreSQL leases |
| `EXECUTION_RUNTIME_FILE` | *(unset)* | Leave **unset** when running `pg`, `web-unit`, `browser`, or `e2e` checks (the frozen prepared-runtime bundle supports `unit`-only checks) |

Required `config/projects.toml` entry for Banter:

```toml
[[projects]]
id = 7718
path = "devops/scripts/banter"
default_branch = "main"
reviewer_user_ids = [3807] # banter-ai-review-commenter
```

## 2. Installing the standing policy & optional per-MR supplemental profile

Standing policies live in `<STATE_DIR>/automation-policies/` (default
`~/.local/state/gitlab-autofix/automation-policies/`, directory mode `0700`, file mode
`0600`). Copy the validated Banter template under maintenance approval:

```bash
STATE_DIR="${STATE_DIR:-$HOME/.local/state/gitlab-autofix}"
install -d -m 700 "$STATE_DIR/automation-policies" "$STATE_DIR/repair-profiles"
install -m 600 config/banter-7718-policy.example.json "$STATE_DIR/automation-policies/7718.json"
```

- **Standing policy (`7718.json`)**: authorizes manual `issue_fix` and `mr_fix` on `feat/*`
  and `fix/*` → `main` within `apps/**`, `packages/**`, `docs/**`. Even with this broad
  allowlist, `candidate_guard.py` independently blocks `Dockerfile*`, `docker-compose*`,
  `compose*`, `.dockerignore`, `.gitlab-ci.yml`, `.gitlab/**`, and `.env*` (except
  `.env.example`).
- **Lightweight standing checks (E2E only when explicitly needed)**: `7718.json` runs only
  fast, low-RAM `unit` (~490 MiB) and path-conditional `web-unit` (~600 MiB,
  `required_if_changed: ["apps/web/**"]`) checks by default. Heavy Playwright `e2e`
  (`apps/web/e2e/*.spec.ts`, ~1.3–2.6 GiB) is **omitted** from the standing baseline
  because MRs never auto-merge and operators inspect UI changes before merging; add a
  targeted `kind: "e2e"` check in a per-MR supplemental profile (`7718-<mr_iid>.json`)
  only when an MR failure or review finding specifically requires browser/layout e2e proof.
- **Optional per-MR supplemental profile (`repair-profiles/7718-<mr_iid>.json`)**: when a
  review-remediation MR needs target-specific `pg` / `unit` / `web-unit` / `e2e` checks or a
  narrower file scope, copy `config/banter-7718-mr1482-supplemental.example.json` to
  `"$STATE_DIR/repair-profiles/7718-<mr_iid>.json"` (`chmod 600`) and update `mr_iid`,
  `branch`, and `base_sha` to the MR's current head SHA.

> **Digest note:** changing `7718.json`, `.env`, or `projects.toml` changes `policy_digest`
> or `config_digest`. Re-bind readiness/reconciliation evidence before owner enablement.

## 3. Queuing a review-remediation job

1. Open the private dashboard → **Owned MRs**.
2. Inspect **Observed CI** on the target MR:
   - `code failure`: standard failed-check repair (admissible in V1 and review mode).
   - `review failure`: AI review gate (`ai-code-review`) rejected while code checks passed;
     **Queue fix** is enabled only when `REVIEW_REMEDIATION=true` and `reviewer_user_ids`
     includes `3807`.
   - `infra failure` / `unknown`: **Queue fix** is disabled; inspect runner/pod logs or
     retry the GitLab pipeline manually.
3. Click **Queue fix** and confirm. The worker claims the job serially, collects only the
   trusted `ai-review-memory/v1` summary bound to the **current failed pipeline and head
   SHA** (older pipeline comments are ignored), runs the model within the 90-minute cap,
   tears down agent processes, runs Required Checks independently at the clean candidate
   commit, and non-force pushes to the MR source branch.

## 4. External re-review acceptance loop

Worker verification proves **Required Checks passed and the non-force push was verified**;
it never certifies external AI or human reviewer acceptance.

1. **Dashboard state after push**: both **Jobs** and **Job detail** show
   **`Worker delivery verified — external review pending`** (and `Publication evidence` →
   `External review: Pending — re-run reviewer on delivered head`).
2. **Automatic MR pipeline on delivered head**: the worker's non-force push to the MR source
   branch triggers a new GitLab `merge_request_event` pipeline on the new head SHA (while
   Autofix ignores any resulting webhook in manual-only mode).
3. **Check reviewer verdict in GitLab**:
   - Wait for the new MR pipeline, including `ai-code-review`, to finish on the delivered
     commit.
   - **Accepted**: all verify/security jobs pass **and** `ai-code-review` passes (verdict is
     not `REJECTED`), followed by normal human review/merge decision. Autofix never
     auto-merges.
   - **Rejected again / new findings**: inspect the new `ai-code-review` summary and job
     report. If another bounded pass is warranted (and `AttemptBudget` has remaining
     attempts under `MAX_MR_ATTEMPTS=3`), update any pinned `base_sha` in
     `repair-profiles/7718-<mr_iid>.json` to the new head SHA and deliberately click
     **Queue fix** again. Never auto-retry.
   - **Needs review (`needs_human`)**: worker blocked publication (check failed, scope/guard
     violation, stale head, or timeout). Inspect **Job detail** → `Worker verification` /
     logs; preserved candidate commits stay in the workspace for manual inspection.
