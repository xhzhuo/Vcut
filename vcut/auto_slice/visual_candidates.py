"""Build visual-first candidates from generic visual frame evidence."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from vcut.auto_slice.shot_detect import find_overlapping_shot, snap_range_to_shot
from vcut.io.fingerprint import canonical_path

_SPLIT_RE = re.compile(r"[\s,，。；;：:、/\\|\[\]()（）{}<>《》'\"“”]+")


def _text_parts(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    text = str(value or "").strip()
    return [text] if text else []


def _frame_text(frame: dict[str, Any]) -> str:
    parts: list[str] = []
    for key in ("main_subject", "scene_context", "human_action", "object_interaction", "composition", "visual_state", "motion_level"):
        parts.extend(_text_parts(frame.get(key)))
    parts.extend(_text_parts(frame.get("visible_subjects")))
    parts.extend(_text_parts(frame.get("screen_text")))
    return " ".join(parts)


def _query_terms(query: dict[str, Any]) -> list[str]:
    text = " ".join(
        _text_parts(query.get("intent"))
        + _text_parts(query.get("positive_criteria"))
        + _text_parts(query.get("negative_criteria"))
        + _text_parts(query.get("observation_prompt"))
    )
    terms = [item.strip() for item in _SPLIT_RE.split(text) if len(item.strip()) >= 2]
    # Keep deterministic order while removing duplicates.
    seen: set[str] = set()
    result: list[str] = []
    for term in terms:
        if term not in seen:
            seen.add(term)
            result.append(term)
    return result[:80]


def _match_visual_queries(frames: list[dict[str, Any]], visual_queries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    evidence_text = " ".join(_frame_text(frame) for frame in frames)
    matches: list[dict[str, Any]] = []
    for query in visual_queries:
        terms = _query_terms(query)
        hits = [term for term in terms if term and term in evidence_text]
        if hits:
            matches.append({"label": query.get("label", ""), "matched_terms": hits[:12]})
    return matches


def _visual_summary(frames: list[dict[str, Any]]) -> dict[str, Any]:
    if not frames:
        return {}
    return {
        "start_frame_time": float(frames[0].get("frame_time", 0.0)),
        "end_frame_time": float(frames[-1].get("frame_time", frames[0].get("frame_time", 0.0))),
        "visible_subjects": sorted({item for frame in frames for item in _text_parts(frame.get("visible_subjects"))})[:12],
        "main_subjects": [str(frame.get("main_subject", "")).strip() for frame in frames if str(frame.get("main_subject", "")).strip()][:8],
        "scene_contexts": [str(frame.get("scene_context", "")).strip() for frame in frames if str(frame.get("scene_context", "")).strip()][:8],
        "human_actions": [str(frame.get("human_action", "")).strip() for frame in frames if str(frame.get("human_action", "")).strip()][:8],
        "object_interactions": [str(frame.get("object_interaction", "")).strip() for frame in frames if str(frame.get("object_interaction", "")).strip()][:8],
        "screen_text": [text for frame in frames for text in _text_parts(frame.get("screen_text"))][:20],
        "visual_states": [str(frame.get("visual_state", "")).strip() for frame in frames if str(frame.get("visual_state", "")).strip()][:8],
        "quality_avg": round(sum(float(frame.get("quality", 5) or 5) for frame in frames) / len(frames), 2),
    }


def _group_frames(frames: list[dict[str, Any]], *, gap_tolerance: float) -> list[list[dict[str, Any]]]:
    if not frames:
        return []
    ordered = sorted(frames, key=lambda item: float(item.get("frame_time", 0.0)))
    groups: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = [ordered[0]]
    for frame in ordered[1:]:
        prev_time = float(current[-1].get("frame_time", 0.0))
        this_time = float(frame.get("frame_time", prev_time))
        if this_time - prev_time <= gap_tolerance and not bool(frame.get("scene_change", False)):
            current.append(frame)
            continue
        groups.append(current)
        current = [frame]
    groups.append(current)
    return groups


def build_visual_candidates(
    videos: list[Path],
    *,
    visual_frame_index: dict[str, list[dict[str, Any]]],
    visual_queries: list[dict[str, Any]],
    shot_index: dict[str, list[dict[str, Any]]],
    metadata_index: dict[str, dict[str, Any]],
    auto_slice_config: dict[str, Any],
) -> list[dict[str, Any]]:
    if not bool(auto_slice_config.get("visual_scan_enabled", True)):
        return []
    min_seconds = float(auto_slice_config.get("visual_candidate_min_seconds", 1.5))
    gap = float(auto_slice_config.get("visual_candidate_gap_tolerance_seconds", 1.5))
    interval = float(auto_slice_config.get("visual_sample_interval_seconds", 1.0))
    candidates: list[dict[str, Any]] = []
    for video in videos:
        src_video = canonical_path(str(video))
        duration = float((metadata_index.get(src_video) or {}).get("duration") or 0.0)
        frames = [
            frame
            for frame in visual_frame_index.get(src_video, [])
            if str(frame.get("analysis_status", "ok")).strip().lower() != "blocked"
        ]
        shots = shot_index.get(src_video, [])
        count = 0
        for group in _group_frames(frames, gap_tolerance=max(gap, interval + 0.1)):
            if not group:
                continue
            raw_start = max(0.0, float(group[0].get("frame_time", 0.0)) - interval / 2.0)
            raw_end = float(group[-1].get("frame_time", raw_start)) + interval / 2.0
            if duration > 0:
                raw_end = min(duration, raw_end)
            if raw_end - raw_start < min_seconds:
                raw_end = min(duration if duration > 0 else raw_start + min_seconds, raw_start + min_seconds)
            start, end, shot = snap_range_to_shot(raw_start, raw_end, shots)
            if end <= start:
                continue
            count += 1
            summary = _visual_summary(group)
            matched_queries = _match_visual_queries(group, visual_queries)
            candidates.append(
                {
                    "candidate_id": f"{video.stem}_visual_{count:04d}",
                    "video_file": video.name,
                    "src_video": src_video,
                    "start": round(start, 3),
                    "end": round(end, 3),
                    "duration": round(end - start, 3),
                    "transcript_text": "",
                    "source": "visual_scan",
                    "source_reasons": ["visual_scan"],
                    "visual_evidence": summary,
                    "visual_span": {"start": round(raw_start, 3), "end": round(raw_end, 3)},
                    "matched_visual_queries": matched_queries,
                    "shot": shot or find_overlapping_shot(start, end, shots),
                }
            )
    return candidates
