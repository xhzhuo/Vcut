"""Write auto-slice results as manual-compatible Excel files."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from openpyxl import Workbook


def _time_range(start: float, end: float) -> str:
    return f"{start:.3f}s-{end:.3f}s"


def _video_name(value: str | Path) -> str:
    text = str(value).strip()
    if not text:
        return ""
    return Path(text).name


def write_auto_slice_xlsx(
    *,
    segments: list[dict[str, Any]],
    profile: dict[str, Any],
    output_path: str | Path,
    video_files: list[str | Path] | None = None,
) -> Path:
    """Write segments using the existing manual xlsx layout.

    ``video_files`` preserves source-video coverage: videos without matched
    segments are still written as empty rows so users can review and fill gaps.
    """
    labels = [str(item.get("name", "")).strip() for item in profile.get("labels", []) if str(item.get("name", "")).strip()]
    if not labels:
        raise ValueError("auto-slice profile labels cannot be empty.")

    grouped: dict[str, dict[str, list[str]]] = {}
    order: list[str] = []

    for video in video_files or []:
        name = _video_name(video)
        if not name or name in grouped:
            continue
        grouped[name] = {label: [] for label in labels}
        order.append(name)

    for segment in segments:
        video_file = _video_name(str(segment.get("video_file", "")).strip())
        label = str(segment.get("label", "")).strip()
        if not video_file or label not in labels:
            continue
        if video_file not in grouped:
            grouped[video_file] = {name: [] for name in labels}
            order.append(video_file)
        start = float(segment.get("start", 0.0))
        end = float(segment.get("end", 0.0))
        if end <= start:
            continue
        grouped[video_file][label].append(_time_range(start, end))

    if not grouped:
        raise ValueError("auto-slice xlsx requires at least one source video or writable range.")

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "切片方案"
    sheet.append(["序号", "视频", *labels])
    for index, video_file in enumerate(order, start=1):
        label_ranges = grouped[video_file]
        sheet.append([index, video_file, *["/".join(label_ranges[label]) for label in labels]])

    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(path)
    workbook.close()
    return path
