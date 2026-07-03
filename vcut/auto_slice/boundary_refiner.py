"""Boundary refinement for auto-slice coarse matches."""

from __future__ import annotations

from typing import Any


def _label_specs(profile: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(label.get("name", "")): label for label in profile.get("labels", [])}


def _find_transcript_span(match: dict[str, Any], transcript_index: dict[str, dict]) -> tuple[float, float] | None:
    src_video = str(match.get("src_video", "")).strip()
    transcript = transcript_index.get(src_video, {})
    segments = transcript.get("segments", [])
    if not isinstance(segments, list):
        return None
    start = float(match.get("coarse_start", 0.0))
    end = float(match.get("coarse_end", start))
    overlaps: list[tuple[float, float]] = []
    for item in segments:
        try:
            item_start = float(item.get("start", 0.0))
            item_end = float(item.get("end", item_start))
        except (TypeError, ValueError):
            continue
        if item_end > start and item_start < end:
            overlaps.append((item_start, item_end))
    if not overlaps:
        return None
    return min(item[0] for item in overlaps), max(item[1] for item in overlaps)


def _frame_quantize(start: float, end: float, fps: float) -> tuple[int, int, float, float]:
    safe_fps = fps if fps > 0 else 30.0
    start_frame = max(0, int(start * safe_fps + 0.999999))
    end_frame = max(start_frame + 1, int(end * safe_fps))
    return start_frame, end_frame, round(start_frame / safe_fps, 3), round(end_frame / safe_fps, 3)


def _apply_visual_span(start: float, end: float, match: dict[str, Any], methods: list[str]) -> tuple[float, float]:
    visual_span = match.get("visual_span") if isinstance(match.get("visual_span"), dict) else None
    if not visual_span:
        return start, end
    try:
        visual_start = float(visual_span.get("start", start))
        visual_end = float(visual_span.get("end", end))
    except (TypeError, ValueError):
        return start, end
    if visual_end <= visual_start:
        return start, end
    source = str(match.get("candidate_source", ""))
    if source == "visual_scan" and abs(start - visual_start) <= 1.0:
        start = max(0.0, visual_start)
        methods.append("visual_start")
    if end > visual_end + 0.35:
        end = visual_end
        methods.append("visual_tail_guard")
    return start, end


def _apply_shot_bounds(start: float, end: float, match: dict[str, Any], methods: list[str]) -> tuple[float, float]:
    shot = match.get("shot") if isinstance(match.get("shot"), dict) else None
    if not shot:
        return start, end
    try:
        shot_start = float(shot.get("start", start))
        shot_end = float(shot.get("end", end))
    except (TypeError, ValueError):
        return start, end
    if shot_end <= shot_start:
        return start, end
    if abs(start - shot_start) <= 0.75:
        start = max(0.0, shot_start)
        methods.append("shot_start")
    if abs(end - shot_end) <= 0.75 or end > shot_end:
        end = shot_end
        methods.append("shot_end")
    return start, end


def refine_matches(
    *,
    matches: list[dict[str, Any]],
    profile: dict[str, Any],
    transcript_index: dict[str, dict],
    metadata_index: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Convert coarse LLM matches into final manual-compatible segments."""
    specs = _label_specs(profile)
    refined: list[dict[str, Any]] = []
    for index, match in enumerate(matches, start=1):
        label = str(match.get("label", "")).strip()
        spec = specs.get(label)
        if not spec:
            raise ValueError(f"Unknown auto-slice label: {label}")
        duration_spec = spec.get("duration", {}) if isinstance(spec.get("duration"), dict) else {}
        min_seconds = float(duration_spec.get("min_seconds", 2.0))
        max_seconds = float(duration_spec.get("max_seconds", 8.0))

        src_video = str(match.get("src_video", "")).strip()
        metadata = metadata_index.get(src_video, {})
        video_duration = float(metadata.get("duration") or 0.0)
        fps = float(metadata.get("fps") or 30.0)

        start = max(0.0, float(match.get("coarse_start", 0.0)))
        end = float(match.get("coarse_end", start))
        if video_duration > 0:
            end = min(end, video_duration)
        if end <= start:
            raise ValueError(f"Invalid auto-slice match range for label `{label}`.")

        methods = ["coarse_match"]
        if str(match.get("candidate_source", "")) == "visual_scan" or match.get("visual_evidence"):
            methods.append("visual_scan")

        transcript_span = _find_transcript_span(match, transcript_index)
        if transcript_span:
            span_start, span_end = transcript_span
            if abs(span_start - start) <= 1.0:
                start = max(0.0, span_start)
                methods.append("asr_start")
            if abs(span_end - end) <= 1.0 or span_end < end:
                end = min(end, span_end)
                methods.append("asr_end")

        start, end = _apply_visual_span(start, end, match, methods)
        start, end = _apply_shot_bounds(start, end, match, methods)

        if end - start > max_seconds:
            end = start + max_seconds
            methods.append("max_duration")
        if end - start < min_seconds:
            end = start + min_seconds
            if video_duration > 0:
                end = min(end, video_duration)
            methods.append("min_duration")
        if end <= start:
            raise ValueError(f"Auto-slice refined range is too short for label `{label}`.")

        start_frame, end_frame, start, end = _frame_quantize(start, end, fps)
        methods.append("frame_quantize")
        item = {
            "segment_id": f"auto_{index:04d}",
            "video_file": str(match.get("video_file", "")),
            "src_video": src_video,
            "label": label,
            "start": start,
            "end": end,
            "duration": round(end - start, 3),
            "start_frame": start_frame,
            "end_frame": end_frame,
            "confidence": round(float(match.get("confidence", 0.0)), 3),
            "reason": str(match.get("reason", "")).strip(),
            "boundary_method": "+".join(dict.fromkeys(methods)),
            "coarse_start": round(float(match.get("coarse_start", 0.0)), 3),
            "coarse_end": round(float(match.get("coarse_end", 0.0)), 3),
            "transcript_text": str(match.get("transcript_text", "")).strip(),
        }
        for key in ("visual_evidence", "matched_visual_queries", "visual_span", "shot", "source_reasons"):
            value = match.get(key)
            if value:
                item[key] = value
        refined.append(item)
    return refined
