import json
from datetime import date
from io import BytesIO
from types import SimpleNamespace

import pytest
from docx import Document

from app import ai_provider, planning
from app.models import MemberStatus
from app.planning import PlanningGenerationError
from app.rag import RetrievalMatch, chunk_text
from app.routers.api import extract_docx_requirements


def test_chunk_text_overlaps_and_preserves_document_text():
    text = " ".join(f"requirement-{index}" for index in range(80))
    chunks = chunk_text(text, max_chars=120, overlap=20)
    assert len(chunks) > 1
    assert all(len(chunk) <= 120 for chunk in chunks)
    assert all(chunks[index][-10:] in chunks[index + 1] for index in range(len(chunks) - 1))


def test_docx_extraction_includes_paragraphs_and_tables():
    document = Document()
    document.add_paragraph("Users need secure access to the workspace.")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Acceptance"
    table.cell(0, 1).text = "Only invited users can sign in."
    output = BytesIO()
    document.save(output)

    extracted = extract_docx_requirements(output.getvalue())

    assert "Users need secure access" in extracted
    assert "Acceptance | Only invited users" in extracted


def test_generation_validates_provider_json(monkeypatch):
    payload = {
        "stories": [
            {
                "title": "Secure sign-in",
                "story_type": "Feature",
                "priority": "High",
                "points": 5,
                "acceptance_criteria": "Invited users can authenticate.",
                "suggested_role": "Backend Developer",
            }
        ]
    }
    monkeypatch.setattr(planning, "complete_chat", lambda *args, **kwargs: json.dumps(payload))

    stories = planning.generate_stories("Users can sign in.", "BRD.docx", [])

    assert len(stories) == 1
    assert stories[0].points == 5


def test_generation_reports_malformed_provider_output(monkeypatch):
    monkeypatch.setattr(planning, "complete_chat", lambda *args, **kwargs: "not json")

    with pytest.raises(PlanningGenerationError, match="valid story plan"):
        planning.generate_stories("Users can sign in.", "BRD.docx", [])


def test_resource_plan_reports_timeline_and_staffing_gap():
    available = [
        SimpleNamespace(status=MemberStatus.available, role="Backend Developer"),
        SimpleNamespace(status=MemberStatus.available, role="Frontend Developer"),
        SimpleNamespace(status=MemberStatus.available, role="QA Tester"),
    ]
    unavailable = [
        SimpleNamespace(status=MemberStatus.sprint, role="Backend Developer"),
    ]
    team = SimpleNamespace(members=available + unavailable)
    project = SimpleNamespace(id="project-id")
    sprint = SimpleNamespace(capacity_points=20)

    class Rows(list):
        def unique(self):
            return self

    class FakeDB:
        def get(self, model, identifier):
            return project

        def scalars(self, statement):
            return Rows([team])

        def scalar(self, statement):
            return sprint

    stories = [
        planning.PlannedStory(
            title=f"Backend story {index}",
            story_type="Feature",
            priority="High",
            points=13,
            acceptance_criteria="The behavior works as required.",
            suggested_role="Backend Developer",
        )
        for index in range(2)
    ]
    plan = planning.calculate_resource_plan(
        FakeDB(),
        "project-id",
        stories,
        date(2026, 1, 15),
        14,
        today=date(2026, 1, 1),
    )

    assert plan.total_story_points == 26
    assert plan.expected_completion_date == date(2026, 1, 29)
    assert plan.available_resources == 3
    assert plan.required_resources == 6
    assert plan.additional_resources == 3
    assert not plan.feasible_by_due_date
    assert plan.by_role[0].additional == 5
    assert len(plan.sprint_schedule) == 2
    assert all(len(sprint.story_titles) == 1 for sprint in plan.sprint_schedule)


def test_resource_plan_rejects_non_future_target():
    with pytest.raises(ValueError, match="future"):
        planning.calculate_resource_plan(
            SimpleNamespace(),
            "project-id",
            [],
            date(2026, 1, 1),
            14,
            today=date(2026, 1, 1),
        )


def test_rag_answer_requires_and_cites_evidence(monkeypatch):
    prompts = []
    monkeypatch.setattr(
        planning,
        "complete_chat",
        lambda messages, **kwargs: prompts.extend(messages) or "The team can deliver [S1].",
    )
    evidence = [RetrievalMatch("Sprint review", None, "Velocity was 20 points.", 0.9)]

    answer = planning.answer_question("How much can we deliver?", evidence)

    assert "[S1]" in answer
    assert "[S1] Sprint review" in prompts[1]["content"]


