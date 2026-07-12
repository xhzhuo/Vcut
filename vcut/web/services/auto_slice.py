"""Automatic slicing domain service."""

from __future__ import annotations

import json
import logging
import os
import shutil
import sys
import threading
import uuid
from pathlib import Path
from typing import Any

from fastapi import Depends, HTTPException

from vcut.auto_slice.profile import DEFAULT_SLICE_PROFILE, normalize_slice_profile, write_slice_profile
from vcut.auto_slice.xlsx_writer import write_auto_slice_xlsx
from vcut.web.context import get_context
from vcut.web.dependencies import get_current_user
from vcut.web.errors import public_pipeline_error, write_task_error_log
from vcut.web.paths import (
    VIDEO_EXTENSIONS as _VIDEO_EXTENSIONS,
    auto_slice_artifact_dir as _auto_slice_artifact_dir,
    auto_slice_xlsx_path as _auto_slice_xlsx_path,
    brand_dir as _brand_dir,
    manual_xlsx_path as _manual_xlsx_path,
    slice_profile_path as _slice_profile_path,
    validate_brand_name as _validate_brand_name,
    validate_filename as _validate_filename,
)
from vcut.web.task_progress import detect_auto_slice_progress, refresh_running_tasks
from vcut.web.tasks import AutoSliceTask, public_task_dict, record_task_failure, run_logged_process

logger = logging.getLogger(__name__)
_tasks = get_context().manual_tasks
_auto_slice_tasks = get_context().auto_slice_tasks
_lock = get_context().task_lock

_AUTO_SLICE_STAGE_ORDER = [
    ("transcripts", "transcripts.json", 18),
    ("shot_detect", "shots.json", 28),
    ("visual_queries", "visual_queries.json", 34),
    ("visual_scan", "visual_frames.json", 48),
    ("candidates", "candidates.json", 58),
    ("visual_candidates", "visual_candidates.json", 64),
    ("label_match", "label_matches.json", 72),
    ("refine", "refined_segments.json", 86),
    ("xlsx", "切片方案.auto.xlsx", 100),
]


def _brand_videos(brand: str) -> list[Path]:
    brand_dir = _brand_dir(brand)
    if not brand_dir.exists():
        return []
    return sorted(path for path in brand_dir.iterdir() if path.is_file() and path.suffix.lower() in _VIDEO_EXTENSIONS)


def _load_brand_slice_profile(brand: str) -> dict[str, Any]:
    path = _slice_profile_path(brand)
    if not path.exists():
        return normalize_slice_profile(DEFAULT_SLICE_PROFILE)
    try:
        return normalize_slice_profile(json.loads(path.read_text(encoding="utf-8")))
    except (json.JSONDecodeError, OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"切片定义无法读取：{exc}") from exc


def _write_brand_slice_profile(brand: str, profile: dict[str, Any]) -> dict[str, Any]:
    normalized = normalize_slice_profile(profile)
    write_slice_profile(normalized, _slice_profile_path(brand))
    return normalized


def _auto_slice_task_dict(task: AutoSliceTask) -> dict[str, Any]:
    return public_task_dict(task, output_xlsx=task.output_xlsx)


def _run_auto_slice_task(task: AutoSliceTask) -> None:
    try:
        brand_dir = _brand_dir(task.brand)
        profile_path = _slice_profile_path(task.brand)
        output_path = _auto_slice_xlsx_path(task.brand)
        task.output_xlsx = str(output_path)
        cmd = [
            sys.executable,
            "main.py",
            "--auto-slice-dir",
            str(brand_dir),
            "--slice-profile",
            str(profile_path),
            "--auto-slice-output",
            str(output_path),
            "--group-name",
            task.brand,
        ]
        env = os.environ.copy()
        env["VCUT_ARTIFACTS_DIR"] = str(get_context().artifacts_dir)
        logger.info("Starting auto-slice pipeline: %s", " ".join(cmd))
        returncode, output_lines = run_logged_process(
            task,
            cmd,
            env=env,
            cwd=str(Path(__file__).resolve().parents[3]),
            log_prefix="auto-slice",
            logger=logger,
        )
        if task.status == "aborted":
            return
        if returncode != 0:
            detect_auto_slice_progress(task)
            if not task.stage or task.stage == "starting":
                task.stage = "failed"
                task.progress = max(task.progress, 5)
            tail = "\n".join(output_lines[-30:]) if output_lines else "(no output)"
            raw_error = f"Auto-slice exited with code {returncode}\n\n--- last output ---\n{tail}"
            write_task_error_log(task.brand, raw_error)
            record_task_failure(task, raw_error, public_pipeline_error(raw_error))
            logger.error("Auto-slice failed (exit %d): %s", returncode, tail)
            return
        detect_auto_slice_progress(task)
        if task.status != "done":
            task.status = "done"
            task.stage = "complete"
            task.progress = 100
    except Exception as exc:
        if task.status == "aborted":
            return
        logger.exception("Auto-slice failed")
        detect_auto_slice_progress(task)
        if not task.stage or task.stage == "starting":
            task.stage = "failed"
            task.progress = max(task.progress, 5)
        write_task_error_log(task.brand, str(exc))
        record_task_failure(task, str(exc), public_pipeline_error(str(exc)))
    finally:
        task.process = None


