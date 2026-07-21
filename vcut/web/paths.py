"""Validated filesystem paths used by Web domain services."""

from __future__ import annotations

import re
from pathlib import Path

from fastapi import HTTPException

from vcut.web.context import WebContext, get_context

SAFE_NAME_RE = re.compile(r"^[^<>:\"/\\|?*\x00-\x1f]+$")
VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv"}
UPLOAD_EXTENSIONS = VIDEO_EXTENSIONS | {".xlsx", ".json"}


def validate_child_name(value: str, *, field: str) -> str:
    name = str(value or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail=f"{field} 不能为空")
    if name in {".", ".."} or Path(name).name != name or not SAFE_NAME_RE.match(name):
        raise HTTPException(status_code=400, detail=f"{field} 含有不支持的字符")
    return name


def validate_brand_name(value: str) -> str:
    return validate_child_name(value, field="品牌名称")


def validate_filename(value: str) -> str:
    return validate_child_name(value, field="文件名")


def validate_upload_filename(value: str) -> str:
    filename = validate_filename(value)
    suffix = Path(filename).suffix.lower()
    if suffix not in UPLOAD_EXTENSIONS:
        allowed = ", ".join(sorted(UPLOAD_EXTENSIONS))
        raise HTTPException(status_code=400, detail=f"不支持的文件类型，仅支持 {allowed}")
    if suffix == ".xlsx" and filename not in {"切片方案.xlsx", "切片方案.auto.xlsx"}:
        raise HTTPException(status_code=400, detail="切片方案文件必须命名为 切片方案.xlsx 或 切片方案.auto.xlsx")
    if suffix == ".json" and filename != "slice_profile.json":
        raise HTTPException(status_code=400, detail="切片定义文件必须命名为 slice_profile.json")
    return filename


def _context(context: WebContext | None) -> WebContext:
    return context or get_context()


def brand_dir(brand: str, context: WebContext | None = None) -> Path:
    return _context(context).inputs_dir / validate_brand_name(brand)


def artifacts_brand_dir(brand: str, context: WebContext | None = None) -> Path:
    return _context(context).artifacts_dir / validate_brand_name(brand)


def artifact_cache_dir(brand: str, context: WebContext | None = None) -> Path:
    return artifacts_brand_dir(brand, context) / "cache"


def artifact_run_dir(brand: str, video_stem: str, context: WebContext | None = None) -> Path:
    return artifacts_brand_dir(brand, context) / "runs" / validate_child_name(video_stem, field="成品标识")


def artifact_outputs_dir(brand: str, context: WebContext | None = None) -> Path:
    return artifacts_brand_dir(brand, context) / "outputs"


def auto_slice_artifact_dir(brand: str, context: WebContext | None = None) -> Path:
    return artifacts_brand_dir(brand, context) / "auto_slice"


def manual_xlsx_path(brand: str, context: WebContext | None = None) -> Path:
    return brand_dir(brand, context) / "切片方案.xlsx"


def auto_slice_xlsx_path(brand: str, context: WebContext | None = None) -> Path:
    return brand_dir(brand, context) / "切片方案.auto.xlsx"


def slice_profile_path(brand: str, context: WebContext | None = None) -> Path:
    return brand_dir(brand, context) / "slice_profile.json"


def output_brand_dir(brand: str, context: WebContext | None = None) -> Path:
    return _context(context).output_dir / validate_brand_name(brand)


def output_search_dirs(brand: str, context: WebContext | None = None) -> list[Path]:
    return [output_brand_dir(brand, context), artifact_outputs_dir(brand, context), artifacts_brand_dir(brand, context)]


__all__ = [
    "UPLOAD_EXTENSIONS",
    "VIDEO_EXTENSIONS",
    "artifact_cache_dir",
    "artifact_outputs_dir",
    "artifact_run_dir",
    "artifacts_brand_dir",
    "auto_slice_artifact_dir",
    "auto_slice_xlsx_path",
    "brand_dir",
    "manual_xlsx_path",
    "output_brand_dir",
    "output_search_dirs",
    "slice_profile_path",
    "validate_brand_name",
    "validate_child_name",
    "validate_filename",
    "validate_upload_filename",
]
