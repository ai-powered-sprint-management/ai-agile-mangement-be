import hashlib
import math
import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai_provider import EMBEDDING_DIMENSIONS, embed_texts
from app.models import KnowledgeChunk, KnowledgeDocument

DIMENSIONS = EMBEDDING_DIMENSIONS
LOCAL_EMBEDDING_MODEL = "local-hash-128"


def local_embed_text(text: str) -> list[float]:
    vector = [0.0] * DIMENSIONS
    for token in re.findall(r"[a-z0-9]+", text.lower()):
        digest = hashlib.sha256(token.encode()).digest()
        index = int.from_bytes(digest[:2], "big") % DIMENSIONS
        vector[index] += 1.0 if digest[2] % 2 else -1.0
    norm = math.sqrt(sum(value * value for value in vector)) or 1.0
    return [value / norm for value in vector]


def embed_text(text: str) -> list[float]:
    return local_embed_text(text)


def chunk_text(text: str, max_chars: int = 1800, overlap: int = 240) -> list[str]:
    clean_text = re.sub(r"\s+", " ", text).strip()
    if not clean_text:
        return []
    chunks = []
    start = 0
    while start < len(clean_text):
        end = min(start + max_chars, len(clean_text))
        if end < len(clean_text):
            boundary = clean_text.rfind(" ", start + max_chars // 2, end)
            if boundary > start:
                end = boundary
        chunks.append(clean_text[start:end].strip())
        if end == len(clean_text):
            break
        start = max(start + 1, end - overlap)
    return chunks


@dataclass(frozen=True)
class RetrievalMatch:
    title: str
    source_uri: str | None
    content: str
    score: float


def retrieve_chunks(
    db: Session,
    question: str,
    project_id: str | None,
    limit: int = 5,
) -> list[RetrievalMatch]:
    query_vectors, embedding_model = embed_texts([question])
    query_vector = query_vectors[0]
    statement = select(KnowledgeChunk, KnowledgeDocument).join(KnowledgeDocument).where(
        KnowledgeChunk.embedding.is_not(None),
        KnowledgeChunk.embedding_model == embedding_model,
    )
    if project_id:
        statement = statement.where(KnowledgeDocument.project_id == project_id)
    bind = getattr(db, "bind", None)
    if bind is not None and bind.dialect.name == "postgresql":
        statement = statement.order_by(
            KnowledgeChunk.embedding.cosine_distance(query_vector)
        ).limit(limit)
        matches = []
        for chunk, document in db.execute(statement):
            vector = chunk.embedding or []
            similarity = sum(left * right for left, right in zip(query_vector, vector))
            if similarity > 0:
                matches.append(
                    RetrievalMatch(document.title, document.source_uri, chunk.content, similarity)
                )
        return matches
    matches = []
    for chunk, document in db.execute(statement):
        vector = chunk.embedding or []
        if len(query_vector) != len(vector):
            continue
        score = sum(left * right for left, right in zip(query_vector, vector))
        if score > 0:
            matches.append(RetrievalMatch(document.title, document.source_uri, chunk.content, score))
    return sorted(matches, key=lambda match: match.score, reverse=True)[:limit]