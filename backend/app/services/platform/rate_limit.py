"""Rate limiter distribuido (Redis con fallback thread-safe en memoria).

Protege endpoints sensibles (`/auth/*`, `/ia/*`) contra fuerza bruta y abuso de
cuota (ASVS V2.2.1 / OWASP LLM10:2025) sin agregar dependencias nuevas.
"""
from __future__ import annotations

import math
import threading
import time
from typing import Any

from fastapi import HTTPException, Request

from ...config import settings

_LOCK = threading.Lock()
_MEMORY_BUCKETS: dict[str, tuple[int, float]] = {}
_REDIS_CLIENT: Any = None
_REDIS_INIT_FAILED = False


def reset_rate_limit_store() -> None:
    """Limpia contadores locales (aislamiento entre pruebas)."""
    with _LOCK:
        _MEMORY_BUCKETS.clear()


def _get_redis():
    global _REDIS_CLIENT, _REDIS_INIT_FAILED
    if _REDIS_INIT_FAILED or not settings.redis_url:
        return None
    if _REDIS_CLIENT is not None:
        return _REDIS_CLIENT
    try:
        import redis
        client = redis.from_url(
            settings.redis_url,
            socket_connect_timeout=0.25,
            socket_timeout=0.25,
            decode_responses=True,
        )
        _REDIS_CLIENT = client
        return client
    except Exception:
        _REDIS_INIT_FAILED = True
        return None


def client_ip(request: Request | None) -> str:
    """Extrae IP de origen para llaves de rate limit."""
    if request is None:
        return "internal"
    fwd = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    if fwd:
        return fwd
    return request.client.host if request.client else "unknown"


def _raise_429(retry_after: int) -> None:
    wait_s = max(1, int(retry_after))
    raise HTTPException(
        status_code=429,
        detail={
            "code": "RATE_LIMITED",
            "message": f"Demasiadas solicitudes. Intenta nuevamente en {wait_s} segundos.",
        },
        headers={"Retry-After": str(wait_s)},
    )


def check_rate_limit(key: str, limit: int, window_s: int) -> None:
    """Incrementa el contador de `key` en ventana fija y lanza 429 si excede `limit`."""
    if not settings.rate_limit_enabled or limit <= 0 or window_s <= 0:
        return

    redis_client = _get_redis()
    if redis_client is not None:
        rkey = f"acredittia:rl:{key}"
        try:
            count = int(redis_client.incr(rkey))
            if count == 1:
                redis_client.expire(rkey, window_s)
            if count > limit:
                ttl = redis_client.ttl(rkey)
                _raise_429(ttl if isinstance(ttl, int) and ttl > 0 else window_s)
            return
        except HTTPException:
            raise
        except Exception:
            # Si Redis no responde, degradar limpiamente al store en memoria.
            pass

    now = time.monotonic()
    with _LOCK:
        prev = _MEMORY_BUCKETS.get(key)
        if prev is None or now >= prev[1]:
            count = 1
            reset_at = now + window_s
        else:
            count = prev[0] + 1
            reset_at = prev[1]
        _MEMORY_BUCKETS[key] = (count, reset_at)
        if len(_MEMORY_BUCKETS) > 10_000:
            expired = [k for k, (_, exp) in _MEMORY_BUCKETS.items() if now >= exp]
            for k in expired:
                _MEMORY_BUCKETS.pop(k, None)
        if count > limit:
            _raise_429(math.ceil(reset_at - now))
