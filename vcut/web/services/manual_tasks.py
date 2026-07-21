"""Manual render task domain service."""

from __future__ import annotations

import logging
import os
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import Depends, HTTPException
from fastapi.responses import FileResponse

from vcut.core.cancellation import CANCEL_FILE_ENV
from vcut.core.pipeline_paths import partial_output_path, variant_output_path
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
from vcut.web.process_control import TerminationResult, terminate_process_tree
from vcut.web.tasks import Task, public_task_dict, record_task_failure, run_logged_process

logger = logging.getLogger(__name__)


def _task_output_filename(task: Task) -> str:
    created = time.strftime("%Y%m%d_%H%M%S", time.localtime(task.created_at))
    return f"{task.brand}_{created}_版本01.mp4"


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
    if task.status != "done":
        return []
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


def _remove_unpublished_outputs(task: Task) -> list[str]:
    """Remove only output paths owned by this cancelled task."""
    failures: list[str] = []
    count = max(1, int(task.variants or 1))
    for index in range(1, count + 1):
        final_path = _task_output_path(task, index)
        if final_path is None:
            continue
        for path in (final_path, Path(partial_output_path(str(final_path)))):
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("Could not remove cancelled output %s: %s", path, exc)
                failures.append(f"{path}: {exc}")
    return failures


def _write_cancel_marker(task: Task) -> None:
    if not task.cancel_file:
        cancel_dir = Path(tempfile.gettempdir()) / "vcut-cancel"
        cancel_dir.mkdir(parents=True, exist_ok=True)
        task.cancel_file = str(cancel_dir / f"{task.id}.requested")
    Path(task.cancel_file).write_text("cancel\n", encoding="utf-8")


def _clear_cancel_marker(task: Task) -> None:
    if not task.cancel_file:
        return
    try:
        Path(task.cancel_file).unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("Could not remove cancellation marker for task %s: %s", task.id, exc)


def _finish_abort(task: Task) -> None:
    """Verify process-tree termination before publishing a final abort state."""
    deadline = time.monotonic() + 1.0
    while task.process is None and task.worker and task.worker.is_alive() and time.monotonic() < deadline:
        time.sleep(0.02)

    proc = task.process
    result = TerminationResult(True, "not_started")
    if proc is not None:
        try:
            result = terminate_process_tree(proc, job_handle=task.process_job)
        except Exception as exc:  # noqa: BLE001
            logger.exception("Abort process-tree termination failed for task %s", task.id)
            result = TerminationResult(False, "exception", str(exc))

    if task.worker and task.worker is not threading.current_thread():
        task.worker.join(timeout=2.0)

    context = get_context()
    with context.task_lock:
        task.abort_completed_at = time.time()
        if result.stopped and (proc is not None or not task.worker or not task.worker.is_alive()):
            cleanup_failures = _remove_unpublished_outputs(task)
            if cleanup_failures:
                task.status = "abort_failed"
                task.stage = "abort_failed"
                task.abort_error = "; ".join(cleanup_failures)
                task.error = "后台处理已停止，但未完成成片清理失败，请再次中止"
                logger.error("Task %s output cleanup failed: %s", task.id, task.abort_error)
            else:
                task.status = "aborted"
                task.stage = "aborted"
                task.error = "剪辑已中止，后台处理已停止"
                task.abort_error = ""
                logger.info("Task %s abort verified via %s", task.id, result.method)
        else:
            task.status = "abort_failed"
            task.stage = "abort_failed"
            task.abort_error = result.detail or "无法确认后台进程已经停止"
            task.error = "中止没有完成，后台进程可能仍在运行，请再次中止"
            logger.error(
                "Task %s abort could not be verified via %s: %s",
                task.id,
                result.method,
                task.abort_error,
            )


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
        if task.cancel_event.is_set():
            return
        inputs_dir = get_context().inputs_dir
        xlsx_path = str(inputs_dir / task.brand / "切片方案.xlsx")
        video_dir = str(inputs_dir / task.brand)
        output_path = str(_select_task_output_dir(task.brand) / _task_output_filename(task))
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
        cancel_dir = Path(tempfile.gettempdir()) / "vcut-cancel"
        cancel_dir.mkdir(parents=True, exist_ok=True)
        task.cancel_file = str(cancel_dir / f"{task.id}.requested")
        Path(task.cancel_file).unlink(missing_ok=True)
        env[CANCEL_FILE_ENV] = task.cancel_file

        logger.info("Starting manual pipeline: %s", " ".join(cmd))
        returncode, output_lines = run_logged_process(
            task,
            cmd,
            env=env,
            cwd=str(Path(__file__).resolve().parents[3]),
            log_prefix="pipeline",
            logger=logger,
        )

        # Cancellation owns the final status after process-tree verification.
        if task.cancel_event.is_set() or task.status in {"aborting", "aborted", "abort_failed"}:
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
                raise RuntimeError(
                    "RENDER_QUALITY_STATUS_MISSING: pipeline exited successfully but "
                    "not every output has a passed render_quality.json"
                )

    except Exception as exc:
        if task.cancel_event.is_set() or task.status in {"aborting", "aborted", "abort_failed"}:
            return
        logger.exception("Pipeline failed")
        raw_error = str(exc)
        record_task_failure(task, raw_error, public_pipeline_error(raw_error))
    finally:
        _clear_cancel_marker(task)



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
        raise HTTPException(status_code=400, detail="生成版本数量必须是数字") from None
    if variants < 1 or variants > 10:
        raise HTTPException(status_code=400, detail="生成版本数量必须在 1 到 10 之间")

    context = get_context()
    with context.task_lock:
        refresh_running_tasks()
        # Check if any task is actually running
        if any(
            t.status in {"running", "aborting"}
            or (t.status == "abort_failed" and t.process is not None and t.process.poll() is None)
            for t in context.manual_tasks.values()
        ):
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
    task.worker = thread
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
    context = get_context()
    with context.task_lock:
        task = context.manual_tasks.get(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")
        if task.status == "done":
            raise HTTPException(status_code=409, detail="任务已经完成，无法中止")
        if task.status == "aborted":
            return {"ok": True, "status": "aborted"}
        if task.status == "aborting":
            return {"ok": True, "status": "aborting"}
        if task.status not in {"running", "abort_failed"}:
            raise HTTPException(status_code=400, detail=f"任务状态是 {task.status}，无法中止")

        task.cancel_event.set()
        _write_cancel_marker(task)
        task.status = "aborting"
        task.stage = "aborting"
        task.error = "正在停止后台处理，请稍候"
        task.abort_error = ""
        task.abort_started_at = time.time()
        worker = threading.Thread(target=_finish_abort, args=(task,), daemon=True)
        task.abort_worker = worker
        worker.start()

    return {"ok": True, "status": "aborting"}


async def download_task(task_id: str, current_user: str = Depends(get_current_user)):
    return await download_task_variant(task_id, 1, current_user=current_user)


async def download_task_variant(task_id: str, variant_index: int, current_user: str = Depends(get_current_user)):
    task = get_context().manual_tasks.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    if task.status != "done":
        raise HTTPException(status_code=400, detail="任务未完成")
    if variant_index < 1 or variant_index > max(1, int(task.variants or 1)):
        raise HTTPException(status_code=404, detail="版本不存在")
    output_path = _task_output_path(task, variant_index)
    if not output_path or not output_path.exists():
        raise HTTPException(status_code=404, detail="输出文件不存在")

    return FileResponse(
        str(output_path),
        media_type="video/mp4",
        filename=output_path.name,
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
