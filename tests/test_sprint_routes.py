from datetime import date, timedelta
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.models import Priority, Project, Sprint, Story, StoryStatus, Team, TeamMember
from app.routers.api import router


def build_client():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    test_sessions = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = test_sessions()

    northstar = Project(
        code="NSP",
        name="Northstar",
        description="Northstar project.",
    )
    other_project = Project(
        code="ATC",
        name="Atlas",
        description="Atlas project.",
    )
    db.add_all([northstar, other_project])
    db.flush()
    northstar_sprint = Sprint(
        project_id=northstar.id,
        name="Sprint 2",
        start_date=date(2026, 2, 1),
        end_date=date(2026, 2, 14),
        capacity_points=42,
        goal="Deliver Northstar improvements",
    )
    other_sprint = Sprint(
        project_id=other_project.id,
        name="Sprint 99",
        start_date=date(2027, 1, 1),
        end_date=date(2027, 1, 14),
        capacity_points=60,
        goal="Deliver Atlas improvements",
    )
    db.add_all([northstar_sprint, other_sprint])
    db.flush()
    db.add_all(
        [
            Story(
                project_id=northstar.id,
                sprint_id=northstar_sprint.id,
                key=f"NSP-{index}",
                title=f"Northstar story {index}",
                story_type="Feature",
                priority=Priority.medium,
                points=3,
                status=StoryStatus.todo,
                owner_initials="AM",
            )
            for index in range(1, 4)
        ]
    )
    db.commit()
    northstar_id = northstar.id
    sprint_id = northstar_sprint.id
    db.close()

    app = FastAPI()
    app.include_router(router)

    def override_get_db():
        session: Session = test_sessions()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db
    return TestClient(app), northstar_id, sprint_id, engine


def test_current_sprint_defaults_to_northstar_not_global_latest():
    client, _, _, engine = build_client()
    try:
        response = client.get("/api/sprints/current")
        assert response.status_code == 200
        assert response.json()["name"] == "Sprint 2"
        assert response.json()["project"]["code"] == "NSP"
        assert len(response.json()["stories"]) == 3
    finally:
        client.close()
        engine.dispose()


def test_current_sprint_prefers_active_sprint_over_future_and_old_sprints():
    client, project_id, _, engine = build_client()
    try:
        with Session(engine) as db:
            active_start = date.today() - timedelta(days=2)
            active = Sprint(
                project_id=project_id,
                name="Active Sprint",
                start_date=active_start,
                end_date=active_start + timedelta(days=13),
                capacity_points=40,
                goal="Active delivery",
            )
            future_start = date.today() + timedelta(days=30)
            future = Sprint(
                project_id=project_id,
                name="Future Sprint",
                start_date=future_start,
                end_date=future_start + timedelta(days=13),
                capacity_points=40,
                goal="Upcoming delivery",
            )
            db.add_all([active, future])
            db.commit()

        response = client.get(f"/api/sprints/current?project_id={project_id}")
        assert response.status_code == 200
        assert response.json()["name"] == "Active Sprint"
    finally:
        client.close()
        engine.dispose()


def test_project_sprint_browsing_returns_sprints_and_stories():
    client, project_id, sprint_id, engine = build_client()
    try:
        sprints_response = client.get(f"/api/projects/{project_id}/sprints")
        assert sprints_response.status_code == 200
        assert [sprint["name"] for sprint in sprints_response.json()] == ["Sprint 2"]

        sprint_response = client.get(f"/api/sprints/{sprint_id}")
        assert sprint_response.status_code == 200
        assert sprint_response.json()["project"]["id"] == str(project_id)
        assert len(sprint_response.json()["stories"]) == 3

        missing_project = client.get(f"/api/projects/{uuid4()}/sprints")
        missing_sprint = client.get(f"/api/sprints/{uuid4()}")
        assert missing_project.status_code == 404
        assert missing_sprint.status_code == 404
    finally:
        client.close()
        engine.dispose()


