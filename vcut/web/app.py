"""FastAPI web interface for VCut — manual pipeline mode."""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, UploadFile, File, Form, Depends, Request
from fastapi.responses import HTMLResponse, FileResponse
from starlette.middleware.sessions import SessionMiddleware

import openpyxl
import vcut.core.env  # noqa: F401 — load .env on import
from vcut.auto_slice.profile import DEFAULT_SLICE_PROFILE, normalize_slice_profile, write_slice_profile
from vcut.auto_slice.xlsx_writer import write_auto_slice_xlsx
from vcut.core.pipeline_paths import variant_output_path
from vcut.manual.review_defaults import DEFAULT_REVIEW_CRITERIA_ITEMS_ZH

logger = logging.getLogger(__name__)

app = FastAPI(title="VCut")

# ---------------------------------------------------------------------------
# Auth configuration
# ---------------------------------------------------------------------------
AUTH_USER = os.getenv("VCUT_AUTH_USER", "").strip()
AUTH_PASSWORD = os.getenv("VCUT_AUTH_PASSWORD", "").strip()
AUTH_ENABLED = bool(AUTH_USER)

_secret_key = os.getenv("VCUT_SECRET_KEY", "").strip() or secrets.token_hex(32)
app.add_middleware(SessionMiddleware, secret_key=_secret_key, max_age=86400)

_SAFE_NAME_RE = re.compile(r"^[^<>:\"/\\|?*\x00-\x1f]+$")
_VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv"}
_UPLOAD_EXTENSIONS = _VIDEO_EXTENSIONS | {".xlsx", ".json"}


def _validate_child_name(value: str, *, field: str) -> str:
    name = str(value or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail=f"{field} 不能为空")
    if name in {".", ".."} or Path(name).name != name or not _SAFE_NAME_RE.match(name):
        raise HTTPException(status_code=400, detail=f"{field} 含有不支持的字符")
    return name


def _validate_brand_name(value: str) -> str:
    return _validate_child_name(value, field="品牌名称")


def _validate_filename(value: str) -> str:
    return _validate_child_name(value, field="文件名")


def _validate_upload_filename(value: str) -> str:
    filename = _validate_filename(value)
    suffix = Path(filename).suffix.lower()
    if suffix not in _UPLOAD_EXTENSIONS:
        allowed = ", ".join(sorted(_UPLOAD_EXTENSIONS))
        raise HTTPException(status_code=400, detail=f"不支持的文件类型，仅支持 {allowed}")
    if suffix == ".xlsx" and filename not in {"切片方案.xlsx", "切片方案.auto.xlsx"}:
        raise HTTPException(status_code=400, detail="切片方案文件必须命名为 切片方案.xlsx 或 切片方案.auto.xlsx")
    if suffix == ".json" and filename != "slice_profile.json":
        raise HTTPException(status_code=400, detail="切片定义文件必须命名为 slice_profile.json")
    return filename


def _brand_dir(brand: str) -> Path:
    return INPUTS_DIR / _validate_brand_name(brand)


def _artifacts_brand_dir(brand: str) -> Path:
    return ARTIFACTS_DIR / _validate_brand_name(brand)


def _artifact_cache_dir(brand: str) -> Path:
    return _artifacts_brand_dir(brand) / "cache"


def _artifact_run_dir(brand: str, video_stem: str) -> Path:
    return _artifacts_brand_dir(brand) / "runs" / _validate_child_name(video_stem, field="成品标识")


def _artifact_outputs_dir(brand: str) -> Path:
    return _artifacts_brand_dir(brand) / "outputs"


def _auto_slice_artifact_dir(brand: str) -> Path:
    return _artifacts_brand_dir(brand) / "auto_slice"


def _manual_xlsx_path(brand: str) -> Path:
    return _brand_dir(brand) / "切片方案.xlsx"


def _auto_slice_xlsx_path(brand: str) -> Path:
    return _brand_dir(brand) / "切片方案.auto.xlsx"


def _slice_profile_path(brand: str) -> Path:
    return _brand_dir(brand) / "slice_profile.json"


