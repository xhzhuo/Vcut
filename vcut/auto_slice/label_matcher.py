"""LLM label matching for auto-slice candidates."""

from __future__ import annotations

import json
import os
from typing import Any

from vcut.core.config import DEFAULT_MODEL_NAMES
from vcut.stages.strategy import _call_openai_chat, _parse_json_robust


def _candidate_prompt_entry(candidate: dict[str, Any]) -> dict[str, Any]:
    text = str(candidate.get("transcript_text", "")).strip()
    entry = {
        "candidate_id": str(candidate.get("candidate_id", "")),
        "video_file": str(candidate.get("video_file", "")),
        "start": float(candidate.get("start", 0.0)),
        "end": float(candidate.get("end", 0.0)),
        "duration": float(candidate.get("duration", 0.0)),
        "transcript_text": text[:220],
        "source": str(candidate.get("source", "")),
    }
    for key in ("source_reasons", "visual_evidence", "matched_visual_queries", "visual_span", "shot"):
        value = candidate.get(key)
        if value:
            entry[key] = value
    return entry


def _label_prompt_entry(label: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": str(label.get("name", "")),
        "intent": str(label.get("intent", "")),
        "positive_criteria": list(label.get("positive_criteria", [])),
        "negative_criteria": list(label.get("negative_criteria", [])),
        "boundary_rules": dict(label.get("boundary_rules", {})),
        "duration": dict(label.get("duration", {})),
    }


def _extract_items(parsed: Any) -> list[dict[str, Any]]:
    if isinstance(parsed, list):
        items = parsed
    elif isinstance(parsed, dict):
        items = parsed.get("items") or parsed.get("matches") or parsed.get("segments")
    else:
        items = None
    if not isinstance(items, list):
        raise RuntimeError("Auto-slice label matcher did not return a valid items list.")
    return [item for item in items if isinstance(item, dict)]


def _group_candidates_by_video(candidates: list[dict[str, Any]]) -> list[tuple[str, list[dict[str, Any]]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    order: list[str] = []
    for candidate in candidates:
        src_video = str(candidate.get("src_video") or candidate.get("video_file") or "").strip()
        if not src_video:
            continue
        if src_video not in grouped:
            grouped[src_video] = []
            order.append(src_video)
        grouped[src_video].append(candidate)
    return [(src_video, grouped[src_video]) for src_video in order]


def _build_match(
    *,
    item: dict[str, Any],
    label_name: str,
    candidate: dict[str, Any],
) -> dict[str, Any]:
    try:
        confidence = float(item.get("confidence", 0.0))
    except (TypeError, ValueError):
        confidence = 0.0
    confidence = max(0.0, min(1.0, confidence))
    match = {
        "label": label_name,
        "candidate_id": str(candidate.get("candidate_id", "")),
        "video_file": str(candidate.get("video_file", "")),
        "src_video": str(candidate.get("src_video", "")),
        "coarse_start": float(candidate.get("start", 0.0)),
        "coarse_end": float(candidate.get("end", 0.0)),
        "transcript_text": str(candidate.get("transcript_text", "")).strip(),
        "candidate_source": str(candidate.get("source", "")),
        "source_reasons": candidate.get("source_reasons", []),
        "reason": str(item.get("reason", "")).strip(),
        "confidence": confidence,
    }
    for key in ("visual_evidence", "matched_visual_queries", "visual_span", "shot"):
        value = candidate.get(key)
        if value:
            match[key] = value
    return match


def match_labels_with_llm(
    *,
    profile: dict[str, Any],
    candidates: list[dict[str, Any]],
    strategy_config: dict[str, Any],
) -> list[dict[str, Any]]:
    """Ask the strategy LLM to map labels to candidates, grouped by source video."""
    labels = list(profile.get("labels", []))
    if not labels:
        raise ValueError("slice profile labels cannot be empty.")
    if not candidates:
        raise ValueError("auto-slice candidates cannot be empty.")

    api_key_env = str(strategy_config.get("api_key_env", "MIMO_API_KEY")).strip() or "MIMO_API_KEY"
    api_key = os.getenv(api_key_env, "").strip()
    if not api_key:
        raise RuntimeError(f"{api_key_env} is required for auto-slice label matching.")
    endpoint = str(strategy_config.get("endpoint", "")).strip() or os.getenv("OPENAI_BASE_URL", "").strip() or "https://token-plan-cn.xiaomimimo.com/v1/chat/completions"
    model_name = str(strategy_config.get("model_name", DEFAULT_MODEL_NAMES["strategy"])).strip() or DEFAULT_MODEL_NAMES["strategy"]
    max_prompt_candidates = int(strategy_config.get("auto_slice_max_prompt_candidates", 180))

    labels_by_name = {str(label.get("name", "")): label for label in labels}
    matches: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    system = (
        "你是视频自动切片助手。你会一次只处理一个视频的候选片段。"
        "目标是尽量从这个视频中为每个用户定义的 label 找到符合定义的粗候选。"
        "候选可能来自 ASR、固定滑窗、通用视觉扫描或镜头边界。"
        "视觉证据只描述通用画面元素、动作、环境、文字和状态；必须结合用户 labels 的 intent/criteria/boundary_rules 判断，"
        "不要预设任何品牌、行业或固定业务标签。"
        "只返回严格 JSON，不要解释。JSON 格式："
        '{"items":[{"label":"标签名","candidate_id":"候选ID","reason":"选择理由","confidence":0.0}]}。'
        "每个 label 在当前视频内只返回 1 个最符合定义的最佳候选。"
        "如果当前视频中某个 label 没有符合定义的候选，不要硬选；直接不返回该 label。"
        "不要选择 negative_criteria 描述的内容。start/end 边界稍后由算法精修，所以这里只需要选择语义和视觉证据匹配的候选。"
    )

    for src_video, video_candidates in _group_candidates_by_video(candidates):
        candidates_for_prompt = video_candidates[:max_prompt_candidates]
        prompt = {
            "video": str(src_video),
            "labels": [_label_prompt_entry(label) for label in labels],
            "candidates": [_candidate_prompt_entry(candidate) for candidate in candidates_for_prompt],
        }
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)},
        ]
        content = _call_openai_chat(messages, model_name=model_name, api_key=api_key, endpoint=endpoint)
        parsed = _parse_json_robust(content)
        items = _extract_items(parsed)

        candidates_by_id = {str(candidate.get("candidate_id", "")): candidate for candidate in candidates_for_prompt}
        per_video_labels: set[str] = set()

        for item in items:
            label_name = str(item.get("label", "")).strip()
            candidate_id = str(item.get("candidate_id", "")).strip()
            if label_name not in labels_by_name:
                raise RuntimeError(f"Auto-slice matcher returned unknown label: {label_name}")
            candidate = candidates_by_id.get(candidate_id)
            if not candidate:
                raise RuntimeError(f"Auto-slice matcher returned unknown candidate_id: {candidate_id}")
            key = (label_name, candidate_id)
            if key in seen:
                continue
            counter_key = f"{src_video}\n{label_name}"
            if counter_key in per_video_labels:
                continue
            seen.add(key)
            per_video_labels.add(counter_key)
            matches.append(_build_match(item=item, label_name=label_name, candidate=candidate))

    if not matches:
        raise RuntimeError("Auto-slice matcher found no matching candidates.")
    return matches

