import threading
import time
from collections import deque
from typing import Deque, Dict

from cache_service import get_redis_client


class RateLimitExceeded(Exception):
    def __init__(self, message: str = "Too many requests. Please slow down and try again shortly."):
        super().__init__(message)
        self.message = message


_LOCK = threading.Lock()
_BUCKETS: Dict[str, Deque[float]] = {}


def check_rate_limit(key: str, max_requests: int, window_seconds: int) -> None:
    client = get_redis_client()
    if client is not None:
        rkey = f"shortcraft:rl:{key}"
        try:
            pipe = client.pipeline()
            pipe.incr(rkey, 1)
            pipe.ttl(rkey)
            count, ttl = pipe.execute()
            if ttl is None or int(ttl) < 0:
                client.expire(rkey, window_seconds)
            if int(count) > max_requests:
                raise RateLimitExceeded(
                    f"Rate limit exceeded ({max_requests} requests per {window_seconds}s). Please wait a moment."
                )
            return
        except RateLimitExceeded:
            raise
        except Exception:
            pass

    now = time.monotonic()
    cutoff = now - window_seconds
    with _LOCK:
        dq = _BUCKETS.get(key)
        if dq is None:
            dq = deque()
            _BUCKETS[key] = dq
        while dq and dq[0] < cutoff:
            dq.popleft()
        if len(dq) >= max_requests:
            raise RateLimitExceeded(
                f"Rate limit exceeded ({max_requests} requests per {window_seconds}s). Please wait a moment."
            )
        dq.append(now)
