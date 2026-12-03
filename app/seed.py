from datetime import date, timedelta
import hashlib
import re

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.auth import hash_password
from app.config import get_settings
from app.db import SessionLocal
from app.models import (
    KnowledgeChunk,
    KnowledgeDocument,
    MemberStatus,
    Priority,
    Project,
    Sprint,
    Story,
    StoryStatus,
    Team,
    TeamMember,
    User,
)
from app.rag import LOCAL_EMBEDDING_MODEL, chunk_text, local_embed_text

SPRINTS_PER_PROJECT = 20
STORIES_PER_SPRINT = 50
DEFAULT_SPRINT_GOAL = "Deliver the highest-value usable increment"

PROJECTS = (
    {
        "code": "NSP",
        "name": "Northstar platform",
        "description": "A focused workspace for the next generation of customer experiences.",
        "domain": "customer collaboration workspace",
        "goal": "Improve collaboration and make customer workflows easier to complete",
        "capabilities": (
            "workspace onboarding",
            "team invitations",
            "project search",
            "sprint planning",
            "story collaboration",
            "activity notifications",
            "dashboard reporting",
            "accessibility settings",
            "role management",
            "workflow automation",
        ),
    },
    {
        "code": "ATC",
        "name": "Atlas Commerce",
        "description": "A digital commerce platform for product discovery, orders, and customer retention.",
        "domain": "digital commerce platform",
        "goal": "Make product discovery and order completion more reliable",
        "capabilities": (
            "product discovery",
            "catalog management",
            "saved shopping lists",
            "checkout validation",
            "order tracking",
            "returns processing",
            "promotion rules",
            "inventory visibility",
            "customer profiles",
            "sales reporting",
        ),
    },
    {
        "code": "PAN",
        "name": "Pulse Analytics",
        "description": "An analytics workspace for trusted metrics, dashboards, and scheduled reporting.",
        "domain": "business analytics workspace",
        "goal": "Increase confidence in metrics and reduce time to insight",
        "capabilities": (
            "event collection",
            "metric definitions",
            "dashboard filters",
            "scheduled reports",
            "data exports",
            "anomaly alerts",
            "workspace sharing",
            "data freshness",
            "access controls",
            "usage analytics",
        ),
    },
    {
        "code": "BSP",
        "name": "Beacon Support",
        "description": "A customer support platform for case routing, service knowledge, and response quality.",
        "domain": "customer support platform",
        "goal": "Help support teams resolve customer cases faster and consistently",
        "capabilities": (
            "case intake",
            "queue routing",
            "response templates",
            "service knowledge",
            "customer history",
            "escalation rules",
            "agent availability",
            "service-level alerts",
            "feedback collection",
            "support reporting",
        ),
    },
    {
        "code": "RLY",
        "name": "Relay Logistics",
        "description": "A logistics coordination system for shipments, delivery events, and exception handling.",
        "domain": "logistics coordination system",
        "goal": "Improve shipment visibility and respond quickly to delivery exceptions",
        "capabilities": (
            "shipment booking",
            "route planning",
            "delivery tracking",
            "fleet availability",
            "warehouse handoff",
            "proof of delivery",
            "exception alerts",
            "carrier integrations",
            "delivery estimates",
            "operations reporting",
        ),
    },
    {
        "code": "HLC",
        "name": "Haven Health",
        "description": "A healthcare coordination product for appointments, care teams, and patient communication.",
        "domain": "healthcare coordination product",
        "goal": "Make care coordination clear, accessible, and dependable",
        "capabilities": (
            "appointment booking",
            "care team access",
            "patient reminders",
            "visit preparation",
            "care plan updates",
            "referral tracking",
            "secure messaging",
            "accessibility support",
            "consent management",
            "clinic reporting",
        ),
    },
    {
        "code": "FIN",
        "name": "Summit Finance",
        "description": "A personal finance application for account visibility, budgeting, and secure payments.",
        "domain": "personal finance application",
        "goal": "Give customers a secure and understandable view of their finances",
        "capabilities": (
            "account aggregation",
            "transaction search",
            "budget categories",
            "spending insights",
            "bill reminders",
            "payment approvals",
            "identity verification",
            "fraud alerts",
            "statement exports",
            "financial summaries",
        ),
    },
    {
        "code": "EDU",
        "name": "Canvas Learning",
        "description": "A learning platform for course delivery, learner progress, and instructor workflows.",
        "domain": "digital learning platform",
        "goal": "Make course participation and learner progress easier to understand",
        "capabilities": (
            "course enrollment",
            "lesson navigation",
            "assignment submission",
            "instructor feedback",
            "learner progress",
            "course announcements",
            "learning resources",
            "assessment results",
            "accessibility options",
            "classroom reporting",
        ),
    },
    {
        "code": "DEV",
        "name": "Forge Developer Platform",
        "description": "A developer platform for service ownership, build workflows, and operational insights.",
        "domain": "developer platform",
        "goal": "Reduce friction in building, releasing, and operating services",
        "capabilities": (
            "service catalog",
            "build pipelines",
            "deployment approvals",
            "environment setup",
            "secret rotation",
            "release tracking",
            "incident handoff",
            "dependency insights",
            "developer access",
            "platform reporting",
        ),
    },
    {
        "code": "GRN",
        "name": "Terra Sustainability",
        "description": "A sustainability reporting product for emissions data, targets, and supplier evidence.",
        "domain": "sustainability reporting product",
        "goal": "Make environmental data easier to verify and act on",
        "capabilities": (
            "emissions capture",
            "supplier submissions",
            "evidence review",
            "reporting periods",
            "reduction targets",
            "energy tracking",
            "waste metrics",
            "data validation",
            "audit history",
            "sustainability reports",
        ),
    },
)

