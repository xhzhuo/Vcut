"""Shared in-memory task models and subprocess lifecycle helpers for the Web app."""

from __future__ import annotations

import logging
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Iterable

from vcut.web.process_control import close_job_handle, start_managed_process


@dataclass
class BaseTask:
    id: str
    brand: str
    created_at: float = field(default_factory=time.time)
    status: str = "pending"
    stage: str = ""
    progress: int = 0
    error: str = ""
    internal_error: str = field(default="", repr=False)
    process_exit_seen_at: float | None = field(default=None, repr=False)
    process: subprocess.Popen | None = field(default=None, repr=False)
    process_job: int | None = field(default=None, repr=False)
    worker: threading.Thread | None = field(default=None, repr=False)
    abort_worker: threading.Thread | None = field(default=None, repr=False)
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)
    cancel_file: str = field(default="", repr=False)
    abort_started_at: float | None = field(default=None, repr=False)
    abort_completed_at: float | None = field(default=None, repr=False)
    abort_error: str = field(default="", repr=False)


@dataclass
class Task(BaseTask):
    goal: str = ""
    output_file: str = ""
    labels: list[str] = field(default_factory=list)
    variants: int = 1
    artifacts_subdir: str = ""
    unique_src_video: bool = False
    use_understanding: bool = False
    review_criteria: str = ""
    selection_optimizer: bool = False


@dataclass
class AutoSliceTask(BaseTask):
    output_xlsx: str = ""


def public_task_dict(task: BaseTask, **extra: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "id": task.id,
        "brand": task.brand,
        "status": task.status,
        "stage": task.stage,
        "progress": task.progress,
        "error": task.error,
    }
    payload.update(extra)
    return payload


def record_task_failure(task: BaseTask, raw_error: str, public_error: str) -> None:
    task.status = "failed"
    task.internal_error = str(raw_error)
    task.error = public_error


def run_logged_process(
    task: BaseTask,
    command: list[str],
    *,
    env: dict[str, str],
    cwd: str,
    log_prefix: str,
    logger: logging.Logger,
    max_lines: int = 80,
) -> tuple[int, list[str]]:
    if task.cancel_event.is_set():
        return 130, []
    managed = start_managed_process(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
        cwd=cwd,
    )
    proc = managed.process
    task.process = proc
    task.process_job = managed.job_handle
    task.process_exit_seen_at = None
    output_lines: list[str] = []
    try:
        for raw_line in proc.stdout:  # type: ignore[union-attr]
            line = raw_line.strip()
            if not line:
                continue
            logger.info("[%s] %s", log_prefix, line)
            output_lines.append(line)
            if len(output_lines) > max_lines:
                output_lines.pop(0)
        proc.wait()
        return int(proc.returncode or 0), output_lines
    finally:
        close_job_handle(managed.job_handle)
        task.process_job = None
        task.process = None


def reconcile_running_tasks(
    tasks: Iterable[BaseTask],
    *,
    detect_progress: Callable[[BaseTask], None],
    current_time: float,
    stale_seconds: float,
) -> None:
    for task in tasks:
        if task.status != "running":
            continue
        proc = task.process
        if proc is None:
            if current_time - task.created_at > stale_seconds:
                task.status = "failed"
                task.stage = "interrupted"
                task.progress = 0
                task.error = "任务已中断，请重新提交"
            continue
        if proc.poll() is None:
            task.process_exit_seen_at = None
            continue
        detect_progress(task)
        if task.status != "running":
            continue
        if task.process_exit_seen_at is None:
            task.process_exit_seen_at = current_time
            continue
        if current_time - task.process_exit_seen_at < stale_seconds:
            continue
        if proc.returncode == 0:
            task.status = "done"
            task.stage = "complete"
            task.progress = 100
        else:
            task.status = "failed"
            task.stage = "interrupted"
            task.error = "生成没有完成，请重新提交"


__all__ = [
    "AutoSliceTask",
    "BaseTask",
    "Task",
    "public_task_dict",
    "reconcile_running_tasks",
    "record_task_failure",
    "run_logged_process",
]
