# MR-only initial release — offline source checkpoint

**2026-11-20. Owner-approved source stage completed; not built, deployed, live-qualified
or activated.** The owner confirmed the four focused public test seams. No GitLab or
provider request, real agent, service start, operational state/configuration change,
Git commit/tag/push, or package upgrade was performed in this stage.

**Later source extension:** the separately approved On/Off pipeline switch has been
added. The counts below describe the earlier MR-only run, not the updated contract
or switch tests. See [the switch ledger](live-readiness-g6-5-pipeline-switch-evidence.md)
for current behavior and validation; all live/release/production gates remain held.

## Delivered in working source

- **Qualified MR-only activation:** `src/autofix/release_qualification.py` validates
  private owner approvals and hashed model/case/safety attachments against exact
  Runtime configuration, policies and paired source/artifact identities. It verifies
  the installed backend against the primary wheel and rechecks after adapter preparation.
  Default Runtime now binds prepared manifest/policy identities; missing preparation,
  unversioned source, changed evidence, unsupported resource controls and held fallback
  cannot enable. See [the installed evidence interface](mr-only-activation-evidence.md).
- **Failed-only/code-coverage fences:** grants restrict admission to `mr_fix` plus
  `pipeline_repair` and `failed`. Fresh canceled/successful/unsupported targets cannot
  reach execution. Named qualified CI failures are checked before agent launch;
  unknown, revision-mismatched and failed-bridge cases require review. Publication
  re-observes current pipeline authority and coverage before a non-force update.
- **Owned-MR monitoring:** a shared read-only module supplies ten-row bounded pages,
  30-second caching/cooldown, five-second upstream work bounds, response byte caps and
  no transport retries/redirects. Held startup/view reads cannot construct execution
  adapters or contact GitLab. Cached metadata becomes visibly stale; local job/budget
  projections remain current. Ownership/scope and action hints are server-controlled.
- **Dashboard:** the neighboring frontend has an Owned MRs view, CI/branch/update
  details, associated job lifecycle/phase, GitLab/job links and confirmed Run / Retry
  and Cancel controls through the existing Operator Action interface. Manual-start
  presentation is MR-only. Fresh local cancellation remains available if only GitLab
  inventory is stale; global hold/auth/stale-response guards remain authoritative.
- **Matched contract:** backend/frontend OpenAPI copies and generated client types
  include the owned-MR snapshot. The interface has 21 operations; no HTTP global-enable
  route was added. Existing monitoring/identity/evidence protections are preserved.

## Offline verification

| Selected lane | Result |
| --- | --- |
| Guarded backend interfaces: three new MR-only files plus nine existing hold/auth/policy/MCP/artifact/fallback files | **160 passed**, zero binding errors; owned temporary state removed |
| Eleven frontend render/client/control/polling/fixture/mobile files | **75 passed** |
| Changed Python Ruff checks; TypeScript build-mode typecheck; changed frontend ESLint checks | Passed |
| Local OpenAPI validation and byte-for-byte paired contract comparison | Passed: **21 operations, 300 refs, 10 examples**, network denied |
| Client declaration regeneration from the local contract | Completed with external networking/listeners denied |

The backend guard forbids native/network effects, operational `.env`/process probes
and non-owned SQLite. The MR-only lane permits no Git children (including fixture
commits/tags/pushes). Frontend tests use fixture transport and prohibit listeners;
no real browser/TLS lane ran. These are source-interface results, not worker-model,
live delivery or installed-service evidence. Synthetic approval records are fixtures,
never substitutes for genuine qualification or owner review.

Persistent owner-only record root:

`/home/hrywi/.local/state/gitlab-autofix-qualification/mr-only-source-20261119T200541Z-baacdc7e/`

`permission.json`, guarded backend case ledgers under `backend-validation/` and
`backend-final/`,
frontend logs and final validation summary retain this stage outside `/tmp`.
Final publication of these notes does not create a release tag or change older tags.

## Remaining permission gates

1. Verify the exact `litellm/tencent-kimi-k3.1-pro` provider/model route, pricing and
   native tool compatibility under separately approved metadata/probe bounds. No
   provider configuration/key was changed; model selection is not inference permission.
2. Approve one coordinated versioned primary/held-fallback build after final source
   review. The current working tree is not an activatable package. No source tags,
   branch pointers or remotes were repointed/pushed.
3. Approve exact test MR/source/base/checks, allowed CI effects, one-agent resource/
   attempt limits and cleanup for real MR-only qualification. The retained seed is
   closed and its failure cause/original authorization remain unverified; no reopen,
   rerun, scope substitution or attempt refund follows automatically.
4. Accept scoped evidence and separately approve G6.6 production preservation and
   held deployment checks, G6.7 review, then local owner activation. Auto-issue and
   AI success-report execution remain outside the initial operational grant.

The [MR-only plan](live-readiness-g6-5-mr-only-plan.md) is the next-work entry point;
the original all-flow G6.5 matrix has not been declared passed.
