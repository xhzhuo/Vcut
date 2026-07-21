"""Strict technical quality checks for a rendered video."""

from __future__ import annotations

import json
import math
import re
import subprocess
from pathlib import Path
from typing import Any

from vcut.io.ffmpeg_utils import (
    decode_process_output,
    resolve_ffmpeg_command,
    resolve_ffprobe_command,
)


def _run_media_command(command: list[str]) -> tuple[str, str]:
    try:
        result = subprocess.run(
            command,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=False,
        )
    except FileNotFoundError as exc:
        raise RuntimeError(f"Media inspection command is not available: {command[0]}") from exc
    except subprocess.CalledProcessError as exc:
        stderr = decode_process_output(exc.stderr)
        stdout = decode_process_output(exc.stdout)
        detail = stderr or stdout or "unknown media inspection error"
        raise RuntimeError(detail) from exc
    return decode_process_output(result.stdout), decode_process_output(result.stderr)


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if math.isfinite(parsed) else default


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _parse_frame_rate(value: Any) -> float:
    text = str(value or "").strip()
    if not text:
        return 0.0
    if "/" not in text:
        return _safe_float(text)
    numerator, denominator = text.split("/", 1)
    denominator_value = _safe_float(denominator)
    if denominator_value <= 0:
        return 0.0
    return _safe_float(numerator) / denominator_value


def _probe_rendered_video(output_path: Path) -> dict[str, Any]:
    command = [
        resolve_ffprobe_command(),
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_streams",
        "-show_format",
        str(output_path),
    ]
    stdout, _stderr = _run_media_command(command)
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError("ffprobe returned invalid JSON for the rendered video") from exc
    if not isinstance(payload, dict):
        raise RuntimeError("ffprobe returned an invalid rendered-video payload")

    streams = payload.get("streams")
    if not isinstance(streams, list):
        streams = []
    video_stream = next(
        (stream for stream in streams if stream.get("codec_type") == "video"),
        None,
    )
    audio_stream = next(
        (stream for stream in streams if stream.get("codec_type") == "audio"),
        None,
    )
    format_info = payload.get("format") if isinstance(payload.get("format"), dict) else {}
    duration = _safe_float(format_info.get("duration"))
    if duration <= 0:
        duration = max(
            (_safe_float(stream.get("duration")) for stream in streams),
            default=0.0,
        )

    return {
        "has_video": video_stream is not None,
        "has_audio": audio_stream is not None,
        "duration_seconds": round(duration, 3),
        "width": _safe_int(video_stream.get("width")) if video_stream else 0,
        "height": _safe_int(video_stream.get("height")) if video_stream else 0,
        "fps": round(
            _parse_frame_rate(
                (video_stream or {}).get("avg_frame_rate")
                or (video_stream or {}).get("r_frame_rate")
            ),
            3,
        ),
        "audio_sample_rate": _safe_int((audio_stream or {}).get("sample_rate")),
        "audio_channels": _safe_int((audio_stream or {}).get("channels")),
        "video_codec": str((video_stream or {}).get("codec_name", "")),
        "audio_codec": str((audio_stream or {}).get("codec_name", "")),
    }


def _extract_durations(log_text: str, field: str) -> list[float]:
    pattern = rf"{re.escape(field)}\s*:\s*([0-9]+(?:\.[0-9]+)?)"
    return [float(value) for value in re.findall(pattern, log_text, flags=re.I)]


def _extract_max_volume(log_text: str) -> float | None:
    matches = re.findall(r"max_volume:\s*(-?inf|-?[0-9]+(?:\.[0-9]+)?)\s*dB", log_text, re.I)
    if not matches:
        return None
    value = matches[-1].lower()
    if value == "-inf":
        return -120.0
    if value == "inf":
        return 0.0
    return float(value)