def _output_search_dirs(brand: str) -> list[Path]:
    return [_output_brand_dir(brand), _artifact_outputs_dir(brand), _artifacts_brand_dir(brand)]


def _output_brand_dir(brand: str) -> Path:
    return OUTPUT_DIR / _validate_brand_name(brand)


def get_current_user(request: Request) -> str:
    if not AUTH_ENABLED:
        return "anonymous"
    user = request.session.get("user")
    if not user:
        raise HTTPException(status_code=401, detail="未登录")
    return user

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
INPUTS_DIR = Path(os.getenv("VCUT_INPUTS_DIR", str(Path(__file__).resolve().parents[2] / "inputs")))
ARTIFACTS_DIR = Path(os.getenv("VCUT_ARTIFACTS_DIR", str(Path(__file__).resolve().parents[2] / "artifacts")))
OUTPUT_DIR = Path(os.getenv("VCUT_OUTPUT_DIR", str(Path(__file__).resolve().parents[2] / "output")))

# ---------------------------------------------------------------------------
# Task state
# ---------------------------------------------------------------------------
@dataclass
class Task:
    id: str
    brand: str
    created_at: float = field(default_factory=time.time)
    goal: str = ""
    status: str = "pending"
    stage: str = ""
    progress: int = 0
    output_file: str = ""
    error: str = ""
    internal_error: str = field(default="", repr=False)
    process_exit_seen_at: float | None = field(default=None, repr=False)
    labels: list[str] = field(default_factory=list)
    variants: int = 1
    artifacts_subdir: str = ""
    unique_src_video: bool = False
    use_understanding: bool = False
    review_criteria: str = ""
    process: subprocess.Popen | None = field(default=None, repr=False)


@dataclass
class AutoSliceTask:
    id: str
    brand: str
    created_at: float = field(default_factory=time.time)
    status: str = "pending"
    stage: str = ""
    progress: int = 0
    output_xlsx: str = ""
    error: str = ""
    internal_error: str = field(default="", repr=False)
    process_exit_seen_at: float | None = field(default=None, repr=False)
    process: subprocess.Popen | None = field(default=None, repr=False)


_tasks: dict[str, Task] = {}
_auto_slice_tasks: dict[str, AutoSliceTask] = {}
_lock = threading.Lock()
_STALE_STARTING_SECONDS = 10


def _refresh_running_tasks(now: float | None = None) -> None:
    """Reconcile stale in-memory running tasks before accepting a new job."""
    current_time = time.time() if now is None else now
    for task in _tasks.values():
        if task.status != "running":
            continue
        proc = task.process
        if proc is None:
            if current_time - task.created_at > _STALE_STARTING_SECONDS:
                task.status = "failed"
                task.stage = "interrupted"
                task.progress = 0
                task.error = "任务已中断，请重新提交"
            continue
        if proc.poll() is None:
            task.process_exit_seen_at = None
            continue
        _detect_progress(task)
        if task.status != "running":
            continue
        if task.process_exit_seen_at is None:
            task.process_exit_seen_at = current_time
            continue
        if current_time - task.process_exit_seen_at < _STALE_STARTING_SECONDS:
            continue
        if proc.returncode == 0:
            task.status = "done"
            task.stage = "complete"
            task.progress = 100
        else:
            task.status = "failed"
            task.stage = "interrupted"
            task.error = "生成没有完成，请重新提交"


