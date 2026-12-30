import hashlib
import json
import os
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple
from app.config import settings


_SALT = settings.RATE_LIMIT_SALT or os.environ.get("VERCEL_PROJECT_ID") or uuid.getnode().to_bytes(6, "big").hex()
_REDIS_CLIENT = None
_REDIS_LOCK = threading.Lock()
_REDIS_LAST_ERR_TS = 0.0


def _hash_ip(ip: str) -> str:
    """Hash IP in-memory/Redis keys so raw user IPs are never stored persistently."""
    return hashlib.sha256(f"{_SALT}:{ip}".encode("utf-8")).hexdigest()[:24]


def get_redis_client():
    """Return a connected Redis client when USE_REDIS is enabled, or None for in-memory fallback."""
    global _REDIS_CLIENT, _REDIS_LAST_ERR_TS
    if not settings.USE_REDIS:
        return None
    if _REDIS_CLIENT is not None:
        return _REDIS_CLIENT
    # Backoff briefly after failed connection so requests never hang repeatedly
    if time.monotonic() - _REDIS_LAST_ERR_TS < 15.0:
        return None
    with _REDIS_LOCK:
        if _REDIS_CLIENT is not None:
            return _REDIS_CLIENT
        try:
            import redis
            client = redis.from_url(settings.REDIS_URL, socket_timeout=1.5, socket_connect_timeout=1.5, decode_responses=True)
            client.ping()
            _REDIS_CLIENT = client
            return _REDIS_CLIENT
        except Exception:
            _REDIS_LAST_ERR_TS = time.monotonic()
            return None


def check_sliding_rate_limit(
    bucket: str,
    client_ip: str,
    window_seconds: float,
    limit: int,
    fallback_store: Dict[str, List[float]],
) -> Tuple[bool, int]:
    """
    Sliding-window rate limiter backed by Redis ZSET when USE_REDIS=true,
    falling back seamlessly to the local in-memory bucket dictionary.
    Returns `(allowed, retry_after_seconds)`.
    """
    now = time.time()
    cutoff = now - window_seconds

    r = get_redis_client()
    if r is not None:
        key = f"cg:rl:{bucket}:{_hash_ip(client_ip)}"
        member = f"{now:.6f}:{uuid.uuid4().hex[:8]}"
        try:
            pipe = r.pipeline()
            pipe.zremrangebyscore(key, 0, cutoff)
            pipe.zcard(key)
            _, count = pipe.execute()
            if int(count) >= limit:
                oldest = r.zrange(key, 0, 0, withscores=True)
                oldest_ts = oldest[0][1] if oldest else cutoff
                retry_after = max(1, int(window_seconds - (now - oldest_ts)))
                return False, retry_after
            pipe2 = r.pipeline()
            pipe2.zadd(key, {member: now})
            pipe2.expire(key, int(window_seconds) + 5)
            pipe2.execute()
            return True, 0
        except Exception:
            pass

    timestamps = [t for t in fallback_store[client_ip] if t > cutoff]
    if len(timestamps) >= limit:
        fallback_store[client_ip] = timestamps
        retry_after = max(1, int(window_seconds - (now - timestamps[0])))
        return False, retry_after
    timestamps.append(now)
    fallback_store[client_ip] = timestamps
    return True, 0


def save_job_snapshot(kind: str, job_id: str, payload: Dict[str, Any], ttl_seconds: Optional[int] = None) -> None:
    """Persist ephemeral job state to Redis when USE_REDIS=true for multi-worker/restart reads."""
    r = get_redis_client()
    if r is None:
        return
    try:
        ttl = ttl_seconds or settings.FILE_TTL_SECONDS
        r.setex(f"cg:{kind}:{job_id}", max(60, int(ttl)), json.dumps(payload))
    except Exception:
        pass


def load_job_snapshot(kind: str, job_id: str) -> Optional[Dict[str, Any]]:
    r = get_redis_client()
    if r is None:
        return None
    try:
        raw = r.get(f"cg:{kind}:{job_id}")
        if raw:
            return json.loads(raw)
    except Exception:
        pass
    return None
