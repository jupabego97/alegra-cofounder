"""Arranque local: python run.py"""

import os

import uvicorn

from app.config import get_settings


if __name__ == "__main__":
    settings = get_settings()
    port = int(os.getenv("PORT", settings.port))
    uvicorn.run("app.main:app", host=settings.host, port=port, reload=True)