def _public_pipeline_error(raw_error: str) -> str:
    """Convert technical pipeline failures into user-facing next steps."""
    raw = str(raw_error or "").strip()
    lower = raw.lower()

    label_match = re.search(r"No (?:more )?segments? found for label: ([^\n\r]+)", raw, re.I)
    if not label_match:
        label_match = re.search(r"No more unique candidates available for label: ([^\n\r]+)", raw, re.I)
    if label_match:
        label = label_match.group(1).strip().strip("`'\"")
        return f"标签「{label}」可用素材不足。请补充这个标签的素材，或调整标签顺序后重试。"

    if "only generated" in lower and "unique plans" in lower:
        return "这次没有找到足够的合格片段组合。可以减少生成数量，调整标签顺序，或补充更多素材后重试。"

    if "video understanding api key missing" in lower or "visual frame api key missing" in lower:
        return "画面扫描没有完成：视觉理解 API Key 未配置。请检查 .env 后重试。"

    if "visual frame api" in lower or "visual scan" in lower:
        return "画面扫描暂时没有完成。请稍后重试；如果多次失败，请检查视觉模型接口或联系维护人员。"

    if (
        "urlopen error" in lower
        or "connectionrefused" in lower
        or "winerror 10061" in lower
        or "timed out" in lower
        or "timeout" in lower
        or "request failed" in lower
        or "server error" in lower
    ):
        return "智能选片暂时没有完成。请稍后重试；如果多次失败，请联系维护人员。"

    if "unique_src_video" in lower or "different source video" in lower:
        return "可用素材不足以满足不同来源的要求。可以关闭素材不重复要求，或补充更多来源素材后重试。"

    if (
        "manual xlsx not found" in lower
        or "no label columns found" in lower
        or "missing required column" in lower
        or "no manual segments parsed" in lower
        or "invalid time" in lower
        or "invalid time range" in lower
    ):
        return "切片方案文件内容无法用于生成。请确认切片方案已上传，标签列和时间范围填写完整后重试。"

    if (
        "manual video dir not found" in lower
        or "source video" in lower
        or "input video does not exist" in lower
        or "no clips to concatenate" in lower
        or "edit plan is empty" in lower
    ):
        return "素材文件无法用于生成。请确认素材文件可以正常打开，并且切片方案中的素材名称与上传文件一致。"

    if (
        "ffmpeg" in lower
        or "audio extraction" in lower
        or "concatenate" in lower
        or "render" in lower
    ):
        return "视频片段拼接没有完成。请确认素材文件可以正常打开，然后稍后重试。"

    if "llm 选片失败" in lower or "reviewer rejected" in lower:
        return "这次没有选出通过检查的片段组合。可以调整剪辑目标、标签顺序，或补充更匹配的素材后重试。"

    if (
        "api" in lower
        or "json" in lower
        or "traceback" in lower
        or "exception" in lower
        or "config" in lower
        or "key" in lower
        or "token" in lower
    ):
        return "智能选片暂时没有完成。请稍后重试；如果多次失败，请联系维护人员。"

    return "生成没有完成。请确认素材文件可以正常打开、切片方案文件已上传，然后稍后重试。"

# ---------------------------------------------------------------------------
# Progress detection for manual pipeline
# ---------------------------------------------------------------------------
_MANUAL_STAGE_ORDER = [
    ("segments", "manual_segments.json", 20),
    ("transcripts", "manual_transcripts.json", 40),
    ("visual", "manual_visual.json", 60),
    ("strategy", "edit_plan.json", 80),
]


def _detect_progress(task: Task) -> None:
    if task.status != "running":
        return

    base = ARTIFACTS_DIR / task.artifacts_subdir if task.artifacts_subdir else ARTIFACTS_DIR
    cache = base / "cache"

    def _variant_stem(index: int) -> str:
        return Path(variant_output_path(f"{task.id}.mp4", index)).stem

    def _expected_variant_paths(root: Path, prefix: str, suffix: str) -> list[Path]:
        count = max(1, int(task.variants or 1))
        return [root / f"{prefix}{_variant_stem(idx)}{suffix}" for idx in range(1, count + 1)]

    def _is_current_artifact(path: Path) -> bool:
        return path.exists() and path.stat().st_mtime >= task.created_at

    def _completed_current(paths: list[Path]) -> int:
        return sum(1 for path in paths if _is_current_artifact(path))

    # Find the last completed stage
    last_stage = None
    last_pct = 0

    for stage_name, filename, pct in _MANUAL_STAGE_ORDER:
        if stage_name == "visual" and not task.use_understanding:
            continue
        if filename == "edit_plan.json":
            plan_paths = [base / "runs" / _variant_stem(idx) / "edit_plan.json" for idx in range(1, max(1, int(task.variants or 1)) + 1)]
            plan_count = _completed_current(plan_paths)
            exists = plan_count == len(plan_paths)
            if 0 < plan_count < len(plan_paths):
                task.stage = "strategy"
                task.progress = min(79, 60 + int(20 * plan_count / len(plan_paths)))
                break
        else:
            exists = _is_current_artifact(cache / filename)

        if exists:
            last_stage = stage_name
            last_pct = pct
        else:
            # Stage not done, use the last completed stage
            if last_stage:
                task.stage = last_stage
                task.progress = last_pct
            break
    else:
        if last_stage:
            task.stage = last_stage
            task.progress = last_pct

    if task.output_file and Path(task.output_file).exists():
        output_paths = _expected_variant_paths(Path(task.output_file).parent, "", ".mp4")
        output_count = sum(1 for path in output_paths if path.exists())
        if output_count < len(output_paths):
            task.stage = "render"
            task.progress = min(95, 80 + int(15 * output_count / len(output_paths)))
            return
        task.status = "done"
        task.stage = "complete"
        task.progress = 100


