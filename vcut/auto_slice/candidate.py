"""Candidate generation for auto-slice mode."""

from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path
from typing import Any

from vcut.io.ffmpeg_utils import decode_process_output, resolve_ffprobe_command
from vcut.io.fingerprint import canonical_path, short_hash
from vcut.stages.asr import transcribe_to_artifacts

logger = logging.getLogger(__name__)

VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv"}


def discover_video_files(video_dir: str | Path) -> list[Path]:
    root = Path(video_dir)
    if not root.exists() or not root.is_dir():
        raise FileNotFoundError(f"auto-slice video dir not found: {video_dir}")
    videos = sorted(path for path in root.iterdir() if path.is_file() and path.suffix.lower() in VIDEO_EXTENSIONS)
    if not videos:
        raise ValueError(f"No video files found in auto-slice dir: {video_dir}")
    return videos


def _parse_frame_rate(raw: str) -> float:
    value = str(raw or "").strip()
    if not value or value == "0/0":
        return 30.0
    if "/" in value:
        left, right = value.split("/", maxsplit=1)
        try:
            denominator = float(right)
            if denominator > 0:
                return round(float(left) / denominator, 3)
        except ValueError:
            return 30.0
    try:
        number = float(value)
    except ValueError:
        return 30.0
    return number if number > 0 else 30.0


def probe_video_metadata(video_path: str | Path) -> dict[str, Any]:
    ffprobe = resolve_ffprobe_command()
    command = [
        ffprobe,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(video_path),
    ]
    try:
        proc = subprocess.run(command, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=False)
    except FileNotFoundError as exc:
        raise RuntimeError("ffprobe is not available.") from exc
    except subprocess.CalledProcessError as exc:
        details = decode_process_output(exc.stderr) or decode_process_output(exc.stdout)
        raise RuntimeError(f"ffprobe failed for {video_path}: {details}") from exc

    payload = json.loads(proc.stdout.decode("utf-8", errors="replace"))
    duration = 0.0
    try:
        duration = float(payload.get("format", {}).get("duration") or 0.0)
    except (TypeError, ValueError):
        duration = 0.0
    fps = 30.0
    for stream in payload.get("streams", []):
        if stream.get("codec_type") == "video":
            fps = _parse_frame_rate(stream.get("avg_frame_rate") or stream.get("r_frame_rate"))
            break
    return {"duration": round(max(0.0, duration), 3), "fps": fps}


def _video_cache_id(video_path: Path) -> str:
    return f"{video_path.stem}_{short_hash(str(video_path), length=8)}"


def build_transcript_index(
    videos: list[Path],
    *,
    cache_dir: Path,
    asr_config: dict,
) -> dict[str, dict]:
    """Transcribe each source video with local cache reuse."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    index: dict[str, dict] = {}
    for video in videos:
        src_video = canonical_path(str(video))
        video_cache_dir = cache_dir / _video_cache_id(video)
        transcript_json = video_cache_dir / str(asr_config.get("transcript_json", "transcript.json"))
        transcript_srt = video_cache_dir / str(asr_config.get("transcript_srt", "transcript.srt"))
        if transcript_json.exists() and transcript_srt.exists():
            index[src_video] = json.loads(transcript_json.read_text(encoding="utf-8"))
            continue
        index[src_video] = transcribe_to_artifacts(
            video_path=src_video,
            transcript_json_path=transcript_json,
            transcript_srt_path=transcript_srt,
            asr_config=asr_config,
        )
    return index


def _profile_max_duration(profile: dict[str, Any]) -> float:
    values: list[float] = []
    for label in profile.get("labels", []):
        duration = label.get("duration", {}) if isinstance(label, dict) else {}
        try:
            values.append(float(duration.get("max_seconds", 8.0)))
        except (TypeError, ValueError):
            continue
    return max(values or [8.0])


def _window_candidates(duration: float, *, window: float, step: float) -> list[tuple[float, float]]:
    if duration <= 0:
        return []
    if duration <= window:
        return [(0.0, round(duration, 3))]
    ranges: list[tuple[float, float]] = []
    start = 0.0
    while start < duration:
        end = min(duration, start + window)
        ranges.append((round(start, 3), round(end, 3)))
        if end >= duration:
            break
        start += step
    return ranges


def build_candidates(
    videos: list[Path],
    *,
    transcript_index: dict[str, dict],
    profile: dict[str, Any],
    metadata_index: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Build ASR sentence and fixed-window candidates for label matching."""
    metadata_index = metadata_index or {}
    max_window = max(2.0, _profile_max_duration(profile))
    step = max(1.0, max_window * 0.75)
    candidates: list[dict[str, Any]] = []

    for video in videos:
        src_video = canonical_path(str(video))
        meta = metadata_index.get(src_video) or probe_video_metadata(src_video)
        duration = float(meta.get("duration") or 0.0)
        transcript = transcript_index.get(src_video, {})
        transcript_segments = transcript.get("segments", [])
        if not isinstance(transcript_segments, list):
            transcript_segments = []

        count = 0
        for item in transcript_segments:
            try:
                start = max(0.0, float(item.get("start", 0.0)))
                end = min(duration, float(item.get("end", start)))
            except (TypeError, ValueError):
                continue
            if end <= start:
                continue
            text = str(item.get("text", "")).strip()
            if end - start > max_window:
                windows = _window_candidates(end - start, window=max_window, step=step)
                ranges = [(start + s, start + e) for s, e in windows]
            else:
                ranges = [(start, end)]
            for window_start, window_end in ranges:
                count += 1
                candidates.append(
                    {
                        "candidate_id": f"{video.stem}_{count:04d}",
                        "video_file": video.name,
                        "src_video": src_video,
                        "start": round(window_start, 3),
                        "end": round(window_end, 3),
                        "duration": round(window_end - window_start, 3),
                        "transcript_text": text,
                        "source": "asr",
                    }
                )

        if count:
            continue

        for start, end in _window_candidates(duration, window=max_window, step=step):
            count += 1
            candidates.append(
                {
                    "candidate_id": f"{video.stem}_{count:04d}",
                    "video_file": video.name,
                    "src_video": src_video,
                    "start": start,
                    "end": end,
                    "duration": round(end - start, 3),
                    "transcript_text": "",
                    "source": "fixed_window",
                }
            )

    if not candidates:
        raise ValueError("No auto-slice candidates were generated.")
    logger.info("[auto-slice] generated %d candidates", len(candidates))
    return candidates
