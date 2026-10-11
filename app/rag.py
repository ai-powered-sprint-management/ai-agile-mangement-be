import hashlib
import math
import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import KnowledgeChunk, KnowledgeDocument

DIMENSIONS = 128


def embed_text(text: str) -> list[float]:
    vector = [0.0] * DIMENSIONS
    for token in re.findall(r"[a-z0-9]+", text.lower()):
        digest = hashlib.sha256(token.encode()).digest()
        index = int.from_bytes(digest[:2], "big") % DIMENSIONS
        vector[index] += 1.0 if digest[2] % 2 else -1.0
    norm = math.sqrt(sum(value * value for value in vector)) or 1.0
    return [value / norm for value in vector]


@dataclass(frozen=True)
class RetrievalMatch:
    title: str
    source_uri: str | None
    content: str
    score: float


def retrieve_chunks(db: Session, question: str, project_id: str | None, limit: int = 5) -> list[RetrievalMatch]:
    query_vector = embed_text(question)
    statement = select(KnowledgeChunk, KnowledgeDocument).join(KnowledgeDocument).where(KnowledgeChunk.embedding.is_not(None))
    if project_id:
        statement = statement.where(KnowledgeDocument.project_id == project_id)
    matches = []
    for chunk, document in db.execute(statement):
        score = sum(left * right for left, right in zip(query_vector, chunk.embedding or []))
        matches.append(RetrievalMatch(document.title, document.source_uri, chunk.content, score))
    return sorted(matches, key=lambda match: match.score, reverse=True)[:limit]