# ---------------------------------------------------------------------------
# Pipeline runner
# ---------------------------------------------------------------------------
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
        xlsx_path = str(INPUTS_DIR / task.brand / "切片方案.xlsx")
        video_dir = str(INPUTS_DIR / task.brand)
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
        env["VCUT_ARTIFACTS_DIR"] = str(ARTIFACTS_DIR)

        logger.info("Starting manual pipeline: %s", " ".join(cmd))
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=env,
            cwd=str(Path(__file__).resolve().parents[2]),
        )
        task.process = proc
        task.process_exit_seen_at = None

        output_lines: list[str] = []
        for line in proc.stdout:  # type: ignore[union-attr]
            line = line.strip()
            if line:
                logger.info("[pipeline] %s", line)
                output_lines.append(line)
                if len(output_lines) > 80:
                    output_lines.pop(0)

        proc.wait()

        # If user aborted, don't overwrite the status
        if task.status == "aborted":
            return

        if proc.returncode != 0:
            task.status = "failed"
            tail = "\n".join(output_lines[-30:]) if output_lines else "(no output)"
            raw_error = f"Pipeline exited with code {proc.returncode}\n\n--- last output ---\n{tail}"
            task.internal_error = raw_error
            _write_auto_slice_error_log(task, raw_error)
            task.error = _public_pipeline_error(raw_error)
            logger.error("Pipeline failed (exit %d): %s", proc.returncode, tail)
        else:
            # Find actual output file (pipeline may have redirected the path)
            actual = _find_output_video(task)
            if actual:
                task.output_file = actual
            _detect_progress(task)
            if task.status != "done":
                task.status = "done"
                task.stage = "complete"
                task.progress = 100

    except Exception as exc:
        if task.status == "aborted":
            return
        logger.exception("Pipeline failed")
        task.status = "failed"
        raw_error = str(exc)
        task.internal_error = raw_error
        task.error = _public_pipeline_error(raw_error)
    finally:
        task.process = None


# ---------------------------------------------------------------------------
# Auto-slice task helpers
# ---------------------------------------------------------------------------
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


def _detect_auto_slice_progress(task: AutoSliceTask) -> None:
    if task.status != "running":
        return
    base = _auto_slice_artifact_dir(task.brand)
    last_stage = "starting"
    last_pct = 5
    for stage_name, filename, pct in _AUTO_SLICE_STAGE_ORDER:
        path = base / filename
        if path.exists() and path.stat().st_mtime >= task.created_at:
            last_stage = stage_name
            last_pct = pct
            continue
        break
    task.stage = last_stage
    task.progress = last_pct
    if (_auto_slice_xlsx_path(task.brand).exists() or (base / "切片方案.auto.xlsx").exists()) and last_pct >= 100:
        task.status = "done"
        task.stage = "complete"
        task.progress = 100
        task.output_xlsx = str(_auto_slice_xlsx_path(task.brand))


def _write_auto_slice_error_log(task: AutoSliceTask, raw_error: str) -> None:
    try:
        error_path = _auto_slice_artifact_dir(task.brand) / "error.log"
        error_path.parent.mkdir(parents=True, exist_ok=True)
        error_path.write_text(str(raw_error or ""), encoding="utf-8")
    except OSError:
        logger.exception("Failed to write auto-slice error log")