STORY_ACTIONS = ("Improve", "Add", "Automate", "Harden", "Streamline")
STORY_CONTEXTS = (
    "for administrators",
    "for mobile users",
    "with clear validation",
    "with audit history",
    "for shared workspaces",
    "with keyboard support",
    "for high-volume workflows",
    "with role-based access",
    "for first-time users",
    "with useful reporting",
)
STORY_TYPES = ("Feature", "Improvement", "Bug", "Accessibility", "Technical debt")
STORY_POINTS = (1, 2, 3, 5, 8, 13)
STORY_STATUSES = (
    StoryStatus.done,
    StoryStatus.done,
    StoryStatus.done,
    StoryStatus.review,
    StoryStatus.progress,
    StoryStatus.todo,
)


def _create_initial_project(db: Session) -> None:
    project = Project(
        code="NSP",
        name="Northstar platform",
        description="A focused workspace for the next generation of customer experiences.",
    )
    sprint = Sprint(
        name="Sprint 24",
        start_date=date(2026, 9, 2),
        end_date=date(2026, 9, 15),
        capacity_points=42,
        project=project,
    )
    db.add(project)
    db.flush()
    teams = [
        (
            "Frontend Development",
            "Frontend",
            [
                ("Aarav Mehta", "Senior Frontend Developer", "AM", MemberStatus.available),
                ("Riya Kapoor", "Frontend Developer", "RK", MemberStatus.sprint),
            ],
        ),
        (
            "Backend Development",
            "Backend",
            [
                ("Sahil Lal", "Backend Developer", "SL", MemberStatus.available),
                ("Neha Joshi", "API Engineer", "NJ", MemberStatus.sprint),
            ],
        ),
        (
            "DevOps",
            "DevOps",
            [
                ("Jayant Nair", "DevOps Engineer", "JN", MemberStatus.available),
                ("Vikram Singh", "Platform Engineer", "VS", MemberStatus.sprint),
            ],
        ),
        (
            "AI / ML",
            "AI / ML",
            [
                ("Meera Shah", "Machine Learning Engineer", "MS", MemberStatus.available),
                ("Omar Khan", "AI Research Engineer", "OK", MemberStatus.sprint),
            ],
        ),
    ]
    for name, short_name, members in teams:
        db.add(
            Team(
                name=name,
                short_name=short_name,
                project=project,
                members=[
                    TeamMember(name=member_name, role=role, initials=initials, status=status)
                    for member_name, role, initials, status in members
                ],
            )
        )
    stories = [
        ("NSP-241", "Improve first-run workspace setup", "Feature", Priority.high, 8, StoryStatus.progress, "AM", "Strong fit"),
        ("NSP-238", "Add keyboard navigation to boards", "Accessibility", Priority.medium, 5, StoryStatus.review, "RK", "Strong fit"),
        ("NSP-245", "Create weekly digest preferences", "Feature", Priority.medium, 3, StoryStatus.todo, "SL", "Consider"),
        ("NSP-229", "Audit empty states across products", "Design", Priority.low, 3, StoryStatus.todo, "JN", "Consider"),
    ]
    db.add_all(
        [
            Story(
                key=key,
                title=title,
                story_type=story_type,
                priority=priority,
                points=points,
                status=status,
                owner_initials=owner,
                ai_signal=signal,
                project_id=project.id,
                sprint=sprint,
            )
            for key, title, story_type, priority, points, status, owner, signal in stories
        ]
    )
    db.commit()


