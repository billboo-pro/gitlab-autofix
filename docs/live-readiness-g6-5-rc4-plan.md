# MR-only rc.4 — coordinated local release proposal

**2026-11-20. Next stage after the owner's model-assumption decision.** No commit,
tag, build, remote push, production change or activation is authorized by this note.
The [MR-only plan](live-readiness-g6-5-mr-only-plan.md) remains governing.

**Separate execution permission received:** the owner selected **Approve local rc.4
release**, approving the local version/branch/commit/tag/offline paired-build and
artifact-check scope below. Remote/operational/live/activation permissions remain
excluded. Protected output root:
`/home/hrywi/.local/state/gitlab-autofix-qualification/mr-only-rc4-20261120T141019Z-a100be31/`.

## Exact proposed local scope

- Preserve all existing backend/frontend work and old branch/tag identities.
- Use new local branches `release/1.0.0-rc.4` and annotated tags `v1.0.0-rc.4`
  in both repositories. Backend version is `1.0.0rc4`; frontend is `1.0.0-rc.4`.
  Commit only reviewed feature/source/test/sanitized-document/version files; no
  operational `.env`, project configuration, SQLite, private evidence or credentials.
- Update package/version markers and manifest script identity. Backend lock changes,
  if needed, are root-version metadata only: no dependency resolution or upgrade.
  Preserve both dependency sets and all existing remotes; do not create a remote.
- Build serially from the new tagged source, using cached pinned tools/dependencies
  offline, **600 seconds / 2 GiB per build**. No package install/sync/download or test
  server. Primary and held-fallback backend wheel/sdist and frontend production/
  held-fallback bundles must have matching contract/policy/prompts/state schema.
- Keep approved origin `https://autofix-dashboard.taila1cbb8.ts.net` and the existing
  two approved loopback origins. No DNS, ingress, cookie/CORS or topology change.
- Use new persistent owner-only release/evidence directories outside operational
  state and `/tmp`. Never replace historical `dist`, previous release extractions,
  existing tags or user work. Any ambiguous/unexpected work is preserved and reviewed.
- Capture source identities, dependency/tool versions and hashes; inspect inventories,
  installed/extracted primary bytes and compatible held fallback; run selected offline
  artifact/held/contract checks only. The coordinated manifest remains activation false
  and remote-publication false. No source/fixture company push is implied.

## Model assumption and go-live limit

The selected model is `litellm/tencent-kimi-k3.1-pro`. Gateway access, advertised
function calling and USD 2/M input / 10/M output prices were observed. The owner
explicitly accepted actual-worker compatibility as an assumption to move forward
and ended standalone investigation. Record that limitation separately; do not
create a fabricated native/tool pass or install synthetic readiness records.

This candidate is a **versioned test/deployment input**, not qualified production
execution. The subsequent exact, owner-approved MR qualification must observe
actual worker/model usage, independently meaningful checks, controlled non-force
delivery, settled repaired-head CI and owned cleanup. Production remains held with
the pipeline feature Off; activation is separately approved only after scoped review.

## After the local build

Choose one designated eligible test MR and exact allowed files/checks/failure jobs,
fresh source/base/CI bindings, model/attempt/resource limits and teardown. Reopening
the retained closed seed or using a new resource requires its explicit scope; no
old-job resumption or consumed-attempt reset. Then complete the real MR-only case,
G6.6 held production preservation/deployment checks, G6.7 review and owner activation.
Auto-issue and unrelated resource classes remain deferred and disabled.
