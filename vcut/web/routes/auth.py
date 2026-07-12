"""Authentication and HTML entry routes."""

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from vcut.web.services import auth as service

router = APIRouter()
router.add_api_route("/", service.index, methods=["GET"], response_class=HTMLResponse)
router.add_api_route("/api/auth/login", service.login, methods=["POST"])
router.add_api_route("/api/auth/logout", service.logout, methods=["POST"])
router.add_api_route("/api/auth/status", service.auth_status, methods=["GET"])

__all__ = ["router"]
