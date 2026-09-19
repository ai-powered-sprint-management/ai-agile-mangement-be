from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import hash_password
from app.db import SessionLocal
from app.models import MemberStatus, Priority, Project, Sprint, Story, StoryStatus, Team, TeamMember, User


def seed_database(db: Session) -> None:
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
    if not tester or not suraj or suraj.role == "Admin":
        db.commit()
    if db.scalar(select(Project).where(Project.code == "NSP")):
        return
    project = Project(code="NSP", name="Northstar platform", description="A focused workspace for the next generation of customer experiences.")
    sprint = Sprint(name="Sprint 24", start_date=date(2026, 9, 2), end_date=date(2026, 9, 15), capacity_points=42, project=project)
    db.add(project)
    db.flush()
    teams = [
        ("Frontend Development", "Frontend", [("Aarav Mehta", "Senior Frontend Developer", "AM", MemberStatus.available), ("Riya Kapoor", "Frontend Developer", "RK", MemberStatus.sprint)]),
        ("Backend Development", "Backend", [("Sahil Lal", "Backend Developer", "SL", MemberStatus.available), ("Neha Joshi", "API Engineer", "NJ", MemberStatus.sprint)]),
        ("DevOps", "DevOps", [("Jayant Nair", "DevOps Engineer", "JN", MemberStatus.available), ("Vikram Singh", "Platform Engineer", "VS", MemberStatus.sprint)]),
        ("AI / ML", "AI / ML", [("Meera Shah", "Machine Learning Engineer", "MS", MemberStatus.available), ("Omar Khan", "AI Research Engineer", "OK", MemberStatus.sprint)]),
    ]
    for name, short_name, members in teams:
        team = Team(name=name, short_name=short_name, project=project)
        team.members = [TeamMember(name=member_name, role=role, initials=initials, status=status) for member_name, role, initials, status in members]
        db.add(team)
    stories = [
        ("NSP-241", "Improve first-run workspace setup", "Feature", Priority.high, 8, StoryStatus.progress, "AM", "Strong fit"),
        ("NSP-238", "Add keyboard navigation to boards", "Accessibility", Priority.medium, 5, StoryStatus.review, "RK", "Strong fit"),
        ("NSP-245", "Create weekly digest preferences", "Feature", Priority.medium, 3, StoryStatus.todo, "SL", "Consider"),
        ("NSP-229", "Audit empty states across products", "Design", Priority.low, 3, StoryStatus.todo, "JN", "Consider"),
    ]
    db.add_all([Story(key=key, title=title, story_type=story_type, priority=priority, points=points, status=status, owner_initials=owner, ai_signal=signal, project_id=project.id, sprint=sprint) for key, title, story_type, priority, points, status, owner, signal in stories])
    db.commit()


if __name__ == "__main__":
    with SessionLocal() as db:
        seed_database(db)