def _auto_slice_result_payload(brand: str) -> dict[str, Any]:
    refined_path = _auto_slice_artifact_dir(brand) / "refined_segments.json"
    if not refined_path.exists():
        raise HTTPException(status_code=404, detail="暂无自动切片结果")
    try:
        segments = json.loads(refined_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise HTTPException(status_code=400, detail="自动切片结果无法读取") from exc
    profile = _load_brand_slice_profile(brand)
    return {
        "xlsx_name": "切片方案.auto.xlsx",
        "labels": [label["name"] for label in profile["labels"]],
        "segments": segments if isinstance(segments, list) else [],
    }


def _save_auto_slice_result(brand: str, segments: list[dict[str, Any]]) -> dict[str, Any]:
    if not isinstance(segments, list) or not segments:
        raise HTTPException(status_code=400, detail="自动切片结果不能为空")
    profile = _load_brand_slice_profile(brand)
    allowed_labels = {label["name"] for label in profile["labels"]}
    brand_dir = _brand_dir(brand)
    normalized: list[dict[str, Any]] = []
    for idx, row in enumerate(segments, start=1):
        video_file = _validate_filename(str(row.get("video_file") or row.get("video") or ""))
        source = brand_dir / video_file
        if not source.exists() or source.suffix.lower() not in _VIDEO_EXTENSIONS:
            raise HTTPException(status_code=400, detail=f"素材文件不存在：{video_file}")
        label = str(row.get("label", "")).strip()
        if label not in allowed_labels:
            raise HTTPException(status_code=400, detail=f"未知标签：{label}")
        try:
            start = round(float(row.get("start", 0.0)), 3)
            end = round(float(row.get("end", 0.0)), 3)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="时间范围必须是数字") from None
        if end <= start:
            raise HTTPException(status_code=400, detail="结束时间必须大于开始时间")
        normalized.append(
            {
                "segment_id": str(row.get("segment_id") or f"auto_{idx:04d}"),
                "video_file": video_file,
                "src_video": str(source.resolve(strict=False)),
                "label": label,
                "start": start,
                "end": end,
                "duration": round(end - start, 3),
                "confidence": round(float(row.get("confidence", 0.0) or 0.0), 3),
                "reason": str(row.get("reason", "")).strip(),
                "boundary_method": str(row.get("boundary_method", "manual_edit")).strip() or "manual_edit",
            }
        )
    artifact_dir = _auto_slice_artifact_dir(brand)
    artifact_dir.mkdir(parents=True, exist_ok=True)
    refined_path = artifact_dir / "refined_segments.json"
    refined_path.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8")
    output_path = write_auto_slice_xlsx(segments=normalized, profile=profile, output_path=_auto_slice_xlsx_path(brand), video_files=[path.name for path in _brand_videos(brand)])
    shutil.copy2(output_path, artifact_dir / "切片方案.auto.xlsx")
    return _auto_slice_result_payload(brand)


async def get_slice_profile(brand: str, defaults: bool = False, current_user: str = Depends(get_current_user)):
    brand = _validate_brand_name(brand)
    if not _brand_dir(brand).exists():
        raise HTTPException(status_code=404, detail="品牌不存在")
    if defaults:
        return normalize_slice_profile(DEFAULT_SLICE_PROFILE)
    return _load_brand_slice_profile(brand)


async def save_slice_profile(brand: str, body: dict, current_user: str = Depends(get_current_user)):
    brand = _validate_brand_name(brand)
    if not _brand_dir(brand).exists():
        raise HTTPException(status_code=404, detail="品牌不存在")
    try:
        return _write_brand_slice_profile(brand, body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


async def create_auto_slice_task(brand: str, current_user: str = Depends(get_current_user)):
    brand = _validate_brand_name(brand)
    if not _brand_dir(brand).exists():
        raise HTTPException(status_code=404, detail="品牌不存在")
    if not _brand_videos(brand):
        raise HTTPException(status_code=400, detail="请先上传视频素材")
    profile = _load_brand_slice_profile(brand)
    _write_brand_slice_profile(brand, profile)
    with _lock:
        refresh_running_tasks()
        if any(t.status == "running" for t in _tasks.values()) or any(t.status == "running" for t in _auto_slice_tasks.values()):
            raise HTTPException(status_code=429, detail="已有任务在运行，请等待完成")
    task_id = uuid.uuid4().hex[:12]
    task = AutoSliceTask(
        id=task_id,
        brand=brand,
        status="running",
        stage="starting",
        progress=0,
        output_xlsx=str(_auto_slice_xlsx_path(brand)),
    )
    with _lock:
        _auto_slice_tasks[task_id] = task
    thread = threading.Thread(target=_run_auto_slice_task, args=(task,), daemon=True)
    thread.start()
    return {"id": task_id, "status": "running"}


async def get_auto_slice_task(task_id: str, current_user: str = Depends(get_current_user)):
    task = _auto_slice_tasks.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    detect_auto_slice_progress(task)
    return _auto_slice_task_dict(task)


async def get_auto_slice_result(brand: str, current_user: str = Depends(get_current_user)):
    brand = _validate_brand_name(brand)
    return _auto_slice_result_payload(brand)


async def save_auto_slice_result(brand: str, body: dict, current_user: str = Depends(get_current_user)):
    brand = _validate_brand_name(brand)
    return _save_auto_slice_result(brand, body.get("segments", []))


async def confirm_auto_slice_result(brand: str, body: dict, current_user: str = Depends(get_current_user)):
    brand = _validate_brand_name(brand)
    auto_path = _auto_slice_xlsx_path(brand)
    if not auto_path.exists():
        artifact_auto = _auto_slice_artifact_dir(brand) / "切片方案.auto.xlsx"
        if artifact_auto.exists():
            auto_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(artifact_auto, auto_path)
        else:
            raise HTTPException(status_code=404, detail="暂无自动切片方案")
    manual_path = _manual_xlsx_path(brand)
    overwrite = bool(body.get("overwrite", False))
    if manual_path.exists() and not overwrite:
        raise HTTPException(status_code=409, detail="正式切片方案已存在，需要确认覆盖")
    shutil.copy2(auto_path, manual_path)
    return {"ok": True, "filename": manual_path.name}

