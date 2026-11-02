import json
import math
from datetime import date, timedelta
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.ai_provider import AIProviderError, complete_chat
from app.models import MemberStatus, Priority, Project, Sprint, Team, TeamMember
from app.rag import RetrievalMatch
from app.schemas import PlannedStory, ResourcePlan, ResourceRolePlan, SprintAllocation


class PlanningGenerationError(RuntimeError):
    pass


def answer_question(question: str, evidence: list[RetrievalMatch]) -> str:
    if not evidence:
        return "I could not find indexed project evidence to answer this. Upload or index relevant project documents first."
    context = "\n\n".join(
        f"[S{index}] {match.title}\n{match.content}"
        for index, match in enumerate(evidence, start=1)
    )
    return complete_chat(
        [
            {
                "role": "system",
                "content": (
                    "Answer the user's Agile planning question using only the supplied "
                    "project evidence. Cite each factual claim with source markers such "
                    "as [S1]. If evidence is insufficient, say what is missing. Do not "
                    "invent project facts or recommendations unsupported by the sources."
                ),
            },
            {
                "role": "user",
                "content": f"Question:\n{question}\n\nProject evidence:\n{context}",
            },
        ]
    )


def generate_stories(
    requirements: str,
    title: str,
    evidence: list[RetrievalMatch],
    available_roles: list[str] | None = None,
) -> list[PlannedStory]:
    context = "\n\n".join(
        f"[{index}] {match.title}: {match.content}"
        for index, match in enumerate(evidence, start=1)
    )
    role_instruction = (
        f"Use only these existing team roles for suggested_role: {', '.join(available_roles)}."
        if available_roles
        else "Use the most suitable practical delivery role for suggested_role."
    )
    prompt = (
        "Convert the business requirements into a practical, non-duplicated Agile "
        "backlog. Return a JSON object with a 'stories' array. Each story must have "
        "title, story_type, priority (High, Medium, or Low), points (1, 2, 3, 5, 8, "
        "or 13), acceptance_criteria (concise testable criteria), and suggested_role. "
        f"{role_instruction} "
        "Split work so each story is independently reviewable; do not invent scope "
        "unsupported by the requirements. Estimate conservatively. Return 1 to 50 stories."
    )
    try:
        content = complete_chat(
            [
                {"role": "system", "content": prompt},
                {
                    "role": "user",
                    "content": (
                        f"Document: {title}\n\nBusiness requirements:\n{requirements[:40000]}"
                        f"\n\nRelevant project evidence:\n{context or 'No previous indexed evidence.'}"
                    ),
                },
            ],
            json_mode=True,
        )
        raw = json.loads(content)
        stories = raw["stories"]
        if not isinstance(stories, list) or not stories:
            raise ValueError("stories must be a non-empty list")
        return [PlannedStory.model_validate(story) for story in stories[:50]]
    except AIProviderError:
        raise
    except (json.JSONDecodeError, KeyError, TypeError, ValueError, ValidationError) as error:
        raise PlanningGenerationError(f"Could not generate a valid story plan: {error}") from error


def _role_key(value: str) -> str:
    return " ".join(word for word in value.lower().split() if word not in {"developer", "engineer", "senior", "junior"})


def _allocate_sprints(
    stories: list[PlannedStory],
    capacity: int,
    sprint_length_days: int,
    start_date: date,
) -> list[SprintAllocation]:
    if capacity <= 0 or not stories:
        return []
    priority_order = {Priority.high: 0, Priority.medium: 1, Priority.low: 2}
    pending = sorted(
        stories,
        key=lambda story: (
            priority_order.get(story.priority, 1),
            story.points,
            story.title,
        ),
    )
    schedule = []
    while pending:
        remaining_capacity = capacity
        assigned = []
        deferred = []
        for story in pending:
            if story.points <= remaining_capacity:
                assigned.append(story)
                remaining_capacity -= story.points
            else:
                deferred.append(story)
        if not assigned:
            assigned.append(pending[0])
            deferred = pending[1:]
        sprint_number = len(schedule) + 1
        sprint_start = start_date + timedelta(days=(sprint_number - 1) * sprint_length_days)
        planned_points = sum(story.points for story in assigned)
        schedule.append(
            SprintAllocation(
                sprint_number=sprint_number,
                start_date=sprint_start,
                end_date=sprint_start + timedelta(days=sprint_length_days - 1),
                planned_points=planned_points,
                capacity_points=capacity,
                capacity_exceeded=planned_points > capacity,
                story_titles=[story.title for story in assigned],
            )
        )
        pending = deferred
    return schedule


