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
    ai_signal: str
    acceptance_criteria: str
    done: bool


class StoryCreate(BaseModel):
    title: str = Field(min_length=3, max_length=240)
    story_type: str = "Feature"
    priority: Priority = Priority.medium
    points: int = Field(default=3, ge=1, le=13)
    owner_initials: str = "SM"
    acceptance_criteria: str = Field(default="", max_length=2000)


class ProjectResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    code: str
    name: str
    description: str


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
    project: ProjectResponse
    stories: list[StoryResponse]


class RAGQueryRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    project_id: str | None = None
    sprint_id: str | None = None
    conversation_id: str | None = None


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
