"""Rendered output, edit-plan, and feedback domain service."""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any

from fastapi import Depends, HTTPException
from fastapi.responses import FileResponse

from vcut.web.context import get_context
from vcut.web.dependencies import get_current_user
from vcut.web.paths import (
    artifact_cache_dir as _artifact_cache_dir,
    artifact_outputs_dir as _artifact_outputs_dir,
    artifact_run_dir as _artifact_run_dir,
    artifacts_brand_dir as _artifacts_brand_dir,
    output_search_dirs as _output_search_dirs,
    validate_brand_name as _validate_brand_name,
    validate_filename as _validate_filename,
)

def _find_brand_outputs(brand: str) -> list[Path]:
    """Find all output mp4 files for a brand across output and artifacts dirs."""
    seen: set[str] = set()
    results: list[Path] = []
    for search_dir in _output_search_dirs(brand):
        if not search_dir.exists():
            continue
        for f in sorted(search_dir.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True):
            key = f.name
            if key not in seen:
                seen.add(key)
                results.append(f)
    return results


def _find_edit_plan_for_video(brand: str, video_name: str) -> dict | None:
    """Find the edit plan associated with a video."""
    brand_dir = _artifacts_brand_dir(brand)
    if not brand_dir.exists():
        return None

    stem = Path(video_name).stem

    # Primary: runs/{video_stem}/edit_plan.json (current pipeline convention)
    exact = _artifact_run_dir(brand, stem) / "edit_plan.json"
    if exact.exists():
        try:
            return json.loads(exact.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass

    legacy_exact = brand_dir / f"edit_plan_{stem}.json"
    if legacy_exact.exists():
        try:
            return json.loads(legacy_exact.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass

    # Legacy fallback: only use edit_plan.json when no per-video plan exists.
    # Showing the newest unrelated plan is worse than showing no plan.
    single = brand_dir / "edit_plan.json"
    if single.exists() and not list(brand_dir.glob("edit_plan_*.json")):
        try:
            return json.loads(single.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass

    return None


def _load_feedback(brand: str, video_name: str) -> dict | None:
    stem = Path(video_name).stem
    for fb_path in [
        _artifact_run_dir(brand, stem) / "feedback.json",
        get_context().artifacts_dir / brand / "feedback" / f"{stem}.json",
    ]:
        if not fb_path.exists():
            continue
        try:
            return json.loads(fb_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
    return None


def _load_segment_label_map(brand: str) -> dict[str, str]:
    """Load segment_id -> label mapping from manual_segments.json."""
    for seg_path in [_artifact_cache_dir(brand) / "manual_segments.json", get_context().artifacts_dir / brand / "manual_segments.json"]:
        if not seg_path.exists():
            continue
        try:
            segments = json.loads(seg_path.read_text(encoding="utf-8"))
            return {s["segment_id"]: s.get("label", "") for s in segments if "segment_id" in s}
        except (json.JSONDecodeError, OSError):
            continue
    return {}


def _enrich_plan_with_labels(plan: list[dict], label_map: dict[str, str]) -> list[dict]:
    """Add label field to each plan item from segment label map."""
    enriched = []
    for item in plan:
        item = dict(item)
        seg_id = item.get("segment_id", "")
        item["label"] = label_map.get(seg_id, "")
        enriched.append(item)
    return enriched


async def list_brand_outputs(brand: str, current_user: str = Depends(get_current_user)):
    brand = _validate_brand_name(brand)
    outputs = _find_brand_outputs(brand)
    label_map = _load_segment_label_map(brand)
    results = []
    for vpath in outputs:
        plan = _find_edit_plan_for_video(brand, vpath.name)
        if plan and label_map:
            plan = _enrich_plan_with_labels(plan, label_map)
        feedback = _load_feedback(brand, vpath.name)
        stat = vpath.stat()
        results.append({
            "name": vpath.name,
            "size_mb": round(stat.st_size / 1024 / 1024, 1),
            "created_at": time.strftime("%Y-%m-%d %H:%M", time.localtime(stat.st_mtime)),
            "plan": plan,
            "feedback": feedback,
        })
    return results


async def get_edit_plan(brand: str, filename: str, current_user: str = Depends(get_current_user)):
    brand = _validate_brand_name(brand)
    filename = _validate_filename(filename)
    plan = _find_edit_plan_for_video(brand, filename)
    if plan is None:
        raise HTTPException(status_code=404, detail="未找到对应的 edit plan")
    label_map = _load_segment_label_map(brand)
    if label_map:
        plan = _enrich_plan_with_labels(plan, label_map)
    return plan


async def save_feedback(brand: str, filename: str, body: dict, current_user: str = Depends(get_current_user)):
    brand = _validate_brand_name(brand)
    filename = _validate_filename(filename)
    fb_path = _artifact_run_dir(brand, Path(filename).stem) / "feedback.json"
    fb_path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "video": filename,
        "brand": brand,
        "rating": body.get("rating", 0),
        "comment": body.get("comment", ""),
        "tags": body.get("tags", []),
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    fb_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


async def rename_output(brand: str, filename: str, body: dict, current_user: str = Depends(get_current_user)):
    brand = _validate_brand_name(brand)
    filename = _validate_filename(filename)
    new_name = _validate_filename(body.get("name", ""))
    if not new_name.endswith(".mp4"):
        new_name += ".mp4"
    if Path(new_name).suffix.lower() != ".mp4":
        raise HTTPException(status_code=400, detail="成品文件必须是 .mp4")

    # Find the file
    for search_dir in _output_search_dirs(brand):
        old_path = search_dir / filename
        if old_path.exists():
            new_path = search_dir / new_name
            if new_path.exists():
                raise HTTPException(status_code=409, detail="目标文件名已存在")
            old_stem = Path(filename).stem
            new_stem = Path(new_name).stem
            run_old = _artifact_run_dir(brand, old_stem)
            run_new = _artifact_run_dir(brand, new_stem)
            legacy_plan_old = _artifacts_brand_dir(brand) / f"edit_plan_{old_stem}.json"
            legacy_plan_new = _artifacts_brand_dir(brand) / f"edit_plan_{new_stem}.json"
            if run_old.exists() and run_new.exists():
                raise HTTPException(status_code=409, detail="目标剪辑方案文件已存在")
            if legacy_plan_old.exists() and legacy_plan_new.exists():
                raise HTTPException(status_code=409, detail="目标剪辑方案文件已存在")
            old_path.rename(new_path)
            if run_old.exists():
                run_old.rename(run_new)
            if legacy_plan_old.exists():
                legacy_plan_old.rename(legacy_plan_new)
            return {"ok": True, "new_name": new_name}

    raise HTTPException(status_code=404, detail="文件不存在")


async def delete_output(brand: str, filename: str, current_user: str = Depends(get_current_user)):
    brand = _validate_brand_name(brand)
    filename = _validate_filename(filename)
    deleted = False
    for search_dir in _output_search_dirs(brand):
        fpath = search_dir / filename
        if fpath.exists():
            fpath.unlink()
            deleted = True
    if not deleted:
        raise HTTPException(status_code=404, detail="文件不存在")
    stem = Path(filename).stem
    run_dir = _artifact_run_dir(brand, stem)
    if run_dir.exists():
        shutil.rmtree(run_dir, ignore_errors=True)
    fb_path = _artifacts_brand_dir(brand) / "feedback" / f"{stem}.json"
    if fb_path.exists():
        fb_path.unlink()
    brand_dir = _artifacts_brand_dir(brand)
    if brand_dir.exists():
        exact_plan = brand_dir / f"edit_plan_{stem}.json"
        if exact_plan.exists():
            try:
                exact_plan.unlink()
            except OSError:
                pass
    return {"ok": True}


async def download_output(brand: str, filename: str, current_user: str = Depends(get_current_user)):
    brand = _validate_brand_name(brand)
    filename = _validate_filename(filename)
    for search_dir in _output_search_dirs(brand):
        fpath = search_dir / filename
        if fpath.exists():
            return FileResponse(str(fpath), media_type="video/mp4", filename=filename)
    raise HTTPException(status_code=404, detail="文件不存在")