def test_rag_without_evidence_does_not_call_ai(monkeypatch):
    monkeypatch.setattr(
        planning,
        "complete_chat",
        lambda *args, **kwargs: pytest.fail("AI should not be called without evidence"),
    )
    assert "could not find indexed" in planning.answer_question("question", [])


def test_embeddings_use_local_fallback_when_provider_key_is_missing(monkeypatch):
    monkeypatch.setattr(
        ai_provider,
        "get_settings",
        lambda: SimpleNamespace(
            app_env="development",
            ai_api_key="",
            ai_embedding_model="unused",
        ),
    )

    vectors, model = ai_provider.embed_texts(["A sprint requirement"])

    assert model == "local-hash-128"
    assert len(vectors[0]) == 1536


def test_embeddings_can_use_local_fallback_with_provider_key(monkeypatch):
    monkeypatch.setattr(
        ai_provider,
        "get_settings",
        lambda: SimpleNamespace(
            app_env="development",
            ai_api_key="gemini-test-key",
            ai_embedding_model="local-hash-128",
        ),
    )
    monkeypatch.setattr(
        ai_provider,
        "_post",
        lambda *args, **kwargs: pytest.fail("Local embeddings must not call the provider"),
    )

    vectors, model = ai_provider.embed_texts(["A sprint requirement"])

    assert model == "local-hash-128"
    assert len(vectors[0]) == 1536


def test_chat_completion_uses_configured_gemini_endpoint(monkeypatch):
    settings = SimpleNamespace(
        ai_api_key="gemini-test-key",
        ai_base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        ai_chat_model="gemini-3.1-flash-lite",
    )
    requests = []

    def fake_urlopen(request, timeout):
        requests.append((request, timeout))
        return BytesIO(
            b'{"choices":[{"message":{"content":"generated plan"}}]}'
        )

    monkeypatch.setattr(ai_provider, "get_settings", lambda: settings)
    monkeypatch.setattr(ai_provider, "urlopen", fake_urlopen)

    answer = ai_provider.complete_chat(
        [{"role": "user", "content": "Create a plan"}],
        json_mode=True,
    )

    request, timeout = requests[0]
    request_payload = json.loads(request.data)
    assert answer == "generated plan"
    assert request.full_url == (
        "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    )
    assert request_payload["model"] == "gemini-3.1-flash-lite"
    assert request_payload["response_format"] == {"type": "json_object"}
    assert timeout == 60


def test_provider_explains_missing_api_key(monkeypatch):
    monkeypatch.setattr(
        ai_provider,
        "get_settings",
        lambda: SimpleNamespace(ai_api_key=""),
    )

    with pytest.raises(ai_provider.AIProviderError, match="AI_API_KEY"):
        ai_provider._post("chat/completions", {})


def test_embeddings_reject_incompatible_provider_dimensions(monkeypatch):
    settings = SimpleNamespace(
        app_env="development",
        ai_api_key="provider-key",
        ai_embedding_model="embedding-model",
    )
    monkeypatch.setattr(ai_provider, "get_settings", lambda: settings)
    monkeypatch.setattr(
        ai_provider,
        "_post",
        lambda *args, **kwargs: {
            "data": [{"index": 0, "embedding": [0.1] * 1535}]
        },
    )

    with pytest.raises(ai_provider.AIProviderError, match="1536-dimension"):
        ai_provider.embed_texts(["A requirement"])


def test_embeddings_reject_non_finite_provider_values(monkeypatch):
    settings = SimpleNamespace(
        app_env="development",
        ai_api_key="provider-key",
        ai_embedding_model="embedding-model",
    )
    monkeypatch.setattr(ai_provider, "get_settings", lambda: settings)
    monkeypatch.setattr(
        ai_provider,
        "_post",
        lambda *args, **kwargs: {
            "data": [{"index": 0, "embedding": [float("nan")] + [0.1] * 1535}]
        },
    )

    with pytest.raises(ai_provider.AIProviderError, match="non-finite"):
        ai_provider.embed_texts(["A requirement"])


@pytest.mark.parametrize(
    ("api_key", "embedding_model"),
    [("", "text-embedding-3-small"), ("provider-key", "local-hash-128")],
)
def test_production_requires_configured_semantic_embeddings(
    monkeypatch,
    api_key,
    embedding_model,
):
    monkeypatch.setattr(
        ai_provider,
        "get_settings",
        lambda: SimpleNamespace(
            app_env="production",
            ai_api_key=api_key,
            ai_embedding_model=embedding_model,
        ),
    )
    monkeypatch.setattr(
        ai_provider,
        "_post",
        lambda *args, **kwargs: pytest.fail("Invalid production config must fail closed"),
    )

    with pytest.raises(ai_provider.AIProviderError, match="local hashed-token fallback"):
        ai_provider.embed_texts(["A requirement"])