def _scan_rendered_video(
    output_path: Path,
    thresholds: dict[str, Any],
    *,
    include_audio: bool,
) -> dict[str, Any]:
    black_seconds = float(thresholds["max_black_seconds"])
    freeze_seconds = float(thresholds["max_freeze_seconds"])
    silence_seconds = float(thresholds["max_silence_seconds"])
    video_filter = (
        f"blackdetect=d={black_seconds}:pix_th={thresholds['black_pixel_threshold']}:"
        f"pic_th={thresholds['black_picture_ratio']},"
        f"freezedetect=n={thresholds['freeze_noise_db']}dB:d={freeze_seconds}"
    )
    audio_filter = (
        f"silencedetect=n={thresholds['silence_noise_db']}dB:d={silence_seconds},"
        "volumedetect"
    )
    command = [
        resolve_ffmpeg_command(),
        "-hide_banner",
        "-nostats",
        "-v",
        "info",
        "-i",
        str(output_path),
        "-vf",
        video_filter,
    ]
    if include_audio:
        command.extend(["-af", audio_filter])
    command.extend(["-f", "null", "-"])
    stdout, stderr = _run_media_command(command)
    log_text = "\n".join(part for part in (stdout, stderr) if part)
    black_durations = _extract_durations(log_text, "black_duration")
    freeze_durations = _extract_durations(log_text, "freeze_duration")
    silence_durations = _extract_durations(log_text, "silence_duration")
    return {
        "max_black_seconds": round(max(black_durations, default=0.0), 3),
        "max_freeze_seconds": round(max(freeze_durations, default=0.0), 3),
        "max_silence_seconds": round(max(silence_durations, default=0.0), 3),
        "max_volume_db": _extract_max_volume(log_text),
        "black_event_count": len(black_durations),
        "freeze_event_count": len(freeze_durations),
        "silence_event_count": len(silence_durations),
    }


def _issue(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}


