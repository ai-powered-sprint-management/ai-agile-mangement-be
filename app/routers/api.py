from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.auth import verify_password
from app.db import get_db
from app.models import Project, Sprint, Story, Team, TeamMember, User
from app.schemas import LoginRequest, LoginResponse, ProjectResponse, RAGQueryRequest, SprintResponse, StoryCreate, StoryResponse, TeamMemberAssignment, TeamMemberCreate, TeamResponse

router = APIRouter(prefix="/api")


def require_admin(x_user_role: str | None = Header(default=None)) -> None:
    if x_user_role != "Admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required")


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.post("/auth/login", response_model=LoginResponse)
def login(payload: LoginRequest, db: Session = Depends(get_db)) -> LoginResponse:
    user = db.scalar(select(User).where(User.username == payload.user_id))
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    return LoginResponse(access_token="demo-token", user_name=user.display_name, username=user.username, role=user.role)


@router.get("/projects/current", response_model=ProjectResponse)
def current_project(db: Session = Depends(get_db)) -> Project:
    project = db.scalar(select(Project).where(Project.code == "NSP"))
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@router.get("/projects", response_model=list[ProjectResponse])
def list_projects(db: Session = Depends(get_db)) -> list[Project]:
    return list(db.scalars(select(Project).order_by(Project.name)).all())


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


@router.delete("/admin/team-members/{member_id}", status_code=204, dependencies=[Depends(require_admin)])
def delete_team_member(member_id: UUID, db: Session = Depends(get_db)) -> None:
    member = db.get(TeamMember, member_id)
    if not member:
        raise HTTPException(status_code=404, detail="Team member not found")
    db.delete(member)
    db.commit()


@router.post("/admin/team-members", response_model=TeamResponse, status_code=201, dependencies=[Depends(require_admin)])
def create_team_member(payload: TeamMemberCreate, db: Session = Depends(get_db)) -> Team:
    team = db.scalar(select(Team).where(Team.id == payload.team_id, Team.project_id == payload.project_id).options(joinedload(Team.members)))
    if not team:
        raise HTTPException(status_code=404, detail="Destination team not found for this project")
    member = TeamMember(name=payload.name.strip(), role=payload.role.strip(), initials=payload.initials.strip().upper(), status=payload.status, team_id=team.id)
    db.add(member)
    db.commit()
    db.refresh(team)
    return team


@router.post("/admin/team-members/{member_id}/assign", response_model=TeamResponse, dependencies=[Depends(require_admin)])
def assign_team_member(member_id: UUID, payload: TeamMemberAssignment, db: Session = Depends(get_db)) -> Team:
    member = db.get(TeamMember, member_id)
    team = db.scalar(select(Team).where(Team.id == payload.team_id, Team.project_id == payload.project_id).options(joinedload(Team.members)))
    if not member or not team:
        raise HTTPException(status_code=404, detail="Team member or destination team not found")
    member.team_id = team.id
    db.commit()
    db.refresh(team)
    return team


@router.post("/rag/query")
def rag_query(payload: RAGQueryRequest) -> dict:
    return {"answer": "RAG retrieval is not connected yet. The frontend contract is ready for project context and source citations.", "responseId": None, "confidence": "unavailable", "sources": [], "recommendations": []}
