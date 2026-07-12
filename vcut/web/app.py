"""VCut FastAPI composition root.

The public ``vcut.web.app:app`` entrypoint and historical helper imports remain
available while route registration and business services live in focused modules.
"""

from __future__ import annotations

import sys
import types

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from fastapi.exceptions import RequestValidationError

from vcut.web import service as _service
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
app.add_exception_handler(RequestValidationError, validation_exception_handler)
app.add_middleware(SessionMiddleware, secret_key=_service.SECRET_KEY, max_age=86400)
app.mount("/static", StaticFiles(directory=str(_service.WEB_DIR / "static")), name="static")

for router in (brands_router, auto_slice_router, tasks_router, outputs_router, auth_router, presets_router):
    app.include_router(router)


# Compatibility exports: existing tests and local integrations import helpers
# from vcut.web.app. Assignments are mirrored to the service module so existing
# monkeypatch/configuration patterns continue to affect endpoint behavior.
for _name in dir(_service):
    if not _name.startswith("__"):
        globals().setdefault(_name, getattr(_service, _name))


class _CompatModule(types.ModuleType):
    def __setattr__(self, name: str, value: object) -> None:
        if hasattr(_service, name):
            setattr(_service, name, value)
        super().__setattr__(name, value)


sys.modules[__name__].__class__ = _CompatModule

__all__ = ["app"]
