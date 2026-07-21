"""FastAPI dependencies shared by Web domain routers."""

from __future__ import annotations

from fastapi import HTTPException, Request

from vcut.web.context import get_context


def get_current_user(request: Request) -> str:
    context = get_context()
    if not context.auth_enabled:
        return "anonymous"
    user = request.session.get("user")
    if not user:
        raise HTTPException(status_code=401, detail="未登录")
    return str(user)


__all__ = ["get_current_user"]