def inspect_rendered_video(
    *,
    output_video: str,
    expected_clip_count: int,
    rendered_clip_count: int,
    expected_duration_seconds: float,
    render_config: dict | None = None,
) -> dict[str, Any]:
    """Return a strict, serializable post-render quality report."""
    config = dict(render_config or {})
    quality_config = dict(config.get("quality", {}))
    thresholds: dict[str, Any] = {
        "min_file_size_bytes": int(quality_config.get("min_file_size_bytes", 1024)),
        "duration_tolerance_seconds": float(
            quality_config.get("duration_tolerance_seconds", 1.0)
        ),
        "duration_tolerance_ratio": float(
            quality_config.get("duration_tolerance_ratio", 0.08)
        ),
        "max_black_seconds": float(quality_config.get("max_black_seconds", 3.0)),
        "max_freeze_seconds": float(quality_config.get("max_freeze_seconds", 5.0)),
        "max_silence_seconds": float(quality_config.get("max_silence_seconds", 5.0)),
        "min_max_volume_db": float(quality_config.get("min_max_volume_db", -45.0)),
        "black_pixel_threshold": float(
            quality_config.get("black_pixel_threshold", 0.10)
        ),
        "black_picture_ratio": float(
            quality_config.get("black_picture_ratio", 0.98)
        ),
        "freeze_noise_db": float(quality_config.get("freeze_noise_db", -50.0)),
        "silence_noise_db": float(quality_config.get("silence_noise_db", -50.0)),
        "fps_tolerance": float(quality_config.get("fps_tolerance", 0.5)),
    }
    require_audio = bool(quality_config.get("require_audio", True))
    output_path = Path(output_video).resolve()
    issues: list[dict[str, str]] = []
    actual: dict[str, Any] = {
        "file_exists": output_path.exists() and output_path.is_file(),
        "file_size_bytes": output_path.stat().st_size if output_path.is_file() else 0,
        "rendered_clip_count": int(rendered_clip_count),
    }
    report: dict[str, Any] = {
        "schema_version": 1,
        "status": "failed",
        "output_path": str(output_path),
        "expected": {
            "clip_count": int(expected_clip_count),
            "duration_seconds": round(float(expected_duration_seconds), 3),
            "require_audio": require_audio,
        },
        "actual": actual,
        "thresholds": thresholds,
        "detections": {},
        "issues": issues,
    }

    if not actual["file_exists"]:
        issues.append(_issue("output_missing", "渲染命令结束后没有找到输出视频"))
        return report
    if actual["file_size_bytes"] < thresholds["min_file_size_bytes"]:
        issues.append(
            _issue(
                "output_too_small",
                f"输出视频文件过小：{actual['file_size_bytes']} bytes",
            )
        )
    if int(rendered_clip_count) != int(expected_clip_count):
        issues.append(
            _issue(
                "clip_count_mismatch",
                f"实际处理片段数 {rendered_clip_count} 与计划片段数 {expected_clip_count} 不一致",
            )
        )

    try:
        probe = _probe_rendered_video(output_path)
    except Exception as exc:  # noqa: BLE001
        issues.append(_issue("probe_failed", f"无法读取成片媒体信息：{exc}"))
        return report
    actual.update(probe)

    if not probe["has_video"]:
        issues.append(_issue("video_stream_missing", "成片缺少视频流"))
    if require_audio and not probe["has_audio"]:
        issues.append(_issue("audio_stream_missing", "成片缺少音频流"))
    if probe["width"] <= 0 or probe["height"] <= 0 or probe["fps"] <= 0:
        issues.append(_issue("invalid_video_spec", "成片分辨率或帧率无效"))

    expected_duration = float(expected_duration_seconds)
    actual_duration = float(probe["duration_seconds"])
    allowed_duration_delta = max(
        thresholds["duration_tolerance_seconds"],
        expected_duration * thresholds["duration_tolerance_ratio"],
    )
    actual["duration_delta_seconds"] = round(abs(actual_duration - expected_duration), 3)
    if actual_duration <= 0 or abs(actual_duration - expected_duration) > allowed_duration_delta:
        issues.append(
            _issue(
                "duration_mismatch",
                f"成片时长 {actual_duration:.3f}s 与计划时长 {expected_duration:.3f}s 不一致",
            )
        )

    target_width = _safe_int(config.get("target_width"))
    target_height = _safe_int(config.get("target_height"))
    target_fps = _safe_float(config.get("target_fps"))
    target_audio_sr = _safe_int(config.get("target_audio_sample_rate"))
    target_audio_channels = _safe_int(config.get("target_audio_channels"))
    if target_width > 0 and probe["width"] != target_width:
        issues.append(_issue("width_mismatch", f"成片宽度不是目标值 {target_width}"))
    if target_height > 0 and probe["height"] != target_height:
        issues.append(_issue("height_mismatch", f"成片高度不是目标值 {target_height}"))
    if target_fps > 0 and abs(probe["fps"] - target_fps) > thresholds["fps_tolerance"]:
        issues.append(_issue("fps_mismatch", f"成片帧率不是目标值 {target_fps}"))
    if require_audio and target_audio_sr > 0 and probe["audio_sample_rate"] != target_audio_sr:
        issues.append(
            _issue("audio_sample_rate_mismatch", f"成片音频采样率不是目标值 {target_audio_sr}")
        )
    if require_audio and target_audio_channels > 0 and probe["audio_channels"] != target_audio_channels:
        issues.append(
            _issue("audio_channels_mismatch", f"成片音频声道数不是目标值 {target_audio_channels}")
        )

    if probe["has_video"] and (probe["has_audio"] or not require_audio):
        try:
            detections = _scan_rendered_video(
                output_path,
                thresholds,
                include_audio=bool(probe["has_audio"]),
            )
        except Exception as exc:  # noqa: BLE001
            issues.append(_issue("decode_scan_failed", f"成片无法完成解码检查：{exc}"))
        else:
            report["detections"] = detections
            if detections["max_black_seconds"] >= thresholds["max_black_seconds"]:
                issues.append(_issue("long_black", "成片存在过长黑场"))
            if detections["max_freeze_seconds"] >= thresholds["max_freeze_seconds"]:
                issues.append(_issue("long_freeze", "成片存在过长冻结画面"))
            if (
                probe["has_audio"]
                and detections["max_silence_seconds"]
                >= thresholds["max_silence_seconds"]
            ):
                issues.append(_issue("long_silence", "成片存在过长静音"))
            max_volume = detections.get("max_volume_db")
            if probe["has_audio"] and max_volume is None:
                issues.append(_issue("volume_not_detected", "无法读取成片音量"))
            elif probe["has_audio"] and max_volume < thresholds["min_max_volume_db"]:
                issues.append(_issue("audio_too_quiet", "成片整体音量异常低"))

    report["status"] = "passed" if not issues else "failed"
    return report


__all__ = ["inspect_rendered_video"]
