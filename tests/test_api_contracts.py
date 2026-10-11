from app.schemas import KnowledgeDocumentCreate, RAGQueryResponse, StoryCreate


def test_story_validation_rejects_out_of_range_points():
    try:
        StoryCreate(title="Too large", points=21)
    except ValueError:
        return
    raise AssertionError("story points should be limited to the planning scale")


def test_rag_response_exposes_async_status_and_sources():
    response = RAGQueryResponse(status="queued", answer="queued", confidence="pending", sources=[], recommendations=[])
    assert response.status == "queued"
    assert response.sources == []


def test_document_contract_requires_chunks():
    document = KnowledgeDocumentCreate(project_id="00000000-0000-0000-0000-000000000001", source_type="retrospective", title="Sprint retro", content_hash="12345678", chunks=["Keep pairing"])
    assert document.chunks == ["Keep pairing"]