def _ensure_project_team(db: Session, project: Project) -> None:
    team = db.scalar(select(Team).where(Team.project_id == project.id))
    if team:
        return
    db.add(
        Team(
            name="Product Engineering",
            short_name="Product",
            project_id=project.id,
            members=[
                TeamMember(name="Alex Morgan", role="Product Engineer", initials="AM", status=MemberStatus.available),
                TeamMember(name="Taylor Kim", role="Quality Engineer", initials="TK", status=MemberStatus.sprint),
                TeamMember(name="Jordan Lee", role="Product Designer", initials="JL", status=MemberStatus.available),
                TeamMember(name="Casey Patel", role="Platform Engineer", initials="CP", status=MemberStatus.sprint),
            ],
        )
    )
    db.flush()


def _sprint_plan(project: Project) -> tuple[list[str], date]:
    if project.code == "NSP":
        return [f"Sprint {number}" for number in range(5, 25)], date(2026, 9, 2)
    last_start = date.today() - timedelta(days=13)
    first_start = last_start - timedelta(days=14 * (SPRINTS_PER_PROJECT - 1))
    return (
        [f"Sprint {number:02}" for number in range(1, SPRINTS_PER_PROJECT + 1)],
        first_start,
    )


def _story_key(project_code: str, used_keys: set[str], next_number: int) -> tuple[str, int]:
    while True:
        next_number += 1
        key = f"{project_code}-{next_number}"
        if key not in used_keys:
            used_keys.add(key)
            return key, next_number


