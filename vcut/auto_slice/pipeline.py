"""Auto-slice pipeline that produces manual-compatible slicing xlsx files."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Callable

from vcut.auto_slice.boundary_refiner import refine_matches
from vcut.auto_slice.candidate import (
    build_candidates,
    build_transcript_index,
    discover_video_files,
    probe_video_metadata,
)
from vcut.auto_slice.candidate_merge import merge_candidates
from vcut.auto_slice.label_matcher import match_labels_with_llm
from vcut.auto_slice.profile import load_slice_profile
from vcut.auto_slice.shot_detect import detect_shots
from vcut.auto_slice.visual_candidates import build_visual_candidates
from vcut.auto_slice.visual_query import build_visual_queries
from vcut.auto_slice.visual_scan import build_visual_frame_index
from vcut.auto_slice.xlsx_writer import write_auto_slice_xlsx
from vcut.io.fingerprint import canonical_path

ProgressCallback = Callable[[str, int], None]


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _progress(callback: ProgressCallback | None, stage: str, pct: int) -> None:
    if callback is None:
        return
    try:
        callback(stage, pct)
    except Exception:
        pass


def run_auto_slice_pipeline(
    *,
    config: dict,
    video_dir: str,
    profile_path: str,
    output_xlsx: str,
    artifacts_dir: Path,
    progress_callback: ProgressCallback | None = None,
    discover_videos_fn=discover_video_files,
    build_transcript_index_fn=build_transcript_index,
    build_candidates_fn=build_candidates,
    detect_shots_fn=detect_shots,
    build_visual_queries_fn=build_visual_queries,
    build_visual_frame_index_fn=build_visual_frame_index,
    build_visual_candidates_fn=build_visual_candidates,
    merge_candidates_fn=merge_candidates,
    match_labels_fn=match_labels_with_llm,
    refine_matches_fn=refine_matches,
    probe_video_metadata_fn=probe_video_metadata,
) -> dict[str, Any]:
    """Run auto-slice and write xlsx/artifacts without rendering video."""
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    _progress(progress_callback, "starting", 5)

    auto_slice_config = dict(config.get("auto_slice", {}))
    understanding_config = dict(config.get("understanding", {}))

    profile = load_slice_profile(profile_path)
    _write_json(artifacts_dir / "profile.normalized.json", profile)

    videos = discover_videos_fn(video_dir)
    metadata_index = {canonical_path(str(video)): probe_video_metadata_fn(video) for video in videos}
    _write_json(artifacts_dir / "metadata.json", metadata_index)

    _progress(progress_callback, "transcripts", 18)
    transcript_index = build_transcript_index_fn(
        videos,
        cache_dir=artifacts_dir / "transcripts",
        asr_config=dict(config.get("asr", {})),
    )
    _write_json(artifacts_dir / "transcripts.json", transcript_index)

    _progress(progress_callback, "shot_detect", 28)
    shot_index = detect_shots_fn(
        videos,
        metadata_index=metadata_index,
        auto_slice_config=auto_slice_config,
    )
    _write_json(artifacts_dir / "shots.json", shot_index)

    _progress(progress_callback, "visual_queries", 34)
    visual_queries = build_visual_queries_fn(profile)
    _write_json(artifacts_dir / "visual_queries.json", visual_queries)

    _progress(progress_callback, "visual_scan", 48)
    visual_frame_index = build_visual_frame_index_fn(
        videos,
        metadata_index=metadata_index,
        visual_queries=visual_queries,
        cache_dir=artifacts_dir / "visual_frames",
        auto_slice_config=auto_slice_config,
        understanding_config=understanding_config,
    )
    _write_json(artifacts_dir / "visual_frames.json", visual_frame_index)

    _progress(progress_callback, "candidates", 58)
    text_candidates = build_candidates_fn(
        videos,
        transcript_index=transcript_index,
        profile=profile,
        metadata_index=metadata_index,
    )
    _write_json(artifacts_dir / "text_candidates.json", text_candidates)

    _progress(progress_callback, "visual_candidates", 64)
    visual_candidates = build_visual_candidates_fn(
        videos,
        visual_frame_index=visual_frame_index,
        visual_queries=visual_queries,
        shot_index=shot_index,
        metadata_index=metadata_index,
        auto_slice_config=auto_slice_config,
    )
    _write_json(artifacts_dir / "visual_candidates.json", visual_candidates)

    candidates = merge_candidates_fn(
        text_candidates=text_candidates,
        visual_candidates=visual_candidates,
        shot_index=shot_index,
    )
    _write_json(artifacts_dir / "candidates.json", candidates)

    _progress(progress_callback, "label_match", 72)
    strategy_config = dict(config.get("strategy", {}))
    matches = match_labels_fn(
        profile=profile,
        candidates=candidates,
        strategy_config=strategy_config,
    )
    _write_json(artifacts_dir / "label_matches.json", matches)

    _progress(progress_callback, "refine", 86)
    refined = refine_matches_fn(
        matches=matches,
        profile=profile,
        transcript_index=transcript_index,
        metadata_index=metadata_index,
    )
    _write_json(artifacts_dir / "refined_segments.json", refined)

    _progress(progress_callback, "xlsx", 94)
    output_path = write_auto_slice_xlsx(segments=refined, profile=profile, output_path=output_xlsx, video_files=[video.name for video in videos])
    artifact_xlsx = artifacts_dir / "切片方案.auto.xlsx"
    if output_path.resolve(strict=False) != artifact_xlsx.resolve(strict=False):
        artifact_xlsx.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(output_path, artifact_xlsx)

    _progress(progress_callback, "complete", 100)
    return {
        "output_xlsx": str(output_path),
        "artifact_xlsx": str(artifact_xlsx),
        "labels": [label["name"] for label in profile["labels"]],
        "segment_count": len(refined),
        "video_count": len(videos),
        "matched_video_count": len({str(item.get("video_file", "")) for item in refined if str(item.get("video_file", "")).strip()}),
        "visual_candidate_count": len(visual_candidates),
    }
