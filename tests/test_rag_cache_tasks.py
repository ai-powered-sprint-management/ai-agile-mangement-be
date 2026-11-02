from app import cache
from app.rag import embed_text
from app.tasks import celery_app, run_planning_analysis


def test_embedding_is_deterministic_and_normalized():
    vector = embed_text("Sprint goal and acceptance criteria")
    assert vector == embed_text("Sprint goal and acceptance criteria")
    assert round(sum(value * value for value in vector), 5) == 1


def test_cache_fails_open_without_redis(monkeypatch):
    monkeypatch.setattr(cache, "get_cache", lambda: None)
    assert cache.read_cache("missing") is None
    cache.write_cache("key", {"value": 1})
    assert cache.read_cache("key") == {"value": 1}
    cache.invalidate_cache("key")
    assert cache.read_cache("key") is None


def test_worker_has_separate_retryable_task_contract():
    assert celery_app.conf.task_routes["app.tasks.run_planning_analysis"]["queue"] == "ai"
    assert celery_app.conf.task_routes["app.tasks.generate_sprint_report"]["queue"] == "reports"
    assert run_planning_analysis.autoretry_for == (ConnectionError,)