def _auto_slice_task_dict(task: AutoSliceTask) -> dict[str, Any]:
    return {
        "id": task.id,
        "brand": task.brand,
        "status": task.status,
        "stage": task.stage,
        "progress": task.progress,
        "output_xlsx": task.output_xlsx,
        "error": task.error,
    }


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
        env["VCUT_ARTIFACTS_DIR"] = str(ARTIFACTS_DIR)
        logger.info("Starting auto-slice pipeline: %s", " ".join(cmd))
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=env,
            cwd=str(Path(__file__).resolve().parents[2]),
        )
        task.process = proc
        task.process_exit_seen_at = None
        output_lines: list[str] = []
        for line in proc.stdout:  # type: ignore[union-attr]
            line = line.strip()
            if line:
                logger.info("[auto-slice] %s", line)
                output_lines.append(line)
                if len(output_lines) > 80:
                    output_lines.pop(0)
        proc.wait()
        if task.status == "aborted":
            return
        if proc.returncode != 0:
            _detect_auto_slice_progress(task)
            task.status = "failed"
            if not task.stage or task.stage == "starting":
                task.stage = "failed"
                task.progress = max(task.progress, 5)
            tail = "\n".join(output_lines[-30:]) if output_lines else "(no output)"
            raw_error = f"Auto-slice exited with code {proc.returncode}\n\n--- last output ---\n{tail}"
            task.internal_error = raw_error
            _write_auto_slice_error_log(task, raw_error)
            task.error = _public_pipeline_error(raw_error)
            logger.error("Auto-slice failed (exit %d): %s", proc.returncode, tail)
            return
        _detect_auto_slice_progress(task)
        if task.status != "done":
            task.status = "done"
            task.stage = "complete"
            task.progress = 100
    except Exception as exc:
        if task.status == "aborted":
            return
        logger.exception("Auto-slice failed")
        _detect_auto_slice_progress(task)
        task.status = "failed"
        if not task.stage or task.stage == "starting":
            task.stage = "failed"
            task.progress = max(task.progress, 5)
        task.internal_error = str(exc)
        _write_auto_slice_error_log(task, str(exc))
        task.error = _public_pipeline_error(str(exc))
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

# ---------------------------------------------------------------------------
# Storage limits & usage
# ---------------------------------------------------------------------------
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


@app.get("/api/storage")
async def storage_usage(current_user: str = Depends(get_current_user)):
    inputs_mb = _dir_size_mb(INPUTS_DIR)
    output_mb = _dir_size_mb(OUTPUT_DIR)
    artifacts_mb = _dir_size_mb(ARTIFACTS_DIR)
    return {
        "inputs": {"used_mb": inputs_mb, "limit_mb": INPUTS_LIMIT_GB * 1024},
        "output": {"used_mb": output_mb, "limit_mb": OUTPUT_LIMIT_GB * 1024},
        "artifacts": {"used_mb": artifacts_mb},
    }


# ---------------------------------------------------------------------------
# API: Brands
# ---------------------------------------------------------------------------
@app.get("/api/brands")
async def list_brands(current_user: str = Depends(get_current_user)):
    if not INPUTS_DIR.exists():
        return []

    brands = []
    for d in sorted(INPUTS_DIR.iterdir()):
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


@app.get("/api/brands/{brand}/xlsx")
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


# ---------------------------------------------------------------------------
# API: Auto-slice profiles, tasks, and results
# ---------------------------------------------------------------------------
@app.get("/api/brands/{brand}/slice-profile")
async def get_slice_profile(brand: str, current_user: str = Depends(get_current_user)):
    brand = _validate_brand_name(brand)
    if not _brand_dir(brand).exists():
        raise HTTPException(status_code=404, detail="品牌不存在")
    return _load_brand_slice_profile(brand)


