# GitLab Automation

One-shot automation of eligible GitLab webhook events and approved operator requests,
producing execution reports and publishing code only when a repair or issue
implementation is appropriate.

## Language

**Automation Owner**:
The GitLab user whose issue assignments and merge-request authorship determine
eligibility. The person who triggered a pipeline is not necessarily its MR author.
_Avoid_: Pipeline triggerer, repository owner

**Eligible Issue**:
An open issue assigned to the Automation Owner and labelled `ready-for-agent`.
_Avoid_: Any labelled issue

**Became Ready**:
The transition of an issue from not eligible to eligible, including creation in an
eligible state or the addition of the required assignment or label.
_Avoid_: Every issue update

**Eligible Merge Request**:
An open MR authored by the Automation Owner within the permitted project scope.
_Avoid_: Any MR, a pipeline triggered by the owner

**Owned Merge Request**:
A Merge Request authored by the Automation Owner. Ownership alone does not establish
eligibility for an Automation Job.
_Avoid_: Dashboard Operator's MR, a pipeline triggered by the owner

**CI Reviewer**:
A designated CI principal that publishes code-review findings on an Eligible Merge
Request. Its findings are claims to assess, not approval of repair scope.
_Avoid_: Any comment author, Automation Owner

**Current Review**:
A CI Reviewer's final aggregate assessment for the review pipeline covering the
source revision named by an Execution Target. It is distinct from individual
reviewer-role opinions and comments that merely arrived recently.
_Avoid_: Newest comment, comments after a commit timestamp, any reviewer opinion

**Review Briefing**:
The bounded Current Review evidence supplied to an Agent Run and recorded in its
Execution Report. It is distinct from the complete CI assessment and repair-scope approval.
_Avoid_: Raw review memory, complete review, agent instructions

**Actionable Review Finding**:
A CRITICAL or HIGH defect claim from a Current Review that requires assessment
within the authorized repair scope. Severity alone does not confirm the defect.
_Avoid_: Confirmed defect, scope approval, every warning

**Terminal Pipeline Event**:
A pipeline event with status `success`, `failed` or `canceled`, subject to checking
that individual jobs are no longer running.
_Avoid_: Proof that no jobs are running

**Failed MR Pipeline Event**:
An MR pipeline event whose observed status is `failed`. It does not establish that
individual jobs have stopped or that the pipeline covers the MR's current revision.
_Avoid_: Canceled pipeline, any terminal pipeline

**Pipeline Claim**:
Exclusive acceptance of a pipeline ID for processing, preventing duplicate event
deliveries or competing executions from starting another automatic agent.
_Avoid_: CI success, successful repair; the chart's `Completed` flag means claimed

**Automation Job**:
One accepted execution for an eligible issue transition or MR pipeline event. It
ends after reporting and any required publication; it does not wait for future CI.
_Avoid_: Long-lived workflow, GitLab CI job

**General Automation**:
Event-driven execution of eligible work under standing authorization, without a
new Operator Action for each Automation Job. It remains limited by the approved scope and safety policy.
_Avoid_: Supervised Run, unrestricted automation

**Automation Hold**:
A state blocking new automation admission and the launch of queued work while
preserving existing work and history. It does not undo effects already admitted or constitute Job Cancellation.
_Avoid_: Dry run, canceled queue, dashboard-only proof

**Pipeline Automation Switch**:
A Runtime-scoped control arming future eligible MR pipeline work. Switching Off
requests cancellation of unfinished MR-autofix work while monitoring remains available;
switching On neither performs Operational Activation nor resumes old Automation Jobs.
_Avoid_: Automation Hold, resume agent, restart queue

**Standing Automation Policy**:
Reusable approved scope and verification/publication conditions governing General
Automation. It does not replace fresh Execution Target authority or observed Verification Evidence.
_Avoid_: Agent-selected checklist, fixed-head Repair Profile

**Agent Run**:
An autonomous reporting or coding effort within an Automation Job.
_Avoid_: Listener, CI watcher

**Autofix Attempt**:
An Agent Run directed at diagnosing and correcting a Merge Request defect. It does
not itself establish Publication or successful correction.
_Avoid_: Failed pipeline, Verified Repair

**Execution Target**:
The resolved MR, branch and source revision that an Automation Job is authorized
to inspect or repair. It is distinct from the issue or pipeline that triggered the job.
_Avoid_: Original trigger, guessed issue branch

**Supervised Run**:
An operator-requested Automation Job confined to one Execution Target, with its
result reviewed before wider automation is authorized.
_Avoid_: General queue restart, proof of repair

**Prepared Repair**:
A candidate correction offered for verification and possible Publication. It is
not a Published or Verified Repair merely because a local revision exists.
_Avoid_: Published, Verified Repair

**Publication**:
Verified delivery of commits to the intended branch and creation or reuse of the
required MR. It is distinct from CI success and complete issue acceptance.
_Avoid_: CI success

**Publication Evidence**:
Independent observations establishing that the intended commits reached the intended
branch and that the required eligible MR exists. A verified push alone is incomplete evidence.
_Avoid_: Agent claim, push success alone

**Required Check**:
A check whose execution is necessary to substantiate the current repair or delivery
claim. An unavailable or skipped Required Check is an evidence gap, not a pass.
_Avoid_: Any passing test, optional reassurance

**Verification Gate**:
The decision whether an Agent Run has sufficient Required Check evidence for its
proposed Publication.
_Avoid_: Commit exists, CI was green before the change

**Repair Profile**:
An explicitly approved repair scope and set of Required Checks for an identified
Execution Target. Prior attempts and the MR description are not approval by themselves.
_Avoid_: Agent-selected scope, unreviewed test plan

