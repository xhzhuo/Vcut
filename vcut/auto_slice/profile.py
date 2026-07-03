"""Slice-profile loading and validation for auto-slice mode."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any


DEFAULT_SLICE_PROFILE: dict[str, list[dict[str, Any]]] = {
    "labels": [
        {
            "name": "痛点描述",
            "intent": "找到用户描述问题、困扰、麻烦或需求的片段，适合作为广告开头。",
            "positive_criteria": ["出现明确问题、困扰、抱怨、需求或使用前状态。"],
            "negative_criteria": ["不要包含产品解决方案、购买引导或纯品牌露出。"],
            "boundary_rules": {
                "start": "从痛点句或问题场景开始。",
                "end": "在进入解决方案、产品展示或 CTA 前结束。",
            },
            "duration": {"min_seconds": 2, "max_seconds": 8},
        },
        {
            "name": "产品展示",
            "intent": "找到清晰展示产品、使用动作、卖点或效果的片段。",
            "positive_criteria": ["产品或关键使用动作清楚可见。"],
            "negative_criteria": ["不要选择纯铺垫、纯情绪或与产品无关的空镜。"],
            "boundary_rules": {
                "start": "从产品或使用动作开始可辨认的位置切入。",
                "end": "在产品展示或卖点表达完成后结束。",
            },
            "duration": {"min_seconds": 2, "max_seconds": 10},
        },
        {
            "name": "结尾 CTA",
            "intent": "找到品牌收束、行动号召、情绪落点或口号片段。",
            "positive_criteria": ["有明确收束感，适合作为成片结尾。"],
            "negative_criteria": ["不要带入下一场景的开头帧或新的无关话题。"],
            "boundary_rules": {
                "start": "从收束句、品牌露出或情绪落点开始。",
                "end": "在结尾动作完成处结束，不带入下一场景。",
            },
            "duration": {"min_seconds": 2, "max_seconds": 8},
        },
    ]
}


def _listify(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    text = str(value).strip()
    if not text:
        return []
    return [line.strip() for line in text.replace("；", "\n").replace(";", "\n").splitlines() if line.strip()]


def _duration_value(raw: dict[str, Any], key: str, default: float) -> float:
    value = raw.get(key, default)
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"duration.{key} must be a number.") from None
    return round(number, 3)


def normalize_slice_profile(payload: dict[str, Any] | None) -> dict[str, list[dict[str, Any]]]:
    """Validate and normalize a slice profile into the internal JSON shape."""
    data = deepcopy(DEFAULT_SLICE_PROFILE) if payload is None else deepcopy(payload)
    labels = data.get("labels") if isinstance(data, dict) else None
    if not isinstance(labels, list) or not labels:
        raise ValueError("slice profile must contain at least one label.")

    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, raw_label in enumerate(labels, start=1):
        if not isinstance(raw_label, dict):
            raise ValueError(f"label #{idx} must be an object.")
        name = str(raw_label.get("name", "")).strip()
        if not name:
            raise ValueError(f"label #{idx} name cannot be empty.")
        if name in seen:
            raise ValueError(f"duplicate label name: {name}")
        seen.add(name)

        duration = raw_label.get("duration") if isinstance(raw_label.get("duration"), dict) else {}
        min_seconds = _duration_value(duration, "min_seconds", 2.0)
        max_seconds = _duration_value(duration, "max_seconds", 8.0)
        if min_seconds <= 0 or max_seconds <= 0:
            raise ValueError(f"label `{name}` duration must be > 0.")
        if max_seconds < min_seconds:
            raise ValueError(f"label `{name}` max_seconds must be >= min_seconds.")

        rules = raw_label.get("boundary_rules") if isinstance(raw_label.get("boundary_rules"), dict) else {}
        normalized.append(
            {
                "name": name,
                "intent": str(raw_label.get("intent", "")).strip() or f"找到符合「{name}」定义的片段。",
                "positive_criteria": _listify(raw_label.get("positive_criteria")),
                "negative_criteria": _listify(raw_label.get("negative_criteria")),
                "boundary_rules": {
                    "start": str(rules.get("start", "")).strip(),
                    "end": str(rules.get("end", "")).strip(),
                },
                "duration": {
                    "min_seconds": min_seconds,
                    "max_seconds": max_seconds,
                },
            }
        )

    return {"labels": normalized}


def load_slice_profile(path: str | Path) -> dict[str, list[dict[str, Any]]]:
    profile_path = Path(path)
    if not profile_path.exists() or not profile_path.is_file():
        raise FileNotFoundError(f"slice profile not found: {profile_path}")
    try:
        payload = json.loads(profile_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"slice profile is not valid JSON: {profile_path}") from exc
    return normalize_slice_profile(payload)


def write_slice_profile(profile: dict[str, Any], path: str | Path) -> None:
    normalized = normalize_slice_profile(profile)
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8")



