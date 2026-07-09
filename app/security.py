"""Utilidades de seguridad: redacción de secretos y sanitización de errores."""

from __future__ import annotations

import re
from typing import Any

from app.config import get_settings

_REDACTED = "[REDACTED]"

# Patrones típicos de secretos en texto libre / excepciones
_SECRET_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"sk-[A-Za-z0-9_\-]{10,}"),
    re.compile(r"sk-proj-[A-Za-z0-9_\-]{10,}"),
    re.compile(r"(?i)(api[_-]?key|token|secret|password|authorization)\s*[:=]\s*['\"]?([^\s'\"]+)"),
    re.compile(r"(?i)basic\s+[A-Za-z0-9+/=]{8,}"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9\-._~+/]+=*"),
]


def _known_secrets() -> list[str]:
    settings = get_settings()
    values = [
        settings.openai_key(),
        settings.alegra_token_value(),
        settings.access_token_value(),
        settings.secret_key.get_secret_value(),
    ]
    return [v for v in values if v and len(v) >= 6]


def redact_secrets(text: str) -> str:
    """Elimina secretos conocidos y patrones típicos de un string."""
    if not text:
        return text
    out = text
    for secret in _known_secrets():
        if secret and secret in out:
            out = out.replace(secret, _REDACTED)
        # También variantes base64 parciales / email:token
        email = get_settings().alegra_email
        if email and secret:
            combo = f"{email}:{secret}"
            if combo in out:
                out = out.replace(combo, _REDACTED)
    for pattern in _SECRET_PATTERNS:
        out = pattern.sub(_REDACTED, out)
    return out


def safe_error_message(exc: BaseException, *, public: str = "Error interno del servidor") -> str:
    """Mensaje seguro para respuestas HTTP: nunca incluye secretos ni stack traces."""
    raw = redact_secrets(str(exc))
    # Evitar filtrar detalles internos en producción
    settings = get_settings()
    if settings.is_production:
        # Solo mensajes de negocio cortos y ya controlados
        if isinstance(exc, RuntimeError) and "no está configurada" in raw.lower():
            return redact_secrets(raw)
        if "alegra" in raw.lower() and "configurado" in raw.lower():
            return redact_secrets(raw)
        return public
    return raw or public


def sanitize_public_payload(data: Any) -> Any:
    """Sanitiza estructuras que podrían ir al cliente (sin secretos)."""
    if isinstance(data, str):
        return redact_secrets(data)
    if isinstance(data, dict):
        blocked = {
            "authorization",
            "api_key",
            "apikey",
            "token",
            "secret",
            "password",
            "openai_api_key",
            "alegra_token",
            "access_token",
        }
        return {
            k: ("[REDACTED]" if str(k).lower() in blocked else sanitize_public_payload(v))
            for k, v in data.items()
        }
    if isinstance(data, list):
        return [sanitize_public_payload(x) for x in data]
    return data
