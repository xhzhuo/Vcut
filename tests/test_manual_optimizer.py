"""Fixed-label multi-proposal selection optimizer tests."""

from __future__ import annotations

import pytest

from vcut.manual import optimizer
from vcut.manual.goal import GoalNormalizationError


LABELS = ["开头", "中间段1", "中间段2", "结尾"]


def _segments() -> list[dict]:
    result = []
    for label_index, label in enumerate(LABELS):
        for candidate_index in range(1, 4):
            segment_id = f"S{label_index + 1}{candidate_index}"
            result.append(
                {
                    "segment_id": segment_id,
                    "label": label,
                    "video_file": f"{segment_id}.mp4",
                    "src_video": f"/{segment_id}.mp4",
                    "start": 0.0,
                    "end": 3.0,
                    "duration": 3.0,
                    "transcript_text": f"{label}-{candidate_index}",
                }
            )
    return result


def _proposal() -> dict:
    return {
        "plans": [
            {
                "items": [
                    {"label": label, "segment_id": f"S{idx + 1}{plan_idx}", "reason": "ok"}
                    for idx, label in enumerate(LABELS)
                ],
                "strategy_summary": f"plan {plan_idx}",
            }
            for plan_idx in range(1, 4)
        ]
    }


def _reviews(*, approved: bool, score: float, boundary: dict | None) -> dict:
    return {
        "reviews": [
            {
                "plan_id": f"V1P{idx}",
                "approved": approved,
                "score": score,
                "weakest_boundary": boundary,
                "global_issues": [],
            }
            for idx in range(1, 4)
        ]
    }


def _ranking(winner: str = "V1P1") -> dict:
    return {
        "winner_plan_id": winner,
        "ranking": [
            {"plan_id": f"V1P{idx}", "rank": idx, "score": 100 - idx, "reason": "ok"}
            for idx in range(1, 4)
        ],
    }


def _balanced_policy(label_count: int = 4) -> dict:
    return optimizer._source_policy(
        label_count=label_count,
        unique_src_video=False,
        optimizer_config={
            "source_diversity_enabled": True,
            "max_source_share": 0.5,
            "fail_when_infeasible": True,
        },
    )


def _selected_with_sources(sources: list[str]) -> list[dict]:
    selected = []
    for index, source in enumerate(sources):
        selected.append(
            {
                "segment_id": f"X{index + 1}",
                "label": LABELS[index],
                "src_video": source,
            }
        )
    return selected


def _mixed_source_segments() -> list[dict]:
    result = _segments()
    for item in result:
        candidate_index = int(str(item["segment_id"])[-1])
        if candidate_index == 1:
            item["src_video"] = "/A.mp4"
        else:
            item["src_video"] = f"/{item['label']}_{candidate_index}.mp4"
    return result


def test_balanced_source_policy_rejects_over_half_and_accepts_half() -> None:
    policy = _balanced_policy()

    assert optimizer._validate_source_policy(_selected_with_sources(["A", "A", "A", "A"]), policy)
    assert optimizer._validate_source_policy(_selected_with_sources(["A", "A", "A", "B"]), policy)
    assert not optimizer._validate_source_policy(_selected_with_sources(["A", "A", "B", "C"]), policy)
    assert not optimizer._validate_source_policy(_selected_with_sources(["A", "B", "C", "D"]), policy)


def test_source_policy_for_three_and_one_labels() -> None:
    three = _balanced_policy(3)
    one = _balanced_policy(1)

    assert three["effective_max_segments_per_source"] == 1
    assert optimizer._validate_source_policy(_selected_with_sources(["A", "A", "B"]), three)
    assert one["enabled"] is False
    assert not optimizer._validate_source_policy(_selected_with_sources(["A"]), one)


def test_strict_unique_source_policy_still_rejects_any_duplicate() -> None:
    policy = optimizer._source_policy(
        label_count=4,
        unique_src_video=True,
        optimizer_config={"max_source_share": 0.5},
    )

    assert policy["mode"] == "strict_unique"
    assert optimizer._validate_source_policy(_selected_with_sources(["A", "A", "B", "C"]), policy)


