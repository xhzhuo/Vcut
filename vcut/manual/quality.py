"""Lightweight quality checks for manual-mode edit selections."""

from __future__ import annotations

import os
import re
import unicodedata
from difflib import SequenceMatcher

from vcut.manual.segments import normalize_manual_label


def _norm_text(value: str) -> str:
    text = str(value or "").strip().lower()
    return re.sub(r"\s+", "", text)


def _segment_text(segment: dict) -> str:
    parts = [
        str(segment.get("transcript_text", "")),
        str(segment.get("multimodal_summary", "")),
    ]
    return _norm_text(" ".join(part for part in parts if part))


def _norm_id(value: object) -> str:
    return unicodedata.normalize("NFC", str(value or "").strip())


def normalize_source_identity(value: object) -> str:
    source = unicodedata.normalize("NFC", str(value or "").strip())
    if not source:
        return ""
    return os.path.normcase(os.path.normpath(source))


def _candidate_sources_by_label(
    segments: list[dict],
    labels: list[str],
) -> dict[str, set[str]]:
    result = {label: set() for label in labels}
    for segment in segments:
        label = normalize_manual_label(str(segment.get("label", "")))
        if label not in result:
            continue
        source = normalize_source_identity(segment.get("src_video"))
        if source:
            result[label].add(source)
    return result


def _has_unique_source_assignment(
    sources_by_label: dict[str, set[str]],
    labels: list[str],
) -> bool:
    matched_source: dict[str, str] = {}

    def _assign(label: str, visited: set[str]) -> bool:
        for source in sorted(sources_by_label.get(label, set())):
            if source in visited:
                continue
            visited.add(source)
            previous_label = matched_source.get(source)
            if previous_label is None or _assign(previous_label, visited):
                matched_source[source] = label
                return True
        return False

    ordered_labels = sorted(labels, key=lambda label: len(sources_by_label.get(label, set())))
    return all(_assign(label, set()) for label in ordered_labels)


def validate_manual_source_feasibility(
    segments: list[dict],
    *,
    labels: list[str],
    unique_src_video: bool = False,
) -> list[str]:
    """Return hard source-rule issues before any selection call."""
    normalized_labels = [
        normalize_manual_label(str(label)) for label in labels if str(label).strip()
    ]
    sources_by_label = _candidate_sources_by_label(segments, normalized_labels)
    issues = [
        f"标签「{label}」没有带有效来源的候选片段"
        for label in normalized_labels
        if not sources_by_label.get(label)
    ]
    if issues or len(normalized_labels) <= 1:
        return issues

    if unique_src_video:
        if not _has_unique_source_assignment(sources_by_label, normalized_labels):
            details = "；".join(
                f"{label}={len(sources_by_label.get(label, set()))}个来源"
                for label in normalized_labels
            )
            issues.append(f"严格来源唯一规则不可行：无法为每个标签分配不同来源；{details}")
        return issues

    distinct_sources = set().union(*(sources_by_label.values()))
    if len(distinct_sources) < 2:
        issues.append("来源规则不可行：多段任务的所有标签候选只能来自同一个视频")
    return issues


def _count_keyword_mentions(text: str, keywords: list[str]) -> int:
    count = 0
    for keyword in keywords:
        kw = _norm_text(keyword)
        if not kw:
            continue
        count += text.count(kw)
    return count


