from celery import Celery

from app.config import get_settings
from app.db import SessionLocal
from app.observability import increment
from app.planning import answer_question
from app.rag import retrieve_chunks


celery_app = Celery(
    "orbit",
    broker=get_settings().redis_url,
    backend=get_settings().redis_url,
)
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_routes={
        "app.tasks.generate_sprint_report": {"queue": "reports"},
        "app.tasks.run_planning_analysis": {"queue": "ai"},
    },
)


@celery_app.task(name="app.tasks.run_planning_analysis", bind=True, autoretry_for=(ConnectionError,), retry_backoff=True, retry_kwargs={"max_retries": 3})
def run_planning_analysis(self, question: str, project_id: str | None = None, sprint_id: str | None = None) -> dict:
    increment("ai_tasks_started")
    with SessionLocal() as db:
        matches = retrieve_chunks(db, question, project_id)
        answer = answer_question(question, matches)
        sources = [
            {"title": match.title, "source_uri": match.source_uri or "", "score": f"{match.score:.3f}"}
            for match in matches
        ]
    return {
        "status": "complete",
        "question": question,
        "project_id": project_id,
        "sprint_id": sprint_id,
        "answer": answer,
        "message": answer,
        "sources": sources,
        "confidence": "grounded" if sources else "unavailable",
    }


@celery_app.task(name="app.tasks.generate_sprint_report")
def generate_sprint_report(project_id: str, sprint_id: str) -> dict:
    increment("report_tasks_started")
    return {"status": "ready_for_worker", "project_id": project_id, "sprint_id": sprint_id}