@app.put("/api/brands/{brand}/slice-profile")
async def save_slice_profile(brand: str, body: dict, current_user: str = Depends(get_current_user)):
    brand = _validate_brand_name(brand)
    if not _brand_dir(brand).exists():
        raise HTTPException(status_code=404, detail="品牌不存在")
    try:
        return _write_brand_slice_profile(brand, body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/brands/{brand}/auto-slice-tasks")
async def create_auto_slice_task(brand: str, current_user: str = Depends(get_current_user)):
    brand = _validate_brand_name(brand)
    if not _brand_dir(brand).exists():
        raise HTTPException(status_code=404, detail="品牌不存在")
    if not _brand_videos(brand):
        raise HTTPException(status_code=400, detail="请先上传视频素材")
    profile = _load_brand_slice_profile(brand)
    _write_brand_slice_profile(brand, profile)
    with _lock:
        _refresh_running_tasks()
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


@app.get("/api/auto-slice-tasks/{task_id}")
async def get_auto_slice_task(task_id: str, current_user: str = Depends(get_current_user)):
    task = _auto_slice_tasks.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    _detect_auto_slice_progress(task)
    return _auto_slice_task_dict(task)


@app.get("/api/brands/{brand}/auto-slice/result")
async def get_auto_slice_result(brand: str, current_user: str = Depends(get_current_user)):
    brand = _validate_brand_name(brand)
    return _auto_slice_result_payload(brand)


@app.put("/api/brands/{brand}/auto-slice/result")
async def save_auto_slice_result(brand: str, body: dict, current_user: str = Depends(get_current_user)):
    brand = _validate_brand_name(brand)
    return _save_auto_slice_result(brand, body.get("segments", []))


@app.post("/api/brands/{brand}/auto-slice/confirm")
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

# ---------------------------------------------------------------------------
# API: Brand management
# ---------------------------------------------------------------------------
@app.post("/api/brands")
async def create_brand(body: dict, current_user: str = Depends(get_current_user)):
    name = _validate_brand_name(body.get("name", ""))
    brand_dir = INPUTS_DIR / name
    if brand_dir.exists():
        raise HTTPException(status_code=409, detail=f"品牌 '{name}' 已存在")
    brand_dir.mkdir(parents=True, exist_ok=True)
    return {"name": name}


@app.delete("/api/brands/{brand}")
async def delete_brand(brand: str, current_user: str = Depends(get_current_user)):
    brand_dir = _brand_dir(brand)
    if not brand_dir.exists():
        raise HTTPException(status_code=404, detail="品牌不存在")
    shutil.rmtree(brand_dir)
    return {"ok": True}


@app.get("/api/brands/{brand}/files")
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


@app.post("/api/brands/{brand}/files")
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


@app.delete("/api/brands/{brand}/files/{filename}")
async def delete_brand_file(brand: str, filename: str, current_user: str = Depends(get_current_user)):
    file_path = _brand_dir(brand) / _validate_filename(filename)
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="文件不存在")
    file_path.unlink()
    return {"ok": True}


# ---------------------------------------------------------------------------
# API: Tasks
# ---------------------------------------------------------------------------
@app.post("/api/tasks")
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

    with _lock:
        _refresh_running_tasks()
        # Check if any task is actually running
        if any(t.status == "running" for t in _tasks.values()):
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
        status="running",
        stage="starting",
        progress=0,
        artifacts_subdir=brand,
    )

    with _lock:
        _tasks[task_id] = task

    thread = threading.Thread(target=_run_manual_pipeline, args=(task,), daemon=True)
    thread.start()

    return {"id": task_id, "status": "running"}


@app.get("/api/tasks")
async def list_tasks(current_user: str = Depends(get_current_user)):
    with _lock:
        _refresh_running_tasks()
    return [_task_dict(t) for t in _tasks.values()]


@app.get("/api/tasks/{task_id}")
async def get_task(task_id: str, current_user: str = Depends(get_current_user)):
    with _lock:
        _refresh_running_tasks()
        task = _tasks.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    _detect_progress(task)
    return _task_dict(task)


@app.post("/api/tasks/{task_id}/abort")
async def abort_task(task_id: str, current_user: str = Depends(get_current_user)):
    logger.info("Abort requested for task %s", task_id)
    task = _tasks.get(task_id)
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


