# Radar 7971 CI inventory (V1.1 context)

Status: **read-only discovery, 2026-11-24. Deferred to V1.1; not a V1 target.**
No model run, push, publication or configuration change was performed. Short inventory only,
to size the runner/runtime work for adding Radar.

## Project
`devops/scripts/radar` (id **7971**), default branch `main`, private. Multi-service
monorepo; a parent pipeline triggers **child pipelines per service**.

Parent stages: `checks → ai_review → build → deploy`.
Child triggers: `radar` (backend), `radar-frontend`, `radar-lidar`, `radar-otelcol`,
`radar-otelcol-rum`, `radar-mobile`.

## Test/build jobs (from `.gitlab/ci/*.yml`)
| Service | Jobs | Commands |
| --- | --- | --- |
| backend (Go 1.25) | `radar:lint`, `:build-smoke`, `:test:unit`, `:test:integration` (manual) | `go vet ./...`; `go build ./...`; `gotestsum … -- -short -coverprofile=… ./...`; `gotestsum … -- -tags=integration ./...` |
| frontend (Next.js) | `radar-frontend:lint`, `:build-smoke`, `:test:unit` | `npm ci --prefer-offline` + `npm run lint` (oxlint); `npm run build`; **`npm run test:ci` = Jest** (`jest --ci --coverage --reporters=jest-junit`) |
| lidar (Python 3.12) | `radar-lidar:lint`, `:build-smoke`, `:test:unit` | `uv sync --frozen`; `ruff check`/`format --check`; `compileall` + import smoke; **`uv run pytest tests/unit -v`** |
| otelcol | `radar-otelcol:build-smoke` | `buildah build … -f otelcol/cmd/otelcol-radar/Dockerfile` |
| otelcol-rum (Go) | `:build-smoke`, `:test` | buildah build; **`go test ./...`** in `otelcol/receiver/radarrumreceiver` and `.../exporter` |
| mobile (Expo/RN) | `:checks`, Android/EAS (gated) | `npm ci`, `npx expo lint`, `npx tsc --noEmit` |

Confirmed toolchains: **Go 1.25**, **Node/npm 10.9.3 + Next.js**, **Jest 29**,
**Playwright 1.56**, **oxlint**, **Python 3.12 + uv + pytest**, **Expo/React Native**,
**buildah**.

## Shared parent checks
`sast_check`, `trivy-fs-vuln`, `trivy-fs-secrets`, `secret_check`, `secret_detection`,
`semgrep-sast`, `sonarqube-scan` (backend), `probe:ai-gateway-tencent`,
`ai-review:wiring-selftest`, and AI review (`ai-code-review`, reviewer roles
correctness/tests/ops-regression/security, **`ai-review:size-gate`**).

## Pipeline caveat (eligibility)
A "failed MR pipeline" here is often **not a code test failure**. Observed: pipeline 853179
(MR !662) failed on **`ai-review:size-gate`**; because the shared `checks` stage failed, the
`build`-stage **child pipelines (and their Go/Jest/pytest tests) never ran**. So a Radar MR
candidate must have a code-attributable failure, not a size/AI-review or infra failure.

## What adding Radar would require (V1.1)
- New check kinds/runners: **Go** (`go vet/build/test`, gotestsum), **Jest**, **Playwright
  `.spec.ts`** (today `.spec.cjs` only), **Python/uv/pytest**, **Expo/tsc/oxlint**, and
  **buildah** build-smoke.
- Per-service prepared runtimes (Go/Node/Python/Android toolchains, caches, browsers,
  hashes) and network/registry allowlists plus CI-secret handling (`TCR_*`, `MA_KIT_TOKEN`,
  `EXPO_TOKEN`, …), which the app deliberately strips/denies today.
- **Child-pipeline-aware Required Checks** (select the specific `radar:*` jobs), and
  awareness of `ai-review:size-gate` (large diffs fail regardless of code).
- Per-service policy/`allowed_changes`/checks and multi-project UI.

## Host resources (measured 2026-11-24, WSL2)
- RAM **9.7 GiB total / 8.3 GiB available**, swap **4 GiB**, **8 vCPU**, no cgroup memory cap.
- Disk **936 GiB free** (of 1007 GiB).
- Host is not the constraint. V1 now defaults to **check worker 4096 MiB**, **agent heap
  3072 MiB**, **check heap 3072 MiB**, **admission floor 4096 MiB**; tune against measured
  peak memory (each check logs `peak_memory_mb`).
