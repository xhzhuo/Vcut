"""Artifact-based progress detection shared by Web task services."""

from __future__ import annotations

import json
import time
from pathlib import Path

from vcut.core.pipeline_paths import variant_output_path
from vcut.web.context import get_context
from vcut.web.paths import auto_slice_artifact_dir, auto_slice_xlsx_path
from vcut.web.tasks import AutoSliceTask, BaseTask, Task, reconcile_running_tasks

STALE_STARTING_SECONDS = 10

MANUAL_STAGE_ORDER = [
    ("segments", "manual_segments.json", 20),
    ("transcripts", "manual_transcripts.json", 40),
    ("visual", "manual_visual.json", 60),
    ("strategy", "edit_plan.json", 80),
]

AUTO_SLICE_STAGE_ORDER = [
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


def detect_manual_progress(task: Task) -> None:
    if task.status != "running":
        return
    artifacts_dir = get_context().artifacts_dir
    base = artifacts_dir / task.artifacts_subdir if task.artifacts_subdir else artifacts_dir
    cache = base / "cache"

    def variant_stem(index: int) -> str:
        output_file = task.output_file or f"{task.id}.mp4"
        return Path(variant_output_path(output_file, index)).stem

    def is_current(path: Path) -> bool:
        return path.exists() and path.stat().st_mtime >= task.created_at

    if task.use_understanding:
        visual_path = cache / "manual_visual.json"
        progress_path = cache / "manual_visual_progress.json"
        if not is_current(visual_path) and is_current(progress_path):
            try:
                visual_progress = json.loads(progress_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                visual_progress = {}
            if visual_progress.get("status") == "running":
                current = max(0, int(visual_progress.get("current", 0) or 0))
                total = max(1, int(visual_progress.get("total", 1) or 1))
                task.stage = "visual"
                task.progress = min(59, max(41, 40 + int(19 * current / total)))
                return

    last_stage = None
    last_pct = 0
    for stage_name, filename, pct in MANUAL_STAGE_ORDER:
        if stage_name == "visual" and not task.use_understanding:
            continue
        if filename == "edit_plan.json":
            plan_paths = [base / "runs" / variant_stem(index) / filename for index in range(1, max(1, int(task.variants or 1)) + 1)]
            plan_count = sum(1 for path in plan_paths if is_current(path))
            exists = plan_count == len(plan_paths)
            if 0 < plan_count < len(plan_paths):
                task.stage = "strategy"
                task.progress = min(79, 60 + int(20 * plan_count / len(plan_paths)))
                break
        else:
            exists = is_current(cache / filename)
        if exists:
            last_stage = stage_name
            last_pct = pct
        else:
            if last_stage:
                task.stage = last_stage
                task.progress = last_pct
            break
    else:
        if last_stage:
            task.stage = last_stage
            task.progress = last_pct

    if task.output_file and Path(task.output_file).exists():
        count = max(1, int(task.variants or 1))
        output_paths = [Path(task.output_file).parent / f"{variant_stem(index)}.mp4" for index in range(1, count + 1)]
        output_count = sum(1 for path in output_paths if path.exists())
        if output_count < len(output_paths):
            task.stage = "render"
            task.progress = min(95, 80 + int(15 * output_count / len(output_paths)))
            return
        quality_paths = [
            base / "runs" / variant_stem(index) / "render_quality.json"
            for index in range(1, count + 1)
        ]
        passed_quality_count = 0
        for quality_path in quality_paths:
            if not is_current(quality_path):
                continue
            try:
                report = json.loads(quality_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            if isinstance(report, dict) and report.get("status") == "passed":
                passed_quality_count += 1
        if passed_quality_count < len(quality_paths):
            task.stage = "render"
            task.progress = 95
            return
        task.status = "done"
        task.stage = "complete"
        task.progress = 100


def detect_auto_slice_progress(task: AutoSliceTask) -> None:
    if task.status != "running":
        return
    base = auto_slice_artifact_dir(task.brand)
    last_stage = "starting"
    last_pct = 5
    for stage_name, filename, pct in AUTO_SLICE_STAGE_ORDER:
        path = base / filename
        if path.exists() and path.stat().st_mtime >= task.created_at:
            last_stage = stage_name
            last_pct = pct
            continue
        break
    task.stage = last_stage
    task.progress = last_pct
    if (auto_slice_xlsx_path(task.brand).exists() or (base / "切片方案.auto.xlsx").exists()) and last_pct >= 100:
        task.status = "done"
        task.stage = "complete"
        task.progress = 100
        task.output_xlsx = str(auto_slice_xlsx_path(task.brand))


def refresh_running_tasks(now: float | None = None) -> None:
    context = get_context()
    current_time = time.time() if now is None else now
    reconcile_running_tasks(
        context.manual_tasks.values(),
        detect_progress=lambda task: detect_manual_progress(task),  # type: ignore[arg-type]
        current_time=current_time,
        stale_seconds=STALE_STARTING_SECONDS,
    )
    reconcile_running_tasks(
        context.auto_slice_tasks.values(),
        detect_progress=lambda task: detect_auto_slice_progress(task),  # type: ignore[arg-type]
        current_time=current_time,
        stale_seconds=STALE_STARTING_SECONDS,
    )


__all__ = ["STALE_STARTING_SECONDS", "detect_auto_slice_progress", "detect_manual_progress", "refresh_running_tasks"]