def _story_for(
    project: Project,
    profile: dict[str, object],
    sprint: Sprint,
    sprint_index: int,
    story_index: int,
    key: str,
    owner_initials: list[str],
) -> Story:
    capabilities = profile["capabilities"]
    capability = capabilities[story_index // len(STORY_CONTEXTS)]
    context = STORY_CONTEXTS[story_index % len(STORY_CONTEXTS)]
    action = STORY_ACTIONS[(story_index + sprint_index) % len(STORY_ACTIONS)]
    title = f"{action} {capability} {context} ({sprint.name})"
    status = STORY_STATUSES[(story_index + sprint_index) % len(STORY_STATUSES)]
    acceptance_criteria = (
        f"Given a user of the {profile['domain']}, when they {action.lower()} {capability} "
        f"{context}, then the result is available in the {project.name} workspace. "
        "The change must include automated coverage and meet the project's accessibility "
        "and reliability standards."
    )
    return Story(
        project_id=project.id,
        sprint_id=sprint.id,
        key=key,
        title=title,
        story_type=STORY_TYPES[(story_index + sprint_index) % len(STORY_TYPES)],
        priority=(Priority.high, Priority.medium, Priority.low)[(story_index + sprint_index) % 3],
        points=STORY_POINTS[(story_index + sprint_index) % len(STORY_POINTS)],
        status=status,
        owner_initials=owner_initials[story_index % len(owner_initials)],
        ai_signal=("Strong fit", "Consider", "Needs review")[(story_index + sprint_index) % 3],
        acceptance_criteria=acceptance_criteria,
        done=status == StoryStatus.done,
    )


def _sprint_document_content(
    project: Project,
    sprint: Sprint,
    stories: list[Story],
    team_members: list[TeamMember],
) -> str:
    status_counts = {
        status.value: sum(story.status == status for story in stories)
        for status in StoryStatus
    }
    member_summary = ", ".join(
        f"{member.name} ({member.role}, {member.initials})" for member in team_members
    )
    story_details = "\n".join(
        (
            f"- {story.key}: {story.title}; priority {story.priority.value}; "
            f"{story.points} points; status {story.status.value}. "
            f"Acceptance criteria: {story.acceptance_criteria or 'To be refined by the team.'}"
        )
        for story in stories
    )
    return (
        "Synthetic demonstration project knowledge. These planning, review, and story details "
        "were generated for local development and are not records of real customer activity.\n"
        f"Project: {project.name} ({project.code}). {project.description}\n"
        f"Sprint: {sprint.name}, {sprint.start_date.isoformat()} through {sprint.end_date.isoformat()}.\n"
        f"Sprint goal: {sprint.goal}\n"
        f"Capacity: {sprint.capacity_points} story points.\n"
        f"Review notes: {sprint.review_notes or 'The team reviewed the increment and recorded follow-up work in the sprint backlog.'}\n"
        f"Retrospective notes: {sprint.retrospective_notes or 'The team will keep work visible, validate changes early, and improve automated coverage.'}\n"
        f"Team: {member_summary or 'No team roster has been added.'}\n"
        f"Story status totals: {status_counts}.\n"
        "Stories and acceptance criteria:\n"
        f"{story_details}"
    )


def _index_sprint_document(
    db: Session,
    project: Project,
    sprint: Sprint,
    stories: list[Story],
    team_members: list[TeamMember],
) -> bool:
    content = _sprint_document_content(project, sprint, stories, team_members)
    content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
    slug = re.sub(r"[^a-z0-9]+", "-", sprint.name.lower()).strip("-")
    source_uri = f"seed://{project.code}/{slug}"
    existing_documents = list(
        db.scalars(
            select(KnowledgeDocument)
            .where(
                KnowledgeDocument.project_id == project.id,
                KnowledgeDocument.source_uri == source_uri,
            )
            .order_by(KnowledgeDocument.id)
        )
    )
    document = next(
        (
            candidate
            for candidate in existing_documents
            if candidate.content_hash == content_hash
        ),
        existing_documents[0] if existing_documents else None,
    )
    for duplicate in existing_documents:
        if duplicate is not document:
            db.delete(duplicate)
    if document and document.content_hash == content_hash:
        return False
    if not document:
        document = KnowledgeDocument(project_id=project.id)
    else:
        db.execute(
            delete(KnowledgeChunk)
            .where(KnowledgeChunk.document_id == document.id)
            .execution_options(synchronize_session=False)
        )
        db.expire(document, ["chunks"])
    document.source_type = "synthetic_sprint_summary"
    document.title = f"{project.name} - {sprint.name} planning and stories"
    document.source_uri = source_uri
    document.content_hash = content_hash
    document.chunks = [
        KnowledgeChunk(
            chunk_index=index,
            content=part,
            embedding=local_embed_text(part),
            embedding_model=LOCAL_EMBEDDING_MODEL,
        )
        for index, part in enumerate(chunk_text(content))
    ]
    db.add(document)
    return True


def _seed_project(db: Session, profile: dict[str, object]) -> tuple[int, int]:
    project = db.scalar(select(Project).where(Project.code == profile["code"]))
    if not project:
        project = Project(
            code=profile["code"],
            name=profile["name"],
            description=profile["description"],
        )
        db.add(project)
        db.flush()

    _ensure_project_team(db, project)
    planned_sprint_names, base_start = _sprint_plan(project)
    sprint_map = {
        sprint.name: sprint
        for sprint in db.scalars(select(Sprint).where(Sprint.project_id == project.id)).all()
    }
    for index, sprint_name in enumerate(planned_sprint_names):
        sprint = sprint_map.get(sprint_name)
        start_date = base_start + timedelta(days=14 * index)
        if not sprint:
            sprint = Sprint(
                project_id=project.id,
                name=sprint_name,
                start_date=start_date,
                end_date=start_date + timedelta(days=13),
                capacity_points=42,
                goal=f"{profile['goal']} (iteration {index + 1})",
            )
            db.add(sprint)
            sprint_map[sprint_name] = sprint
    db.flush()

    team_members = list(
        db.scalars(
            select(TeamMember)
            .join(Team)
            .where(Team.project_id == project.id)
            .order_by(TeamMember.initials)
        ).all()
    )
    owner_initials = [member.initials for member in team_members] or ["SM"]
    used_keys = set(
        db.scalars(select(Story.key).where(Story.project_id == project.id)).all()
    )
    numeric_keys = [
        int(match.group(1))
        for key in used_keys
        if (match := re.fullmatch(rf"{re.escape(project.code)}-(\d+)", key))
    ]
    next_number = max(numeric_keys, default=0)

    created_stories = 0
    created_documents = 0
    ordered_sprints = [
        sprint_map[name]
        for name in planned_sprint_names
    ]
    for sprint_index, sprint in enumerate(ordered_sprints):
        if sprint.goal == DEFAULT_SPRINT_GOAL:
            sprint.goal = f"{profile['goal']} (iteration {sprint_index + 1})"
        if not sprint.review_notes:
            sprint.review_notes = (
                f"The team reviewed progress on {profile['domain']} workflows, "
                "validated the sprint increment, and recorded follow-up stories."
            )
        if not sprint.retrospective_notes:
            sprint.retrospective_notes = (
                "Keep work small and visible, involve quality review early, and "
                "improve automated coverage for critical workflows."
            )
        existing_stories = list(
            db.scalars(
                select(Story)
                .where(Story.sprint_id == sprint.id)
                .order_by(Story.key)
            ).all()
        )
        missing_count = max(0, STORIES_PER_SPRINT - len(existing_stories))
        added_stories = []
        for story_index in range(missing_count):
            key, next_number = _story_key(project.code, used_keys, next_number)
            added_stories.append(
                _story_for(
                    project,
                    profile,
                    sprint,
                    sprint_index,
                    story_index,
                    key,
                    owner_initials,
                )
            )
        if added_stories:
            db.add_all(added_stories)
            db.flush()
            created_stories += len(added_stories)
        sprint_stories = existing_stories + added_stories
        if _index_sprint_document(db, project, sprint, sprint_stories, team_members):
            created_documents += 1

    db.commit()
    return created_stories, created_documents


def seed_database(db: Session) -> None:
    if get_settings().app_env.lower() == "production":
        raise RuntimeError("Demo seed data and fixed development accounts are disabled in production.")
    tester = db.scalar(select(User).where(User.username == "tester"))
    suraj = db.scalar(select(User).where(User.username == "suraj"))
    if not tester:
        db.add(User(username="tester", password_hash=hash_password("tester123"), display_name="Sprint Tester", role="Tester"))
    if not suraj:
        db.add(User(username="suraj", password_hash=hash_password("1234"), display_name="Suraj Maurya", role="Admin"))
    elif suraj.role != "Admin":
        suraj.role = "Admin"
        suraj.display_name = "Suraj Maurya"
        suraj.password_hash = hash_password("1234")
    db.commit()

    if not db.scalar(select(Project.id).where(Project.code == "NSP")):
        _create_initial_project(db)

    total_stories = 0
    total_documents = 0
    for profile in PROJECTS:
        stories_added, documents_added = _seed_project(db, profile)
        total_stories += stories_added
        total_documents += documents_added
    print(
        f"Seeded {len(PROJECTS)} projects with up to {SPRINTS_PER_PROJECT} sprints "
        f"and {STORIES_PER_SPRINT} stories per sprint. Added {total_stories} stories "
        f"and indexed {total_documents} sprint knowledge documents."
    )


if __name__ == "__main__":
    with SessionLocal() as db:
        seed_database(db)
