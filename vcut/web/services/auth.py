"""Authentication and HTML entry domain service."""

from __future__ import annotations

from pathlib import Path

from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse

from vcut.web.context import get_context
from vcut.web.dependencies import get_current_user

WEB_DIR = Path(__file__).resolve().parents[1]
STATIC_VERSION_PLACEHOLDER = "__STATIC_VERSION__"


def _static_asset_version() -> str:
    static_dir = WEB_DIR / "static"
    return str(max(path.stat().st_mtime_ns for path in static_dir.iterdir() if path.is_file()))


async def index():
    html_path = WEB_DIR / "index.html"
    html = html_path.read_text(encoding="utf-8").replace(
        STATIC_VERSION_PLACEHOLDER,
        _static_asset_version(),
    )
    return HTMLResponse(
        html,
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"}
    )


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------
async def login(body: dict, request: Request):
    context = get_context()
    if not context.auth_enabled:
        return {"ok": True, "user": "anonymous"}
    user = (body.get("user") or body.get("username") or "").strip()
    password = body.get("password", "").strip()
    if user == context.auth_user and password == context.auth_password:
        request.session["user"] = user
        return {"ok": True, "user": user}
    raise HTTPException(status_code=401, detail="用户名或密码错误")


async def logout(request: Request):
    request.session.clear()
    return {"ok": True}


async def auth_status(current_user: str = Depends(get_current_user)):
    return {"enabled": get_context().auth_enabled, "user": current_user, "logged_in": True}
