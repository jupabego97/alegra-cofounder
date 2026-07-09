from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pathlib import Path

from app.auth import (
    clear_access_cookie,
    constant_time_token_match,
    create_access_cookie_value,
    rate_limit,
    request_has_access,
    set_access_cookie,
)
from app.config import get_settings

router = APIRouter(tags=["auth"])
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parent.parent / "templates"))


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    settings = get_settings()
    if not settings.access_protection_enabled:
        return RedirectResponse("/", status_code=302)
    if request_has_access(request):
        return RedirectResponse("/", status_code=302)
    return templates.TemplateResponse(
        "login.html",
        {
            "request": request,
            "app_name": settings.app_name,
            "error": None,
        },
    )


@router.post("/login")
async def login_submit(request: Request, token: str = Form(...)):
    settings = get_settings()
    rate_limit(request)
    if not settings.access_protection_enabled:
        return RedirectResponse("/", status_code=302)

    if not constant_time_token_match(token.strip(), settings.access_token_value()):
        return templates.TemplateResponse(
            "login.html",
            {
                "request": request,
                "app_name": settings.app_name,
                "error": "Token incorrecto",
            },
            status_code=401,
        )

    response = RedirectResponse("/", status_code=302)
    set_access_cookie(response, create_access_cookie_value())
    return response


@router.post("/logout")
def logout():
    response = RedirectResponse("/login", status_code=302)
    clear_access_cookie(response)
    return response
