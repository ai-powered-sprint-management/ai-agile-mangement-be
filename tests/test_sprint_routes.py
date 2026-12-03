from datetime import date, timedelta
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import create_access_token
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
    client = TestClient(app)
    client.headers["Authorization"] = f"Bearer {create_access_token('admin', 'Admin')}"
    return client, northstar_id, sprint_id, engine


def test_project_setup_creates_project_team_and_members_for_admin():
    client, _, _, engine = build_client()
    token = create_access_token("admin", "Admin")
    try:
        response = client.post(
            "/api/projects/setup",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "code": "demo",
                "name": "Demo Project",
                "description": "A project created from the requirements planner.",
                "team_name": "Delivery Team",
                "members": [
                    {"name": "Priya Shah", "role": "Developer"},
                    {"name": "Arun Kumar", "role": "QA Engineer"},
                ],
            },
        )

        assert response.status_code == 201
        setup = response.json()
        assert setup["project"]["code"] == "DEMO"
        assert setup["team"]["project_id"] == setup["project"]["id"]
        assert setup["team"]["name"] == "Delivery Team"
        assert [(member["name"], member["initials"]) for member in setup["team"]["members"]] == [
            ("Priya Shah", "PS"),
            ("Arun Kumar", "AK"),
        ]
        sprint_response = client.get(f"/api/sprints/current?project_id={setup['project']['id']}")
        assert sprint_response.status_code == 200
        assert sprint_response.json()["name"] == "Sprint 1"
        assert sprint_response.json()["capacity_points"] == 6
    finally:
        client.close()
        engine.dispose()


def test_project_setup_requires_admin_access():
    client, _, _, engine = build_client()
    user_token = create_access_token("member", "Developer")
    payload = {
        "code": "DEMO",
        "name": "Demo Project",
        "team_name": "Delivery Team",
        "members": [{"name": "Priya Shah", "role": "Developer"}],
    }
    try:
        client.headers.pop("Authorization")
        assert client.post("/api/projects/setup", json=payload).status_code == 401
        response = client.post(
            "/api/projects/setup",
            headers={"Authorization": f"Bearer {user_token}"},
            json=payload,
        )
        assert response.status_code == 403
    finally:
        client.close()
        engine.dispose()


def test_api_requires_login_and_limits_writes_to_admins():
    client, _, _, engine = build_client()
    try:
        client.headers.pop("Authorization")
        assert client.get("/api/projects").status_code == 401

        client.headers["Authorization"] = f"Bearer {create_access_token('tester', 'Tester')}"
        assert client.get("/api/projects").status_code == 200
        response = client.post(
            "/api/projects",
            json={"code": "TEST", "name": "Test Project"},
        )
        assert response.status_code == 403
    finally:
        client.close()
        engine.dispose()


def test_project_setup_can_add_available_member_from_existing_team():
    client, _, _, engine = build_client()
    token = create_access_token("admin", "Admin")
    with Session(engine) as db:
        source_project = db.scalar(select(Project).where(Project.code == "NSP"))
        source_team = Team(project_id=source_project.id, name="Platform", short_name="Platform")
        member = TeamMember(name="Sam Lee", role="Developer", initials="SL")
        source_team.members.append(member)
        db.add(source_team)
        db.commit()
        member_id = member.id
        source_team_id = source_team.id

    try:
        response = client.post(
            "/api/projects/setup",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "code": "TEAM",
                "name": "Team Project",
                "team_name": "New Delivery Team",
                "existing_member_ids": [str(member_id)],
            },
        )

        assert response.status_code == 201
        setup = response.json()
        assert len(setup["team"]["members"]) == 1
        assert setup["team"]["members"][0]["id"] == str(member_id)
        assert setup["team"]["members"][0]["role"] == "Developer"
        assert setup["team"]["project_id"] == setup["project"]["id"]
        sprint_response = client.get(f"/api/sprints/current?project_id={setup['project']['id']}")
        assert sprint_response.json()["capacity_points"] == 3
        teams_response = client.get("/api/teams")
        source = next(team for team in teams_response.json() if team["id"] == str(source_team_id))
        assert source["members"] == []
    finally:
        client.close()
        engine.dispose()


def test_project_setup_rejects_existing_members_with_other_project_assignments():
    client, _, sprint_id, engine = build_client()
    token = create_access_token("admin", "Admin")
    with Session(engine) as db:
        source_project = db.scalar(select(Project).where(Project.code == "NSP"))
        source_team = Team(project_id=source_project.id, name="Platform", short_name="Platform")
        member = TeamMember(name="Sam Lee", role="Developer", initials="SL")
        source_team.members.append(member)
        sprint = db.get(Sprint, sprint_id)
        sprint.team_members.append(member)
        db.add(source_team)
        db.commit()
        member_id = member.id

    try:
        response = client.post(
            "/api/projects/setup",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "code": "BUSY",
                "name": "Busy Member Project",
                "team_name": "New Delivery Team",
                "existing_member_ids": [str(member_id)],
            },
        )

        assert response.status_code == 409
        assert "assigned to another project's stories or sprints" in response.json()["detail"]
        projects = client.get("/api/projects").json()
        assert all(project["code"] != "BUSY" for project in projects)
    finally:
        client.close()
        engine.dispose()


