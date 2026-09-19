from datetime import date
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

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


class StoryCreate(BaseModel):
    title: str = Field(min_length=3, max_length=240)
    story_type: str = "Feature"
    priority: Priority = Priority.medium
    points: int = Field(default=3, ge=1, le=13)
    owner_initials: str = "SM"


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


class SprintResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    start_date: date
    end_date: date
    capacity_points: int
    project: ProjectResponse
    stories: list[StoryResponse]


class RAGQueryRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    project_id: str | None = None
    sprint_id: str | None = None
    conversation_id: str | None = None
