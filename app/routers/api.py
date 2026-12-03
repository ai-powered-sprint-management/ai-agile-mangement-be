import hashlib
import re
from datetime import date, timedelta
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4
from zipfile import BadZipFile

from docx import Document as WordDocument
from docx.opc.exceptions import PackageNotFoundError
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from lxml.etree import XMLSyntaxError
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session, joinedload

from app.ai_provider import AIProviderError, embed_texts
from app.auth import create_access_token, verify_password
from app.cache import invalidate_cache, read_cache, write_cache
from app.config import get_settings
from app.db import get_db
from app.models import Impediment, KnowledgeChunk, KnowledgeDocument, MemberStatus, Priority, Project, Sprint, Story, StoryStatus, Team, TeamMember, User
from app.planning import PlanningGenerationError, answer_question, calculate_resource_plan, generate_stories
from app.rag import chunk_text, retrieve_chunks
from app.security import current_claims, require_admin
from app.observability import increment, snapshot, timed
from app.schemas import (
    KnowledgeDocumentCreate,
    ImpedimentCreate,
    ImpedimentResponse,
    ImpedimentUpdate,
    LoginRequest,
    LoginResponse,
    PlannedStory,
    ProjectCreate,
    ProjectResponse,
    ProjectSetupCreate,
    ProjectSetupResponse,
    ProjectUpdate,
    ProjectReportResponse,
    RAGQueryRequest,
    RAGQueryResponse,
    RequirementPlanResponse,
    RequirementPlanSaveRequest,
    ResourcePlan,
    SprintCreate,
    SprintResourceAdd,
    SprintResourceAssignment,
    SprintResponse,
    SprintSummaryResponse,
    SprintUpdate,
    StoryCreate,
    StoryResponse,
    StoryPageResponse,
    StoryUpdate,
    TeamMemberAssignment,
    TeamMemberCreate,
    TeamResponse,
)

public_router = APIRouter(prefix="/api")
router = APIRouter(prefix="/api", dependencies=[Depends(current_claims)])


def extract_docx_requirements(content: bytes) -> str:
    word = WordDocument(BytesIO(content))
    paragraphs = [paragraph.text.strip() for paragraph in word.paragraphs if paragraph.text.strip()]
    table_rows = [
        " | ".join(cell.text.strip() for cell in row.cells)
        for table in word.tables
        for row in table.rows
        if any(cell.text.strip() for cell in row.cells)
    ]
    return "\n".join(paragraphs + table_rows)


def replace_document_chunks(
    db: Session,
    document: KnowledgeDocument,
    chunks: list[KnowledgeChunk],
) -> None:
    document.chunks.clear()
    db.flush()
    document.chunks = chunks


def store_requirement_file(
    content: bytes,
    storage_dir: Path,
    project_id: UUID,
    content_hash: str,
) -> str:
    project_directory = storage_dir / str(project_id)
    project_directory.mkdir(parents=True, exist_ok=True)
    filename = f"{content_hash}.docx"
    destination = project_directory / filename
    temporary_file = project_directory / f".{uuid4().hex}.tmp"
    try:
        temporary_file.write_bytes(content)
        temporary_file.replace(destination)
    finally:
        temporary_file.unlink(missing_ok=True)
    return f"local-storage/{project_id}/{filename}"


@public_router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/metrics", dependencies=[Depends(require_admin)])
def metrics() -> dict[str, float | int]:
    return snapshot()


@public_router.post("/auth/login", response_model=LoginResponse)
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


@router.post("/projects", response_model=ProjectResponse, status_code=201, dependencies=[Depends(require_admin)])
def create_project(payload: ProjectCreate, db: Session = Depends(get_db)) -> Project:
    if db.scalar(select(Project).where(Project.code == payload.code)):
        raise HTTPException(status_code=409, detail="Project code already exists")
    project = Project(code=payload.code, name=payload.name, description=payload.description)
    db.add(project)
    db.commit()
    db.refresh(project)
    invalidate_cache("orbit:projects")
    return project


