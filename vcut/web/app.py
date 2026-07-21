"""VCut FastAPI composition root."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from fastapi.exceptions import RequestValidationError

from vcut.web.context import get_context
from vcut.web.routes import (
    auth_router,
    auto_slice_router,
    brands_router,
    outputs_router,
    presets_router,
    tasks_router,
)
from vcut.web.validation import validation_exception_handler


app = FastAPI(title="VCut")
WEB_DIR = Path(__file__).parent
app.add_exception_handler(RequestValidationError, validation_exception_handler)
app.add_middleware(SessionMiddleware, secret_key=get_context().secret_key, max_age=86400)
app.mount("/static", StaticFiles(directory=str(WEB_DIR / "static")), name="static")

for router in (brands_router, auto_slice_router, tasks_router, outputs_router, auth_router, presets_router):
    app.include_router(router)

__all__ = ["WEB_DIR", "app"]
