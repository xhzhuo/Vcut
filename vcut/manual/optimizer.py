"""Multi-proposal optimization for fixed-order manual label selection."""

from __future__ import annotations

import json
import math
import os
import time
import unicodedata
from collections import Counter
from typing import Any

from vcut.core.config import DEFAULT_MODEL_NAMES
from vcut.manual.goal import normalize_goal_with_llm
from vcut.manual.prompt_loader import load_manual_prompt
from vcut.manual.quality import validate_manual_selection
from vcut.manual.reviewer import _adjacent_pairs, _segment_summary
from vcut.manual.segments import normalize_manual_label
from vcut.stages.strategy import _call_openai_chat, _parse_json_robust


class SourceDiversityError(RuntimeError):
    """Raised when labeled candidates cannot satisfy the configured source policy."""

    def __init__(self, message: str, diagnostic: dict):
        super().__init__(message)
        self.diagnostic = diagnostic


def _llm_settings(
    model_name: str | None,
    api_key_env: str | None,
    endpoint: str | None,
) -> tuple[str, str, str]:
    key_env = str(api_key_env or "").strip() or "OPENAI_API_KEY"
    api_key = os.getenv(key_env, "").strip()
    if not api_key:
        raise RuntimeError(f"{key_env} is required for optimized manual selection.")
    return (
        str(model_name or "").strip() or DEFAULT_MODEL_NAMES["strategy"],
        api_key,
        str(endpoint or "").strip()
        or os.getenv("OPENAI_BASE_URL", "").strip()
        or "https://ark.cn-beijing.volces.com/api/v3/chat/completions",
    )


