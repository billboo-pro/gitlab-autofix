# Claim pipeline IDs before agent execution

After authoritative eligibility and running-job checks, atomically claim the project/pipeline
ID before creating an agent. This follows the webhook flowchart and prevents duplicates or
race conditions from starting multiple repair runs. Unlike claiming only after a successful
run, it means interrupted or unsuccessful executions do not automatically repeat: preserve
their reports, require review, and allow only an explicit local manual retry.
