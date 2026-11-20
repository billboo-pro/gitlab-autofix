# G6.5 — lost-checkpoint recovery ledger

**2026-11-20 planning checkpoint. Metadata recovery only; not a G6.5 pass,
production change, release rebuild or coding permission.**

The owner reports losing the protected qualification checkpoint. `/tmp/opencode`
is empty, including the G6.5 fixture/state directory and coordinated rc.3 release
directory referenced by the [historical rc.3 ledger](live-readiness-g6-5-rc3-evidence.md).
Those detailed records and artifacts are **missing**, not recreated by the repository
summaries. Historical accepted gate summaries remain recorded; their protected
evidence availability has not been re-established.

## Surviving source and unavailable evidence

- Both local annotated `v1.0.0-rc.3` tags still resolve to the recorded commits:
  backend `cd1a943999cf5f3355aea89b5862919d21dfd975` and frontend
  `a4dec9b55892d627d3fdd8a2050a4e6e5582287b`.
- The source and sanitized release/check/delivery summaries survive. Rebuilding
  artifacts requires separate approval; a rebuild is not automatically the same
  historical artifact or evidence identity.
- Fixture SQLite/history/claims, exact approved oracles/policies/target bindings,
  worker reports, detailed check receipts and extracted rc.3 packages are unavailable.
  GitLab metadata cannot reconstruct the lost local history or prove the old checks.
- The recorded jobs #1/#2 and job #3 delivery remain historical observations.
  Missing state does not refund attempts, license another issue-new run, or permit
  inventing/reinitializing historical jobs and claims.

## Approved first recovery scope and result

The owner selected **Approve recovery reads**: exactly the same configured project,
the existing dedicated app identity, at most **16 GETs / 2 MiB / 180 seconds**, one
page each of app-owned issue/MR metadata, up to two qualification source-head
bindings and their current pipeline/job status. No retries, redirects, GitLab writes,
company-code/log downloads, agents/models, recreated fixtures or production changes.
Stop on ambiguity, changed authority, incomplete inventory or a budget bound.

The one-shot reader made **three GETs**, all HTTP 200, reading **169,797 response
bytes**. It verified the dedicated app against the configured identity pin and
verified the configured project ID/path/default branch. The issue inventory then
reported another page, so recovery stopped at the approved one-page boundary with
`collection_exceeds_single_page_permission`. It did **not** read MR inventory,
qualification branch heads, pipelines, jobs, logs or company source files.

No target is rebound and no fresh CI result is claimed. Nine offline reader-safety
cases passed before this attempt; these are not application or qualification tests.
The prior read budgets and historical effects were not reset. Production Runtime,
Store, accounts, queue, unit and activation remained untouched.

## Separately approved narrowed pass — closed issue observed

The owner then selected **Approve narrowed reads** for a new 16-GET / 2-MiB /
180-second pass. It kept the original frozen app/project, searched issue titles
only for `G6.5`, and limited one app-owned MR page to
`2026-11-07T00:00:00Z` through `2026-11-10T00:00:00Z`. No pagination, alternate
title/ref guessing, broad-inventory repeat, retries or writes were approved.

This pass made **four GETs**, all HTTP 200, reading **37,070 response bytes**.
It verified unchanged app/project identity, found one matching qualification issue
and three app-owned MRs within the window, then stopped with
`qualification_issue_no_longer_open`. The uniquely matching qualification issue
is now **closed**. No branch, pipeline or job status was read and no original
coding eligibility is inferred. Five offline filter-safety cases passed first.
These are metadata-recovery findings, not a qualification pass.

The new pass is stored separately under `narrowed-metadata/` within the persistent
directory below. Its receipts preserve host UTC `2026-11-19T17:47:04Z`. The first
reader and ledger remain unchanged: **seven GETs / 206,867 response bytes** across
the two separately authorized passes, with no reset/refund or automatic retry.

## Separately approved closed-fixture reconciliation — metadata recovered

The owner selected **Approve closed-fixture reads** for another bounded pass:
16 GETs / 2 MiB / 180 seconds, the same frozen identity/project and narrow filters,
up to two uniquely matched fixture MRs/heads/current pipelines. This explicitly
permitted observations of closed/non-eligible records, not reopening, admission,
coding or a qualification retry. Real closed states were retained without faking
eligibility. Discovered fixture IDs/refs were saved privately before further checks.