@router.post(
    "/projects/setup",
    response_model=ProjectSetupResponse,
    status_code=201,
    dependencies=[Depends(require_admin)],
)
def setup_project(payload: ProjectSetupCreate, db: Session = Depends(get_db)) -> ProjectSetupResponse:
    if db.scalar(select(Project).where(Project.code == payload.code)):
        raise HTTPException(status_code=409, detail="Project code already exists")

    existing_members = list(
        db.scalars(
            select(TeamMember)
            .where(TeamMember.id.in_(payload.existing_member_ids))
            .options(joinedload(TeamMember.team))
        ).unique()
    ) if payload.existing_member_ids else []
    if len(existing_members) != len(payload.existing_member_ids):
        raise HTTPException(status_code=404, detail="One or more selected workspace members could not be found")
    if any(member.status != MemberStatus.available for member in existing_members):
        raise HTTPException(status_code=409, detail="Only available workspace members can be added to this project")

    project = Project(
        code=payload.code,
        name=payload.name.strip(),
        description=payload.description.strip(),
    )
    db.add(project)
    db.flush()

    team = Team(
        project_id=project.id,
        name=payload.team_name.strip(),
        short_name=payload.team_name.strip()[:50],
    )
    team.members.extend(existing_members)
    for member in payload.members:
        initials = "".join(part[0] for part in member.name.split()[:2]).upper()[:5]
        team.members.append(
            TeamMember(
                name=member.name.strip(),
                role=member.role.strip(),
                initials=initials,
                status=MemberStatus.available,
            )
        )
    db.add(team)
    db.flush()
    db.add(
        Sprint(
            project_id=project.id,
            name="Sprint 1",
            start_date=date.today(),
            end_date=date.today() + timedelta(days=13),
            capacity_points=max(3, len(team.members) * 3),
            goal=f"Deliver the first increment for {project.name}"[:240],
        )
    )

    assigned_story = db.scalar(
        select(Story.id)
        .where(
            Story.assigned_member_id.in_(payload.existing_member_ids),
            Story.project_id != project.id,
        )
        .limit(1)
    ) if payload.existing_member_ids else None
    assigned_sprint = db.scalar(
        select(Sprint.id)
        .join(Sprint.team_members)
        .where(
            TeamMember.id.in_(payload.existing_member_ids),
            Sprint.project_id != project.id,
        )
        .limit(1)
    ) if payload.existing_member_ids else None
    if assigned_story or assigned_sprint:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="A selected member is assigned to another project's stories or sprints. Unassign them before moving.",
        )

    result = ProjectSetupResponse(
        project=ProjectResponse.model_validate(project),
        team=TeamResponse.model_validate(team),
    )
    db.commit()
    invalidate_cache("orbit:projects", "orbit:teams")
    return result


@router.put("/projects/{project_id}", response_model=ProjectResponse, dependencies=[Depends(require_admin)])
def update_project(project_id: UUID, payload: ProjectUpdate, db: Session = Depends(get_db)) -> Project:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    if payload.code and payload.code != project.code and db.scalar(select(Project).where(Project.code == payload.code)):
        raise HTTPException(status_code=409, detail="Project code already exists")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(project, field, value)
    db.commit()
    db.refresh(project)
    invalidate_cache("orbit:projects")
    return project


@router.delete("/projects/{project_id}", status_code=204, dependencies=[Depends(require_admin)])
def delete_project(project_id: UUID, db: Session = Depends(get_db)) -> None:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    db.delete(project)
    db.commit()
    invalidate_cache("orbit:projects", "orbit:stories", "orbit:sprints:current")


@router.get("/sprints/current", response_model=SprintResponse)
def current_sprint(project_id: UUID | None = None, db: Session = Depends(get_db)) -> Sprint:
    today = date.today()
    statement = (
        select(Sprint)
        .options(
            joinedload(Sprint.project),
            joinedload(Sprint.stories).joinedload(Story.assignee),
            joinedload(Sprint.impediments),
            joinedload(Sprint.team_members),
        )
    )
    if project_id is None:
        project_id = db.scalar(select(Project.id).where(Project.code == "NSP"))
    if project_id is not None:
        statement = statement.where(Sprint.project_id == project_id)
    sprint = db.scalars(
        statement.where(Sprint.start_date <= today, Sprint.end_date >= today)
        .order_by(Sprint.start_date.desc())
    ).unique().first()
    if not sprint:
        sprint = db.scalars(
            statement.where(Sprint.start_date <= today).order_by(Sprint.start_date.desc())
        ).unique().first()
    if not sprint:
        sprint = db.scalars(statement.order_by(Sprint.start_date.asc())).unique().first()
    if not sprint:
        raise HTTPException(status_code=404, detail="Sprint not found")
    return sprint


