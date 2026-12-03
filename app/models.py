from datetime import date, datetime
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import Boolean, Column, Date, DateTime, ForeignKey, Integer, String, Table, Text, UniqueConstraint, func
from sqlalchemy import Enum as SqlEnum
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from pgvector.sqlalchemy import Vector

from app.db import Base


class Priority(StrEnum):
    high = "High"
    medium = "Medium"
    low = "Low"


class StoryStatus(StrEnum):
    todo = "To do"
    progress = "In progress"
    review = "In review"
    done = "Done"


class MemberStatus(StrEnum):
    available = "Available"
    sprint = "In a sprint"


sprint_team_members = Table(
    "sprint_team_members",
    Base.metadata,
    Column("sprint_id", PgUUID(as_uuid=True), ForeignKey("sprints.id", ondelete="CASCADE"), primary_key=True),
    Column("member_id", PgUUID(as_uuid=True), ForeignKey("team_members.id", ondelete="CASCADE"), primary_key=True),
)


class User(Base):
    __tablename__ = "users"
    id: Mapped[UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid4)
    username: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    role: Mapped[str] = mapped_column(String(80), nullable=False, default="Tester")


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid4)
    code: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=True)
    sprints: Mapped[list["Sprint"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    teams: Mapped[list["Team"]] = relationship(back_populates="project", cascade="all, delete-orphan")


class Sprint(Base):
    __tablename__ = "sprints"
    id: Mapped[UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    capacity_points: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    goal: Mapped[str] = mapped_column(String(240), nullable=False, default="Deliver the highest-value usable increment")
    review_notes: Mapped[str | None] = mapped_column(Text)
    retrospective_notes: Mapped[str | None] = mapped_column(Text)
    project: Mapped[Project] = relationship(back_populates="sprints")
    stories: Mapped[list["Story"]] = relationship(back_populates="sprint")
    team_members: Mapped[list["TeamMember"]] = relationship(
        secondary=sprint_team_members,
        back_populates="sprints",
    )
    impediments: Mapped[list["Impediment"]] = relationship(back_populates="sprint", cascade="all, delete-orphan")


class Team(Base):
    __tablename__ = "teams"
    id: Mapped[UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    short_name: Mapped[str] = mapped_column(String(50), nullable=False)
    project: Mapped[Project] = relationship(back_populates="teams")
    members: Mapped[list["TeamMember"]] = relationship(back_populates="team", cascade="all, delete-orphan")


class TeamMember(Base):
    __tablename__ = "team_members"
    id: Mapped[UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid4)
    team_id: Mapped[UUID] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    role: Mapped[str] = mapped_column(String(120), nullable=False)
    initials: Mapped[str] = mapped_column(String(5), nullable=False)
    status: Mapped[MemberStatus] = mapped_column(SqlEnum(MemberStatus, name="member_status"), default=MemberStatus.available, nullable=False)
    team: Mapped[Team] = relationship(back_populates="members")
    sprints: Mapped[list[Sprint]] = relationship(
        secondary=sprint_team_members,
        back_populates="team_members",
    )
    stories: Mapped[list["Story"]] = relationship(back_populates="assignee")


class Story(Base):
    __tablename__ = "stories"
    id: Mapped[UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    sprint_id: Mapped[UUID | None] = mapped_column(ForeignKey("sprints.id", ondelete="SET NULL"))
    key: Mapped[str] = mapped_column(String(30), nullable=False)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    story_type: Mapped[str] = mapped_column(String(50), nullable=False, default="Feature")
    priority: Mapped[Priority] = mapped_column(SqlEnum(Priority, name="story_priority"), default=Priority.medium, nullable=False)
    points: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    status: Mapped[StoryStatus] = mapped_column(SqlEnum(StoryStatus, name="story_status"), default=StoryStatus.todo, nullable=False)
    owner_initials: Mapped[str] = mapped_column(String(5), nullable=False)
    assigned_member_id: Mapped[UUID | None] = mapped_column(ForeignKey("team_members.id", ondelete="SET NULL"))
    ai_signal: Mapped[str] = mapped_column(String(80), nullable=False, default="Needs review")
    acceptance_criteria: Mapped[str] = mapped_column(Text, nullable=False, default="")
    done: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sprint: Mapped[Sprint | None] = relationship(back_populates="stories")
    assignee: Mapped[TeamMember | None] = relationship(back_populates="stories")
    __table_args__ = (UniqueConstraint("project_id", "key", name="uq_stories_project_key"),)


class Impediment(Base):
    __tablename__ = "impediments"
    id: Mapped[UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid4)
    sprint_id: Mapped[UUID] = mapped_column(ForeignKey("sprints.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    resolved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sprint: Mapped[Sprint] = relationship(back_populates="impediments")


class KnowledgeDocument(Base):
    __tablename__ = "knowledge_documents"
    id: Mapped[UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    source_type: Mapped[str] = mapped_column(String(50), nullable=False)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    source_uri: Mapped[str | None] = mapped_column(String(500))
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=True)
    chunks: Mapped[list["KnowledgeChunk"]] = relationship(back_populates="document", cascade="all, delete-orphan")
    __table_args__ = (UniqueConstraint("project_id", "content_hash", name="uq_knowledge_document_hash"),)


class KnowledgeChunk(Base):
    __tablename__ = "knowledge_chunks"
    id: Mapped[UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid4)
    document_id: Mapped[UUID] = mapped_column(ForeignKey("knowledge_documents.id", ondelete="CASCADE"), nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(1536))
    embedding_model: Mapped[str] = mapped_column(String(100), nullable=False, default="local-hash-128")
    document: Mapped[KnowledgeDocument] = relationship(back_populates="chunks")
    __table_args__ = (UniqueConstraint("document_id", "chunk_index", name="uq_knowledge_chunk_order"),)
