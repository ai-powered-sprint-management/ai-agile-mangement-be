from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.auth import create_access_token, verify_password
from app.cache import invalidate_cache, read_cache, write_cache
from app.db import get_db
from app.models import KnowledgeChunk, KnowledgeDocument, Project, Sprint, Story, Team, TeamMember, User
from app.rag import embed_text, retrieve_chunks
from app.security import require_admin
from app.observability import increment, snapshot, timed
from app.schemas import KnowledgeDocumentCreate, LoginRequest, LoginResponse, ProjectResponse, RAGQueryRequest, RAGQueryResponse, SprintResponse, StoryCreate, StoryResponse, TeamMemberAssignment, TeamMemberCreate, TeamResponse

router = APIRouter(prefix="/api")


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/metrics")
def metrics() -> dict[str, float | int]:
    return snapshot()


@router.post("/auth/login", response_model=LoginResponse)
def login(payload: LoginRequest, db: Session = Depends(get_db)) -> LoginResponse:
    user = db.scalar(select(User).where(User.username == payload.user_id))
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    return LoginResponse(access_token=create_access_token(user.username, user.role), user_name=user.display_name, username=user.username, role=user.role)


@router.get("/projects/current", response_model=ProjectResponse)
def current_project(db: Session = Depends(get_db)) -> Project:
    project = db.scalar(select(Project).where(Project.code == "NSP"))
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@router.get("/projects", response_model=list[ProjectResponse])
def list_projects(db: Session = Depends(get_db)) -> list[Project]:
    cached = read_cache("orbit:projects")
    if cached is not None:
        return cached
    projects = list(db.scalars(select(Project).order_by(Project.name)).all())
    write_cache("orbit:projects", [ProjectResponse.model_validate(project).model_dump(mode="json") for project in projects], 120)
    return projects


@router.get("/sprints/current", response_model=SprintResponse)
def current_sprint(db: Session = Depends(get_db)) -> Sprint:
    sprint = db.scalars(select(Sprint).options(joinedload(Sprint.project), joinedload(Sprint.stories), joinedload(Sprint.impediments)).order_by(Sprint.start_date.desc())).unique().first()
    if not sprint:
        raise HTTPException(status_code=404, detail="Sprint not found")
    return sprint


@router.get("/stories", response_model=list[StoryResponse])
def list_stories(db: Session = Depends(get_db)) -> list[Story]:
    cached = read_cache("orbit:stories")
    if cached is not None:
        return cached
    stories = list(db.scalars(select(Story).order_by(Story.key)).all())
    write_cache("orbit:stories", [StoryResponse.model_validate(story).model_dump(mode="json") for story in stories], 45)
    return stories


@router.post("/stories", response_model=StoryResponse, status_code=201)
def create_story(payload: StoryCreate, db: Session = Depends(get_db)) -> Story:
    project = db.scalar(select(Project).where(Project.code == "NSP"))
    sprint = db.scalar(select(Sprint).order_by(Sprint.start_date.desc()))
    if not project or not sprint:
        raise HTTPException(status_code=404, detail="Project or sprint not found")
    story_count = len(db.scalars(select(Story).where(Story.project_id == project.id)).all())
    story = Story(key=f"NSP-{250 + story_count}", project_id=project.id, sprint_id=sprint.id, title=payload.title, story_type=payload.story_type, priority=payload.priority, points=payload.points, owner_initials=payload.owner_initials, acceptance_criteria=payload.acceptance_criteria)
    db.add(story)
    db.commit()
    db.refresh(story)
    invalidate_cache("orbit:stories", "orbit:sprints:current")
    return story


@router.get("/teams", response_model=list[TeamResponse])
def list_teams(db: Session = Depends(get_db)) -> list[Team]:
    cached = read_cache("orbit:teams")
    if cached is not None:
        return cached
    teams = list(db.scalars(select(Team).options(joinedload(Team.members)).order_by(Team.name)).unique().all())
    write_cache("orbit:teams", [TeamResponse.model_validate(team).model_dump(mode="json") for team in teams], 60)
    return teams


@router.delete("/admin/team-members/{member_id}", status_code=204, dependencies=[Depends(require_admin)])
def delete_team_member(member_id: UUID, db: Session = Depends(get_db)) -> None:
    member = db.get(TeamMember, member_id)
    if not member:
        raise HTTPException(status_code=404, detail="Team member not found")
    db.delete(member)
    db.commit()
    invalidate_cache("orbit:teams")


@router.post("/admin/team-members", response_model=TeamResponse, status_code=201, dependencies=[Depends(require_admin)])
def create_team_member(payload: TeamMemberCreate, db: Session = Depends(get_db)) -> Team:
    team = db.scalar(select(Team).where(Team.id == payload.team_id, Team.project_id == payload.project_id).options(joinedload(Team.members)))
    if not team:
        raise HTTPException(status_code=404, detail="Destination team not found for this project")
    member = TeamMember(name=payload.name.strip(), role=payload.role.strip(), initials=payload.initials.strip().upper(), status=payload.status, team_id=team.id)
    db.add(member)
    db.commit()
    db.refresh(team)
    invalidate_cache("orbit:teams")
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
    invalidate_cache("orbit:teams")
    return team


@router.post("/rag/documents", response_model=dict[str, object], status_code=201, dependencies=[Depends(require_admin)])
def index_document(payload: KnowledgeDocumentCreate, db: Session = Depends(get_db)) -> dict[str, object]:
    document = KnowledgeDocument(project_id=payload.project_id, source_type=payload.source_type, title=payload.title, source_uri=payload.source_uri, content_hash=payload.content_hash)
    document.chunks = [KnowledgeChunk(chunk_index=index, content=chunk, embedding=embed_text(chunk)) for index, chunk in enumerate(payload.chunks)]
    db.add(document)
    db.commit()
    db.refresh(document)
    return {"id": str(document.id), "chunks": len(document.chunks), "status": "indexed"}


@router.post("/rag/query", response_model=RAGQueryResponse, status_code=202)
def rag_query(payload: RAGQueryRequest, db: Session = Depends(get_db)) -> RAGQueryResponse:
    finish_retrieval = timed("rag_retrievals")
    matches = retrieve_chunks(db, payload.question, payload.project_id)
    finish_retrieval()
    increment("rag_matches" if matches else "rag_empty_matches")
    if matches:
        sources = [{"title": match.title, "source_uri": match.source_uri or "", "score": f"{match.score:.3f}"} for match in matches]
        answer = "Retrieved project evidence is ready for the planning worker to summarize and cite."
    else:
        sources = []
        answer = "No indexed project evidence matched this question. Index stories, guidelines, reviews, or retrospectives first."
    try:
        from app.tasks import run_planning_analysis

        job = run_planning_analysis.delay(payload.question, payload.project_id, payload.sprint_id)
        increment("ai_tasks_queued")
        return RAGQueryResponse(status="queued", answer=answer, response_id=job.id, confidence="pending", sources=sources, recommendations=[])
    except Exception:
        increment("ai_worker_unavailable")
        return RAGQueryResponse(status="worker_unavailable", answer=answer + " Start Redis and a Celery AI worker for asynchronous recommendations.", confidence="retrieved" if matches else "unavailable", sources=sources, recommendations=[])


@router.get("/tasks/{task_id}")
def task_status(task_id: str) -> dict[str, object]:
    try:
        from app.tasks import celery_app

        result = celery_app.AsyncResult(task_id)
        response: dict[str, object] = {"task_id": task_id, "status": result.status}
        if result.ready():
            response["result"] = result.result
        return response
    except Exception:
        return {"task_id": task_id, "status": "broker_unavailable", "result": None}
