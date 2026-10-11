import json
from typing import Any

from app.config import get_settings
from app.observability import increment


def get_cache():
    try:
        import redis

        return redis.from_url(get_settings().redis_url, decode_responses=True)
    except Exception:
        return None


def read_cache(key: str) -> Any | None:
    client = get_cache()
    if client is None:
        return None
    try:
        value = client.get(key)
        increment("cache_hits" if value else "cache_misses")
        return json.loads(value) if value else None
    except Exception:
        increment("cache_unavailable")
        return None


def write_cache(key: str, value: Any, ttl_seconds: int = 60) -> None:
    client = get_cache()
    if client is None:
        return
    try:
        client.setex(key, ttl_seconds, json.dumps(value, default=str))
    except Exception:
        increment("cache_write_errors")
        return


def invalidate_cache(*keys: str) -> None:
    client = get_cache()
    if client is None or not keys:
        return
    try:
        client.delete(*keys)
    except Exception:
        increment("cache_invalidation_errors")
        return