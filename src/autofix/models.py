from dataclasses import asdict, dataclass
from typing import Literal

JobKind = Literal["mr_fix", "mr_success", "issue_fix"]


@dataclass(frozen=True)
class Identity:
    id: int
    username: str


@dataclass(frozen=True)
class Project:
    id: int
    path: str
    default_branch: str = "main"
    clone_url: str = ""
    instructions: str = ""
    reviewer_user_ids: tuple[int, ...] = ()


@dataclass(frozen=True)
class Event:
    kind: JobKind
    project_id: int
    iid: int
    pipeline_id: int | None = None
    sha: str = ""
    branch: str = ""
    pipeline_status: str = ""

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
        return asdict(self)


@dataclass(frozen=True)
class Job:
    id: int
    key: str
    event: Event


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