The pass completed with **14 GETs**, all HTTP 200, reading **181,388 response
bytes**. The qualification issue and both fixture MRs are **closed**; their source
branches still exist and match their observed MR heads. Issue-new's retained source
head also matches its worker-created MR candidate marker. The seed's original
historical head pin remains unavailable; its recovered current head is an
observation, not proof that the lost seed authorization is unchanged.

| Recovered fixture | Current-head pipeline | Job status counts | Bridge jobs |
| --- | --- | --- | --- |
| Issue-new delivery | `success`, exact observed source SHA | 24 successful; no failed, skipped or active jobs | 0 |
| Repair seed | `failed`, exact observed source SHA | 17 successful, 1 failed, 6 skipped; no active jobs | 0 |

Both job and bridge collections were complete within one page. Thus the old
issue-new CI timeout is now resolved by a **fresh settled, head-bound CI observation**.
This does not recreate its lost local 10-case worker receipt, oracle/policy bytes
or full end-to-end evidence. The seed failure's cause was **not** inspected: no
logs, test files or company source were downloaded, so it is not asserted to be
the intended overflow failure merely from the aggregate counts.

Five offline reconciliation-safety cases passed first; these are not application
checks. Records are under `closed-fixture-reconciliation/`, with host UTC receipt
`2026-11-19T17:52:59Z`. All three separate ledgers remain intact: **21 GETs /
388,255 response bytes** in total. No GitLab write, agent/model, Runtime/Store,
fixture recreation, history/budget reset or production change occurred.

## Durable records and next decision

New owner-only persistent directory (outside operational state and `/tmp`):

`/home/hrywi/.local/state/gitlab-autofix-qualification/g6-5-recovery-20261119T173618Z-7682ac86/`

It contains `permission.json`, `frozen-scope.json`, `read-ledger.json`,
`observations.json`, `sanitized-summary.json` and the one-shot reader. Files are
mode 0600 within a mode-0700 directory. Credentials and raw responses are not stored.
Receipts preserve the host-reported UTC observation timestamp
`2026-11-19T17:41:07Z`; this document uses the conversation's planning date.

**Current next step — owner-selected MR-only initial release:** auto-issue is
postponed. Prioritize actual failed-pipeline repair activation, existing-job
monitoring, an owned-MR list and per-MR Run / Retry plus job cancellation. The owner
selected `litellm/tencent-kimi-k3.1-pro`; this model is not yet validated. See
[the MR-only feature plan](live-readiness-g6-5-mr-only-plan.md) for the focused source,
model, release and qualification sequence. Lost issue-specific receipts and the
never-delivered issue-existing oracle need not be reconstructed for this initial
MR-only scope. No source or operational execution permission follows from that choice.

### Earlier broader recovery proposal — deferred outside the initial MR-only scope

The earlier proposed **recovery/requalification preparation scope** was:

1. Rebuild and validate paired rc.3 primary/held-fallback artifacts from the surviving
   tags in fresh persistent storage. Record new hashes; do not assume they reproduce
   the lost manifest/artifacts or overwrite/repoint historical release identities.
2. Recover/review exact oracles and standing-policy inputs through separately scoped
   source reads or newly owner-reviewed oracle construction. The planned issue-existing
   oracle was never delivered and its lost bytes cannot be recovered from CI status.
   Inspect the one seed failure only with specific protected log/source-read approval.
3. Reconcile known consumed attempts and unknown local history without fabricating or
   refunding it. Propose fresh disposable qualification state and explicit remaining
   execution bounds; no production-state restoration, edited SQLite or backlog release.
4. The owner must choose exact closed-fixture reopening/reuse or new owned resources,
   freeze fresh source/base/CI authority, and approve remaining issue-existing/repair/
   reporting and mandatory resource cases. No target replacement, default-base repinning,
   reopened issue/MR or new coding admission follows automatically from these reads.

After targets are identified, recovered bindings are observations, not coding
authority. Artifact rebuilding, oracle/policy reconstruction, fresh worker checks,
resource qualification and any remaining coding need their own reviewed scope.
G6.6 maintenance/held production validation, G6.7 review and activation remain
separate permissions. Live Readiness stays blocked.