@app.get("/api/tasks/{task_id}/download")
async def download_task(task_id: str, current_user: str = Depends(get_current_user)):
    return await download_task_variant(task_id, 1, current_user=current_user)


@app.get("/api/tasks/{task_id}/download/{variant_index}")
async def download_task_variant(task_id: str, variant_index: int, current_user: str = Depends(get_current_user)):
    task = _tasks.get(task_id)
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


# ---------------------------------------------------------------------------
# API: Output videos & edit plans & feedback
# ---------------------------------------------------------------------------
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
        ARTIFACTS_DIR / brand / "feedback" / f"{stem}.json",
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
    for seg_path in [_artifact_cache_dir(brand) / "manual_segments.json", ARTIFACTS_DIR / brand / "manual_segments.json"]:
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


@app.get("/api/brands/{brand}/outputs")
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


@app.get("/api/brands/{brand}/outputs/{filename}/plan")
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


@app.post("/api/brands/{brand}/outputs/{filename}/feedback")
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


@app.put("/api/brands/{brand}/outputs/{filename}")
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


@app.delete("/api/brands/{brand}/outputs/{filename}")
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


@app.get("/api/brands/{brand}/outputs/{filename}/download")
async def download_output(brand: str, filename: str, current_user: str = Depends(get_current_user)):
    brand = _validate_brand_name(brand)
    filename = _validate_filename(filename)
    for search_dir in _output_search_dirs(brand):
        fpath = search_dir / filename
        if fpath.exists():
            return FileResponse(str(fpath), media_type="video/mp4", filename=filename)
    raise HTTPException(status_code=404, detail="文件不存在")


# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
async def index():
    html_path = Path(__file__).parent / "index.html"
    return HTMLResponse(
        html_path.read_text(encoding="utf-8"),
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"}
    )


def _task_dict(task: Task) -> dict[str, Any]:
    return {
        "id": task.id,
        "brand": task.brand,
        "status": task.status,
        "stage": task.stage,
        "progress": task.progress,
        "goal": task.goal,
        "labels": task.labels,
        "variants": task.variants,
        "outputs": _task_outputs(task),
        "error": task.error,
        "unique_src_video": task.unique_src_video,
        "use_understanding": task.use_understanding,
        "review_criteria": task.review_criteria,
    }


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------
@app.post("/api/auth/login")
async def login(body: dict, request: Request):
    if not AUTH_ENABLED:
        return {"ok": True, "user": "anonymous"}
    user = (body.get("user") or body.get("username") or "").strip()
    password = body.get("password", "").strip()
    if user == AUTH_USER and password == AUTH_PASSWORD:
        request.session["user"] = user
        return {"ok": True, "user": user}
    raise HTTPException(status_code=401, detail="用户名或密码错误")


@app.post("/api/auth/logout")
async def logout(request: Request):
    request.session.clear()
    return {"ok": True}


@app.get("/api/auth/status")
async def auth_status(current_user: str = Depends(get_current_user)):
    return {"enabled": AUTH_ENABLED, "user": current_user, "logged_in": True}


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------
def _load_prompts(brand: str) -> list[dict]:
    path = _brand_dir(brand) / "prompts.json"
    if not path.exists():
        return []
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []


def _save_prompts(brand: str, prompts: list[dict]) -> None:
    path = _brand_dir(brand) / "prompts.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(prompts, ensure_ascii=False, indent=2), encoding="utf-8")


@app.get("/api/brands/{brand}/prompts")
async def list_prompts(brand: str, current_user: str = Depends(get_current_user)):
    brand = _validate_brand_name(brand)
    return _load_prompts(brand)


@app.post("/api/brands/{brand}/prompts")
async def create_prompt(brand: str, body: dict, current_user: str = Depends(get_current_user)):
    brand = _validate_brand_name(brand)
    name = body.get("name", "").strip()
    content = body.get("content", "").strip()
    if not name or not content:
        raise HTTPException(status_code=400, detail="名称和内容不能为空")
    prompts = _load_prompts(brand)
    pid = uuid.uuid4().hex[:8]
    prompts.append({"id": pid, "name": name, "content": content})
    _save_prompts(brand, prompts)
    return {"id": pid, "name": name, "content": content}