**Verification Evidence**:
Observed Required Check outcomes bound to an identified candidate revision. It is
distinct from agent assertions, Publication Evidence and complete Acceptance Evidence.
_Avoid_: Agent verification summary, unrelated passing checks

**Verified Repair**:
A correction of an identified Merge Request defect whose agreed acceptance criteria
and Required Checks are satisfied at the repaired revision. It does not by itself
establish complete acceptance of the originating issue.
_Avoid_: Agent completion, Publication alone, unrelated passing tests

**Test Capability**:
Explicit project-scoped authorization and fixture resources supplied to an Agent Run
for designated Required Checks. It does not authorize unrelated data or infrastructure.
_Avoid_: Ambient connection, any reachable server

**Test Lease**:
Recorded ownership of disposable test resources for one Agent Run, retained until
their teardown is verified. A matching name prefix alone does not establish ownership.
_Avoid_: Temporary-looking resource, cleanup by guesswork

**Acceptance Evidence**:
Observations establishing that an issue's mandatory behavior and evidence requirements
are met. It is distinct from Publication Evidence and pipeline status.
_Avoid_: Published, tests somewhere passed

**Approved Staged Delivery**:
An explicitly authorized partial issue delivery with identified remaining requirements
and evidence. It is not complete acceptance of the originating issue.
_Avoid_: Agent-chosen follow-up, issue complete

**Human-Required Outcome**:
An execution outcome requiring review of a blocker, exhausted budget or incomplete
work, with the problems and attempted solutions preserved in its report.
_Avoid_: Successful repair

**Execution Report**:
Structured evidence of an Automation Job's diagnosis, discussions, attempted
solutions, changes, verification and observed publication or pipeline results.
_Avoid_: Dashboard view

**Monitoring Dashboard**:
A human-facing view of automation activity, outcomes, supporting evidence and
operational health across Automation Jobs. It is distinct from a single Execution Report.
_Avoid_: Execution Report

**Live Readiness**:
Evidence-backed readiness of General Automation and the Monitoring Dashboard to
operate within an approved scope. It is not activation or proof of a Verified Repair.
_Avoid_: Already running, deployed, verified repair

**Operational Activation**:
An explicit owner-approved release of Automation Hold for an identified release
and scope. It is not proof of a Verified Repair or permission outside that scope.
_Avoid_: Dashboard startup, automatic resume, readiness sign-off alone

**Dashboard Operator**:
The person authorized to observe automation activity and request Operator Actions
through the Monitoring Dashboard. This authority is distinct from the Automation Owner's GitLab identity.
_Avoid_: Automation Owner

**Operator Action**:
A deliberate request from a Dashboard Operator to change automation state or
acknowledge work requiring attention. Re-deliveries of the same request represent
one Operator Action, not permission for additional effects.
_Avoid_: Agent Run, webhook event

**Manual Autofix Start**:
An Operator Action requesting a fresh Automation Job for a selected Eligible Merge
Request. It neither continues an ended Agent Run nor resets the attempt budget or
releases Automation Hold.
_Avoid_: Resume agent, automatic retry, Operational Activation

**Job Cancellation**:
A request to stop queued or unfinished work in an Automation Job. It does not undo
Publication that has already occurred.
_Avoid_: Rollback, proof that nothing was published

**Budget Reset**:
A return of one Merge Request's accumulated Autofix Attempt count to zero. It neither
erases prior execution history nor starts another Automation Job.
_Avoid_: Retry, history deletion

**Webhook Receipt**:
One delivery of a GitLab webhook event to the automation system. Multiple receipts
can correspond to one Automation Job or none.
_Avoid_: Automation Job, Pipeline Claim

**Intake Decision**:
The assessment of whether a Webhook Receipt is accepted for work or declined, for
example because it is duplicate or ineligible. It is distinct from the Automation Job's eventual outcome.
_Avoid_: Execution outcome, repair result

**Attention Acknowledgment**:
A Dashboard Operator's acknowledgment that an Automation Job requiring attention
has been seen. It does not resolve a blocker, change the job's outcome or certify a repair.
_Avoid_: Resolution, Current Review, successful repair

**Job Lifecycle**:
An Automation Job's progression from waiting for execution, through active work,
to finished work. Finishing does not establish a successful repair.
_Avoid_: Execution Outcome, proof of success

**Execution Outcome**:
The result attributed to an Automation Job after its work ends. It is distinct from
Job Lifecycle, an agent's assertion and the evidence required to establish a Verified Repair.
_Avoid_: Agent claim, CI status

**Execution Phase**:
A coarse, directly observed stage of an Automation Job's active work. It is not a
completion percentage, an agent thought stream or proof of useful progress.
_Avoid_: Job Lifecycle, percent complete, agent reasoning

**Observed GitLab Context**:
A dated observation of the GitLab resources related to an Automation Job. It is
historical context, not a guarantee of their current state.
_Avoid_: Current GitLab state, Execution Target

**Requested Resource**:
The GitLab issue or Merge Request selected by a Dashboard Operator for manual work.
It is distinct from the resolved Execution Target, which may be a reused MR for an issue request.
_Avoid_: Execution Target, guessed branch

**Action Result**:
The observed effect or refusal of an Operator Action. Queuing work or recording a
cancellation request is not the Automation Job's Execution Outcome.
_Avoid_: Execution Outcome, repair success

**Interrupted Action**:
An Operator Action whose processing stopped unexpectedly before its requested effect
or refusal was committed. It requires a new deliberate request rather than automatic execution.
_Avoid_: Automatically retried work, interrupted Automation Job
