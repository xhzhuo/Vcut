"""Generic visual frame scanning for auto-slice mode."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
from typing import Any

import cv2
import requests

from vcut.core.config import DEFAULT_MODEL_NAMES
from vcut.io.fingerprint import canonical_path, get_source_fingerprint, hash_config_block, short_hash
from vcut.io.retry import retry_call

class VisualFrameBlockedError(RuntimeError):
    """Raised when the visual provider explicitly blocks one frame."""


VISUAL_FRAME_FIELDS: dict[str, Any] = {
    "frame_time": 0.0,
    "visible_subjects": [],
    "main_subject": "",
    "scene_context": "",
    "human_action": "",
    "object_interaction": "",
    "screen_text": [],
    "composition": "",
    "visual_state": "",
    "motion_level": "medium",
    "scene_change": False,
    "quality": 5,
    "analysis_status": "ok",
    "block_reason": "",
}

VISUAL_FRAME_PROMPT = """
你是通用视频画面理解助手。请只描述当前这一帧可见的通用画面证据，不要推断品牌、行业或固定业务标签。

只返回严格 JSON，不要 Markdown。字段必须如下：
{
  "frame_time": 数字,
  "visible_subjects": ["人物", "物体", "环境", "文字" 等可见主体类型或具体主体],
  "main_subject": "当前最主要可见主体",
  "scene_context": "画面环境或场景",
  "human_action": "人物动作；无人物则写空字符串",
  "object_interaction": "人物与物体的关系或物体状态；没有则写空字符串",
  "screen_text": ["画面中能读到的文字，按出现顺序"],
  "composition": "特写/中景/远景/手部/物体特写/多人/其他",
  "visual_state": "开始/持续/结束/转场/定格/其他",
  "motion_level": "low/medium/high",
  "scene_change": true 或 false,
  "quality": 1 到 10
}
""".strip()


def _normalize_visual_frame(raw: dict[str, Any], *, frame_time: float, src_video: str, video_file: str) -> dict[str, Any]:
    result = dict(VISUAL_FRAME_FIELDS)
    result["frame_time"] = round(float(raw.get("frame_time", frame_time) or frame_time), 3)
    result["src_video"] = src_video
    result["video_file"] = video_file
    for key in ("main_subject", "scene_context", "human_action", "object_interaction", "composition", "visual_state"):
        result[key] = str(raw.get(key, "")).strip()[:120]
    motion = str(raw.get("motion_level", "medium")).strip().lower()
    result["motion_level"] = motion if motion in {"low", "medium", "high"} else "medium"
    result["scene_change"] = bool(raw.get("scene_change", False))
    status = str(raw.get("analysis_status", "ok")).strip().lower()
    result["analysis_status"] = status if status in {"ok", "blocked"} else "ok"
    result["block_reason"] = str(raw.get("block_reason", "")).strip()[:300]
    try:
        result["quality"] = max(1, min(10, int(float(raw.get("quality", 5)))))
    except (TypeError, ValueError):
        result["quality"] = 5
    subjects = raw.get("visible_subjects", [])
    result["visible_subjects"] = [str(item).strip()[:60] for item in subjects if str(item).strip()] if isinstance(subjects, list) else []
    texts = raw.get("screen_text", [])
    result["screen_text"] = [str(item).strip()[:120] for item in texts if str(item).strip()] if isinstance(texts, list) else []
    return result


def _parse_json_object(text: str) -> dict[str, Any]:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = "\n".join(line for line in stripped.splitlines() if not line.strip().startswith("```"))
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start >= 0 and end > start:
        try:
            parsed = json.loads(stripped[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    snippet = stripped.replace("\r", " ").replace("\n", " ")[:300]
    lowered = snippet.lower()
    if "request was rejected" in lowered and ("high risk" in lowered or "safety" in lowered or "policy" in lowered):
        raise VisualFrameBlockedError(snippet)
    raise RuntimeError(f"Visual frame API did not return a JSON object. content={snippet!r}")


def _extract_content_text(payload: dict[str, Any]) -> str:
    choices = payload.get("choices", [])
    if isinstance(choices, list) and choices:
        message = choices[0].get("message", {}) if isinstance(choices[0], dict) else {}
        content = message.get("content", "")
        if isinstance(content, str):
            return content.strip()
    return ""


def _frame_to_data_url(frame) -> str:
    ok, encoded = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 72])
    if not ok:
        raise RuntimeError("Failed to encode visual scan frame.")
    data = base64.b64encode(encoded.tobytes()).decode("ascii")
    return f"data:image/jpeg;base64,{data}"


def describe_visual_frame(
    frame,
    *,
    frame_time: float,
    understanding_config: dict[str, Any],
    visual_queries: list[dict[str, Any]],
) -> dict[str, Any]:
    api_key_env = str(understanding_config.get("api_key_env") or "MIMO_API_KEY")
    api_key = os.getenv(api_key_env, "").strip()
    if not api_key:
        raise RuntimeError(f"Video understanding API key missing: {api_key_env}")
    endpoint = str(understanding_config.get("endpoint") or os.getenv("OPENAI_BASE_URL", "") or "https://token-plan-cn.xiaomimimo.com/v1/chat/completions")
    model_name = str(understanding_config.get("model_name") or DEFAULT_MODEL_NAMES.get("understanding", "mimo-v2-omni"))
    timeout = float(understanding_config.get("timeout", 60.0))
    prompt = {
        "task": VISUAL_FRAME_PROMPT,
        "frame_time": round(frame_time, 3),
        "label_visual_queries": visual_queries,
        "instruction": "label_visual_queries 只用于提醒你观察哪些通用视觉证据；不要直接输出标签判断。",
    }
    payload = {
        "model": model_name,
        "messages": [
            {
                "role": "system",
                "content": "你必须只输出一个合法 JSON object，不能输出 Markdown、解释、前后缀或自然语言。",
            },
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": json.dumps(prompt, ensure_ascii=False)},
                    {"type": "image_url", "image_url": {"url": _frame_to_data_url(frame), "detail": str(understanding_config.get("image_detail", "low"))}},
                ],
            }
        ],
        "max_completion_tokens": 900,
        "temperature": 0.0,
        "response_format": {"type": "json_object"},
    }
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    def _request() -> requests.Response:
        try:
            response = requests.post(endpoint, headers=headers, json=payload, timeout=timeout)
        except requests.RequestException as exc:
            raise RuntimeError(f"Visual frame API request failed: {exc}") from exc
        if response.status_code >= 500:
            raise RuntimeError(f"Visual frame API server error: {response.status_code}")
        return response

    response = retry_call(_request, max_retries=3, base_delay=2.0, retryable=(RuntimeError,))
    if response.status_code >= 400:
        raise RuntimeError(f"Visual frame API error: status={response.status_code}, body={response.text[:500]}")
    content = _extract_content_text(response.json())
    if not content:
        raise RuntimeError("Visual frame API returned empty content.")
    return _parse_json_object(content)


def _sample_times(duration: float, *, interval: float, max_frames: int) -> list[float]:
    if duration <= 0 or max_frames <= 0:
        return []
    interval = max(0.25, interval)
    times: list[float] = []
    t = min(0.2, max(0.0, duration / 2.0))
    while t < duration and len(times) < max_frames:
        times.append(round(t, 3))
        t += interval
    if not times:
        times.append(0.0)
    return times


def _cache_key(video: Path, config: dict[str, Any], queries: list[dict[str, Any]]) -> str:
    payload = {"source": get_source_fingerprint(str(video)), "config": config, "queries": queries}
    return hash_config_block(payload)


def scan_video_frames(
    video: Path,
    *,
    metadata: dict[str, Any],
    cache_dir: Path,
    auto_slice_config: dict[str, Any],
    understanding_config: dict[str, Any],
    visual_queries: list[dict[str, Any]],
    describe_frame_fn=describe_visual_frame,
) -> list[dict[str, Any]]:
    src_video = canonical_path(str(video))
    cache_dir.mkdir(parents=True, exist_ok=True)
    config_fingerprint = {
        "interval": auto_slice_config.get("visual_sample_interval_seconds", 1.0),
        "max_frames": auto_slice_config.get("max_visual_frames_per_video", 90),
        "model_name": understanding_config.get("model_name"),
        "endpoint": understanding_config.get("endpoint"),
        "image_detail": understanding_config.get("image_detail", "low"),
    }
    cache_path = cache_dir / f"{video.stem}_{short_hash(src_video, 8)}_visual_frames.json"
    fingerprint = _cache_key(video, config_fingerprint, visual_queries)
    if cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if cached.get("_fingerprint") == fingerprint and isinstance(cached.get("frames"), list):
                return cached["frames"]
        except (json.JSONDecodeError, OSError):
            pass

    duration = float(metadata.get("duration") or 0.0)
    interval = float(auto_slice_config.get("visual_sample_interval_seconds", 1.0))
    max_frames = int(auto_slice_config.get("max_visual_frames_per_video", 90))
    times = _sample_times(duration, interval=interval, max_frames=max_frames)
    cap = cv2.VideoCapture(src_video)
    if not cap.isOpened():
        raise RuntimeError(f"Could not open video for visual scan: {src_video}")
    frames: list[dict[str, Any]] = []
    try:
        for frame_time in times:
            cap.set(cv2.CAP_PROP_POS_MSEC, frame_time * 1000.0)
            ok, frame = cap.read()
            if not ok or frame is None:
                raise RuntimeError(f"Could not read visual scan frame at {frame_time:.3f}s from {src_video}")
            try:
                raw = describe_frame_fn(frame, frame_time=frame_time, understanding_config=understanding_config, visual_queries=visual_queries)
            except VisualFrameBlockedError as exc:
                raw = {"analysis_status": "blocked", "block_reason": str(exc), "quality": 1}
            frames.append(_normalize_visual_frame(raw, frame_time=frame_time, src_video=src_video, video_file=video.name))
    finally:
        cap.release()
    cache_path.write_text(json.dumps({"_fingerprint": fingerprint, "frames": frames}, ensure_ascii=False, indent=2), encoding="utf-8")
    return frames


def build_visual_frame_index(
    videos: list[Path],
    *,
    metadata_index: dict[str, dict[str, Any]],
    visual_queries: list[dict[str, Any]],
    cache_dir: Path,
    auto_slice_config: dict[str, Any],
    understanding_config: dict[str, Any],
    describe_frame_fn=describe_visual_frame,
) -> dict[str, list[dict[str, Any]]]:
    if not bool(auto_slice_config.get("visual_scan_enabled", True)):
        return {}
    return {
        canonical_path(str(video)): scan_video_frames(
            video,
            metadata=metadata_index.get(canonical_path(str(video)), {}),
            cache_dir=cache_dir,
            auto_slice_config=auto_slice_config,
            understanding_config=understanding_config,
            visual_queries=visual_queries,
            describe_frame_fn=describe_frame_fn,
        )
        for video in videos
    }