@app.put("/api/brands/{brand}/prompts/{pid}")
async def update_prompt(brand: str, pid: str, body: dict, current_user: str = Depends(get_current_user)):
    brand = _validate_brand_name(brand)
    prompts = _load_prompts(brand)
    for p in prompts:
        if p["id"] == pid:
            p["name"] = body.get("name", p["name"]).strip()
            p["content"] = body.get("content", p["content"]).strip()
            _save_prompts(brand, prompts)
            return p
    raise HTTPException(status_code=404, detail="Prompt 不存在")


@app.delete("/api/brands/{brand}/prompts/{pid}")
async def delete_prompt(brand: str, pid: str, current_user: str = Depends(get_current_user)):
    brand = _validate_brand_name(brand)
    prompts = _load_prompts(brand)
    prompts = [p for p in prompts if p["id"] != pid]
    _save_prompts(brand, prompts)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Review criteria presets
# ---------------------------------------------------------------------------
def _review_criteria_path() -> Path:
    return INPUTS_DIR / "review_criteria.json"


def _load_global_review_criteria_presets() -> list[dict]:
    path = _review_criteria_path()
    if not path.exists():
        return []
    try:
        presets = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    if not isinstance(presets, list):
        return []
    return [item for item in presets if isinstance(item, dict)]


def _save_global_review_criteria_presets(presets: list[dict]) -> None:
    path = _review_criteria_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(presets, ensure_ascii=False, indent=2), encoding="utf-8")


def _review_criteria_response() -> list[dict]:
    return [
        {
            "id": "__default__",
            "name": "默认 Review 标准",
            "content": DEFAULT_REVIEW_CRITERIA_ITEMS_ZH,
            "readonly": True,
        }
    ] + _load_global_review_criteria_presets()


@app.get("/api/review/default-criteria")
async def default_review_criteria(current_user: str = Depends(get_current_user)):
    return {"criteria": DEFAULT_REVIEW_CRITERIA_ITEMS_ZH}


@app.get("/api/review/criteria")
async def list_global_review_criteria(current_user: str = Depends(get_current_user)):
    return _review_criteria_response()


@app.post("/api/review/criteria")
async def create_review_criteria(body: dict, current_user: str = Depends(get_current_user)):
    name = str(body.get("name", "")).strip()
    content = str(body.get("content", "")).strip()
    if not name or not content:
        raise HTTPException(status_code=400, detail="名称和内容不能为空")
    presets = _load_global_review_criteria_presets()
    pid = uuid.uuid4().hex[:8]
    preset = {"id": pid, "name": name, "content": content}
    presets.append(preset)
    _save_global_review_criteria_presets(presets)
    return preset


@app.put("/api/review/criteria/{pid}")
async def update_review_criteria(pid: str, body: dict, current_user: str = Depends(get_current_user)):
    if pid == "__default__":
        raise HTTPException(status_code=400, detail="默认 Review 标准不能修改")
    presets = _load_global_review_criteria_presets()
    for preset in presets:
        if preset.get("id") == pid:
            preset["name"] = str(body.get("name", preset.get("name", ""))).strip()
            preset["content"] = str(body.get("content", preset.get("content", ""))).strip()
            if not preset["name"] or not preset["content"]:
                raise HTTPException(status_code=400, detail="名称和内容不能为空")
            _save_global_review_criteria_presets(presets)
            return preset
    raise HTTPException(status_code=404, detail="Review 标准不存在")


@app.delete("/api/review/criteria/{pid}")
async def delete_review_criteria(pid: str, current_user: str = Depends(get_current_user)):
    if pid == "__default__":
        raise HTTPException(status_code=400, detail="默认 Review 标准不能删除")
    presets = [p for p in _load_global_review_criteria_presets() if p.get("id") != pid]
    _save_global_review_criteria_presets(presets)
    return {"ok": True}


@app.get("/api/brands/{brand}/review-criteria")
async def list_brand_review_criteria(brand: str, current_user: str = Depends(get_current_user)):
    _validate_brand_name(brand)
    return _review_criteria_response()






