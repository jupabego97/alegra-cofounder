"""Autenticación de acceso a la app (token compartido) + rate limiting."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from collections import defaultdict, deque
from typing import Callable

from fastapi import Depends, HTTPException, Request, Response, status
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from app.config import get_settings

COOKIE_NAME = "ac_session"
COOKIE_MAX_AGE = 60 * 60 * 24 * 7  # 7 días


def _serializer() -> URLSafeTimedSerializer:
    settings = get_settings()
    return URLSafeTimedSerializer(
        settings.resolved_secret_key(),
        salt="alegra-cofounder-access-v1",
    )


def create_access_cookie_value() -> str:
    return _serializer().dumps({"auth": True, "nonce": secrets.token_hex(8)})


def verify_access_cookie(value: str | None) -> bool:
    if not value:
        return False
    try:
        data = _serializer().loads(value, max_age=COOKIE_MAX_AGE)
        return bool(data.get("auth"))
    except (BadSignature, SignatureExpired, Exception):
        return False


def constant_time_token_match(provided: str, expected: str) -> bool:
    if not provided or not expected:
        return False
    a = hashlib.sha256(provided.encode("utf-8")).digest()
    b = hashlib.sha256(expected.encode("utf-8")).digest()
    return hmac.compare_digest(a, b)


def set_access_cookie(response: Response, value: str) -> None:
    settings = get_settings()
    response.set_cookie(
        key=COOKIE_NAME,
        value=value,
        httponly=True,
        secure=settings.is_production,
        samesite="lax",
        max_age=COOKIE_MAX_AGE,
        path="/",
    )


def clear_access_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE_NAME, path="/")


def request_has_access(request: Request) -> bool:
    settings = get_settings()
    if not settings.access_protection_enabled:
        return True

    expected = settings.access_token_value()

    # Header preferido para API / automatización
    header = request.headers.get("X-App-Token") or ""
    auth = request.headers.get("Authorization") or ""
    bearer = ""
    if auth.lower().startswith("bearer "):
        bearer = auth[7:].strip()

    if constant_time_token_match(header, expected) or constant_time_token_match(bearer, expected):
        return True

    return verify_access_cookie(request.cookies.get(COOKIE_NAME))


def require_app_access(request: Request) -> None:
    if not request_has_access(request):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="No autorizado. Inicia sesión o envía X-App-Token.",
        )


# --- Rate limit en memoria (por proceso / IP) ---

_hits: dict[str, deque[float]] = defaultdict(deque)


def rate_limit(request: Request) -> None:
    settings = get_settings()
    limit = max(1, settings.rate_limit_per_minute)
    ip = request.client.host if request.client else "unknown"
    now = time.time()
    window = 60.0
    q = _hits[ip]
    while q and now - q[0] > window:
        q.popleft()
    if len(q) >= limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Demasiadas solicitudes. Intenta de nuevo en un minuto.",
        )
    q.append(now)


def protected(deps: list[Callable] | None = None):
    """Atajo: lista de dependencias de protección."""
    base = [Depends(require_app_access), Depends(rate_limit)]
    if deps:
        base.extend(deps)
    return base
