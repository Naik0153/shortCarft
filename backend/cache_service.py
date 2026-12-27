import hashlib
import json
import os
import threading
import time
from typing import Any, Dict, Optional, Tuple

import redis

_MEM_LOCK = threading.Lock()
_MEM_STORE: Dict[str, Tuple[float, str]] = {}
_MEM_MAX_ENTRIES = 512

_REDIS_LOCK = threading.Lock()
_REDIS_CLIENT: Optional[redis.Redis] = None
_REDIS_CHECKED_AT: float = 0.0
_REDIS_AVAILABLE: bool = False


def _redis_url() -> str:
    return os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0").strip()


def get_redis_client() -> Optional[redis.Redis]:
    """Return a live Redis client if reachable, re-checking every 15s on disconnect."""
    global _REDIS_CLIENT, _REDIS_CHECKED_AT, _REDIS_AVAILABLE
    url = _redis_url()
    if not url:
        return None

    now = time.monotonic()
    with _REDIS_LOCK:
        if _REDIS_CLIENT is not None and _REDIS_AVAILABLE:
            return _REDIS_CLIENT
        if _REDIS_CLIENT is not None and (now - _REDIS_CHECKED_AT) < 15.0:
            return None

        _REDIS_CHECKED_AT = now
        try:
            client = redis.Redis.from_url(
                url,
                decode_responses=True,
                socket_connect_timeout=1.0,
                socket_timeout=1.0,
            )
            client.ping()
            _REDIS_CLIENT = client
            _REDIS_AVAILABLE = True
            return _REDIS_CLIENT
        except Exception:
            _REDIS_CLIENT = None
            _REDIS_AVAILABLE = False
            return None


def cache_status() -> Dict[str, Any]:
    client = get_redis_client()
    if client is not None:
        return {"backend": "redis", "redis_connected": True, "url": _redis_url()}
    return {
        "backend": "memory-fallback",
        "redis_connected": False,
        "url": _redis_url(),
    }


def make_cache_key(prefix: str, *parts: Any) -> str:
    raw = json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
    return f"shortcraft:{prefix}:{digest}"


def cache_get_json(key: str) -> Optional[Any]:
    client = get_redis_client()
    if client is not None:
        try:
            val = client.get(key)
            if val is not None:
                return json.loads(val)
            return None
        except Exception:
            pass

    now = time.monotonic()
    with _MEM_LOCK:
        entry = _MEM_STORE.get(key)
        if not entry:
            return None
        exp, payload = entry
        if now > exp:
            _MEM_STORE.pop(key, None)
            return None
        return json.loads(payload)


def _is_sensitive_or_error_payload(value: Any) -> bool:
    """Prevent caching error responses or sensitive auth fields."""
    if not isinstance(value, dict):
        return False
    if value.get("error_code") or (isinstance(value.get("detail"), str) and len(value) <= 3):
        return True
    lowered_keys = {str(k).lower() for k in value.keys()}
    sensitive_markers = ("cookie", "cookies", "po_token", "token", "password", "secret", "api_key")
    return any(any(m in k for m in sensitive_markers) for k in lowered_keys)


def cache_set_json(key: str, value: Any, ttl_seconds: int = 3600) -> None:
    if ttl_seconds <= 0 or _is_sensitive_or_error_payload(value):
        return
    payload = json.dumps(value, ensure_ascii=False, default=str)
    client = get_redis_client()
    if client is not None:
        try:
            client.setex(key, ttl_seconds, payload)
            return
        except Exception:
            pass

    now = time.monotonic()
    with _MEM_LOCK:
        if len(_MEM_STORE) >= _MEM_MAX_ENTRIES:
            # Evict oldest/expired entries
            expired = [k for k, (e, _) in _MEM_STORE.items() if now > e]
            for k in expired:
                _MEM_STORE.pop(k, None)
            if len(_MEM_STORE) >= _MEM_MAX_ENTRIES:
                oldest_key = next(iter(_MEM_STORE))
                _MEM_STORE.pop(oldest_key, None)
        _MEM_STORE[key] = (now + ttl_seconds, payload)


def cache_delete(key: str) -> None:
    client = get_redis_client()
    if client is not None:
        try:
            client.delete(key)
        except Exception:
            pass
    with _MEM_LOCK:
        _MEM_STORE.pop(key, None)
