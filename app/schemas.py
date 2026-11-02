from datetime import date
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models import MemberStatus, Priority, StoryStatus


class LoginRequest(BaseModel):
    user_id: str
    password: str


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user_name: str
    username: str
    role: str


class MemberResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    role: str
    initials: str
    status: MemberStatus


class TeamResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    project_id: UUID
    name: str
    short_name: str
    members: list[MemberResponse]


class StoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    key: str
    title: str
    story_type: str
    priority: Priority
    points: int
    status: StoryStatus
    owner_initials: str
    assigned_member_id: UUID | None = None
    assignee: MemberResponse | None = None
    ai_signal: str
    acceptance_criteria: str
    done: bool


class StoryCreate(BaseModel):
    project_id: UUID | None = None
    sprint_id: UUID | None = None
    assigned_member_id: UUID | None = None
    title: str = Field(min_length=3, max_length=240)
    story_type: str = "Feature"
    priority: Priority = Priority.medium
    points: int = Field(default=3, ge=1, le=13)
    owner_initials: str = "SM"
    acceptance_criteria: str = Field(default="", max_length=2000)


class StoryUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=240)
    story_type: str | None = Field(default=None, min_length=2, max_length=50)
    priority: Priority | None = None
    points: int | None = Field(default=None, ge=1, le=13)
    owner_initials: str | None = Field(default=None, min_length=1, max_length=5)
    assigned_member_id: UUID | None = None
    acceptance_criteria: str | None = Field(default=None, max_length=2000)
    status: StoryStatus | None = None
    ai_signal: str | None = Field(default=None, max_length=80)


class ProjectCreate(BaseModel):
    code: str = Field(min_length=2, max_length=20)
    name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=2000)

    @field_validator("code")
    @classmethod
    def normalize_code(cls, value: str) -> str:
        return value.strip().upper()


class ProjectUpdate(BaseModel):
    code: str | None = Field(default=None, min_length=2, max_length=20)
    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=2000)

    @field_validator("code")
    @classmethod
    def normalize_code(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip().upper()


class ProjectResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    code: str
    name: str
    description: str


class SprintCreate(BaseModel):
    project_id: UUID | None = None
    name: str = Field(min_length=2, max_length=80)
    start_date: date
    end_date: date
    capacity_points: int = Field(default=0, ge=0, le=5000)
    goal: str = Field(default="Deliver the highest-value usable increment", max_length=240)
    review_notes: str | None = Field(default=None, max_length=5000)
    retrospective_notes: str | None = Field(default=None, max_length=5000)


class SprintUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=80)
    start_date: date | None = None
    end_date: date | None = None
    capacity_points: int | None = Field(default=None, ge=0, le=5000)
    goal: str | None = Field(default=None, max_length=240)
    review_notes: str | None = Field(default=None, max_length=5000)
    retrospective_notes: str | None = Field(default=None, max_length=5000)


class SprintResourceAssignment(BaseModel):
    member_ids: list[UUID] = Field(max_length=100)


class TeamMemberAssignment(BaseModel):
    project_id: UUID
    team_id: UUID


class TeamMemberCreate(BaseModel):
    project_id: UUID
    team_id: UUID
    name: str = Field(min_length=2, max_length=120)
    role: str = Field(min_length=2, max_length=120)
    initials: str = Field(min_length=1, max_length=5)
    status: MemberStatus = MemberStatus.available

    @field_validator("status", mode="before")
    @classmethod
    def normalize_status(cls, value: str | MemberStatus) -> str | MemberStatus:
        if value == "available":
            return MemberStatus.available
        if value == "sprint":
            return MemberStatus.sprint
        return value


class ImpedimentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    title: str
    description: str
    resolved: bool


class ImpedimentCreate(BaseModel):
    title: str = Field(min_length=2, max_length=240)
    description: str = Field(default="", max_length=2000)


class ImpedimentUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=240)
    description: str | None = Field(default=None, max_length=2000)
    resolved: bool | None = None


class SprintResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    start_date: date
    end_date: date
    capacity_points: int
    goal: str
    review_notes: str | None
    retrospective_notes: str | None
    impediments: list[ImpedimentResponse] = Field(default_factory=list)
    resources: list[MemberResponse] = Field(default_factory=list, validation_alias="team_members")
    project: ProjectResponse
    stories: list[StoryResponse]


class SprintSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    project_id: UUID
    name: str
    start_date: date
    end_date: date
    capacity_points: int
    goal: str


class StoryPageResponse(BaseModel):
    stories: list[StoryResponse]
    total: int
    offset: int
    limit: int


class ReportCount(BaseModel):
    label: str
    count: int


class SprintReport(BaseModel):
    id: UUID
    name: str
    start_date: date
    story_count: int
    planned_points: int
    completed_points: int


class ProjectReportResponse(BaseModel):
    project_id: UUID
    project_name: str
    total_stories: int
    planned_points: int
    completed_points: int
    assigned_stories: int
    statuses: list[ReportCount]
    priorities: list[ReportCount]
    recent_sprints: list[SprintReport]


class RAGQueryRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    project_id: UUID | None = None
    sprint_id: str | None = None
    conversation_id: str | None = None


class PlannedStory(BaseModel):
    title: str = Field(min_length=3, max_length=240)
    story_type: str = Field(default="Feature", min_length=2, max_length=50)
    priority: Priority = Priority.medium
    points: int = Field(ge=1, le=13)
    acceptance_criteria: str = Field(min_length=3, max_length=2000)
    suggested_role: str = Field(min_length=2, max_length=120)


class ResourceRolePlan(BaseModel):
    role: str
    required: int
    available: int
    additional: int


class SprintAllocation(BaseModel):
    sprint_number: int
    start_date: date
    end_date: date
    planned_points: int
    capacity_points: int
    capacity_exceeded: bool
    story_titles: list[str]


class ResourcePlan(BaseModel):
    due_date: date
    expected_completion_date: date | None
    total_story_points: int
    sprint_length_days: int
    sprints_needed: int
    sprints_until_due: int
    available_resources: int
    required_resources: int
    additional_resources: int
    team_capacity_points_per_sprint: int
    feasible_by_due_date: bool
    by_role: list[ResourceRolePlan]
    sprint_schedule: list[SprintAllocation]


class RequirementPlanResponse(BaseModel):
    document_id: UUID
    document_title: str
    stories: list[PlannedStory]
    resource_plan: ResourcePlan


class RequirementPlanSaveRequest(BaseModel):
    project_id: UUID
    stories: list[PlannedStory] = Field(min_length=1, max_length=100)


class KnowledgeDocumentCreate(BaseModel):
    project_id: UUID
    source_type: str = Field(min_length=2, max_length=50)
    title: str = Field(min_length=2, max_length=240)
    source_uri: str | None = Field(default=None, max_length=500)
    content_hash: str = Field(min_length=8, max_length=64)
    chunks: list[str] = Field(min_length=1, max_length=500)


class RAGQueryResponse(BaseModel):
    status: str
    answer: str
    response_id: str | None = None
    confidence: str
    sources: list[dict[str, str]]
    recommendations: list[dict[str, str]]
