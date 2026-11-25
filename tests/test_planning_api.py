from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

from docx import Document
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.db import get_db
from app.models import Project, Story, StoryStatus
from app.routers import api
from app.schemas import PlannedStory
from app.security import current_claims


class EmptyRows(list):
    def unique(self):
        return self

    def all(self):
        return self


class FakeDB:
    def __init__(self, project_id):
        self.project_id = project_id
        self.added = []
        self.rag_results = []
        self.document = None
        self.flush_count = 0

    def get(self, model, identifier):
        if model is Project and identifier == self.project_id:
            return SimpleNamespace(id=self.project_id, code="NSP")
        return None

    def scalar(self, statement):
        if "knowledge_documents" in str(statement):
            return self.document
        return SimpleNamespace(id=uuid4(), capacity_points=21)

    def scalars(self, statement):
        return EmptyRows()

    def execute(self, statement):
        return self.rag_results

    def add(self, item):
        self.added.append(item)

    def add_all(self, items):
        self.added.extend(items)

    def commit(self):
        return None

    def flush(self):
        self.flush_count += 1

    def refresh(self, item):
        if getattr(item, "id", None) is None:
            item.id = uuid4()
        if isinstance(item, Story):
            item.status = StoryStatus.todo
            item.done = False


def build_test_client(db, authenticated=True):
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[get_db] = lambda: db
    if authenticated:
        app.dependency_overrides[current_claims] = lambda: {"username": "tester", "role": "Tester"}
    return TestClient(app)


