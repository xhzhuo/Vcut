"""Manual render task domain service."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import uuid
from pathlib import Path
from typing import Any

from fastapi import Depends, HTTPException
from fastapi.responses import FileResponse

from vcut.core.pipeline_paths import variant_output_path
from vcut.web.context import get_context
from vcut.web.dependencies import get_current_user
from vcut.web.errors import public_pipeline_error, write_task_error_log
from vcut.web.paths import (
    artifact_outputs_dir as _artifact_outputs_dir,
    artifacts_brand_dir as _artifacts_brand_dir,
    manual_xlsx_path as _manual_xlsx_path,
    output_brand_dir as _output_brand_dir,
    output_search_dirs as _output_search_dirs,
    validate_brand_name as _validate_brand_name,
)
from vcut.web.task_progress import detect_manual_progress, refresh_running_tasks
from vcut.web.tasks import Task, public_task_dict, record_task_failure, run_logged_process

logger = logging.getLogger(__name__)
def _find_output_video(task: Task) -> str | None:
    """Find the actual output video after pipeline completes."""
    # Check the expected path first
    if task.output_file and Path(task.output_file).exists():
        return task.output_file
    for search_dir in _output_search_dirs(task.brand):
        if search_dir.exists():
            task_specific = search_dir / f"{task.id}.mp4"
            if task_specific.exists():
                return str(task_specific)
    return None


def _task_output_path(task: Task, index: int) -> Path | None:
    if not task.output_file:
        return None
    return Path(variant_output_path(task.output_file, index))


def _task_outputs(task: Task) -> list[dict[str, Any]]:
    outputs: list[dict[str, Any]] = []
    count = max(1, int(task.variants or 1))
    for index in range(1, count + 1):
        path = _task_output_path(task, index)
        if not path or not path.exists():
            continue
        outputs.append(
            {
                "index": index,
                "name": path.name,
                "size_mb": round(path.stat().st_size / 1024 / 1024, 1),
                "url": f"/api/tasks/{task.id}/download/{index}",
            }
        )
    return outputs


def _is_writable_dir(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".vcut_write_probe_{uuid.uuid4().hex}"
        probe.mkdir()
        probe.rmdir()
        return True
    except OSError as exc:
        logger.warning("Output directory is not writable: %s (%s)", path, exc)
        return False


def _select_task_output_dir(brand: str) -> Path:
    output_dir = _output_brand_dir(brand)
    if _is_writable_dir(output_dir):
        return output_dir.resolve(strict=False)
    artifacts_dir = _artifact_outputs_dir(brand)
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    return artifacts_dir.resolve(strict=False)


def _cleanup_brand_artifacts(brand: str) -> None:
    """Keep historical edit artifacts intact.

    Progress detection is task-scoped by timestamp and task id, so old edit
    plans/reviews remain available as audit records for generated videos.
    """
    brand_dir = _artifacts_brand_dir(brand)
    if not brand_dir.exists():
        return
    logger.info("Preserving historical artifacts for brand: %s", brand)

def _run_manual_pipeline(task: Task) -> None:
    try:
        inputs_dir = get_context().inputs_dir
        xlsx_path = str(inputs_dir / task.brand / "切片方案.xlsx")
        video_dir = str(inputs_dir / task.brand)
        output_path = str(_select_task_output_dir(task.brand) / f"{task.id}.mp4")
        task.output_file = output_path

        # Ensure output dir exists
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)

        cmd = [
            sys.executable, "main.py",
            "--manual-xlsx", xlsx_path,
            "--manual-video-dir", video_dir,
            "--labels", *task.labels,
            "--output-video", output_path,
            "--manual-variants", str(task.variants),
            "--group-name", task.brand,
            "--manual-use-asr-llm",
        ]

        if task.selection_optimizer:
            cmd.append("--manual-selection-optimizer")

        if task.unique_src_video:
            cmd.append("--manual-unique-src-video")

        logger.info("use_understanding=%s", task.use_understanding)
        if task.use_understanding:
            cmd.append("--manual-use-understanding")

        if task.goal:
            cmd.extend(["--manual-goal", task.goal])

        if task.review_criteria.strip():
            cmd.extend(["--manual-review-criteria", task.review_criteria.strip()])

        env = os.environ.copy()
        env["VCUT_ARTIFACTS_DIR"] = str(get_context().artifacts_dir)

        logger.info("Starting manual pipeline: %s", " ".join(cmd))
        returncode, output_lines = run_logged_process(
            task,
            cmd,
            env=env,
            cwd=str(Path(__file__).resolve().parents[3]),
            log_prefix="pipeline",
            logger=logger,
        )

        # If user aborted, don't overwrite the status
        if task.status == "aborted":
            return

        if returncode != 0:
            tail = "\n".join(output_lines[-30:]) if output_lines else "(no output)"
            raw_error = f"Pipeline exited with code {returncode}\n\n--- last output ---\n{tail}"
            write_task_error_log(task.brand, raw_error)
            record_task_failure(task, raw_error, public_pipeline_error(raw_error))
            logger.error("Pipeline failed (exit %d): %s", returncode, tail)
        else:
            # Find actual output file (pipeline may have redirected the path)
            actual = _find_output_video(task)
            if actual:
                task.output_file = actual
            detect_manual_progress(task)
            if task.status != "done":
                task.status = "done"
                task.stage = "complete"
                task.progress = 100

    except Exception as exc:
        if task.status == "aborted":
            return
        logger.exception("Pipeline failed")
        raw_error = str(exc)
        record_task_failure(task, raw_error, public_pipeline_error(raw_error))
    finally:
        task.process = None



async def create_task(body: dict, current_user: str = Depends(get_current_user)):
    brand = _validate_brand_name(body.get("brand", ""))

    xlsx_path = _manual_xlsx_path(brand)
    if not xlsx_path.exists():
        raise HTTPException(status_code=404, detail=f"品牌 '{brand}' 无切片方案.xlsx")

    labels = [str(label).strip() for label in body.get("labels", []) if str(label).strip()]
    if not labels:
        raise HTTPException(status_code=400, detail="缺少 labels 参数")
    try:
        variants = int(body.get("variants", 1))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="生成变体数量必须是数字") from None
    if variants < 1 or variants > 10:
        raise HTTPException(status_code=400, detail="生成变体数量必须在 1 到 10 之间")

    context = get_context()
    with context.task_lock:
        refresh_running_tasks()
        # Check if any task is actually running
        if any(t.status == "running" for t in context.manual_tasks.values()):
            raise HTTPException(status_code=429, detail="已有任务在运行，请等待完成")

    # Clean up old artifacts before creating task to prevent progress detection confusion
    _cleanup_brand_artifacts(brand)

    logger.info("Request body: %s", body)
    task_id = uuid.uuid4().hex[:12]
    task = Task(
        id=task_id,
        brand=brand,
        goal=body.get("goal", ""),
        labels=labels,
        variants=variants,
        unique_src_video=body.get("unique_src_video", False),
        use_understanding=body.get("use_understanding", False),
        review_criteria=str(body.get("review_criteria", "")).strip(),
        selection_optimizer=bool(body.get("selection_optimizer", False)),
        status="running",
        stage="starting",
        progress=0,
        artifacts_subdir=brand,
    )

    with context.task_lock:
        context.manual_tasks[task_id] = task

    thread = threading.Thread(target=_run_manual_pipeline, args=(task,), daemon=True)
    thread.start()

    return {"id": task_id, "status": "running"}


async def list_tasks(current_user: str = Depends(get_current_user)):
    context = get_context()
    with context.task_lock:
        refresh_running_tasks()
    return [_task_dict(t) for t in context.manual_tasks.values()]


async def get_task(task_id: str, current_user: str = Depends(get_current_user)):
    context = get_context()
    with context.task_lock:
        refresh_running_tasks()
        task = context.manual_tasks.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    detect_manual_progress(task)
    return _task_dict(task)


async def abort_task(task_id: str, current_user: str = Depends(get_current_user)):
    logger.info("Abort requested for task %s", task_id)
    task = get_context().manual_tasks.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    if task.status != "running":
        raise HTTPException(status_code=400, detail=f"任务状态是 {task.status}，无法中止")

    # Mark as aborted FIRST so _run_manual_pipeline sees it
    task.status = "aborted"
    task.stage = "aborted"
    task.error = "用户中止"
    logger.info("Task %s marked as aborted", task_id)

    # Kill process tree in background thread
    proc = task.process
    task.process = None
    if proc:
        def _kill():
            try:
                pid = proc.pid
                logger.info("Killing process tree PID=%d", pid)
                if sys.platform == "win32":
                    subprocess.run(
                        ["taskkill", "/T", "/F", "/PID", str(pid)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                else:
                    import signal, os
                    os.killpg(os.getpgid(pid), signal.SIGTERM)
            except Exception as e:
                logger.warning("Failed to kill process tree: %s", e)
        threading.Thread(target=_kill, daemon=True).start()

    return {"ok": True, "status": "aborted"}


async def download_task(task_id: str, current_user: str = Depends(get_current_user)):
    return await download_task_variant(task_id, 1, current_user=current_user)


async def download_task_variant(task_id: str, variant_index: int, current_user: str = Depends(get_current_user)):
    task = get_context().manual_tasks.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    if task.status != "done":
        raise HTTPException(status_code=400, detail="任务未完成")
    if variant_index < 1 or variant_index > max(1, int(task.variants or 1)):
        raise HTTPException(status_code=404, detail="变体不存在")
    output_path = _task_output_path(task, variant_index)
    if not output_path or not output_path.exists():
        raise HTTPException(status_code=404, detail="输出文件不存在")

    return FileResponse(
        str(output_path),
        media_type="video/mp4",
        filename=f"vcut_{task.brand}_{output_path.name}",
    )


def _task_dict(task: Task) -> dict[str, Any]:
    return public_task_dict(
        task,
        goal=task.goal,
        labels=task.labels,
        variants=task.variants,
        outputs=_task_outputs(task),
        unique_src_video=task.unique_src_video,
        use_understanding=task.use_understanding,
        review_criteria=task.review_criteria,
        selection_optimizer=task.selection_optimizer,
    )
