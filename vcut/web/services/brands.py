"""Brand, source-file, xlsx, and storage domain service."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

import openpyxl
from fastapi import Depends, File, HTTPException, UploadFile

from vcut.web.context import get_context
from vcut.web.dependencies import get_current_user
from vcut.web.paths import (
    brand_dir as _brand_dir,
    manual_xlsx_path as _manual_xlsx_path,
    validate_brand_name as _validate_brand_name,
    validate_filename as _validate_filename,
    validate_upload_filename as _validate_upload_filename,
)

logger = logging.getLogger(__name__)

INPUTS_LIMIT_GB = 12
OUTPUT_LIMIT_GB = 6


def _dir_size_mb(path: Path) -> float:
    if not path.exists():
        return 0.0
    total = 0
    for f in path.rglob("*"):
        if f.is_file():
            total += f.stat().st_size
    return round(total / 1024 / 1024, 1)


async def storage_usage(current_user: str = Depends(get_current_user)):
    context = get_context()
    inputs_mb = _dir_size_mb(context.inputs_dir)
    output_mb = _dir_size_mb(context.output_dir)
    artifacts_mb = _dir_size_mb(context.artifacts_dir)
    return {
        "inputs": {"used_mb": inputs_mb, "limit_mb": INPUTS_LIMIT_GB * 1024},
        "output": {"used_mb": output_mb, "limit_mb": OUTPUT_LIMIT_GB * 1024},
        "artifacts": {"used_mb": artifacts_mb},
    }


# ---------------------------------------------------------------------------
# API: Brands
# ---------------------------------------------------------------------------
async def list_brands(current_user: str = Depends(get_current_user)):
    inputs_dir = get_context().inputs_dir
    if not inputs_dir.exists():
        return []

    brands = []
    for d in sorted(inputs_dir.iterdir()):
        if not d.is_dir():
            continue
        xlsx = d / "切片方案.xlsx"
        auto_xlsx = d / "切片方案.auto.xlsx"
        profile = d / "slice_profile.json"
        videos = [f for f in d.iterdir() if f.suffix.lower() in (".mp4", ".mov", ".avi", ".mkv")]
        brands.append({
            "name": d.name,
            "video_count": len(videos),
            "has_xlsx": xlsx.exists(),
            "has_auto_xlsx": auto_xlsx.exists(),
            "has_slice_profile": profile.exists(),
        })
    return brands


async def read_brand_xlsx(brand: str, current_user: str = Depends(get_current_user)):
    xlsx_path = _manual_xlsx_path(brand)
    if not xlsx_path.exists():
        raise HTTPException(status_code=404, detail=f"品牌 '{brand}' 无切片方案.xlsx")

    wb = openpyxl.load_workbook(str(xlsx_path), read_only=True, data_only=True)
    ws = wb.active

    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        raise HTTPException(status_code=400, detail="xlsx 为空")

    headers = [str(h).strip() if h else "" for h in rows[0]]

    # Identify label columns (skip 序号 and 视频)
    skip = {"序号", "视频", "video", "videofile", "sourcevideo"}
    labels = [h for h in headers if h and h.lower() not in skip and h.lower() != "序号"]

    # Count data rows with valid video
    video_col = None
    for i, h in enumerate(headers):
        if h.lower() in ("视频", "video", "videofile", "sourcevideo"):
            video_col = i
            break

    data_rows = 0
    if video_col is not None:
        for row in rows[1:]:
            if row[video_col]:
                data_rows += 1

    wb.close()
    return {"labels": labels, "row_count": data_rows}



async def create_brand(body: dict, current_user: str = Depends(get_current_user)):
    name = _validate_brand_name(body.get("name", ""))
    brand_dir = get_context().inputs_dir / name
    if brand_dir.exists():
        raise HTTPException(status_code=409, detail=f"品牌 '{name}' 已存在")
    brand_dir.mkdir(parents=True, exist_ok=True)
    return {"name": name}


async def delete_brand(brand: str, current_user: str = Depends(get_current_user)):
    brand_dir = _brand_dir(brand)
    if not brand_dir.exists():
        raise HTTPException(status_code=404, detail="品牌不存在")
    shutil.rmtree(brand_dir)
    return {"ok": True}


async def list_brand_files(brand: str, current_user: str = Depends(get_current_user)):
    brand_dir = _brand_dir(brand)
    if not brand_dir.exists():
        raise HTTPException(status_code=404, detail="品牌不存在")
    files = []
    for f in sorted(brand_dir.iterdir()):
        if f.is_file():
            files.append({
                "name": f.name,
                "size_mb": round(f.stat().st_size / 1024 / 1024, 1),
                "type": "auto_xlsx" if f.name == "切片方案.auto.xlsx" else "xlsx" if f.name == "切片方案.xlsx" else "profile" if f.name == "slice_profile.json" else "video" if f.suffix.lower() in (".mp4", ".mov", ".avi", ".mkv") else "other",
            })
    return files


async def upload_brand_file(brand: str, file: UploadFile = File(...), current_user: str = Depends(get_current_user)):
    brand_dir = _brand_dir(brand)
    brand_dir.mkdir(parents=True, exist_ok=True)
    filename = _validate_upload_filename(file.filename or "")
    dest = brand_dir / filename
    if dest.exists():
        raise HTTPException(status_code=409, detail=f"文件 '{filename}' 已存在，请先删除旧文件")
    content = await file.read()
    dest.write_bytes(content)
    logger.info("Uploaded %s to %s (%d bytes)", filename, brand_dir, len(content))
    return {"name": filename, "size_mb": round(len(content) / 1024 / 1024, 1)}


async def delete_brand_file(brand: str, filename: str, current_user: str = Depends(get_current_user)):
    file_path = _brand_dir(brand) / _validate_filename(filename)
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="文件不存在")
    file_path.unlink()
    return {"ok": True}