def test_project_setup_requires_at_least_one_existing_or_new_member():
    client, _, _, engine = build_client()
    token = create_access_token("admin", "Admin")
    try:
        response = client.post(
            "/api/projects/setup",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "code": "EMPTY",
                "name": "Empty Team Project",
                "team_name": "Empty Team",
            },
        )
        assert response.status_code == 422
    finally:
        client.close()
        engine.dispose()


def test_add_sprint_resource_moves_available_workspace_member_and_adjusts_capacity():
    client, project_id, sprint_id, engine = build_client()
    token = create_access_token("admin", "Admin")
    with Session(engine) as db:
        source_project = db.scalar(select(Project).where(Project.code == "ATC"))
        source_team = Team(project_id=source_project.id, name="Platform", short_name="Platform")
        target_team = Team(project_id=project_id, name="Delivery", short_name="Delivery")
        member = TeamMember(name="Sam Lee", role="Developer", initials="SL")
        source_team.members.append(member)
        db.add_all([source_team, target_team])
        db.commit()
        member_id = member.id
        target_team_id = target_team.id

    try:
        response = client.post(
            f"/api/sprints/{sprint_id}/resources/add",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "team_id": str(target_team_id),
                "member_id": str(member_id),
                "capacity_points_to_add": 5,
            },
        )

        assert response.status_code == 201
        sprint = response.json()
        assert sprint["capacity_points"] == 47
        assert [resource["id"] for resource in sprint["resources"]] == [str(member_id)]
        assert sprint["resources"][0]["name"] == "Sam Lee"
        with Session(engine) as db:
            assert db.get(TeamMember, member_id).team_id == target_team_id
    finally:
        client.close()
        engine.dispose()


def test_add_sprint_resource_can_create_new_project_member_and_requires_admin():
    client, project_id, sprint_id, engine = build_client()
    token = create_access_token("admin", "Admin")
    user_token = create_access_token("member", "Developer")
    payload = {
        "team_name": "New Delivery",
        "name": "Priya Shah",
        "role": "Backend Developer",
        "capacity_points_to_add": 4,
    }
    try:
        denied = client.post(
            f"/api/sprints/{sprint_id}/resources/add",
            headers={"Authorization": f"Bearer {user_token}"},
            json=payload,
        )
        assert denied.status_code == 403

        response = client.post(
            f"/api/sprints/{sprint_id}/resources/add",
            headers={"Authorization": f"Bearer {token}"},
            json=payload,
        )
        assert response.status_code == 201
        sprint = response.json()
        assert sprint["capacity_points"] == 46
        assert [(resource["name"], resource["role"], resource["initials"]) for resource in sprint["resources"]] == [
            ("Priya Shah", "Backend Developer", "PS"),
        ]
        teams = client.get("/api/teams").json()
        created_team = next(team for team in teams if team["name"] == "New Delivery")
        assert created_team["project_id"] == str(project_id)
        assert created_team["members"][0]["id"] == sprint["resources"][0]["id"]
    finally:
        client.close()
        engine.dispose()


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


def test_backlog_story_can_be_assigned_to_and_removed_from_project_sprint():
    client, project_id, sprint_id, engine = build_client()
    try:
        create_response = client.post(
            "/api/stories",
            json={
                "project_id": str(project_id),
                "title": "Project backlog story",
                "priority": "High",
                "points": 5,
                "owner_initials": "SM",
            },
        )
        assert create_response.status_code == 201
        story = create_response.json()
        remove_from_sprint = client.put(
            f"/api/stories/{story['id']}",
            json={"sprint_id": None},
        )
        assert remove_from_sprint.status_code == 200
        story = remove_from_sprint.json()
        assert story["sprint_id"] is None

        assign_response = client.put(
            f"/api/stories/{story['id']}",
            json={"sprint_id": str(sprint_id)},
        )
        assert assign_response.status_code == 200
        assert assign_response.json()["sprint_id"] == str(sprint_id)
        sprint_response = client.get(f"/api/sprints/{sprint_id}")
        assert story["id"] in [item["id"] for item in sprint_response.json()["stories"]]

        unassign_response = client.put(
            f"/api/stories/{story['id']}",
            json={"sprint_id": None},
        )
        assert unassign_response.status_code == 200
        assert unassign_response.json()["sprint_id"] is None
        sprint_response = client.get(f"/api/sprints/{sprint_id}")
        assert story["id"] not in [item["id"] for item in sprint_response.json()["stories"]]
    finally:
        client.close()
        engine.dispose()


def test_backlog_story_cannot_be_assigned_to_another_projects_sprint():
    client, project_id, _, engine = build_client()
    with Session(engine) as db:
        other_project = db.scalar(select(Project).where(Project.code == "ATC"))
        other_sprint = Sprint(
            project_id=other_project.id,
            name="Other Project Sprint",
            start_date=date.today(),
            end_date=date.today() + timedelta(days=13),
            capacity_points=20,
            goal="Test project boundary",
        )
        db.add(other_sprint)
        db.commit()
        other_sprint_id = other_sprint.id
    try:
        story_response = client.post(
            "/api/stories",
            json={
                "project_id": str(project_id),
                "title": "Project scoped story",
                "priority": "Medium",
                "points": 3,
                "owner_initials": "SM",
            },
        )
        response = client.put(
            f"/api/stories/{story_response.json()['id']}",
            json={"sprint_id": str(other_sprint_id)},
        )
        assert response.status_code == 422
        assert response.json()["detail"] == "Story sprint must belong to the same project"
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
