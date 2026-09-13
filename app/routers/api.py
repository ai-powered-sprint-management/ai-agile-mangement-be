from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.config import get_settings
from app.db import get_db
from app.models import Project, Sprint, Story, Team
from app.schemas import LoginRequest, LoginResponse, ProjectResponse, RAGQueryRequest, SprintResponse, StoryCreate, StoryResponse, TeamResponse

router = APIRouter(prefix="/api")


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.post("/auth/login", response_model=LoginResponse)
def login(payload: LoginRequest) -> LoginResponse:
    settings = get_settings()
    if payload.user_id != "suraj" or payload.password != "1234":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    return LoginResponse(access_token="demo-token", user_name="Suraj Maurya")


@router.get("/projects/current", response_model=ProjectResponse)
def current_project(db: Session = Depends(get_db)) -> Project:
    project = db.scalar(select(Project).where(Project.code == "NSP"))
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@router.get("/sprints/current", response_model=SprintResponse)
def current_sprint(db: Session = Depends(get_db)) -> Sprint:
    sprint = db.scalar(select(Sprint).options(joinedload(Sprint.project), joinedload(Sprint.stories)).order_by(Sprint.start_date.desc()))
    if not sprint:
        raise HTTPException(status_code=404, detail="Sprint not found")
    return sprint


@router.get("/stories", response_model=list[StoryResponse])
def list_stories(db: Session = Depends(get_db)) -> list[Story]:
    return list(db.scalars(select(Story).order_by(Story.key)).all())


@router.post("/stories", response_model=StoryResponse, status_code=201)
def create_story(payload: StoryCreate, db: Session = Depends(get_db)) -> Story:
    project = db.scalar(select(Project).where(Project.code == "NSP"))
    sprint = db.scalar(select(Sprint).order_by(Sprint.start_date.desc()))
    if not project or not sprint:
        raise HTTPException(status_code=404, detail="Project or sprint not found")
    story_count = len(db.scalars(select(Story).where(Story.project_id == project.id)).all())
    story = Story(key=f"NSP-{250 + story_count}", project_id=project.id, sprint_id=sprint.id, title=payload.title, story_type=payload.story_type, priority=payload.priority, points=payload.points, owner_initials=payload.owner_initials)
    db.add(story)
    db.commit()
    db.refresh(story)
    return story


@router.get("/teams", response_model=list[TeamResponse])
def list_teams(db: Session = Depends(get_db)) -> list[Team]:
    return list(db.scalars(select(Team).options(joinedload(Team.members)).order_by(Team.name)).unique().all())


@router.post("/rag/query")
def rag_query(payload: RAGQueryRequest) -> dict:
    return {"answer": "RAG retrieval is not connected yet. The frontend contract is ready for project context and source citations.", "responseId": None, "confidence": "unavailable", "sources": [], "recommendations": []}