def _call_json(
    *,
    prompt_file: str,
    payload: dict,
    model_name: str,
    api_key: str,
    endpoint: str,
) -> dict:
    content = _call_openai_chat(
        [
            {"role": "system", "content": load_manual_prompt(prompt_file)},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
        model_name=model_name,
        api_key=api_key,
        endpoint=endpoint,
    )
    parsed = _parse_json_robust(content)
    if not isinstance(parsed, dict):
        raise RuntimeError(f"{prompt_file} must return a JSON object.")
    return parsed


def _normalize_id(value: object) -> str:
    return unicodedata.normalize("NFC", str(value or "").strip())


def _normalize_source(value: object) -> str:
    source = unicodedata.normalize("NFC", str(value or "").strip())
    if not source:
        return ""
    return os.path.normcase(os.path.normpath(source))


def _source_policy(
    *,
    label_count: int,
    unique_src_video: bool,
    optimizer_config: dict,
) -> dict:
    diversity_enabled = bool(optimizer_config.get("source_diversity_enabled", True))
    try:
        requested_share = float(optimizer_config.get("max_source_share", 0.5))
    except (TypeError, ValueError) as exc:
        raise ValueError("selection_optimizer.max_source_share must be a number.") from exc
    if not 0 < requested_share <= 1:
        raise ValueError("selection_optimizer.max_source_share must be greater than 0 and at most 1.")

    if unique_src_video:
        mode = "strict_unique"
        enabled = True
        max_count = 1
    elif not diversity_enabled or label_count <= 1:
        mode = "single_label" if label_count <= 1 else "disabled"
        enabled = False
        max_count = max(1, label_count)
    else:
        mode = "balanced"
        enabled = True
        max_count = max(1, math.floor(label_count * requested_share))
    return {
        "mode": mode,
        "enabled": enabled,
        "unique_src_video": bool(unique_src_video),
        "label_count": label_count,
        "requested_max_source_share": requested_share,
        "requested_max_segments_per_source": max_count,
        "effective_max_segments_per_source": max_count,
        "fail_when_infeasible": bool(optimizer_config.get("fail_when_infeasible", True)),
        "relaxed": False,
    }


def _candidate_sources_by_label(
    candidates_by_label: dict[str, list[dict]],
    labels: list[str],
) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for label in labels:
        sources = {
            _normalize_source(item.get("src_video"))
            for item in candidates_by_label.get(label, [])
        }
        result[label] = sorted(source for source in sources if source)
    return result


def _find_source_assignment(
    candidate_sources: dict[str, list[str]],
    labels: list[str],
    max_segments_per_source: int,
) -> dict[str, str] | None:
    """Find a capacitated label-to-source assignment without extra dependencies."""
    slot_owner: dict[tuple[str, int], str] = {}
    assigned_slot: dict[str, tuple[str, int]] = {}

    def _augment(label: str, visited_slots: set[tuple[str, int]]) -> bool:
        for source in candidate_sources.get(label, []):
            for slot_index in range(max_segments_per_source):
                slot = (source, slot_index)
                if slot in visited_slots:
                    continue
                visited_slots.add(slot)
                owner = slot_owner.get(slot)
                if owner is None or _augment(owner, visited_slots):
                    slot_owner[slot] = label
                    assigned_slot[label] = slot
                    return True
        return False

    ordered_labels = sorted(labels, key=lambda item: (len(candidate_sources.get(item, [])), item))
    for label in ordered_labels:
        if not candidate_sources.get(label) or not _augment(label, set()):
            return None
    return {label: assigned_slot[label][0] for label in labels}


def _check_source_feasibility(
    *,
    candidates_by_label: dict[str, list[dict]],
    labels: list[str],
    policy: dict,
) -> tuple[dict, dict]:
    candidate_sources = _candidate_sources_by_label(candidates_by_label, labels)
    diagnostic = {
        "status": "skipped" if not policy["enabled"] else "checking",
        "candidate_sources_by_label": candidate_sources,
        "requested_max_segments_per_source": policy["requested_max_segments_per_source"],
        "effective_max_segments_per_source": policy["effective_max_segments_per_source"],
        "assignment": None,
        "relaxed": False,
    }
    if not policy["enabled"]:
        return policy, diagnostic

    requested_cap = int(policy["requested_max_segments_per_source"])
    assignment = _find_source_assignment(candidate_sources, labels, requested_cap)
    if assignment is not None:
        diagnostic.update({"status": "feasible", "assignment": assignment})
        return policy, diagnostic

    must_fail = bool(policy["unique_src_video"] or policy["fail_when_infeasible"])
    if must_fail:
        diagnostic["status"] = "infeasible"
        details = "; ".join(
            f"{label}=[{', '.join(sources) or 'no source'}]"
            for label, sources in candidate_sources.items()
        )
        mode = "unique_src_video" if policy["unique_src_video"] else "source_diversity"
        raise SourceDiversityError(
            f"{mode} constraint infeasible: each source may supply at most {requested_cap} "
            f"of {len(labels)} labels; candidate sources by label: {details}",
            diagnostic,
        )

    relaxed_policy = dict(policy)
    for cap in range(requested_cap + 1, max(1, len(labels)) + 1):
        assignment = _find_source_assignment(candidate_sources, labels, cap)
        if assignment is not None:
            relaxed_policy["effective_max_segments_per_source"] = cap
            relaxed_policy["relaxed"] = True
            diagnostic.update(
                {
                    "status": "feasible_after_explicit_relaxation",
                    "effective_max_segments_per_source": cap,
                    "assignment": assignment,
                    "relaxed": True,
                }
            )
            return relaxed_policy, diagnostic
    diagnostic["status"] = "infeasible"
    raise SourceDiversityError("source_diversity constraint infeasible: no labeled source assignment.", diagnostic)


def _source_metrics(selected: list[dict], policy: dict) -> dict:
    sources = [_normalize_source(item.get("src_video")) for item in selected]
    counts = Counter(source for source in sources if source)
    max_count = max(counts.values(), default=0)
    label_count = len(selected)
    limit = int(policy.get("effective_max_segments_per_source", max(1, label_count)))
    return {
        "distinct_source_count": len(counts),
        "source_distribution": [
            {"src_video": source, "segment_count": count}
            for source, count in sorted(counts.items())
        ],
        "max_source_count": max_count,
        "max_source_share": round(max_count / label_count, 4) if label_count else 0.0,
        "adjacent_same_source_count": sum(
            1 for left, right in zip(sources, sources[1:]) if left and left == right
        ),
        "missing_source_count": sum(1 for source in sources if not source),
        "source_limit": limit,
        "within_source_limit": not any(count > limit for count in counts.values())
        and all(bool(source) for source in sources),
    }


def _validate_source_policy(selected: list[dict], policy: dict) -> list[str]:
    if not policy.get("enabled"):
        return []
    metrics = _source_metrics(selected, policy)
    issues: list[str] = []
    if metrics["missing_source_count"]:
        issues.append(f"{metrics['missing_source_count']} selected segments are missing src_video")
    if not metrics["within_source_limit"]:
        issues.append(
            "source concentration exceeded: "
            f"max {metrics['max_source_count']} segments from one source, "
            f"limit {metrics['source_limit']}"
        )
    return issues


def _resolve_plan_items(
    items: object,
    *,
    segments: list[dict],
    labels: list[str],
    unique_src_video: bool,
    source_policy: dict | None = None,
) -> list[dict]:
    if not isinstance(items, list) or len(items) != len(labels):
        raise RuntimeError("Optimized selector plan item count must match labels.")
    by_id = {_normalize_id(item.get("segment_id")): item for item in segments}
    selected: list[dict] = []
    for index, expected_label in enumerate(labels):
        record = items[index]
        if not isinstance(record, dict):
            raise RuntimeError("Optimized selector plan items must be JSON objects.")
        picked_label = normalize_manual_label(str(record.get("label", "")))
        if picked_label != expected_label:
            raise RuntimeError("Optimized selector label order mismatch.")
        segment_id = _normalize_id(record.get("segment_id"))
        segment = by_id.get(segment_id)
        if segment is None:
            raise RuntimeError(f"Optimized selector picked unknown segment_id: {segment_id}")
        actual_label = normalize_manual_label(str(segment.get("label", "")))
        if actual_label != expected_label:
            raise RuntimeError(
                f"Optimized selector picked segment {segment_id} from label {actual_label}, "
                f"expected {expected_label}."
            )
        enriched = dict(segment)
        enriched["llm_reason"] = str(record.get("reason", "")).strip()
        selected.append(enriched)
    if unique_src_video:
        sources = [str(item.get("src_video", "")).strip() for item in selected]
        if len(sources) != len(set(sources)):
            raise RuntimeError("Optimized selector violated unique_src_video constraint.")
    policy_issues = _validate_source_policy(selected, dict(source_policy or {}))
    if policy_issues:
        raise RuntimeError("Optimized selector violated source diversity policy: " + "; ".join(policy_issues))
    return selected


def _candidate_payloads(segments: list[dict], labels: list[str]) -> dict[str, list[dict]]:
    # Imported lazily to avoid a module cycle with strategy's optimizer entrypoint.
    from vcut.manual.strategy import _build_llm_candidates

    return _build_llm_candidates(segments, labels)


def _plan_payload(plan: dict, source_policy: dict) -> dict:
    summaries = [_segment_summary(item) for item in plan["selected"]]
    return {
        "plan_id": plan["plan_id"],
        "selected_segments": summaries,
        "adjacent_pairs": _adjacent_pairs(summaries),
        "source_metrics": _source_metrics(plan["selected"], source_policy),
    }


def _plan_snapshot(plan: dict, source_policy: dict) -> dict:
    return {
        "plan_id": plan["plan_id"],
        "segment_ids": [str(item.get("segment_id", "")) for item in plan["selected"]],
        "source_metrics": _source_metrics(plan["selected"], source_policy),
        "repair_history": list(plan.get("repair_history", [])),
    }


def _review_plans(
    plans: list[dict],
    *,
    labels: list[str],
    structured_goal: dict,
    review_config: dict,
    source_policy: dict,
    model_name: str,
    api_key: str,
    endpoint: str,
    call_counter: list[int],
) -> list[dict]:
    call_counter[0] += 1
    parsed = _call_json(
        prompt_file="reviewer_batch_system.zh.md",
        payload={
            "structured_goal": structured_goal,
            "labels_in_order": labels,
            "criteria": str(review_config.get("criteria", "")).strip(),
            "pass_threshold": float(review_config.get("min_score", 85)),
            "source_diversity_policy": source_policy,
            "plans": [_plan_payload(plan, source_policy) for plan in plans],
        },
        model_name=model_name,
        api_key=api_key,
        endpoint=endpoint,
    )
    raw_reviews = parsed.get("reviews")
    if not isinstance(raw_reviews, list):
        raise RuntimeError("Batch reviewer must return reviews[].")
    by_plan = {plan["plan_id"]: plan for plan in plans}
    reviews: dict[str, dict] = {}
    threshold = float(review_config.get("min_score", 85))
    for raw in raw_reviews:
        if not isinstance(raw, dict):
            raise RuntimeError("Batch reviewer entries must be JSON objects.")
        plan_id = str(raw.get("plan_id", "")).strip()
        if plan_id not in by_plan or plan_id in reviews:
            raise RuntimeError(f"Batch reviewer returned invalid plan_id: {plan_id}")
        try:
            score = float(raw.get("score", 0))
        except (TypeError, ValueError):
            score = 0.0
        boundary = raw.get("weakest_boundary")
        normalized_boundary = None
        has_fail = False
        if boundary is not None:
            if not isinstance(boundary, dict):
                raise RuntimeError("weakest_boundary must be an object or null.")
            left = int(boundary.get("left_index", -1))
            right = int(boundary.get("right_index", -1))
            repair_index = int(boundary.get("recommended_repair_index", -1))
            if right != left + 1 or left < 0 or right >= len(labels):
                raise RuntimeError("Batch reviewer returned a non-adjacent boundary.")
            if repair_index not in {left, right}:
                raise RuntimeError("recommended_repair_index must be on the weakest boundary.")
            verdict = str(boundary.get("verdict", "")).strip().lower()
            if verdict not in {"pass", "weak", "fail"}:
                raise RuntimeError("Boundary verdict must be pass, weak, or fail.")
            has_fail = verdict == "fail"
            normalized_boundary = {
                "left_index": left,
                "right_index": right,
                "recommended_repair_index": repair_index,
                "verdict": verdict,
                "issue_type": str(boundary.get("issue_type", "")).strip(),
                "issue": str(boundary.get("issue", "")).strip(),
                "repair_instruction": str(boundary.get("repair_instruction", "")).strip(),
            }
        approved = raw.get("approved") is True and score >= threshold and not has_fail
        reviews[plan_id] = {
            "plan_id": plan_id,
            "approved": approved,
            "score": score,
            "weakest_boundary": normalized_boundary,
            "global_issues": raw.get("global_issues", [])
            if isinstance(raw.get("global_issues", []), list)
            else [str(raw.get("global_issues", ""))],
            "raw": raw,
        }
    if set(reviews) != set(by_plan):
        raise RuntimeError("Batch reviewer must return exactly one review per plan.")
    return [reviews[plan["plan_id"]] for plan in plans]


def _repair_plans(
    plans: list[dict],
    reviews: list[dict],
    *,
    mode: str,
    segments: list[dict],
    labels: list[str],
    candidates_by_label: dict[str, list[dict]],
    structured_goal: dict,
    unique_src_video: bool,
    source_policy: dict,
    model_name: str,
    api_key: str,
    endpoint: str,
    call_counter: list[int],
) -> list[dict]:
    review_by_id = {item["plan_id"]: item for item in reviews}
    tasks = []
    allowed_indexes: dict[str, set[int]] = {}
    for plan in plans:
        review = review_by_id[plan["plan_id"]]
        boundary = review.get("weakest_boundary")
        if not boundary or boundary.get("verdict") == "pass":
            continue
        if mode == "single":
            indexes = {int(boundary["recommended_repair_index"])}
        else:
            indexes = {int(boundary["left_index"]), int(boundary["right_index"])}
        allowed_indexes[plan["plan_id"]] = indexes
        tasks.append(
            {
                "plan_id": plan["plan_id"],
                "mode": mode,
                "original_segment_ids": [str(item.get("segment_id", "")) for item in plan["selected"]],
                "editable_indexes": sorted(indexes),
                "locked_indexes": [idx for idx in range(len(labels)) if idx not in indexes],
                "replacement_candidates": {
                    labels[idx]: candidates_by_label[labels[idx]] for idx in sorted(indexes)
                },
                "weakest_boundary": boundary,
                "source_metrics": _source_metrics(plan["selected"], source_policy),
            }
        )
    if not tasks:
        return plans
    call_counter[0] += 1
    parsed = _call_json(
        prompt_file="repair_selection_system.zh.md",
        payload={
            "structured_goal": structured_goal,
            "labels_in_order": labels,
            "source_diversity_policy": source_policy,
            "repair_tasks": tasks,
        },
        model_name=model_name,
        api_key=api_key,
        endpoint=endpoint,
    )
    raw_repairs = parsed.get("repairs")
    if not isinstance(raw_repairs, list):
        raise RuntimeError("Repairer must return repairs[].")
    repairs: dict[str, dict] = {}
    for raw in raw_repairs:
        if not isinstance(raw, dict):
            raise RuntimeError("Repair entries must be JSON objects.")
        plan_id = str(raw.get("plan_id", "")).strip()
        if plan_id not in allowed_indexes or plan_id in repairs:
            raise RuntimeError(f"Repairer returned invalid plan_id: {plan_id}")
        repairs[plan_id] = raw
    if set(repairs) != set(allowed_indexes):
        raise RuntimeError("Repairer must return exactly one result per repair task.")

    result = []
    for plan in plans:
        raw = repairs.get(plan["plan_id"])
        if raw is None or raw.get("keep_original") is True:
            result.append(plan)
            continue
        replacements = raw.get("replacements")
        if not isinstance(replacements, list) or not replacements:
            raise RuntimeError("Repairer must return replacements[] or keep_original=true.")
        ids = [str(item.get("segment_id", "")) for item in plan["selected"]]
        changed: set[int] = set()
        for replacement in replacements:
            if not isinstance(replacement, dict):
                raise RuntimeError("Repair replacements must be JSON objects.")
            index = int(replacement.get("index", -1))
            if index not in allowed_indexes[plan["plan_id"]] or index in changed:
                raise RuntimeError("Repairer attempted to change a locked or duplicate index.")
            ids[index] = str(replacement.get("segment_id", "")).strip()
            changed.add(index)
        if not changed.issubset(allowed_indexes[plan["plan_id"]]):
            raise RuntimeError("Repairer changed indexes outside the repair boundary.")
        items = [
            {"label": label, "segment_id": ids[idx], "reason": str(raw.get("reason", ""))}
            for idx, label in enumerate(labels)
        ]
        selected = _resolve_plan_items(
            items,
            segments=segments,
            labels=labels,
            unique_src_video=unique_src_video,
            source_policy=source_policy,
        )
        updated = dict(plan)
        updated["selected"] = selected
        updated["parent_plan_id"] = plan["plan_id"]
        updated["repair_history"] = list(plan.get("repair_history", [])) + [
            {"mode": mode, "replacements": replacements, "reason": str(raw.get("reason", ""))}
        ]
        result.append(updated)
    return result


def _rank_plans(
    plans: list[dict],
    reviews: list[dict],
    *,
    structured_goal: dict,
    source_policy: dict,
    model_name: str,
    api_key: str,
    endpoint: str,
    call_counter: list[int],
) -> tuple[dict, dict]:
    approved_ids = {review["plan_id"] for review in reviews if review.get("approved")}
    if not approved_ids:
        raise RuntimeError("Selection optimizer produced no reviewer-approved plan.")
    call_counter[0] += 1
    parsed = _call_json(
        prompt_file="ranker_system.zh.md",
        payload={
            "structured_goal": structured_goal,
            "source_diversity_policy": source_policy,
            "plans": [_plan_payload(plan, source_policy) for plan in plans],
            "reviews": reviews,
        },
        model_name=model_name,
        api_key=api_key,
        endpoint=endpoint,
    )
    winner_id = str(parsed.get("winner_plan_id", "")).strip()
    by_id = {plan["plan_id"]: plan for plan in plans}
    if winner_id not in by_id or winner_id not in approved_ids:
        raise RuntimeError("Ranker winner must be an existing reviewer-approved plan.")
    ranking = parsed.get("ranking")
    if not isinstance(ranking, list):
        raise RuntimeError("Ranker must return ranking[].")
    ranked_ids = [str(item.get("plan_id", "")).strip() for item in ranking if isinstance(item, dict)]
    if len(ranked_ids) != len(by_id) or set(ranked_ids) != set(by_id):
        raise RuntimeError("Ranker must rank every candidate plan exactly once.")
    return by_id[winner_id], parsed


def build_optimized_manual_edit_plans(
    segments: list[dict],
    labels: list[str],
    variants: int,
    *,
    use_llm: bool = False,
    llm_goal: str | None = None,
    llm_model_name: str | None = None,
    llm_api_key_env: str | None = None,
    llm_endpoint: str | None = None,
    unique_src_video: bool = False,
    variant_offset: int = 0,
    prior_plans: list[list[dict]] | None = None,
    used_combinations: list[list[str]] | None = None,
    quality_config: dict | None = None,
    review_config: dict | None = None,
    optimizer_config: dict | None = None,
    review_log: list[dict] | None = None,
    optimization_log: list[dict] | None = None,
    structured_goal: dict | None = None,
) -> list[list[dict]]:
    """Build final variants through multi-proposal review, repair, and ranking."""
    if not use_llm:
        raise RuntimeError("Selection optimizer requires LLM selection.")
    from vcut.manual.strategy import _build_plan_from_selected_segments

    started = time.monotonic()
    config = dict(optimizer_config or {})
    if not bool(dict(review_config or {}).get("enabled", True)):
        raise RuntimeError("Selection optimizer requires strategy.review.enabled=true.")
    proposal_count = max(2, int(config.get("proposal_count", 3)))
    max_single_rounds = max(0, int(config.get("max_single_repair_rounds", 1)))
    pair_enabled = bool(config.get("pair_repair_enabled", True))
    early_score = float(config.get("early_accept_score", 92))
    normalized_labels = [
        normalize_manual_label(str(label)) for label in labels if str(label).strip()
    ]
    if not normalized_labels:
        raise ValueError("labels cannot be empty in manual mode.")
    candidates_by_label = _candidate_payloads(segments, normalized_labels)
    policy = _source_policy(
        label_count=len(normalized_labels),
        unique_src_video=unique_src_video,
        optimizer_config=config,
    )
    try:
        policy, source_feasibility = _check_source_feasibility(
            candidates_by_label=candidates_by_label,
            labels=normalized_labels,
            policy=policy,
        )
    except SourceDiversityError as exc:
        if optimization_log is not None:
            optimization_log.append(
                {
                    "variant_index": variant_offset,
                    "status": "failed",
                    "stage": "source_feasibility",
                    "source_diversity_policy": policy,
                    "source_feasibility": exc.diagnostic,
                    "error": str(exc),
                    "llm_call_count": 0,
                    "elapsed_seconds": round(time.monotonic() - started, 3),
                }
            )
        raise
    model_name, api_key, endpoint = _llm_settings(
        llm_model_name, llm_api_key_env, llm_endpoint
    )
    if structured_goal is None:
        structured_goal = normalize_goal_with_llm(
            llm_goal,
            llm_model_name=llm_model_name,
            llm_api_key_env=llm_api_key_env,
            llm_endpoint=llm_endpoint,
        )
    else:
        structured_goal = dict(structured_goal)
    forbidden = list(used_combinations or [])
    for prior in prior_plans or []:
        forbidden.append([str(item.get("segment_id", "")) for item in prior])
    call_counter = [0]
    output_plans: list[list[dict]] = []
    winner_combinations: list[list[str]] = []

    for output_index in range(max(1, int(variants))):
        trace_record = {
            "variant_index": variant_offset + output_index,
            "status": "running",
            "stage": "proposal",
            "source_diversity_policy": policy,
            "source_feasibility": source_feasibility,
            "repair_rounds": [],
        }
        if optimization_log is not None:
            optimization_log.append(trace_record)
        plans: list[dict] = []
        reviews: list[dict] = []
        try:
            call_counter[0] += 1
            proposal_profiles = [
                "continuity_first_within_source_limit",
                "balanced_continuity_and_source_diversity",
                "source_diversity_first_without_quality_loss",
            ]
            proposed = _call_json(
                prompt_file="selector_variants_system.zh.md",
                payload={
                    "structured_goal": structured_goal,
                    "labels_in_order": normalized_labels,
                    "proposal_count": proposal_count,
                    "proposal_profiles": [
                        proposal_profiles[idx] if idx < len(proposal_profiles) else f"balanced_alternative_{idx + 1}"
                        for idx in range(proposal_count)
                    ],
                    "candidates_by_label": candidates_by_label,
                    "unique_src_video": unique_src_video,
                    "source_diversity_policy": policy,
                    "forbidden_combinations": forbidden + winner_combinations,
                },
                model_name=model_name,
                api_key=api_key,
                endpoint=endpoint,
            )
            raw_plans = proposed.get("plans")
            if not isinstance(raw_plans, list) or len(raw_plans) != proposal_count:
                raise RuntimeError(f"Proposer must return exactly {proposal_count} plans.")
            seen: set[tuple[str, ...]] = set()
            forbidden_set = {tuple(item) for item in forbidden + winner_combinations}
            for idx, raw in enumerate(raw_plans):
                if not isinstance(raw, dict):
                    raise RuntimeError("Proposer plans must be JSON objects.")
                selected = _resolve_plan_items(
                    raw.get("items"),
                    segments=segments,
                    labels=normalized_labels,
                    unique_src_video=unique_src_video,
                    source_policy=policy,
                )
                issues = validate_manual_selection(
                    selected,
                    labels=normalized_labels,
                    quality_config=quality_config,
                    unique_src_video=unique_src_video,
                    candidate_segments=segments,
                    structured_goal=structured_goal,
                )
                if issues:
                    raise RuntimeError("Invalid optimized proposal: " + "; ".join(issues))
                signature = tuple(str(item.get("segment_id", "")) for item in selected)
                if signature in seen or signature in forbidden_set:
                    raise RuntimeError("Proposer returned a duplicate or forbidden combination.")
                seen.add(signature)
                plans.append(
                    {
                        "plan_id": f"V{variant_offset + output_index + 1}P{idx + 1}",
                        "selected": selected,
                        "strategy_summary": str(raw.get("strategy_summary", "")),
                        "repair_history": [],
                    }
                )

            initial_snapshot = [_plan_snapshot(item, policy) for item in plans]
            trace_record.update({"stage": "initial_review", "initial_plans": initial_snapshot})
            reviews = _review_plans(
                plans,
                labels=normalized_labels,
                structured_goal=structured_goal,
                review_config=dict(review_config or {}),
                source_policy=policy,
                model_name=model_name,
                api_key=api_key,
                endpoint=endpoint,
                call_counter=call_counter,
            )
            initial_reviews = reviews
            trace_record["initial_reviews"] = initial_reviews
            should_repair = not any(
                review.get("approved") and float(review.get("score", 0)) >= early_score
                for review in reviews
            )
            before_single = reviews
            if should_repair:
                for round_index in range(max_single_rounds):
                    before_plans = [_plan_snapshot(item, policy) for item in plans]
                    before_reviews = reviews
                    plans = _repair_plans(
                        plans,
                        reviews,
                        mode="single",
                        segments=segments,
                        labels=normalized_labels,
                        candidates_by_label=candidates_by_label,
                        structured_goal=structured_goal,
                        unique_src_video=unique_src_video,
                        source_policy=policy,
                        model_name=model_name,
                        api_key=api_key,
                        endpoint=endpoint,
                        call_counter=call_counter,
                    )
                    reviews = _review_plans(
                        plans,
                        labels=normalized_labels,
                        structured_goal=structured_goal,
                        review_config=dict(review_config or {}),
                        source_policy=policy,
                        model_name=model_name,
                        api_key=api_key,
                        endpoint=endpoint,
                        call_counter=call_counter,
                    )
                    trace_record["repair_rounds"].append(
                        {
                            "mode": "single",
                            "round": round_index + 1,
                            "plans_before": before_plans,
                            "reviews_before": before_reviews,
                            "plans_after": [_plan_snapshot(item, policy) for item in plans],
                            "reviews_after": reviews,
                        }
                    )
            if pair_enabled and should_repair:
                previous_by_id = {item["plan_id"]: item for item in before_single}
                pair_candidates = []
                pair_reviews = []
                for plan, review in zip(plans, reviews):
                    previous = previous_by_id.get(plan["plan_id"], {})
                    current_boundary = review.get("weakest_boundary") or {}
                    previous_boundary = previous.get("weakest_boundary") or {}
                    same_boundary = (
                        current_boundary.get("left_index") == previous_boundary.get("left_index")
                        and current_boundary.get("right_index") == previous_boundary.get("right_index")
                    )
                    no_gain = float(review.get("score", 0)) <= float(previous.get("score", 0))
                    if same_boundary and no_gain and current_boundary.get("verdict") in {"weak", "fail"}:
                        pair_candidates.append(plan)
                        pair_reviews.append(review)
                if pair_candidates:
                    before_plans = [_plan_snapshot(item, policy) for item in plans]
                    before_reviews = reviews
                    repaired_subset = _repair_plans(
                        pair_candidates,
                        pair_reviews,
                        mode="pair",
                        segments=segments,
                        labels=normalized_labels,
                        candidates_by_label=candidates_by_label,
                        structured_goal=structured_goal,
                        unique_src_video=unique_src_video,
                        source_policy=policy,
                        model_name=model_name,
                        api_key=api_key,
                        endpoint=endpoint,
                        call_counter=call_counter,
                    )
                    repaired_by_id = {item["plan_id"]: item for item in repaired_subset}
                    plans = [repaired_by_id.get(item["plan_id"], item) for item in plans]
                    reviews = _review_plans(
                        plans,
                        labels=normalized_labels,
                        structured_goal=structured_goal,
                        review_config=dict(review_config or {}),
                        source_policy=policy,
                        model_name=model_name,
                        api_key=api_key,
                        endpoint=endpoint,
                        call_counter=call_counter,
                    )
                    trace_record["repair_rounds"].append(
                        {
                            "mode": "pair",
                            "round": 1,
                            "plans_before": before_plans,
                            "reviews_before": before_reviews,
                            "plans_after": [_plan_snapshot(item, policy) for item in plans],
                            "reviews_after": reviews,
                        }
                    )

            trace_record.update(
                {
                    "stage": "ranking",
                    "final_plans": [_plan_snapshot(item, policy) for item in plans],
                    "final_reviews": reviews,
                }
            )
            if review_log is not None:
                for candidate, candidate_review in zip(plans, reviews):
                    if candidate_review.get("approved"):
                        continue
                    rejected_plan = _build_plan_from_selected_segments(candidate["selected"])
                    review_log.append(
                        {
                            "status": "rejected",
                            "variant_index": variant_offset + output_index,
                            "selected_segment_ids": [
                                str(item.get("segment_id", "")) for item in candidate["selected"]
                            ],
                            "edit_plan": rejected_plan,
                            "review": candidate_review,
                            "optimizer": True,
                            "optimizer_stage": "final_candidates",
                        }
                    )
            winner, ranking = _rank_plans(
                plans,
                reviews,
                structured_goal=structured_goal,
                source_policy=policy,
                model_name=model_name,
                api_key=api_key,
                endpoint=endpoint,
                call_counter=call_counter,
            )
            final_plan = _build_plan_from_selected_segments(winner["selected"])
            output_plans.append(final_plan)
            winner_ids = [str(item.get("segment_id", "")) for item in winner["selected"]]
            winner_combinations.append(winner_ids)
            winner_review = next(item for item in reviews if item["plan_id"] == winner["plan_id"])
            if review_log is not None:
                review_log.append(
                    {
                        "status": "approved",
                        "variant_index": variant_offset + output_index,
                        "selected_segment_ids": winner_ids,
                        "edit_plan": final_plan,
                        "review": winner_review,
                        "optimizer": True,
                    }
                )
            trace_record.update(
                {
                    "status": "complete",
                    "stage": "complete",
                    "ranking": ranking,
                    "winner_plan_id": winner["plan_id"],
                    "winner_segment_ids": winner_ids,
                    "winner_source_metrics": _source_metrics(winner["selected"], policy),
                    "edit_plan": final_plan,
                    "llm_call_count": call_counter[0],
                    "elapsed_seconds": round(time.monotonic() - started, 3),
                }
            )
        except Exception as exc:
            trace_record.update(
                {
                    "status": "failed",
                    "error": str(exc),
                    "llm_call_count": call_counter[0],
                    "elapsed_seconds": round(time.monotonic() - started, 3),
                }
            )
            if plans and "final_plans" not in trace_record:
                trace_record["final_plans"] = [_plan_snapshot(item, policy) for item in plans]
            if reviews and "final_reviews" not in trace_record:
                trace_record["final_reviews"] = reviews
            raise
    return output_plans


__all__ = ["build_optimized_manual_edit_plans"]
