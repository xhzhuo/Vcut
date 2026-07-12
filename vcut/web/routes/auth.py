"""Authentication and HTML entry routes."""

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from vcut.web.services import auth as service
from vcut.web.schemas import LoginRequest, payload

router = APIRouter()
router.add_api_route("/", service.index, methods=["GET"], response_class=HTMLResponse)


async def login(body: LoginRequest, request: Request):
    return await service.login(payload(body), request)


router.add_api_route("/api/auth/login", login, methods=["POST"])
router.add_api_route("/api/auth/logout", service.logout, methods=["POST"])
router.add_api_route("/api/auth/status", service.auth_status, methods=["GET"])

__all__ = ["router"]
