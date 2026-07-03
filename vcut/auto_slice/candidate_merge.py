"""Merge text, visual, and shot-backed candidates for auto-slice matching."""

from __future__ import annotations

from typing import Any

from vcut.auto_slice.shot_detect import find_overlapping_shot


def _overlap(start_a: float, end_a: float, start_b: float, end_b: float) -> float:
    return max(0.0, min(end_a, end_b) - max(start_a, start_b))


def _best_visual_overlap(candidate: dict[str, Any], visual_candidates: list[dict[str, Any]]) -> dict[str, Any] | None:
    src = str(candidate.get("src_video", ""))
    start = float(candidate.get("start", 0.0))
    end = float(candidate.get("end", start))
    best = None
    best_score = 0.0
    for visual in visual_candidates:
        if str(visual.get("src_video", "")) != src:
            continue
        score = _overlap(start, end, float(visual.get("start", 0.0)), float(visual.get("end", 0.0)))
        if score > best_score:
            best = visual
            best_score = score
    return best if best_score > 0 else None


def merge_candidates(
    *,
    text_candidates: list[dict[str, Any]],
    visual_candidates: list[dict[str, Any]],
    shot_index: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    for candidate in text_candidates:
        item = dict(candidate)
        src = str(item.get("src_video", ""))
        start = float(item.get("start", 0.0))
        end = float(item.get("end", start))
        visual = _best_visual_overlap(item, visual_candidates)
        source_reasons = [str(item.get("source", "asr"))]
        if visual:
            item["visual_evidence"] = visual.get("visual_evidence", {})
            item["visual_span"] = visual.get("visual_span")
            item["matched_visual_queries"] = visual.get("matched_visual_queries", [])
            source_reasons.append("visual_overlap")
        item["shot"] = item.get("shot") or find_overlapping_shot(start, end, shot_index.get(src, []))
        item["source_reasons"] = source_reasons
        merged.append(item)

    existing_ids = {str(item.get("candidate_id", "")) for item in merged}
    for candidate in visual_candidates:
        candidate_id = str(candidate.get("candidate_id", ""))
        if candidate_id and candidate_id in existing_ids:
            continue
        merged.append(dict(candidate))
    if not merged:
        raise ValueError("No auto-slice candidates were available after merge.")
    return merged
