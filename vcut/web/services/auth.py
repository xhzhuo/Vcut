"""Authentication and HTML entry domain service."""

from __future__ import annotations

from pathlib import Path

from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse

from vcut.web.context import get_context
from vcut.web.dependencies import get_current_user

WEB_DIR = Path(__file__).resolve().parents[1]

async def index():
    html_path = WEB_DIR / "index.html"
    return HTMLResponse(
        html_path.read_text(encoding="utf-8"),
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