def make_docx():
    document = Document()
    document.add_paragraph(
        "Business requirement: customers can securely request and track a service."
    )
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def test_upload_word_document_returns_stories_and_resource_plan(monkeypatch, tmp_path):
    project_id = uuid4()
    db = FakeDB(project_id)
    monkeypatch.setattr(
        api,
        "get_settings",
        lambda: SimpleNamespace(
            max_requirement_file_bytes=10 * 1024 * 1024,
            local_storage_dir=tmp_path,
        ),
    )
    monkeypatch.setattr(
        api,
        "embed_texts",
        lambda chunks: ([[0.0, 1.0] for _ in chunks], "test-embedding"),
    )
    monkeypatch.setattr(
        api,
        "generate_stories",
        lambda *args: [
            PlannedStory(
                title="Track a service request",
                story_type="Feature",
                priority="High",
                points=5,
                acceptance_criteria="The customer can view request status.",
                suggested_role="Backend Developer",
            )
        ],
    )
    monkeypatch.setattr(api, "invalidate_cache", lambda *args: None)
    payload = make_docx()

    with build_test_client(db) as client:
        response = client.post(
            "/api/planning/from-document",
            data={
                "project_id": str(project_id),
                "due_date": "2099-12-31",
                "sprint_length_days": "14",
            },
            files={
                "file": (
                    "requirements.docx",
                    payload,
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
        )

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["document_title"] == "requirements.docx"
    assert result["stories"][0]["title"] == "Track a service request"
    assert result["resource_plan"]["total_story_points"] == 5
    assert db.added and db.added[0].source_type == "business_requirements"
    stored_file = tmp_path / str(project_id) / f"{db.added[0].content_hash}.docx"
    assert stored_file.read_bytes() == payload
    assert db.added[0].source_uri == f"local-storage/{project_id}/{stored_file.name}"


def test_reupload_replaces_existing_document_chunks_before_inserting(monkeypatch, tmp_path):
    project_id = uuid4()
    db = FakeDB(project_id)
    db.document = SimpleNamespace(
        id=uuid4(),
        chunks=[SimpleNamespace(chunk_index=0, content="Old indexed chunk")],
        source_type="business_requirements",
        title="requirements.docx",
        source_uri=None,
        content_hash="existing-hash",
    )
    monkeypatch.setattr(
        api,
        "get_settings",
        lambda: SimpleNamespace(
            max_requirement_file_bytes=10 * 1024 * 1024,
            local_storage_dir=tmp_path,
        ),
    )
    monkeypatch.setattr(
        api,
        "embed_texts",
        lambda chunks: ([[0.0, 1.0] for _ in chunks], "test-embedding"),
    )
    monkeypatch.setattr(
        api,
        "retrieve_chunks",
        lambda *args: [],
    )
    monkeypatch.setattr(
        api,
        "generate_stories",
        lambda *args: [
            PlannedStory(
                title="Track a service request",
                story_type="Feature",
                priority="High",
                points=5,
                acceptance_criteria="The customer can view request status.",
                suggested_role="Backend Developer",
            )
        ],
    )
    monkeypatch.setattr(api, "invalidate_cache", lambda *args: None)

    with build_test_client(db) as client:
        response = client.post(
            "/api/planning/from-document",
            data={
                "project_id": str(project_id),
                "due_date": "2099-12-31",
                "sprint_length_days": "14",
            },
            files={
                "file": (
                    "requirements.docx",
                    make_docx(),
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
        )

    assert response.status_code == 200, response.text
    assert db.flush_count == 1
    assert db.document.chunks
    assert db.document.chunks[0].content != "Old indexed chunk"


def test_upload_rejects_non_word_files():
    with build_test_client(FakeDB(uuid4())) as client:
        response = client.post(
            "/api/planning/from-document",
            data={
                "project_id": str(uuid4()),
                "due_date": "2099-12-31",
                "sprint_length_days": "14",
            },
            files={"file": ("requirements.pdf", b"not a Word file", "application/pdf")},
        )
    assert response.status_code == 415


def test_word_planner_requires_authentication():
    with build_test_client(FakeDB(uuid4()), authenticated=False) as client:
        response = client.post(
            "/api/planning/from-document",
            data={
                "project_id": str(uuid4()),
                "due_date": "2099-12-31",
                "sprint_length_days": "14",
            },
            files={"file": ("requirements.docx", make_docx())},
        )
    assert response.status_code == 401


def test_rag_query_returns_grounded_answer_and_source(monkeypatch):
    db = FakeDB(uuid4())
    chunk = SimpleNamespace(
        embedding=[1.0, 0.0],
        embedding_model="test-embedding",
        content="The last sprint delivered 21 points.",
    )
    document = SimpleNamespace(title="Sprint review", source_uri="review.docx")
    db.rag_results = [(chunk, document)]
    monkeypatch.setattr(
        "app.rag.embed_texts",
        lambda texts: ([[1.0, 0.0] for _ in texts], "test-embedding"),
    )
    monkeypatch.setattr(api, "answer_question", lambda question, evidence: "Velocity was 21 points [S1].")

    with build_test_client(db) as client:
        response = client.post(
            "/api/rag/query",
            json={"question": "What was delivered last sprint?"},
        )

    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "complete"
    assert "[S1]" in result["answer"]
    assert result["sources"][0]["title"] == "Sprint review"


def test_approved_plan_creates_backlog_stories(monkeypatch):
    project_id = uuid4()
    db = FakeDB(project_id)
    monkeypatch.setattr(api, "invalidate_cache", lambda *args: None)
    body = {
        "project_id": str(project_id),
        "stories": [
            {
                "title": "Track a service request",
                "story_type": "Feature",
                "priority": "High",
                "points": 5,
                "acceptance_criteria": "The customer can view request status.",
                "suggested_role": "Backend Developer",
            }
        ],
    }

    with build_test_client(db) as client:
        response = client.post("/api/planning/stories", json=body)

    assert response.status_code == 201, response.text
    created = response.json()[0]
    assert created["key"] == "NSP-1"
    assert created["title"] == "Track a service request"
    assert created["ai_signal"] == "AI suggested: Backend Developer"
    assert db.added[0].sprint_id is None
    assert len(db.added) == 1
