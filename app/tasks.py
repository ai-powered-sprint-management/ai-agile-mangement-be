from celery import Celery

from app.config import get_settings
from app.observability import increment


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
    return {
        "status": "ready_for_worker",
        "question": question,
        "project_id": project_id,
        "sprint_id": sprint_id,
        "message": "RAG retrieval, historical similarity, and sprint metrics will run in the AI worker.",
    }


@celery_app.task(name="app.tasks.generate_sprint_report")
def generate_sprint_report(project_id: str, sprint_id: str) -> dict:
    increment("report_tasks_started")
    return {"status": "ready_for_worker", "project_id": project_id, "sprint_id": sprint_id}