def validate_manual_selection(
    selected: list[dict],
    *,
    labels: list[str],
    quality_config: dict | None = None,
    unique_src_video: bool = False,
    candidate_segments: list[dict] | None = None,
    structured_goal: dict | None = None,
) -> list[str]:
    """Return all hard-contract and configured quality issues for a selection."""
    config = dict(quality_config or {})
    quality_enabled = bool(config.get("enabled", True))
    normalized_labels = [
        normalize_manual_label(str(label)) for label in labels if str(label).strip()
    ]

    issues: list[str] = []
    min_text_chars = int(config.get("min_text_chars_for_similarity", 8))
    duplicate_threshold = float(config.get("duplicate_similarity_threshold", 0.86))

    if len(selected) != len(normalized_labels):
        issues.append(
            f"选片数量错误：实际 {len(selected)} 段，应为 {len(normalized_labels)} 段"
        )

    candidates_by_id = {
        _norm_id(item.get("segment_id")): item
        for item in candidate_segments or []
        if _norm_id(item.get("segment_id"))
    }
    seen_ids: set[str] = set()
    sources: list[str] = []
    for index, segment in enumerate(selected):
        candidate = None
        expected_label = normalized_labels[index] if index < len(normalized_labels) else ""
        actual_label = normalize_manual_label(str(segment.get("label", "")))
        if expected_label and actual_label != expected_label:
            issues.append(
                f"第 {index + 1} 段标签错误：实际「{actual_label or '空'}」，应为「{expected_label}」"
            )

        segment_id = _norm_id(segment.get("segment_id"))
        if not segment_id:
            issues.append(f"第 {index + 1} 段缺少 segment_id")
        elif segment_id in seen_ids:
            issues.append(f"重复选择片段：{segment_id}")
        else:
            seen_ids.add(segment_id)

        if candidate_segments is not None:
            candidate = candidates_by_id.get(segment_id)
            if candidate is None:
                issues.append(f"片段不在候选池中：{segment_id or '空 ID'}")
            elif normalize_manual_label(str(candidate.get("label", ""))) != expected_label:
                issues.append(f"片段 {segment_id} 不属于标签「{expected_label}」")

        try:
            start = float(segment.get("start"))
            end = float(segment.get("end"))
            if end <= start:
                issues.append(f"片段 {segment_id or index + 1} 时间范围无效：{start}-{end}")
        except (TypeError, ValueError):
            issues.append(f"片段 {segment_id or index + 1} 缺少有效起止时间")

        source = normalize_source_identity(segment.get("src_video"))
        if not source:
            issues.append(f"片段 {segment_id or index + 1} 缺少 src_video")
        sources.append(source)

        if candidate is not None:
            candidate_source = normalize_source_identity(candidate.get("src_video"))
            if source != candidate_source:
                issues.append(f"片段 {segment_id} 的来源与候选池记录不一致")
            try:
                selected_range = (
                    round(float(segment.get("start")), 3),
                    round(float(segment.get("end")), 3),
                )
                candidate_range = (
                    round(float(candidate.get("start")), 3),
                    round(float(candidate.get("end")), 3),
                )
                if selected_range != candidate_range:
                    issues.append(f"片段 {segment_id} 的时间范围与候选池记录不一致")
            except (TypeError, ValueError):
                pass

    non_empty_sources = [source for source in sources if source]
    if unique_src_video and len(non_empty_sources) != len(set(non_empty_sources)):
        issues.append("严格来源唯一规则违规：存在多个片段来自同一个视频")
    elif len(normalized_labels) > 1 and len(set(non_empty_sources)) < 2:
        issues.append("来源规则违规：多段方案不能全部来自同一个视频")

    must_include = [
        str(item).strip()
        for item in dict(structured_goal or {}).get("must_include", [])
        if str(item).strip()
    ]
    if must_include:
        full_text = "".join(_segment_text(segment) for segment in selected)
        missing_terms = [term for term in must_include if _norm_text(term) not in full_text]
        if missing_terms:
            issues.append("必需内容未出现：" + "、".join(missing_terms))

    if not quality_enabled:
        return issues

    texts = [_segment_text(segment) for segment in selected]
    for idx in range(1, len(texts)):
        prev_text = texts[idx - 1]
        curr_text = texts[idx]
        if len(prev_text) < min_text_chars or len(curr_text) < min_text_chars:
            continue
        similarity = SequenceMatcher(None, prev_text, curr_text).ratio()
        if similarity >= duplicate_threshold:
            prev_label = normalized_labels[idx - 1] if idx - 1 < len(normalized_labels) else f"#{idx}"
            curr_label = normalized_labels[idx] if idx < len(normalized_labels) else f"#{idx + 1}"
            issues.append(
                f"相邻片段内容过于相似：{prev_label} -> {curr_label} similarity={similarity:.2f}"
            )

    product_keywords = [
        str(item).strip()
        for item in config.get("product_keywords", [])
        if str(item).strip()
    ]
    if product_keywords:
        full_text = "".join(texts)
        mention_count = _count_keyword_mentions(full_text, product_keywords)
        min_mentions = int(config.get("min_product_mentions", 1))
        max_mentions = int(config.get("max_product_mentions", 2))
        if mention_count < min_mentions:
            issues.append(f"产品名出现次数不足：{mention_count} 次，期望至少 {min_mentions} 次")
        if mention_count > max_mentions:
            issues.append(f"产品名出现次数过多：{mention_count} 次，期望最多 {max_mentions} 次")

    return issues


def validate_manual_edit_plan(
    edit_plan: list[dict],
    *,
    candidate_segments: list[dict],
    labels: list[str],
    quality_config: dict | None = None,
    unique_src_video: bool = False,
    structured_goal: dict | None = None,
) -> list[str]:
    """Validate that the render plan still points to the canonical selected clips."""
    candidates_by_id = {
        _norm_id(item.get("segment_id")): item
        for item in candidate_segments
        if _norm_id(item.get("segment_id"))
    }
    selected: list[dict] = []
    plan_issues: list[str] = []
    for index, item in enumerate(edit_plan):
        segment_id = _norm_id(item.get("segment_id"))
        candidate = candidates_by_id.get(segment_id)
        if candidate is None:
            plan_issues.append(f"渲染计划包含候选池外片段：{segment_id or '空 ID'}")
            continue
        selected.append(candidate)
        plan_source = normalize_source_identity(item.get("src_video"))
        candidate_source = normalize_source_identity(candidate.get("src_video"))
        if plan_source != candidate_source:
            plan_issues.append(f"渲染计划篡改了片段 {segment_id} 的来源")
        try:
            plan_start = round(float(item.get("start")), 3)
            plan_end = round(float(item.get("end")), 3)
            candidate_start = round(float(candidate.get("start")), 3)
            candidate_end = round(float(candidate.get("end")), 3)
            if (plan_start, plan_end) != (candidate_start, candidate_end):
                plan_issues.append(f"渲染计划篡改了片段 {segment_id} 的时间范围")
        except (TypeError, ValueError):
            plan_issues.append(f"渲染计划中的片段 {segment_id} 时间范围无效")

    plan_issues.extend(
        validate_manual_selection(
            selected,
            labels=labels,
            quality_config=quality_config,
            unique_src_video=unique_src_video,
            candidate_segments=candidate_segments,
            structured_goal=structured_goal,
        )
    )
    return plan_issues


__all__ = [
    "normalize_source_identity",
    "validate_manual_edit_plan",
    "validate_manual_selection",
    "validate_manual_source_feasibility",
]
