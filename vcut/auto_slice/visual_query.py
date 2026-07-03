"""Build generic visual queries from user-authored slice profiles."""

from __future__ import annotations

from typing import Any


def _as_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    text = str(value or "").strip()
    return [text] if text else []


def build_visual_queries(profile: dict[str, Any]) -> list[dict[str, Any]]:
    """Derive label-aware visual observation prompts without fixed business labels."""
    queries: list[dict[str, Any]] = []
    for label in profile.get("labels", []):
        if not isinstance(label, dict):
            continue
        name = str(label.get("name", "")).strip()
        if not name:
            continue
        rules = label.get("boundary_rules") if isinstance(label.get("boundary_rules"), dict) else {}
        positive = _as_list(label.get("positive_criteria"))
        negative = _as_list(label.get("negative_criteria"))
        intent = str(label.get("intent", "")).strip()
        start_rule = str(rules.get("start", "")).strip()
        end_rule = str(rules.get("end", "")).strip()
        queries.append(
            {
                "label": name,
                "intent": intent,
                "positive_visual_question": "观察画面中的主体、动作、环境、屏幕文字和状态变化，判断是否支持该标签定义。",
                "negative_visual_question": "观察画面是否出现该标签不希望选择的内容或新的无关场景。",
                "positive_criteria": positive,
                "negative_criteria": negative,
                "boundary_rules": {"start": start_rule, "end": end_rule},
                "observation_prompt": "；".join(
                    item
                    for item in [
                        f"标签：{name}",
                        f"意图：{intent}" if intent else "",
                        f"要找：{'；'.join(positive)}" if positive else "",
                        f"不要：{'；'.join(negative)}" if negative else "",
                        f"开始边界：{start_rule}" if start_rule else "",
                        f"结束边界：{end_rule}" if end_rule else "",
                    ]
                    if item
                ),
            }
        )
    if not queries:
        raise ValueError("visual queries require at least one slice label.")
    return queries
