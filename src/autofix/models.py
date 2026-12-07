import json
from dataclasses import asdict, dataclass, field
from typing import Literal

JobKind = Literal["mr_fix", "mr_success", "issue_fix"]


@dataclass(frozen=True)
class Identity:
    id: int
    username: str


DEFAULT_ISSUE_LABEL = "ready-for-agent"
ALLOWED_TARGET_BRANCHES = ("main", "staging")


@dataclass(frozen=True)
class Project:
    id: int
    path: str
    default_branch: str = "main"
    clone_url: str = ""
    instructions: str = ""
    reviewer_user_ids: tuple[int, ...] = ()
    # Optional project-specific automation identity. When absent the single
    # configured GitLab owner remains authoritative (Banter V1 behavior).
    automation_owner_id: int | None = None
    issue_label: str = DEFAULT_ISSUE_LABEL


@dataclass(frozen=True)
class Event:
    kind: JobKind
    project_id: int
    iid: int
    pipeline_id: int | None = None
    sha: str = ""
    branch: str = ""
    pipeline_status: str = ""
    target_branch: str = ""
    replay_from_job_id: int | None = None
    resume_from_job_id: int | None = None

    def __post_init__(self) -> None:
        if self.pipeline_id and not self.pipeline_status:
            object.__setattr__(
                self, "pipeline_status", "success" if self.kind == "mr_success" else "failed"
            )

    @property
    def resource(self) -> str:
        category = "issue" if self.kind == "issue_fix" else "mr"
        return f"{category}:{self.project_id}:{self.iid}"

    @property
    def branch_key(self) -> str | None:
        return f"{self.project_id}:{self.branch}" if self.branch else None

    @property
    def pipeline_key(self) -> str:
        return f"pipeline:{self.project_id}:{self.pipeline_id}"

    def to_dict(self) -> dict:
        data = asdict(self)
        if not data.get("target_branch"):
            data.pop("target_branch", None)
        if data.get("replay_from_job_id") is None:
            data.pop("replay_from_job_id", None)
        if data.get("resume_from_job_id") is None:
            data.pop("resume_from_job_id", None)
        return data


@dataclass(frozen=True)
class FixingModel:
    model: str | None
    name: str | None
    source: str
    source_job_id: int | None = None
    selected_at: float | None = None
    catalog_revision: int | None = None
    provider_digest: str | None = None
    definition_json: str = field(default="{}", repr=False)

    @property
    def definition(self) -> dict:
        # Return a new value: callers cannot mutate a queued job's stored metadata.
        return json.loads(self.definition_json)


@dataclass(frozen=True)
class Job:
    id: int
    key: str
    event: Event
    model_selection: FixingModel | None = None


@dataclass(frozen=True)
class AgentResult:
    outcome: Literal["prepared", "published", "reported", "needs_human", "not_a_code_issue"]
    root_cause: str
    discussions: str
    fix_applied: str
    verification: str
    branch: str = ""
    commit: str = ""
    attempted_solutions: tuple[str, ...] = ()
