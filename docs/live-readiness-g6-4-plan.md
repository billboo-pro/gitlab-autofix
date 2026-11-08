# G6.4 — proposed read-only company/worker capability scope

**2026-11-08. Scoped read-only company/worker capability checks passed after the
owner's explicit MR read-capability scope adjustment. Eligible live authority
remains a G6.5 designated-target prerequisite.**

G6.3 closeout is in [the qualification ledger](live-readiness-g6-3-evidence.md).
This stage does not activate automation, resume historical work or permit company
writes. Do not use `doctor`, operational Store initialization or Runtime startup
as a probe.

## Exact requested scope

1. Privately read only the necessary GitLab URL/credential/owner-ID/project-scope/
   worker-config fields from the existing backend `.env`, selected projects file
   (default `config/projects.toml`) and configured app MCP profile. Never dump,
   copy to repository, print or hash credentials. Freeze the selected project
   allow-list before network access; no unrelated account/project/token inventory.
2. Lift the company hold **only for read-only G6.4 requests** using the dedicated
   app identity and those configured projects: authenticated identity, effective
   project access/rights, current eligibility/issue/MR/source revision and pipeline/
   running-job metadata. Use one bounded sweep, at most 30 API reads per project
   and 200 total; no CI log/artifact bulk downloads, clone/fetch, write/API bypass,
   trigger, comment, account/policy action or publication.
3. Exercise the **actual worker GitLab stdio MCP profile**, not interactive MCP
   success: one owned read-only probe process at a time, temporary workspace/log/
   sanitized config under protected `/tmp/opencode`; constrain reads to the same
   selected projects and one observed eligible existing target per project. Bind
   identity/author/project/branches/revision afresh. Missing target, credentials,
   read tools, rights or compatible protocol blocks that capability—do not create
   a target, modify roles or substitute a different identity to obtain a pass.
4. Reuse installed/cached pinned tooling, including the configured
   `@zereight/mcp-gitlab@2.3.7`; no package/network installer or dependency upgrade.
   Read necessary CLI/test capability versions and bounded memory-headroom
   metadata (`/proc/meminfo`/applicable memory limit fields only), not a process or
   environment sweep. Model/provider/PG checks need separate permission and are
   not included.

Raw company/security evidence stays protected; repository notes contain only
sanitized results/counts/identities and references. Stop on a failed prerequisite,
unsupported profile/command, target advance, authority mismatch, permission
failure, unexpected outbound/write, unavailable dependency or uncertain effect.
No speculative retry/scope widening or company tool use before approval.

Production `.env`, accounts/DB/queue/unit and state stay unchanged. Operational and
automation holds remain active; no coding agent/model/PG, webhook admission,
publication, remote push or activation. G6.5–G6.7 remain separate permissions.

## Source facts, not live observations

The configured worker MCP command is pinned in app source; managed publication
overrides its environment with the dedicated app token/API URL and one project ID,
and denies non-read tool families. `GitLabMCPProbe` validates real stdio
identity/MR reads against a pinned target. No private configuration has yet been
read and no company API/MCP request was made while preparing this scope.

## Execution checkpoint

The owner approved the exact scope above. Only necessary app fields were read
privately from the existing backend configuration; one configured project was
frozen before network access. Credential values were not printed, copied to the
repository or hashed. Protected stage directory:
`/tmp/opencode/live-readiness-g6-4-5y7g0m3m/`.

Seven dedicated-app **GET-only** API reads succeeded: current identity (matching
the configured owner), GitLab version, configured project ID/path/default branch
and reported Maintainer role, eligible issue/owned-open-MR inventory, running job
and recent pipeline metadata. Current observations: zero eligible issue items,
zero app-owned open MRs, one running CI job. No cancellation, write, clone/fetch,
Runtime/operational Store initialization or job/publication activity occurred.

The inventory stopped at **`no_existing_eligible_worker_mcp_target`**. A strict
eligible-target MCP authority proof was not attempted or claimed. Cached worker
MCP 2.3.7 is available; the interactive session's 2.3.22 server/identity is not
substituted. Raw project/identity/source/CI content is protected; repository notes
carry only these sanitized counts/roles and references.

Key records: `evidence/permission.json`, `frozen-read-scope.json`,
`company-read-inventory.json` and `sanitized-read-inventory-summary.json`.

Possible narrowly scoped next permission: read an existing MR in the same project
(even if closed/non-owned) **only to verify actual worker-MCP read capability**.
Such evidence cannot pass `GitLabMCPProbe.verify` eligibility/author/fresh-target
authority or authorize coding/publication; that proof still requires a designated
eligible target before G6.5. No target creation or broader identity/project is
permitted without separate approval. G6.4 remains incomplete.

## Owner-approved adjustment and completion

The owner authorized reading one most-recent existing MR in the **same frozen
configured project**, even if closed/non-owned, solely for actual worker-MCP
identity/MR read capability. No eligibility, author authority or publication pass
is claimed from it. Two further GETs selected/read that existing target, bringing
the direct API inventory to nine requests; the read budget stayed unchanged.

Cached app worker MCP **2.3.7**, using the same stdio command/profile and dedicated
token/project binding, passed the two required read calls. App identity and
project/MR/revision match the API snapshot. Cleanup used only its registered owned
process group, not a broad process/environment sweep. No npm package fetch/update,
company write, agent/model or operational Runtime/Store was invoked.

Installed tool versions and bounded memory reads passed: OpenCode v2.2.5, PNPM
11.8.0, available memory 6,408 MB meeting the configured minimum. No provider/
model/PG connectivity or peak-resource proof is inferred. Full sanitized results,
limits and protected references are in
[the G6.4 read-only evidence ledger](live-readiness-g6-4-evidence.md).

The approved G6.4 read-capability scope is complete. G6.5 remains blocked until
the owner designates exact live targets/checks/leases/attempt/resource/cost limits
and authorizes the necessary test-only writes, provider/model and publication
scope. Company/operational/automation holds are not generally lifted.
