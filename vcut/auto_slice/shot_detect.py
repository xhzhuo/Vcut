"""Lightweight shot detection for auto-slice boundary support."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import cv2

from vcut.io.fingerprint import canonical_path


def _frame_diff(prev, current) -> float:
    diff = cv2.absdiff(prev, current)
    return float(diff.mean() / 255.0)


def detect_shots_for_video(
    video_path: str | Path,
    *,
    metadata: dict[str, Any],
    threshold: float = 0.32,
    sample_fps: float = 2.0,
    min_shot_seconds: float = 0.5,
) -> list[dict[str, Any]]:
    """Detect coarse shot ranges with low-resolution frame differences."""
    src_video = canonical_path(str(video_path))
    duration = float(metadata.get("duration") or 0.0)
    fps = float(metadata.get("fps") or 30.0) or 30.0
    if duration <= 0:
        return []

    cap = cv2.VideoCapture(src_video)
    if not cap.isOpened():
        raise RuntimeError(f"Could not open video for shot detection: {src_video}")

    interval = 1.0 / max(sample_fps, 0.1)
    sample_times: list[float] = []
    t = 0.0
    while t < duration:
        sample_times.append(round(t, 3))
        t += interval
    if not sample_times or sample_times[-1] < duration:
        sample_times.append(round(duration, 3))

    boundaries = [0.0]
    previous = None
    previous_time = 0.0
    try:
        for timestamp in sample_times:
            cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, min(timestamp, duration)) * 1000.0)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            gray = cv2.cvtColor(cv2.resize(frame, (96, 54)), cv2.COLOR_BGR2GRAY)
            if previous is not None:
                score = _frame_diff(previous, gray)
                if score >= threshold and timestamp - boundaries[-1] >= min_shot_seconds:
                    boundary = max(previous_time, min(timestamp, duration))
                    if boundary - boundaries[-1] >= min_shot_seconds:
                        boundaries.append(round(boundary, 3))
            previous = gray
            previous_time = timestamp
    finally:
        cap.release()

    if boundaries[-1] < duration:
        boundaries.append(round(duration, 3))
    shots: list[dict[str, Any]] = []
    for idx in range(len(boundaries) - 1):
        start = boundaries[idx]
        end = boundaries[idx + 1]
        if end <= start:
            continue
        shots.append(
            {
                "shot_id": f"shot_{idx + 1:04d}",
                "src_video": src_video,
                "video_file": Path(video_path).name,
                "start": round(start, 3),
                "end": round(end, 3),
                "start_frame": max(0, int(round(start * fps))),
                "end_frame": max(1, int(round(end * fps))),
                "confidence": 0.6,
            }
        )
    return shots or [
        {
            "shot_id": "shot_0001",
            "src_video": src_video,
            "video_file": Path(video_path).name,
            "start": 0.0,
            "end": round(duration, 3),
            "start_frame": 0,
            "end_frame": max(1, int(round(duration * fps))),
            "confidence": 0.3,
        }
    ]


def detect_shots(
    videos: list[Path],
    *,
    metadata_index: dict[str, dict[str, Any]],
    auto_slice_config: dict[str, Any],
) -> dict[str, list[dict[str, Any]]]:
    if not bool(auto_slice_config.get("shot_detect_enabled", True)):
        result: dict[str, list[dict[str, Any]]] = {}
        for video in videos:
            src = canonical_path(str(video))
            meta = metadata_index.get(src, {})
            duration = float(meta.get("duration") or 0.0)
            fps = float(meta.get("fps") or 30.0) or 30.0
            result[src] = [{"shot_id": "shot_0001", "src_video": src, "video_file": video.name, "start": 0.0, "end": round(duration, 3), "start_frame": 0, "end_frame": max(1, int(round(duration * fps))), "confidence": 0.0}]
        return result

    threshold = float(auto_slice_config.get("shot_diff_threshold", 0.32))
    sample_fps = float(auto_slice_config.get("shot_sample_fps", 2.0))
    return {
        canonical_path(str(video)): detect_shots_for_video(
            video,
            metadata=metadata_index.get(canonical_path(str(video)), {}),
            threshold=threshold,
            sample_fps=sample_fps,
        )
        for video in videos
    }


def find_overlapping_shot(start: float, end: float, shots: list[dict[str, Any]]) -> dict[str, Any] | None:
    best: dict[str, Any] | None = None
    best_overlap = 0.0
    for shot in shots:
        shot_start = float(shot.get("start", 0.0))
        shot_end = float(shot.get("end", shot_start))
        overlap = max(0.0, min(end, shot_end) - max(start, shot_start))
        if overlap > best_overlap:
            best = shot
            best_overlap = overlap
    return best


def snap_range_to_shot(start: float, end: float, shots: list[dict[str, Any]], *, tolerance: float = 0.75) -> tuple[float, float, dict[str, Any] | None]:
    shot = find_overlapping_shot(start, end, shots)
    if not shot:
        return start, end, None
    shot_start = float(shot.get("start", start))
    shot_end = float(shot.get("end", end))
    snapped_start = shot_start if abs(start - shot_start) <= tolerance else start
    snapped_end = shot_end if abs(end - shot_end) <= tolerance or end > shot_end else end
    if snapped_end <= snapped_start:
        return start, end, shot
    return round(snapped_start, 3), round(snapped_end, 3), shot
