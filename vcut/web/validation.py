"""Compatibility mapping for typed request validation errors."""

from __future__ import annotations

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


def _detail_for(request: Request, error: dict) -> str:
    path = request.url.path
    field = str((error.get("loc") or [""])[-1])
    message = str(error.get("msg") or "请求内容格式不正确")
    if message.startswith("Value error, "):
        return message.removeprefix("Value error, ")
    if path == "/api/tasks":
        if field == "variants":
            return "生成变体数量必须是数字"
        if field == "labels":
            return "缺少 labels 参数"
    if path.endswith("/auto-slice/result") and field == "segments":
        return "自动切片结果不能为空"
    if "/prompts" in path or path.startswith("/api/review/criteria"):
        return "名称和内容不能为空"
    if path == "/api/brands" and field == "name":
        return "品牌名称 不能为空"
    if path.endswith("/feedback"):
        return "反馈内容格式不正确"
    if path.startswith("/api/brands/") and field == "name":
        return "文件名 不能为空"
    return "请求内容格式不正确"


async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    errors = exc.errors()
    detail = _detail_for(request, errors[0] if errors else {})
    return JSONResponse(status_code=400, content={"detail": detail})


__all__ = ["validation_exception_handler"]
