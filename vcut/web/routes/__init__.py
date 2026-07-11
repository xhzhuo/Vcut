"""Domain routers for the VCut Web API."""

from vcut.web.routes.auth import router as auth_router
from vcut.web.routes.auto_slice import router as auto_slice_router
from vcut.web.routes.brands import router as brands_router
from vcut.web.routes.outputs import router as outputs_router
from vcut.web.routes.presets import router as presets_router
from vcut.web.routes.tasks import router as tasks_router

__all__ = [
    "auth_router",
    "auto_slice_router",
    "brands_router",
    "outputs_router",
    "presets_router",
    "tasks_router",
]