@router.get("/projects/{project_id}/sprints", response_model=list[SprintSummaryResponse])
def list_project_sprints(project_id: UUID, db: Session = Depends(get_db)) -> list[Sprint]:
    if not db.get(Project, project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    return list(
        db.scalars(
            select(Sprint)
            .where(Sprint.project_id == project_id)
            .order_by(Sprint.start_date.desc(), Sprint.name)
        ).all()
    )


@router.get("/projects/{project_id}/stories", response_model=StoryPageResponse)
def list_project_stories(
    project_id: UUID,
    offset: int = 0,
    limit: int = 50,
    status_filter: StoryStatus | None = None,
    priority_filter: Priority | None = None,
    search: str | None = None,
    db: Session = Depends(get_db),
) -> dict[str, object]:
    if not db.get(Project, project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    if offset < 0:
        raise HTTPException(status_code=422, detail="Offset must be zero or greater")
    if not 1 <= limit <= 100:
        raise HTTPException(status_code=422, detail="Limit must be between 1 and 100")

    statement = select(Story).where(Story.project_id == project_id)
    if status_filter is not None:
        statement = statement.where(Story.status == status_filter)
    if priority_filter is not None:
        statement = statement.where(Story.priority == priority_filter)
    if search and search.strip():
        term = f"%{search.strip()}%"
        statement = statement.where(
            Story.title.ilike(term) | Story.key.ilike(term) | Story.owner_initials.ilike(term)
        )

    total = db.scalar(select(func.count()).select_from(statement.subquery())) or 0
    stories = list(
        db.scalars(
            statement.options(joinedload(Story.assignee))
            .order_by(Story.key)
            .offset(offset)
            .limit(limit)
        ).all()
    )
    return {"stories": stories, "total": total, "offset": offset, "limit": limit}


@router.get("/projects/{project_id}/reports", response_model=ProjectReportResponse)
def project_report(project_id: UUID, db: Session = Depends(get_db)) -> dict[str, object]:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    story_filter = Story.project_id == project_id
    totals = db.execute(
        select(
            func.count(Story.id),
            func.coalesce(func.sum(Story.points), 0),
            func.coalesce(
                func.sum(case((Story.status == StoryStatus.done, Story.points), else_=0)),
                0,
            ),
            func.count(Story.assigned_member_id),
        ).where(story_filter)
    ).one()
    statuses = db.execute(
        select(Story.status, func.count(Story.id))
        .where(story_filter)
        .group_by(Story.status)
        .order_by(Story.status)
    ).all()
    priorities = db.execute(
        select(Story.priority, func.count(Story.id))
        .where(story_filter)
        .group_by(Story.priority)
        .order_by(Story.priority)
    ).all()
    recent_sprints = db.execute(
        select(
            Sprint.id,
            Sprint.name,
            Sprint.start_date,
            func.count(Story.id),
            func.coalesce(func.sum(Story.points), 0),
            func.coalesce(
                func.sum(case((Story.status == StoryStatus.done, Story.points), else_=0)),
                0,
            ),
        )
        .outerjoin(Story, Story.sprint_id == Sprint.id)
        .where(Sprint.project_id == project_id, Sprint.start_date <= date.today())
        .group_by(Sprint.id)
        .order_by(Sprint.start_date.desc())
        .limit(20)
    ).all()

    return {
        "project_id": project.id,
        "project_name": project.name,
        "total_stories": totals[0],
        "planned_points": totals[1],
        "completed_points": totals[2],
        "assigned_stories": totals[3],
        "statuses": [
            {"label": status.value, "count": count} for status, count in statuses
        ],
        "priorities": [
            {"label": priority.value, "count": count} for priority, count in priorities
        ],
        "recent_sprints": [
            {
                "id": sprint_id,
                "name": name,
                "start_date": start_date,
                "story_count": story_count,
                "planned_points": planned_points,
                "completed_points": completed_points,
            }
            for sprint_id, name, start_date, story_count, planned_points, completed_points
            in recent_sprints
        ],
    }


@router.post("/projects/{project_id}/sprints", response_model=SprintResponse, status_code=201, dependencies=[Depends(require_admin)])
def create_sprint(project_id: UUID, payload: SprintCreate, db: Session = Depends(get_db)) -> Sprint:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    if payload.start_date > payload.end_date:
        raise HTTPException(status_code=422, detail="Sprint end date must be on or after the start date")
    sprint = Sprint(
        project_id=project_id,
        name=payload.name,
        start_date=payload.start_date,
        end_date=payload.end_date,
        capacity_points=payload.capacity_points,
        goal=payload.goal,
        review_notes=payload.review_notes,
        retrospective_notes=payload.retrospective_notes,
    )
    db.add(sprint)
    db.commit()
    db.refresh(sprint)
    invalidate_cache("orbit:sprints:current")
    return sprint


@router.get("/sprints/{sprint_id}", response_model=SprintResponse)
def get_sprint(sprint_id: UUID, db: Session = Depends(get_db)) -> Sprint:
    sprint = db.scalar(
        select(Sprint)
        .options(
            joinedload(Sprint.project),
            joinedload(Sprint.stories).joinedload(Story.assignee),
            joinedload(Sprint.impediments),
            joinedload(Sprint.team_members),
        )
        .where(Sprint.id == sprint_id)
    )
    if not sprint:
        raise HTTPException(status_code=404, detail="Sprint not found")
    return sprint


@router.put("/sprints/{sprint_id}", response_model=SprintResponse, dependencies=[Depends(require_admin)])
def update_sprint(sprint_id: UUID, payload: SprintUpdate, db: Session = Depends(get_db)) -> Sprint:
    sprint = db.get(Sprint, sprint_id)
    if not sprint:
        raise HTTPException(status_code=404, detail="Sprint not found")
    data = payload.model_dump(exclude_unset=True)
    if "start_date" in data or "end_date" in data:
        start_date = data.get("start_date", sprint.start_date)
        end_date = data.get("end_date", sprint.end_date)
        if start_date > end_date:
            raise HTTPException(status_code=422, detail="Sprint end date must be on or after the start date")
    for field, value in data.items():
        setattr(sprint, field, value)
    db.commit()
    db.refresh(sprint)
    invalidate_cache("orbit:sprints:current")
    return sprint


@router.delete("/sprints/{sprint_id}", status_code=204, dependencies=[Depends(require_admin)])
def delete_sprint(sprint_id: UUID, db: Session = Depends(get_db)) -> None:
    sprint = db.get(Sprint, sprint_id)
    if not sprint:
        raise HTTPException(status_code=404, detail="Sprint not found")
    db.delete(sprint)
    db.commit()
    invalidate_cache("orbit:sprints:current", "orbit:stories")


@router.post("/sprints/{sprint_id}/impediments", response_model=ImpedimentResponse, status_code=201, dependencies=[Depends(require_admin)])
def create_impediment(
    sprint_id: UUID,
    payload: ImpedimentCreate,
    db: Session = Depends(get_db),
) -> Impediment:
    if not db.get(Sprint, sprint_id):
        raise HTTPException(status_code=404, detail="Sprint not found")
    impediment = Impediment(
        sprint_id=sprint_id,
        title=payload.title,
        description=payload.description,
    )
    db.add(impediment)
    db.commit()
    db.refresh(impediment)
    return impediment


@router.put("/impediments/{impediment_id}", response_model=ImpedimentResponse, dependencies=[Depends(require_admin)])
def update_impediment(
    impediment_id: UUID,
    payload: ImpedimentUpdate,
    db: Session = Depends(get_db),
) -> Impediment:
    impediment = db.get(Impediment, impediment_id)
    if not impediment:
        raise HTTPException(status_code=404, detail="Impediment not found")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(impediment, field, value)
    db.commit()
    db.refresh(impediment)
    return impediment


@router.delete("/impediments/{impediment_id}", status_code=204, dependencies=[Depends(require_admin)])
def delete_impediment(impediment_id: UUID, db: Session = Depends(get_db)) -> None:
    impediment = db.get(Impediment, impediment_id)
    if not impediment:
        raise HTTPException(status_code=404, detail="Impediment not found")
    db.delete(impediment)
    db.commit()


@router.put("/sprints/{sprint_id}/resources", response_model=SprintResponse, dependencies=[Depends(require_admin)])
def assign_sprint_resources(
    sprint_id: UUID,
    payload: SprintResourceAssignment,
    db: Session = Depends(get_db),
) -> Sprint:
    sprint = db.scalar(
        select(Sprint)
        .options(
            joinedload(Sprint.project),
            joinedload(Sprint.stories).joinedload(Story.assignee),
            joinedload(Sprint.impediments),
            joinedload(Sprint.team_members),
        )
        .where(Sprint.id == sprint_id)
    )
    if not sprint:
        raise HTTPException(status_code=404, detail="Sprint not found")
    member_ids = set(payload.member_ids)
    members = list(
        db.scalars(
            select(TeamMember)
            .join(Team)
            .where(Team.project_id == sprint.project_id, TeamMember.id.in_(member_ids))
        )
    ) if member_ids else []
    if len(members) != len(member_ids):
        raise HTTPException(status_code=422, detail="Sprint resources must belong to the sprint's project")
    sprint.team_members = members
    for story in sprint.stories:
        if story.assigned_member_id and story.assigned_member_id not in member_ids:
            story.assigned_member_id = None
    db.commit()
    db.refresh(sprint)
    invalidate_cache("orbit:sprints:current")
    return sprint


@router.post(
    "/sprints/{sprint_id}/resources/add",
    response_model=SprintResponse,
    status_code=201,
    dependencies=[Depends(require_admin)],
)
def add_sprint_resource(
    sprint_id: UUID,
    payload: SprintResourceAdd,
    db: Session = Depends(get_db),
) -> Sprint:
    sprint = db.scalar(
        select(Sprint)
        .options(
            joinedload(Sprint.project),
            joinedload(Sprint.stories).joinedload(Story.assignee),
            joinedload(Sprint.impediments),
            joinedload(Sprint.team_members),
        )
        .where(Sprint.id == sprint_id)
    )
    if not sprint:
        raise HTTPException(status_code=404, detail="Sprint not found")
    if payload.team_id:
        team = db.scalar(
            select(Team).where(
                Team.id == payload.team_id,
                Team.project_id == sprint.project_id,
            )
        )
        if not team:
            raise HTTPException(status_code=404, detail="Destination team not found for this sprint's project")
    else:
        team_name = payload.team_name or ""
        team = Team(
            project_id=sprint.project_id,
            name=team_name,
            short_name=team_name[:50],
        )
        db.add(team)
        db.flush()

    if payload.member_id:
        member = db.get(TeamMember, payload.member_id)
        if not member:
            raise HTTPException(status_code=404, detail="Workspace member not found")
        if member.status != MemberStatus.available:
            raise HTTPException(status_code=409, detail="Only available workspace members can be added")
        if any(assigned_member.id == member.id for assigned_member in sprint.team_members):
            raise HTTPException(status_code=409, detail="This member is already allocated to the sprint")
        assigned_story = db.scalar(
            select(Story.id)
            .where(
                Story.assigned_member_id == member.id,
                Story.project_id != sprint.project_id,
            )
            .limit(1)
        )
        assigned_sprint = db.scalar(
            select(Sprint.id)
            .join(Sprint.team_members)
            .where(
                TeamMember.id == member.id,
                Sprint.project_id != sprint.project_id,
            )
            .limit(1)
        )
        if assigned_story or assigned_sprint:
            raise HTTPException(
                status_code=409,
                detail="This member is assigned to another project's stories or sprints. Clear those assignments before moving them.",
            )
        member.team_id = team.id
    else:
        name = payload.name or ""
        initials = payload.initials or "".join(part[0] for part in name.split()[:2]).upper()[:5]
        member = TeamMember(
            team_id=team.id,
            name=name,
            role=payload.role or "",
            initials=initials,
            status=MemberStatus.available,
        )
        db.add(member)

    sprint.team_members.append(member)
    next_capacity = sprint.capacity_points + payload.capacity_points_to_add
    if next_capacity > 5000:
        raise HTTPException(status_code=422, detail="Sprint capacity cannot exceed 5000 points")
    sprint.capacity_points = next_capacity
    db.commit()
    db.refresh(sprint)
    invalidate_cache("orbit:teams", "orbit:sprints:current")
    return sprint


@router.get("/stories", response_model=list[StoryResponse])
def list_stories(db: Session = Depends(get_db)) -> list[Story]:
    cached = read_cache("orbit:stories")
    if cached is not None:
        return cached
    stories = list(
        db.scalars(
            select(Story)
            .options(joinedload(Story.assignee))
            .order_by(Story.key)
        ).all()
    )
    write_cache("orbit:stories", [StoryResponse.model_validate(story).model_dump(mode="json") for story in stories], 45)
    return stories


@router.get("/stories/{story_id}", response_model=StoryResponse)
def get_story(story_id: UUID, db: Session = Depends(get_db)) -> Story:
    story = db.get(Story, story_id)
    if not story:
        raise HTTPException(status_code=404, detail="Story not found")
    return story


@router.post("/stories", response_model=StoryResponse, status_code=201, dependencies=[Depends(require_admin)])
def create_story(payload: StoryCreate, db: Session = Depends(get_db)) -> Story:
    project = db.get(Project, payload.project_id) if payload.project_id else db.scalar(select(Project).where(Project.code == "NSP"))
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    if payload.sprint_id is not None:
        sprint = db.get(Sprint, payload.sprint_id)
        if not sprint:
            raise HTTPException(status_code=404, detail="Sprint not found")
        if sprint.project_id != project.id:
            raise HTTPException(status_code=400, detail="The sprint does not belong to the selected project")
    else:
        sprint = db.scalar(
            select(Sprint)
            .where(Sprint.project_id == project.id)
            .order_by(Sprint.start_date.desc())
        )
        if not sprint:
            raise HTTPException(status_code=404, detail="Sprint not found for the project")

    assignee = _sprint_member(db, sprint, payload.assigned_member_id) if payload.assigned_member_id else None
    story = Story(
        key=_next_story_key(db, project),
        project_id=project.id,
        sprint_id=sprint.id,
        title=payload.title,
        story_type=payload.story_type,
        priority=payload.priority,
        points=payload.points,
        owner_initials=assignee.initials if assignee else payload.owner_initials,
        assigned_member_id=assignee.id if assignee else None,
        acceptance_criteria=payload.acceptance_criteria,
    )
    db.add(story)
    db.commit()
    db.refresh(story)
    invalidate_cache("orbit:stories", "orbit:sprints:current")
    return story


@router.put("/stories/{story_id}", response_model=StoryResponse, dependencies=[Depends(require_admin)])
def update_story(story_id: UUID, payload: StoryUpdate, db: Session = Depends(get_db)) -> Story:
    story = db.get(Story, story_id)
    if not story:
        raise HTTPException(status_code=404, detail="Story not found")
    data = payload.model_dump(exclude_unset=True)
    if "sprint_id" in data:
        sprint_id = data.pop("sprint_id")
        sprint = db.get(Sprint, sprint_id) if sprint_id else None
        if sprint_id and (not sprint or sprint.project_id != story.project_id):
            raise HTTPException(status_code=422, detail="Story sprint must belong to the same project")
        story.sprint_id = sprint.id if sprint else None
        if not sprint:
            story.assigned_member_id = None
        elif story.assigned_member_id:
            is_sprint_member = db.scalar(
                select(TeamMember.id)
                .join(Team)
                .where(
                    TeamMember.id == story.assigned_member_id,
                    Team.project_id == story.project_id,
                    TeamMember.sprints.any(Sprint.id == sprint.id),
                )
            )
            if not is_sprint_member:
                story.assigned_member_id = None
    if "assigned_member_id" in data:
        assignee_id = data.pop("assigned_member_id")
        sprint = db.get(Sprint, story.sprint_id) if story.sprint_id else None
        assignee = _sprint_member(db, sprint, assignee_id) if assignee_id and sprint else None
        if assignee_id and not sprint:
            raise HTTPException(status_code=422, detail="Stories must belong to a sprint before they can be assigned")
        story.assigned_member_id = assignee.id if assignee else None
        if assignee:
            story.owner_initials = assignee.initials
    if "status" in data:
        story.done = data["status"] == StoryStatus.done
    for field, value in data.items():
        setattr(story, field, value)
    db.commit()
    db.refresh(story)
    invalidate_cache("orbit:stories", "orbit:sprints:current")
    return story


def _sprint_member(db: Session, sprint: Sprint, member_id: UUID) -> TeamMember:
    member = db.scalar(
        select(TeamMember)
        .join(Team)
        .where(
            TeamMember.id == member_id,
            Team.project_id == sprint.project_id,
            TeamMember.sprints.any(Sprint.id == sprint.id),
        )
    )
    if not member:
        raise HTTPException(status_code=422, detail="Assignee must be allocated to the story's sprint")
    return member


@router.delete("/stories/{story_id}", status_code=204, dependencies=[Depends(require_admin)])
def delete_story(story_id: UUID, db: Session = Depends(get_db)) -> None:
    story = db.get(Story, story_id)
    if not story:
        raise HTTPException(status_code=404, detail="Story not found")
    db.delete(story)
    db.commit()
    invalidate_cache("orbit:stories", "orbit:sprints:current")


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
    invalidate_cache("orbit:teams", "orbit:stories", "orbit:sprints:current")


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
    assigned_story = db.scalar(
        select(Story.id)
        .where(
            Story.assigned_member_id == member_id,
            Story.project_id != payload.project_id,
        )
        .limit(1)
    )
    if assigned_story:
        raise HTTPException(
            status_code=409,
            detail="Unassign this member from their current project's stories before moving them",
        )
    assigned_sprint = db.scalar(
        select(Sprint.id)
        .join(Sprint.team_members)
        .where(
            TeamMember.id == member_id,
            Sprint.project_id != payload.project_id,
        )
        .limit(1)
    )
    if assigned_sprint:
        raise HTTPException(
            status_code=409,
            detail="Remove this member from their current project's sprints before moving them",
        )
    member.team_id = team.id
    db.commit()
    db.refresh(team)
    invalidate_cache("orbit:teams")
    return team


@router.post("/rag/documents", response_model=dict[str, object], status_code=201, dependencies=[Depends(require_admin)])
def index_document(payload: KnowledgeDocumentCreate, db: Session = Depends(get_db)) -> dict[str, object]:
    project = db.get(Project, payload.project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    try:
        vectors, embedding_model = embed_texts(payload.chunks)
    except AIProviderError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    document = db.scalar(
        select(KnowledgeDocument).where(
            KnowledgeDocument.project_id == payload.project_id,
            KnowledgeDocument.content_hash == payload.content_hash,
        )
    )
    if document:
        document.source_type = payload.source_type
        document.title = payload.title
        document.source_uri = payload.source_uri
    else:
        document = KnowledgeDocument(project_id=payload.project_id, source_type=payload.source_type, title=payload.title, source_uri=payload.source_uri, content_hash=payload.content_hash)
    chunks = [
        KnowledgeChunk(chunk_index=index, content=chunk, embedding=vector, embedding_model=embedding_model)
        for index, (chunk, vector) in enumerate(zip(payload.chunks, vectors))
    ]
    if document.id is not None:
        replace_document_chunks(db, document, chunks)
    else:
        document.chunks = chunks
    db.add(document)
    db.commit()
    db.refresh(document)
    return {"id": str(document.id), "chunks": len(document.chunks), "status": "indexed"}


@router.post("/rag/query", response_model=RAGQueryResponse)
def rag_query(
    payload: RAGQueryRequest,
    db: Session = Depends(get_db),
    _: dict[str, str] = Depends(current_claims),
) -> RAGQueryResponse:
    try:
        finish_retrieval = timed("rag_retrievals")
        try:
            matches = retrieve_chunks(db, payload.question, str(payload.project_id) if payload.project_id else None)
        finally:
            finish_retrieval()
        increment("rag_matches" if matches else "rag_empty_matches")
        sources = [
            {"title": match.title, "source_uri": match.source_uri or "", "score": f"{match.score:.3f}", "excerpt": match.content[:500]}
            for match in matches
        ]
        answer = answer_question(payload.question, matches)
    except AIProviderError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    return RAGQueryResponse(status="complete", answer=answer, confidence="grounded" if matches else "unavailable", sources=sources, recommendations=[])


@router.post("/planning/from-document", response_model=RequirementPlanResponse, dependencies=[Depends(require_admin)])
async def plan_from_document(
    project_id: UUID = Form(...),
    due_date: date = Form(...),
    sprint_length_days: int = Form(..., ge=1, le=60),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    _: dict[str, str] = Depends(current_claims),
) -> RequirementPlanResponse:
    settings = get_settings()
    if not file.filename or not file.filename.lower().endswith(".docx"):
        raise HTTPException(status_code=415, detail="Upload a Microsoft Word .docx file.")
    content = await file.read(settings.max_requirement_file_bytes + 1)
    if len(content) > settings.max_requirement_file_bytes:
        raise HTTPException(status_code=413, detail="The document exceeds the 10 MB upload limit.")
    if not content.startswith(b"PK"):
        raise HTTPException(status_code=415, detail="The uploaded file is not a valid .docx document.")
    if not db.get(Project, project_id):
        raise HTTPException(status_code=404, detail="Project not found.")
    try:
        requirements = extract_docx_requirements(content)
    except (BadZipFile, PackageNotFoundError, XMLSyntaxError, ValueError) as error:
        raise HTTPException(status_code=400, detail="Could not read the Word document.") from error
    if len(requirements) < 30:
        raise HTTPException(status_code=422, detail="The document contains too little readable requirement text.")
    if len(requirements) > 100_000:
        raise HTTPException(status_code=413, detail="The extracted document text exceeds the 100,000 character limit.")
    if due_date <= date.today():
        raise HTTPException(status_code=422, detail="The target completion date must be in the future.")

    title = file.filename[:240]
    content_hash = hashlib.sha256(content).hexdigest()
    chunks = chunk_text(requirements)
    try:
        source_uri = await run_in_threadpool(
            store_requirement_file,
            content,
            settings.local_storage_dir,
            project_id,
            content_hash,
        )
        vectors, embedding_model = await run_in_threadpool(embed_texts, chunks)
        document = db.scalar(
            select(KnowledgeDocument).where(
                KnowledgeDocument.project_id == project_id,
                KnowledgeDocument.content_hash == content_hash,
            )
        )
        if document:
            document.title = title
            document.source_type = "business_requirements"
            document.source_uri = source_uri
        else:
            document = KnowledgeDocument(
                project_id=project_id,
                source_type="business_requirements",
                title=title,
                source_uri=source_uri,
                content_hash=content_hash,
            )
        document_chunks = [
            KnowledgeChunk(chunk_index=index, content=chunk, embedding=vector, embedding_model=embedding_model)
            for index, (chunk, vector) in enumerate(zip(chunks, vectors))
        ]
        if document.id is not None:
            replace_document_chunks(db, document, document_chunks)
        else:
            document.chunks = document_chunks
        db.add(document)
        db.commit()
        db.refresh(document)
        evidence = retrieve_chunks(db, requirements[:2000], str(project_id))
        team_roles = list(
            db.scalars(
                select(TeamMember.role)
                .join(Team)
                .where(Team.project_id == project_id)
                .distinct()
            )
        )
        stories = await run_in_threadpool(
            generate_stories,
            requirements,
            title,
            evidence,
            team_roles,
        )
        resource_plan = calculate_resource_plan(db, project_id, stories, due_date, sprint_length_days)
    except AIProviderError as error:
        db.rollback()
        raise HTTPException(status_code=503, detail=str(error)) from error
    except PlanningGenerationError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return RequirementPlanResponse(
        document_id=document.id,
        document_title=title,
        stories=stories,
        resource_plan=resource_plan,
    )


@router.post("/planning/stories", response_model=list[StoryResponse], status_code=201, dependencies=[Depends(require_admin)])
def save_planned_stories(
    payload: RequirementPlanSaveRequest,
    db: Session = Depends(get_db),
    _: dict[str, str] = Depends(current_claims),
) -> list[Story]:
    project = db.get(Project, payload.project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    members = list(
        db.scalars(
            select(TeamMember)
            .join(Team)
            .where(Team.project_id == payload.project_id)
            .order_by(TeamMember.name)
        )
    )
    stories = []
    assignments: dict[str, int] = {}
    for planned in payload.stories:
        role_key = _normalize_role(planned.suggested_role)
        role_matches = [
            member
            for member in members
            if role_key in _normalize_role(member.role) or _normalize_role(member.role) in role_key
        ]
        candidates = [member for member in role_matches if member.status.value == "Available"]
        if not candidates:
            candidates = [member for member in members if member.status.value == "Available"]
        if not candidates:
            candidates = role_matches or members
        if candidates:
            owner = min(candidates, key=lambda member: assignments.get(member.initials, 0))
            assignments[owner.initials] = assignments.get(owner.initials, 0) + 1
            owner_initials = owner.initials
        else:
            owner_initials = "UN"
        stories.append(
            Story(
                key=_next_story_key(db, project, offset=len(stories)),
                project_id=project.id,
                sprint_id=None,
                title=planned.title,
                story_type=planned.story_type,
                priority=planned.priority,
                points=planned.points,
                owner_initials=owner_initials,
                acceptance_criteria=planned.acceptance_criteria,
                ai_signal=f"AI suggested: {planned.suggested_role}",
            )
        )
    db.add_all(stories)
    db.commit()
    for story in stories:
        db.refresh(story)
    invalidate_cache("orbit:stories", "orbit:sprints:current")
    return stories


def _normalize_role(role: str) -> str:
    return " ".join(
        word for word in re.sub(r"[^a-z0-9 ]", " ", role.lower()).split()
        if word not in {"developer", "engineer", "senior", "junior"}
    )


def _next_story_key(db: Session, project: Project, offset: int = 0) -> str:
    existing = db.scalars(select(Story.key).where(Story.project_id == project.id)).all()
    highest = max(
        (
            int(match.group(1))
            for key in existing
            if (match := re.fullmatch(rf"{re.escape(project.code)}-(\d+)", key))
        ),
        default=0,
    )
    return f"{project.code}-{highest + offset + 1}"


@router.get("/tasks/{task_id}")
def task_status(task_id: str, _: dict[str, str] = Depends(current_claims)) -> dict[str, object]:
    try:
        from app.tasks import celery_app

        result = celery_app.AsyncResult(task_id)
        response: dict[str, object] = {"task_id": task_id, "status": result.status}
        if result.ready():
            response["result"] = result.result
        return response
    except Exception:
        return {"task_id": task_id, "status": "broker_unavailable", "result": None}