def test_project_sprint_story_crud_endpoints_work():
    client, project_id, sprint_id, engine = build_client()
    try:
        project_response = client.post(
            "/api/projects",
            json={
                "code": "RND",
                "name": "Research and Discovery",
                "description": "Experimental project",
            },
        )
        assert project_response.status_code == 201
        project_payload = project_response.json()
        project_uuid = project_payload["id"]

        sprint_response = client.post(
            f"/api/projects/{project_uuid}/sprints",
            json={
                "name": "Sprint 1",
                "start_date": "2026-03-01",
                "end_date": "2026-03-14",
                "capacity_points": 30,
                "goal": "Validate concept",
            },
        )
        assert sprint_response.status_code == 201
        sprint_payload = sprint_response.json()
        sprint_uuid = sprint_payload["id"]

        story_response = client.post(
            "/api/stories",
            json={
                "project_id": project_uuid,
                "sprint_id": sprint_uuid,
                "title": "Create proof of concept",
                "story_type": "Feature",
                "priority": "High",
                "points": 5,
                "owner_initials": "AL",
                "acceptance_criteria": "The regression is validated.",
            },
        )
        assert story_response.status_code == 201
        story_uuid = story_response.json()["id"]

        update_story = client.put(
            f"/api/stories/{story_uuid}",
            json={"status": "Done", "priority": "Medium"},
        )
        assert update_story.status_code == 200
        assert update_story.json()["status"] == "Done"
        assert update_story.json()["done"] is True

        update_sprint = client.put(
            f"/api/sprints/{sprint_uuid}",
            json={"capacity_points": 35, "goal": "Ship the prototype"},
        )
        assert update_sprint.status_code == 200
        assert update_sprint.json()["capacity_points"] == 35

        update_project = client.put(
            f"/api/projects/{project_uuid}",
            json={"description": "Updated description"},
        )
        assert update_project.status_code == 200
        assert update_project.json()["description"] == "Updated description"

        delete_story = client.delete(f"/api/stories/{story_uuid}")
        assert delete_story.status_code == 204

        delete_sprint = client.delete(f"/api/sprints/{sprint_uuid}")
        assert delete_sprint.status_code == 204

        delete_project = client.delete(f"/api/projects/{project_uuid}")
        assert delete_project.status_code == 204
    finally:
        client.close()
        engine.dispose()


def test_project_backlog_is_paginated_and_reports_are_project_scoped():
    client, project_id, _, engine = build_client()
    try:
        page_response = client.get(f"/api/projects/{project_id}/stories?offset=0&limit=2")
        assert page_response.status_code == 200
        page = page_response.json()
        assert page["total"] == 3
        assert page["limit"] == 2
        assert len(page["stories"]) == 2

        second_page = client.get(f"/api/projects/{project_id}/stories?offset=2&limit=2")
        assert second_page.status_code == 200
        assert len(second_page.json()["stories"]) == 1

        invalid_page = client.get(f"/api/projects/{project_id}/stories?offset=-1")
        assert invalid_page.status_code == 422
        invalid_limit = client.get(f"/api/projects/{project_id}/stories?limit=101")
        assert invalid_limit.status_code == 422

        report_response = client.get(f"/api/projects/{project_id}/reports")
        assert report_response.status_code == 200
        report = report_response.json()
        assert report["total_stories"] == 3
        assert report["planned_points"] == 9
        assert report["completed_points"] == 0
        assert report["recent_sprints"][0]["story_count"] == 3

        with Session(engine) as db:
            future_start = date.today() + timedelta(days=30)
            db.add(
                Sprint(
                    project_id=project_id,
                    name="Future Sprint",
                    start_date=future_start,
                    end_date=future_start + timedelta(days=13),
                    capacity_points=40,
                    goal="Upcoming delivery",
                )
            )
            db.commit()
        report = client.get(f"/api/projects/{project_id}/reports").json()
        assert all(item["name"] != "Future Sprint" for item in report["recent_sprints"])
        assert client.get(f"/api/projects/{uuid4()}/reports").status_code == 404
    finally:
        client.close()
        engine.dispose()


