import json
from functools import lru_cache
from threading import Lock
from time import monotonic
from typing import Any

from app.config import get_settings
from app.observability import increment

_memory_cache: dict[str, tuple[float, Any]] = {}
_memory_lock = Lock()
_redis_unavailable_until = 0.0
_redis_lock = Lock()


@lru_cache(maxsize=1)
def get_cache():
    try:
        import redis

        return redis.from_url(
            get_settings().redis_url,
            decode_responses=True,
            socket_connect_timeout=0.2,
            socket_timeout=0.2,
            retry_on_timeout=False,
        )
    except Exception:
        return None


def _read_memory_cache(key: str) -> Any | None:
    now = monotonic()
    with _memory_lock:
        entry = _memory_cache.get(key)
        if not entry:
            return None
        expires_at, value = entry
        if expires_at <= now:
            _memory_cache.pop(key, None)
            return None
        return value


def _write_memory_cache(key: str, value: Any, ttl_seconds: int) -> None:
    with _memory_lock:
        _memory_cache[key] = (monotonic() + ttl_seconds, value)


def _delete_memory_cache(*keys: str) -> None:
    with _memory_lock:
        for key in keys:
            _memory_cache.pop(key, None)


def _redis_available() -> bool:
    return monotonic() >= _redis_unavailable_until


def _mark_redis_unavailable() -> None:
    global _redis_unavailable_until
    with _redis_lock:
        _redis_unavailable_until = monotonic() + 5


def read_cache(key: str) -> Any | None:
    local_value = _read_memory_cache(key)
    if not _redis_available():
        increment("cache_hits" if local_value is not None else "cache_misses")
        return local_value
    client = get_cache()
    if client is None:
        _mark_redis_unavailable()
        return local_value
    try:
        value = client.get(key)
        increment("cache_hits" if value else "cache_misses")
        if value:
            parsed = json.loads(value)
            _write_memory_cache(key, parsed, 5)
            return parsed
        _delete_memory_cache(key)
        increment("cache_misses")
        return None
    except Exception:
        increment("cache_unavailable")
        _mark_redis_unavailable()
        return local_value


def write_cache(key: str, value: Any, ttl_seconds: int = 60) -> None:
    _write_memory_cache(key, value, ttl_seconds)
    if not _redis_available():
        return
    client = get_cache()
    if client is None:
        _mark_redis_unavailable()
        return
    try:
        client.setex(key, ttl_seconds, json.dumps(value, default=str))
    except Exception:
        increment("cache_write_errors")
        _mark_redis_unavailable()


def invalidate_cache(*keys: str) -> None:
    if not keys:
        return
    _delete_memory_cache(*keys)
    if not _redis_available():
        return
    client = get_cache()
    if client is None:
        _mark_redis_unavailable()
        return
    try:
        client.delete(*keys)
    except Exception:
        increment("cache_invalidation_errors")
        _mark_redis_unavailable()