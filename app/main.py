import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.base import BaseHTTPMiddleware

from app.api import auth_routes, chat, health
from app.auth import request_has_access
from app.config import get_settings
from app.db import init_db
from app.security import redact_secrets, safe_error_message

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent

# Rutas públicas (sin cookie / token de acceso)
PUBLIC_PATHS = {"/health", "/login"}
PUBLIC_PREFIXES = ("/static/",)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Cache-Control"] = "no-store"
        # No filtrar secretos en headers custom
        return response


class AccessGateMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        settings = get_settings()
        path = request.url.path

        if not settings.access_protection_enabled:
            return await call_next(request)

        if path in PUBLIC_PATHS or any(path.startswith(p) for p in PUBLIC_PREFIXES):
            return await call_next(request)

        if request_has_access(request):
            return await call_next(request)

        # API → 401 JSON; navegador → login
        accept = request.headers.get("accept", "")
        if path.startswith("/api") or "application/json" in accept:
            return JSONResponse(
                {"detail": "No autorizado. Inicia sesión o envía X-App-Token."},
                status_code=401,
            )
        return RedirectResponse("/login", status_code=302)


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    settings = get_settings()
    if settings.is_production and not settings.access_protection_enabled:
        logger.warning(
            "APP_ACCESS_TOKEN no está configurado. La app queda pública. "
            "Define APP_ACCESS_TOKEN en producción."
        )
    logger.info(
        "Starting %s | alegra=%s openai=%s country=%s access_gate=%s",
        settings.app_name,
        settings.alegra_configured,
        settings.openai_configured,
        settings.alegra_country,
        settings.access_protection_enabled,
    )
    yield


app = FastAPI(
    title="Alegra Cofounder",
    version="0.1.0",
    lifespan=lifespan,
    docs_url=None,  # no exponer Swagger en producción
    redoc_url=None,
    openapi_url=None,
)
init_db()

app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(AccessGateMiddleware)

app.include_router(health.router)
app.include_router(auth_routes.router)
app.include_router(chat.router)

app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.error("Unhandled error on %s: %s", request.url.path, redact_secrets(str(exc)))
    return JSONResponse(
        status_code=500,
        content={"detail": safe_error_message(exc)},
    )


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    settings = get_settings()
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "app_name": settings.app_name,
            "alegra_ok": settings.alegra_configured,
            "openai_ok": settings.openai_configured,
            "country": settings.alegra_country,
            "access_gate": settings.access_protection_enabled,
        },
    )
