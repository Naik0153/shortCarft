import threading
import time
from collections import deque
from typing import Deque, Dict

from cache_service import get_redis_client


class RateLimitExceeded(Exception):
    def __init__(
        self,
        message: str = "Too many requests. Please slow down and try again shortly.",
        retry_after_seconds: int = 10,
    ):
        super().__init__(message)
        self.message = message
        self.retry_after_seconds = max(1, int(retry_after_seconds))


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
                wait_sec = max(1, int(ttl) if ttl and int(ttl) > 0 else window_seconds)
                raise RateLimitExceeded(
                    f"Rate limit exceeded ({max_requests} requests per {window_seconds}s). Please wait {wait_sec}s.",
                    retry_after_seconds=wait_sec,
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
            wait_sec = max(1, int(window_seconds - (now - dq[0])) + 1)
            raise RateLimitExceeded(
                f"Rate limit exceeded ({max_requests} requests per {window_seconds}s). Please wait {wait_sec}s.",
                retry_after_seconds=wait_sec,
            )
        dq.append(now)