def test_sprint_impediments_support_create_update_and_delete():
    client, _, sprint_id, engine = build_client()
    try:
        created = client.post(
            f"/api/sprints/{sprint_id}/impediments",
            json={"title": "External dependency", "description": "Waiting on API access"},
        )
        assert created.status_code == 201
        impediment = created.json()
        assert impediment["resolved"] is False

        updated = client.put(
            f"/api/impediments/{impediment['id']}",
            json={"resolved": True, "description": "Access granted"},
        )
        assert updated.status_code == 200
        assert updated.json()["resolved"] is True
        assert updated.json()["description"] == "Access granted"

        deleted = client.delete(f"/api/impediments/{impediment['id']}")
        assert deleted.status_code == 204
        assert client.put(f"/api/impediments/{impediment['id']}", json={"resolved": False}).status_code == 404
    finally:
        client.close()
        engine.dispose()


def test_story_assignee_must_be_allocated_to_its_sprint():
    client, project_id, sprint_id, engine = build_client()
    test_sessions = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = test_sessions()
    try:
        northstar_team = Team(project_id=project_id, name="Northstar Delivery", short_name="Delivery")
        atlas_project = db.scalar(select(Project).where(Project.code == "ATC"))
        atlas_team = Team(project_id=atlas_project.id, name="Atlas Delivery", short_name="Delivery")
        db.add_all([northstar_team, atlas_team])
        db.flush()
        northstar_member = TeamMember(
            team_id=northstar_team.id,
            name="Alex Morgan",
            role="Developer",
            initials="AM",
        )
        atlas_member = TeamMember(
            team_id=atlas_team.id,
            name="Taylor Chen",
            role="Developer",
            initials="TC",
        )
        db.add_all([northstar_member, atlas_member])
        db.commit()
        northstar_member_id = str(northstar_member.id)
        atlas_member_id = str(atlas_member.id)
    finally:
        db.close()

    try:
        unallocated_response = client.post(
            "/api/stories",
            json={
                "project_id": str(project_id),
                "sprint_id": str(sprint_id),
                "assigned_member_id": northstar_member_id,
                "title": "Must have sprint allocation",
            },
        )
        assert unallocated_response.status_code == 422

        allocation_response = client.put(
            f"/api/sprints/{sprint_id}/resources",
            json={"member_ids": [northstar_member_id]},
        )
        assert allocation_response.status_code == 200
        assert [member["id"] for member in allocation_response.json()["resources"]] == [northstar_member_id]

        create_response = client.post(
            "/api/stories",
            json={
                "project_id": str(project_id),
                "sprint_id": str(sprint_id),
                "assigned_member_id": northstar_member_id,
                "title": "Assigned sprint story",
            },
        )
        assert create_response.status_code == 201
        story = create_response.json()
        assert story["assigned_member_id"] == northstar_member_id
        assert story["assignee"]["name"] == "Alex Morgan"
        assert story["owner_initials"] == "AM"

        sprint_response = client.get(f"/api/sprints/{sprint_id}")
        assigned_story = next(item for item in sprint_response.json()["stories"] if item["id"] == story["id"])
        assert assigned_story["assignee"]["name"] == "Alex Morgan"

        wrong_project_response = client.put(
            f"/api/stories/{story['id']}",
            json={"assigned_member_id": atlas_member_id},
        )
        assert wrong_project_response.status_code == 422

        unassign_response = client.put(
            f"/api/stories/{story['id']}",
            json={"assigned_member_id": None},
        )
        assert unassign_response.status_code == 200
        assert unassign_response.json()["assigned_member_id"] is None
        assert unassign_response.json()["assignee"] is None

        reassign_response = client.put(
            f"/api/stories/{story['id']}",
            json={"assigned_member_id": northstar_member_id},
        )
        assert reassign_response.status_code == 200
        empty_allocation = client.put(
            f"/api/sprints/{sprint_id}/resources",
            json={"member_ids": []},
        )
        assert empty_allocation.status_code == 200
        cleared_story = next(
            item
            for item in empty_allocation.json()["stories"]
            if item["id"] == story["id"]
        )
        assert cleared_story["assigned_member_id"] is None
    finally:
        client.close()
        engine.dispose()