def calculate_resource_plan(
    db: Session,
    project_id: UUID,
    stories: list[PlannedStory],
    due_date: date,
    sprint_length_days: int,
    today: date | None = None,
) -> ResourcePlan:
    current_date = today or date.today()
    days_until_due = (due_date - current_date).days
    if days_until_due < 1:
        raise ValueError("The target completion date must be in the future.")

    project = db.get(Project, project_id)
    if not project:
        raise ValueError("Project not found.")
    teams = list(
        db.scalars(
            select(Team)
            .where(Team.project_id == project_id)
            .options(joinedload(Team.members))
        ).unique()
    )
    members = [member for team in teams for member in team.members]
    available_members = [member for member in members if member.status == MemberStatus.available]
    sprint = db.scalar(
        select(Sprint)
        .where(Sprint.project_id == project_id)
        .order_by(Sprint.start_date.desc())
    )
    team_capacity = sprint.capacity_points if sprint and sprint.capacity_points > 0 else max(3, len(members) * 3)
    points_per_person = max(1, team_capacity // max(1, len(members)))
    total_points = sum(story.points for story in stories)
    available_resources = len(available_members)
    available_capacity_per_sprint = available_resources * points_per_person
    schedule = _allocate_sprints(
        stories,
        available_capacity_per_sprint,
        sprint_length_days,
        current_date,
    )
    sprints_needed = len(schedule)
    sprints_until_due = max(1, days_until_due // sprint_length_days)
    minimum_resources_for_scope = math.ceil(total_points / (points_per_person * sprints_until_due))
    largest_story = max((story.points for story in stories), default=0)
    minimum_resources_for_largest_story = math.ceil(largest_story / points_per_person)
    required_resources = max(minimum_resources_for_scope, minimum_resources_for_largest_story)

    role_story_points: dict[str, int] = {}
    for story in stories:
        role_story_points[story.suggested_role] = role_story_points.get(story.suggested_role, 0) + story.points
    role_plans = []
    for role, points in role_story_points.items():
        role_key = _role_key(role)
        role_stories = [story for story in stories if story.suggested_role == role]
        matching = [
            member
            for member in members
            if role_key in _role_key(member.role) or _role_key(member.role) in role_key
        ]
        available_matching = [member for member in matching if member.status == MemberStatus.available]
        role_required = max(
            math.ceil(points / (points_per_person * sprints_until_due)),
            math.ceil(max(story.points for story in role_stories) / points_per_person),
        )
        role_plans.append(
            ResourceRolePlan(
                role=role,
                required=role_required,
                available=len(available_matching),
                additional=max(0, role_required - len(available_matching)),
            )
        )

    return ResourcePlan(
        due_date=due_date,
        expected_completion_date=(
            current_date + timedelta(days=sprints_needed * sprint_length_days)
            if sprints_needed
            else None
        ),
        total_story_points=total_points,
        sprint_length_days=sprint_length_days,
        sprints_needed=sprints_needed,
        sprints_until_due=sprints_until_due,
        available_resources=available_resources,
        required_resources=required_resources,
        additional_resources=max(0, required_resources - available_resources),
        team_capacity_points_per_sprint=team_capacity,
        feasible_by_due_date=required_resources <= available_resources and sprints_needed <= sprints_until_due,
        by_role=role_plans,
        sprint_schedule=schedule,
    )
