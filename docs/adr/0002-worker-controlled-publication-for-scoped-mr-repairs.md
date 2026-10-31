# Worker-controlled publication for scoped MR repairs

An after-the-fact delivery check cannot prevent an agent from publishing without
required correctness evidence. Explicit operator Repair Profiles therefore select
a prepared-candidate workflow: the agent makes local changes only; the worker stops
agent processes, independently checks the final revision using fresh owned fixtures,
verifies teardown and current MR/branch authority, then performs a non-force push.
Missing checks or pending human acceptance gates preserve work without publication.

This trades additional fixture/check execution and a new `prepared` agent outcome
for a publication decision that does not rely on the agent's self-report. It is
opt-in for identified MRs, not a project-wide PG requirement or a rewrite of new-issue
delivery. Required-check selection and test oracles still need review; same-user
shell access is not an adversarial sandbox. Publication remains separate from new CI,
review approval and complete issue acceptance.
