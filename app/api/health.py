from fastapi import APIRouter

from app.config import get_settings

router = APIRouter(tags=["health"])


@router.get("/health")
def health():
    """Healthcheck público mínimo (sin secretos ni detalle de configuración)."""
    settings = get_settings()
    return {
        "status": "ok",
        "app": settings.app_name,
    }