def test_source_feasibility_fails_before_any_llm_call(monkeypatch) -> None:
    same_source_segments = []
    for item in _segments():
        updated = dict(item)
        updated["src_video"] = "/only.mp4"
        same_source_segments.append(updated)
    monkeypatch.setattr(
        optimizer,
        "_call_json",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("LLM must not be called")),
    )
    traces = []

    with pytest.raises(optimizer.SourceDiversityError, match="source_diversity"):
        optimizer.build_optimized_manual_edit_plans(
            same_source_segments,
            LABELS,
            1,
            use_llm=True,
            review_config={"min_score": 85},
            optimizer_config={"proposal_count": 3},
            optimization_log=traces,
        )

    assert traces[0]["stage"] == "source_feasibility"
    assert traces[0]["source_feasibility"]["status"] == "infeasible"
    assert traces[0]["llm_call_count"] == 0


def test_optimizer_stops_when_goal_normalization_fails(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test")

    def fail_goal(*_args, **_kwargs):
        raise GoalNormalizationError("invalid_response", "bad goal JSON")

    monkeypatch.setattr(optimizer, "normalize_goal_with_llm", fail_goal)
    monkeypatch.setattr(
        optimizer,
        "_call_json",
        lambda **_kwargs: (_ for _ in ()).throw(
            AssertionError("proposer must not run after goal normalization fails")
        ),
    )

    with pytest.raises(GoalNormalizationError, match="invalid_response"):
        optimizer.build_optimized_manual_edit_plans(
            _segments(),
            LABELS,
            1,
            use_llm=True,
            llm_goal="突出产品自然露出",
            review_config={"min_score": 85},
            optimizer_config={"proposal_count": 3},
        )


def test_proposer_result_over_source_limit_is_rejected(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setattr(optimizer, "_call_json", lambda **_kwargs: _proposal())

    with pytest.raises(RuntimeError, match="source diversity policy"):
        optimizer.build_optimized_manual_edit_plans(
            _mixed_source_segments(),
            LABELS,
            1,
            use_llm=True,
            review_config={"min_score": 85},
            optimizer_config={"proposal_count": 3},
        )


@pytest.mark.parametrize("mode", ["single", "pair"])
def test_repair_result_over_source_limit_is_rejected(monkeypatch, mode: str) -> None:
    segments = _mixed_source_segments()
    selected_ids = ["S11", "S21", "S32", "S42"]
    by_id = {item["segment_id"]: item for item in segments}
    plans = [
        {
            "plan_id": "P1",
            "selected": [by_id[segment_id] for segment_id in selected_ids],
            "repair_history": [],
        }
    ]
    reviews = [
        {
            "plan_id": "P1",
            "weakest_boundary": {
                "left_index": 1,
                "right_index": 2,
                "recommended_repair_index": 2,
                "verdict": "weak",
            },
        }
    ]
    monkeypatch.setattr(
        optimizer,
        "_call_json",
        lambda **_kwargs: {
            "repairs": [
                {
                    "plan_id": "P1",
                    "keep_original": False,
                    "replacements": [{"index": 2, "segment_id": "S31"}],
                }
            ]
        },
    )

    with pytest.raises(RuntimeError, match="source diversity policy"):
        optimizer._repair_plans(
            plans,
            reviews,
            mode=mode,
            segments=segments,
            labels=LABELS,
            candidates_by_label=optimizer._candidate_payloads(segments, LABELS),
            structured_goal={},
            unique_src_video=False,
            source_policy=_balanced_policy(),
            model_name="x",
            api_key="x",
            endpoint="x",
            call_counter=[0],
        )


def test_optimizer_early_accept_skips_repairs(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    calls = []

    def fake_call_json(*, prompt_file, payload, **_kwargs):
        calls.append(prompt_file)
        if prompt_file == "selector_variants_system.zh.md":
            assert payload["source_diversity_policy"]["effective_max_segments_per_source"] == 2
            assert payload["proposal_profiles"][:3] == [
                "continuity_first_within_source_limit",
                "balanced_continuity_and_source_diversity",
                "source_diversity_first_without_quality_loss",
            ]
            return _proposal()
        if prompt_file == "reviewer_batch_system.zh.md":
            assert payload["plans"][0]["source_metrics"]["distinct_source_count"] == 4
            return _reviews(approved=True, score=95, boundary=None)
        if prompt_file == "ranker_system.zh.md":
            assert payload["plans"][0]["source_metrics"]["within_source_limit"] is True
            return _ranking("V1P2")
        raise AssertionError(prompt_file)

    monkeypatch.setattr(optimizer, "_call_json", fake_call_json)
    traces = []
    plans = optimizer.build_optimized_manual_edit_plans(
        _segments(),
        LABELS,
        1,
        use_llm=True,
        review_config={"min_score": 85},
        optimizer_config={"proposal_count": 3, "early_accept_score": 92},
        optimization_log=traces,
    )

    assert len(plans) == 1
    assert [item["segment_id"] for item in plans[0]] == ["S12", "S22", "S32", "S42"]
    assert calls == [
        "selector_variants_system.zh.md",
        "reviewer_batch_system.zh.md",
        "ranker_system.zh.md",
    ]
    assert traces[0]["winner_plan_id"] == "V1P2"
    assert traces[0]["llm_call_count"] == 3


def test_optimizer_rejects_duplicate_initial_combinations(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    duplicate = _proposal()["plans"][0]
    monkeypatch.setattr(
        optimizer,
        "_call_json",
        lambda **_kwargs: {"plans": [duplicate, duplicate, duplicate]},
    )

    with pytest.raises(RuntimeError, match="duplicate"):
        optimizer.build_optimized_manual_edit_plans(
            _segments(),
            LABELS,
            1,
            use_llm=True,
            review_config={"min_score": 85},
            optimizer_config={"proposal_count": 3},
        )


def test_optimizer_records_final_reviews_when_no_plan_is_approved(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test")

    def fake_call_json(*, prompt_file, **_kwargs):
        if prompt_file == "selector_variants_system.zh.md":
            return _proposal()
        if prompt_file == "reviewer_batch_system.zh.md":
            return _reviews(approved=False, score=70, boundary=None)
        raise AssertionError(prompt_file)

    monkeypatch.setattr(optimizer, "_call_json", fake_call_json)
    traces = []

    with pytest.raises(RuntimeError, match="no reviewer-approved plan"):
        optimizer.build_optimized_manual_edit_plans(
            _segments(),
            LABELS,
            1,
            use_llm=True,
            review_config={"min_score": 85},
            optimizer_config={
                "proposal_count": 3,
                "max_single_repair_rounds": 0,
                "pair_repair_enabled": False,
            },
            optimization_log=traces,
        )

    assert traces[0]["status"] == "failed"
    assert traces[0]["stage"] == "ranking"
    assert len(traces[0]["final_reviews"]) == 3
    assert all(not review["approved"] for review in traces[0]["final_reviews"])
    assert traces[0]["final_plans"][0]["source_metrics"]["within_source_limit"] is True


def test_optimizer_single_repair_changes_only_editable_index(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    review_count = 0

    def fake_call_json(*, prompt_file, payload, **_kwargs):
        nonlocal review_count
        if prompt_file == "selector_variants_system.zh.md":
            return _proposal()
        if prompt_file == "reviewer_batch_system.zh.md":
            review_count += 1
            if review_count == 1:
                return _reviews(
                    approved=False,
                    score=80,
                    boundary={
                        "left_index": 0,
                        "right_index": 1,
                        "verdict": "weak",
                        "recommended_repair_index": 1,
                        "issue": "weak bridge",
                    },
                )
            return _reviews(approved=True, score=90, boundary=None)
        if prompt_file == "repair_selection_system.zh.md":
            assert all(task["editable_indexes"] == [1] for task in payload["repair_tasks"])
            return {
                "repairs": [
                    {
                        "plan_id": "V1P1",
                        "keep_original": False,
                        "replacements": [{"index": 1, "segment_id": "S22"}],
                        "reason": "better",
                    },
                    {"plan_id": "V1P2", "keep_original": True},
                    {"plan_id": "V1P3", "keep_original": True},
                ]
            }
        if prompt_file == "ranker_system.zh.md":
            return _ranking("V1P1")
        raise AssertionError(prompt_file)

    monkeypatch.setattr(optimizer, "_call_json", fake_call_json)
    traces = []
    plans = optimizer.build_optimized_manual_edit_plans(
        _segments(),
        LABELS,
        1,
        use_llm=True,
        review_config={"min_score": 85},
        optimizer_config={"proposal_count": 3, "pair_repair_enabled": False},
        optimization_log=traces,
    )

    assert [item["segment_id"] for item in plans[0]] == ["S11", "S22", "S31", "S41"]
    history = traces[0]["final_plans"][0]["repair_history"]
    assert history[0]["mode"] == "single"


def test_optimizer_pair_repair_runs_only_after_no_single_gain(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    review_count = 0
    repair_modes = []

    boundary = {
        "left_index": 1,
        "right_index": 2,
        "verdict": "fail",
        "recommended_repair_index": 2,
        "issue": "broken middle",
    }

    def fake_call_json(*, prompt_file, payload, **_kwargs):
        nonlocal review_count
        if prompt_file == "selector_variants_system.zh.md":
            return _proposal()
        if prompt_file == "reviewer_batch_system.zh.md":
            review_count += 1
            if review_count < 3:
                return _reviews(approved=False, score=70, boundary=boundary)
            return _reviews(approved=True, score=90, boundary=None)
        if prompt_file == "repair_selection_system.zh.md":
            mode = payload["repair_tasks"][0]["mode"]
            repair_modes.append(mode)
            if mode == "single":
                return {
                    "repairs": [
                        {"plan_id": f"V1P{idx}", "keep_original": True}
                        for idx in range(1, 4)
                    ]
                }
            return {
                "repairs": [
                    {
                        "plan_id": f"V1P{idx}",
                        "keep_original": False,
                        "replacements": [
                            {"index": 1, "segment_id": f"S2{(idx % 3) + 1}"},
                            {"index": 2, "segment_id": f"S3{(idx % 3) + 1}"},
                        ],
                        "reason": "joint repair",
                    }
                    for idx in range(1, 4)
                ]
            }
        if prompt_file == "ranker_system.zh.md":
            return _ranking()
        raise AssertionError(prompt_file)

    monkeypatch.setattr(optimizer, "_call_json", fake_call_json)
    optimizer.build_optimized_manual_edit_plans(
        _segments(),
        LABELS,
        1,
        use_llm=True,
        review_config={"min_score": 85},
        optimizer_config={"proposal_count": 3, "pair_repair_enabled": True},
    )

    assert repair_modes == ["single", "pair"]


def test_repair_rejects_locked_index_change(monkeypatch) -> None:
    monkeypatch.setattr(
        optimizer,
        "_call_json",
        lambda **_kwargs: {
            "repairs": [
                {
                    "plan_id": "P1",
                    "keep_original": False,
                    "replacements": [{"index": 0, "segment_id": "S12"}],
                }
            ]
        },
    )
    selected = [_segments()[idx * 3] for idx in range(4)]
    plans = [{"plan_id": "P1", "selected": selected, "repair_history": []}]
    reviews = [
        {
            "plan_id": "P1",
            "weakest_boundary": {
                "left_index": 0,
                "right_index": 1,
                "recommended_repair_index": 1,
                "verdict": "weak",
            },
        }
    ]

    with pytest.raises(RuntimeError, match="locked"):
        optimizer._repair_plans(
            plans,
            reviews,
            mode="single",
            segments=_segments(),
            labels=LABELS,
            candidates_by_label=optimizer._candidate_payloads(_segments(), LABELS),
            structured_goal={},
            unique_src_video=False,
            source_policy=_balanced_policy(),
            model_name="x",
            api_key="x",
            endpoint="x",
            call_counter=[0],
        )


def test_ranker_rejects_unknown_winner(monkeypatch) -> None:
    monkeypatch.setattr(
        optimizer,
        "_call_json",
        lambda **_kwargs: {
            "winner_plan_id": "unknown",
            "ranking": [{"plan_id": "P1", "rank": 1}],
        },
    )
    plans = [{"plan_id": "P1", "selected": [_segments()[0]]}]
    reviews = [{"plan_id": "P1", "approved": True, "score": 95}]

    with pytest.raises(RuntimeError, match="winner"):
        optimizer._rank_plans(
            plans,
            reviews,
            structured_goal={},
            source_policy=_balanced_policy(1),
            model_name="x",
            api_key="x",
            endpoint="x",
            call_counter=[0],
        )
