"""Tests for automatic slicing profile, xlsx, and pipeline helpers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import numpy as np

from openpyxl import load_workbook

from vcut.auto_slice import label_matcher, visual_scan
from vcut.auto_slice.boundary_refiner import refine_matches
from vcut.auto_slice.candidate_merge import merge_candidates
from vcut.auto_slice.pipeline import run_auto_slice_pipeline
from vcut.auto_slice.visual_candidates import build_visual_candidates
from vcut.auto_slice.visual_query import build_visual_queries
from vcut.auto_slice.profile import normalize_slice_profile
from vcut.auto_slice.xlsx_writer import write_auto_slice_xlsx
from vcut.io.fingerprint import canonical_path
from vcut.manual.segments import load_manual_segments_from_excel


def _profile() -> dict:
    return {
        "labels": [
            {
                "name": "痛点描述",
                "intent": "找到痛点片段",
                "positive_criteria": ["有问题描述"],
                "negative_criteria": ["不要产品展示"],
                "boundary_rules": {"start": "从痛点开始", "end": "解决方案前结束"},
                "duration": {"min_seconds": 2, "max_seconds": 8},
            }
        ]
    }


def test_normalize_slice_profile_rejects_empty_labels() -> None:
    with pytest.raises(ValueError, match="at least one label"):
        normalize_slice_profile({"labels": []})


def test_normalize_slice_profile_rejects_duplicate_labels() -> None:
    profile = _profile()
    profile["labels"].append(dict(profile["labels"][0]))
    with pytest.raises(ValueError, match="duplicate label"):
        normalize_slice_profile(profile)


def test_normalize_slice_profile_rejects_invalid_duration() -> None:
    profile = _profile()
    profile["labels"][0]["duration"] = {"min_seconds": 8, "max_seconds": 2}
    with pytest.raises(ValueError, match="max_seconds"):
        normalize_slice_profile(profile)


def test_normalize_slice_profile_ignores_legacy_max_segments() -> None:
    profile = _profile()
    profile["labels"][0]["max_segments"] = 8

    normalized = normalize_slice_profile(profile)

    assert "max_segments" not in normalized["labels"][0]


def test_write_auto_slice_xlsx_is_manual_parser_compatible(tmp_path: Path) -> None:
    video_dir = tmp_path / "videos"
    video_dir.mkdir()
    (video_dir / "1.mp4").write_bytes(b"video")
    xlsx = tmp_path / "切片方案.auto.xlsx"

    write_auto_slice_xlsx(
        segments=[{"video_file": "1.mp4", "label": "痛点描述", "start": 1.0, "end": 4.5}],
        profile=normalize_slice_profile(_profile()),
        output_path=xlsx,
    )

    segments = load_manual_segments_from_excel(str(xlsx), str(video_dir))
    assert len(segments) == 1
    assert segments[0]["label"] == "痛点描述"
    assert segments[0]["start"] == 1.0
    assert segments[0]["end"] == 4.5


def test_run_auto_slice_pipeline_writes_artifacts_and_xlsx(tmp_path: Path) -> None:
    video_dir = tmp_path / "brand"
    video_dir.mkdir()
    video = video_dir / "1.mp4"
    video.write_bytes(b"video")
    profile_path = video_dir / "slice_profile.json"
    profile_path.write_text(json.dumps(_profile(), ensure_ascii=False), encoding="utf-8")
    output_xlsx = video_dir / "切片方案.auto.xlsx"
    artifacts_dir = tmp_path / "artifacts" / "brand" / "auto_slice"
    src = canonical_path(str(video))

    def fake_transcripts(videos, *, cache_dir, asr_config):
        return {src: {"segments": [{"start": 1.0, "end": 4.8, "text": "痛点描述"}]}}

    def fake_candidates(videos, *, transcript_index, profile, metadata_index):
        return [
            {
                "candidate_id": "1_0001",
                "video_file": "1.mp4",
                "src_video": src,
                "start": 1.0,
                "end": 4.8,
                "duration": 3.8,
                "transcript_text": "痛点描述",
                "source": "asr",
            }
        ]

    def fake_matches(*, profile, candidates, strategy_config):
        return [
            {
                "label": "痛点描述",
                "candidate_id": "1_0001",
                "video_file": "1.mp4",
                "src_video": src,
                "coarse_start": 1.0,
                "coarse_end": 4.8,
                "reason": "matched",
                "confidence": 0.9,
            }
        ]

    result = run_auto_slice_pipeline(
        config={"asr": {}, "strategy": {}, "auto_slice": {"visual_scan_enabled": False, "shot_detect_enabled": False}},
        video_dir=str(video_dir),
        profile_path=str(profile_path),
        output_xlsx=str(output_xlsx),
        artifacts_dir=artifacts_dir,
        build_transcript_index_fn=fake_transcripts,
        build_candidates_fn=fake_candidates,
        match_labels_fn=fake_matches,
        probe_video_metadata_fn=lambda _path: {"duration": 10.0, "fps": 30.0},
    )

    assert result["segment_count"] == 1
    assert output_xlsx.exists()
    assert (artifacts_dir / "profile.normalized.json").exists()
    assert (artifacts_dir / "candidates.json").exists()
    assert (artifacts_dir / "label_matches.json").exists()
    assert (artifacts_dir / "refined_segments.json").exists()
    parsed = load_manual_segments_from_excel(str(output_xlsx), str(video_dir))
    assert parsed[0]["label"] == "痛点描述"

def test_write_auto_slice_xlsx_keeps_unmatched_video_rows(tmp_path: Path) -> None:
    video_dir = tmp_path / "videos"
    video_dir.mkdir()
    (video_dir / "1.mp4").write_bytes(b"video")
    (video_dir / "2.mp4").write_bytes(b"video")
    xlsx = tmp_path / "切片方案.auto.xlsx"

    write_auto_slice_xlsx(
        segments=[{"video_file": "1.mp4", "label": "痛点描述", "start": 1.0, "end": 4.5}],
        profile=normalize_slice_profile(_profile()),
        output_path=xlsx,
        video_files=["1.mp4", "2.mp4"],
    )

    workbook = load_workbook(xlsx, data_only=True)
    sheet = workbook.active
    assert sheet.max_row == 3
    assert sheet.cell(2, 2).value == "1.mp4"
    assert sheet.cell(3, 2).value == "2.mp4"
    assert sheet.cell(3, 3).value is None
    workbook.close()

    segments = load_manual_segments_from_excel(str(xlsx), str(video_dir))
    assert [segment["src_video"] for segment in segments] == [str(video_dir / "1.mp4")]


def test_label_matcher_keeps_one_best_segment_per_video_label(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("MIMO_API_KEY", "test-key")
    raw_profile = _profile()
    raw_profile["labels"][0]["max_segments"] = 20
    profile = normalize_slice_profile(raw_profile)
    calls: list[list[str]] = []

    video1 = canonical_path(str(tmp_path / "1.mp4"))
    video2 = canonical_path(str(tmp_path / "2.mp4"))
    candidates = [
        {
            "candidate_id": "1_0001",
            "video_file": "1.mp4",
            "src_video": video1,
            "start": 0.0,
            "end": 3.0,
            "duration": 3.0,
            "transcript_text": "痛点 A",
            "source": "asr",
        },
        {
            "candidate_id": "1_0002",
            "video_file": "1.mp4",
            "src_video": video1,
            "start": 3.0,
            "end": 6.0,
            "duration": 3.0,
            "transcript_text": "痛点 B",
            "source": "asr",
        },
        {
            "candidate_id": "2_0001",
            "video_file": "2.mp4",
            "src_video": video2,
            "start": 0.0,
            "end": 3.0,
            "duration": 3.0,
            "transcript_text": "痛点 C",
            "source": "asr",
        },
        {
            "candidate_id": "2_0002",
            "video_file": "2.mp4",
            "src_video": video2,
            "start": 3.0,
            "end": 6.0,
            "duration": 3.0,
            "transcript_text": "痛点 D",
            "source": "asr",
        },
    ]

    def fake_call(messages, *, model_name, api_key, endpoint):
        payload = json.loads(messages[-1]["content"])
        candidate_ids = [item["candidate_id"] for item in payload["candidates"]]
        calls.append(candidate_ids)
        return json.dumps(
            {
                "items": [
                    {"label": "痛点描述", "candidate_id": candidate_ids[0], "reason": "best", "confidence": 0.9},
                    {"label": "痛点描述", "candidate_id": candidate_ids[1], "reason": "extra", "confidence": 0.8},
                ]
            },
            ensure_ascii=False,
        )

    monkeypatch.setattr(label_matcher, "_call_openai_chat", fake_call)

    matches = label_matcher.match_labels_with_llm(profile=profile, candidates=candidates, strategy_config={})

    assert calls == [["1_0001", "1_0002"], ["2_0001", "2_0002"]]
    assert [(match["video_file"], match["candidate_id"]) for match in matches] == [("1.mp4", "1_0001"), ("2.mp4", "2_0001")]




def test_visual_frame_request_uses_json_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MIMO_API_KEY", "test-key")
    captured: dict[str, object] = {}

    class FakeResponse:
        status_code = 200
        text = "{}"

        def json(self):
            return {"choices": [{"message": {"content": '{"main_subject":"subject","quality":8}'}}]}

    def fake_post(endpoint, *, headers, json, timeout):
        captured["payload"] = json
        return FakeResponse()

    monkeypatch.setattr(visual_scan.requests, "post", fake_post)
    frame = np.zeros((4, 4, 3), dtype=np.uint8)

    result = visual_scan.describe_visual_frame(
        frame,
        frame_time=1.0,
        understanding_config={},
        visual_queries=[],
    )

    payload = captured["payload"]
    assert payload["response_format"] == {"type": "json_object"}
    assert payload["temperature"] == 0.0
    assert payload["messages"][0]["role"] == "system"
    assert result["main_subject"] == "subject"


def test_visual_frame_parse_error_includes_content_snippet() -> None:
    with pytest.raises(RuntimeError, match="这是一段自然语言描述"):
        visual_scan._parse_json_object("这是一段自然语言描述，不是 JSON")

def test_visual_queries_are_derived_from_arbitrary_label_definition() -> None:
    profile = normalize_slice_profile(
        {
            "labels": [
                {
                    "name": "任意标签A",
                    "intent": "找到用户自定义的画面状态",
                    "positive_criteria": ["出现用户描述的主体和动作"],
                    "negative_criteria": ["不要无关场景"],
                    "boundary_rules": {"start": "从动作开始", "end": "动作结束前"},
                    "duration": {"min_seconds": 1, "max_seconds": 5},
                }
            ]
        }
    )

    queries = build_visual_queries(profile)

    assert queries[0]["label"] == "任意标签A"
    assert "用户自定义" in queries[0]["observation_prompt"]
    assert "从动作开始" in queries[0]["observation_prompt"]


def test_visual_frames_build_visual_candidates_without_transcript(tmp_path: Path) -> None:
    video = tmp_path / "1.mp4"
    video.write_bytes(b"video")
    src = canonical_path(str(video))
    frames = {
        src: [
            {
                "frame_time": 1.0,
                "src_video": src,
                "video_file": "1.mp4",
                "visible_subjects": ["人物", "物体"],
                "main_subject": "人物展示物体",
                "scene_context": "室内",
                "human_action": "展示",
                "object_interaction": "拿起",
                "screen_text": ["测试文字"],
                "composition": "中景",
                "visual_state": "持续",
                "motion_level": "medium",
                "scene_change": False,
                "quality": 8,
            },
            {
                "frame_time": 2.0,
                "src_video": src,
                "video_file": "1.mp4",
                "visible_subjects": ["人物", "物体"],
                "main_subject": "人物继续展示物体",
                "scene_context": "室内",
                "human_action": "展示",
                "object_interaction": "指向",
                "screen_text": [],
                "composition": "中景",
                "visual_state": "持续",
                "motion_level": "medium",
                "scene_change": False,
                "quality": 8,
            },
        ]
    }
    queries = build_visual_queries(normalize_slice_profile(_profile()))
    shots = {src: [{"shot_id": "shot_0001", "src_video": src, "video_file": "1.mp4", "start": 0.0, "end": 4.0}]}

    candidates = build_visual_candidates(
        [video],
        visual_frame_index=frames,
        visual_queries=queries,
        shot_index=shots,
        metadata_index={src: {"duration": 4.0, "fps": 30.0}},
        auto_slice_config={"visual_scan_enabled": True, "visual_sample_interval_seconds": 1.0},
    )

    assert candidates
    assert candidates[0]["source"] == "visual_scan"
    assert candidates[0]["transcript_text"] == ""
    assert candidates[0]["visual_evidence"]["screen_text"] == ["测试文字"]


def test_merge_candidates_keeps_visual_only_candidate(tmp_path: Path) -> None:
    video = tmp_path / "1.mp4"
    src = canonical_path(str(video))
    visual_candidate = {
        "candidate_id": "1_visual_0001",
        "video_file": "1.mp4",
        "src_video": src,
        "start": 1.0,
        "end": 3.0,
        "duration": 2.0,
        "source": "visual_scan",
        "transcript_text": "",
        "visual_evidence": {"main_subjects": ["主体"]},
    }

    merged = merge_candidates(text_candidates=[], visual_candidates=[visual_candidate], shot_index={})

    assert merged == [visual_candidate]


def test_label_matcher_prompt_includes_visual_and_shot(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("MIMO_API_KEY", "test-key")
    captured: dict[str, object] = {}
    video = canonical_path(str(tmp_path / "1.mp4"))
    candidate = {
        "candidate_id": "1_visual_0001",
        "video_file": "1.mp4",
        "src_video": video,
        "start": 1.0,
        "end": 3.0,
        "duration": 2.0,
        "transcript_text": "",
        "source": "visual_scan",
        "visual_evidence": {"main_subjects": ["主体"], "screen_text": ["文字"]},
        "shot": {"start": 1.0, "end": 3.0},
    }

    def fake_call(messages, *, model_name, api_key, endpoint):
        payload = json.loads(messages[-1]["content"])
        captured["candidate"] = payload["candidates"][0]
        return json.dumps({"items": [{"label": "痛点描述", "candidate_id": "1_visual_0001", "reason": "visual", "confidence": 0.8}]}, ensure_ascii=False)

    monkeypatch.setattr(label_matcher, "_call_openai_chat", fake_call)

    matches = label_matcher.match_labels_with_llm(profile=normalize_slice_profile(_profile()), candidates=[candidate], strategy_config={})

    assert matches[0]["visual_evidence"] == candidate["visual_evidence"]
    assert "visual_evidence" in captured["candidate"]
    assert "shot" in captured["candidate"]


def test_boundary_refiner_uses_shot_end_for_tail_guard() -> None:
    profile = normalize_slice_profile(_profile())
    src = canonical_path("1.mp4")
    refined = refine_matches(
        matches=[
            {
                "label": "痛点描述",
                "candidate_id": "1_visual_0001",
                "video_file": "1.mp4",
                "src_video": src,
                "coarse_start": 1.1,
                "coarse_end": 4.2,
                "candidate_source": "visual_scan",
                "shot": {"start": 1.0, "end": 4.0},
                "visual_span": {"start": 1.0, "end": 4.0},
                "confidence": 0.9,
            }
        ],
        profile=profile,
        transcript_index={},
        metadata_index={src: {"duration": 10.0, "fps": 30.0}},
    )

    assert refined[0]["start"] == 1.0
    assert refined[0]["end"] == 4.0
    assert "shot_end" in refined[0]["boundary_method"]

def test_visual_frame_policy_rejection_is_classified_as_blocked() -> None:
    with pytest.raises(visual_scan.VisualFrameBlockedError, match="high risk"):
        visual_scan._parse_json_object("The request was rejected because it was considered high risk")


def test_scan_video_frames_records_blocked_frame_and_continues(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    video = tmp_path / "1.mp4"
    video.write_bytes(b"video")

    class FakeCapture:
        def isOpened(self) -> bool:
            return True

        def set(self, *_args) -> None:
            return None

        def read(self):
            return True, np.zeros((8, 8, 3), dtype=np.uint8)

        def release(self) -> None:
            return None

    monkeypatch.setattr(visual_scan.cv2, "VideoCapture", lambda _path: FakeCapture())
    calls = {"count": 0}

    def fake_describe(*_args, **_kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            raise visual_scan.VisualFrameBlockedError("high risk")
        return {"main_subject": "normal frame", "quality": 8}

    frames = visual_scan.scan_video_frames(
        video,
        metadata={"duration": 2.0},
        cache_dir=tmp_path / "cache",
        auto_slice_config={"visual_sample_interval_seconds": 1.0, "max_visual_frames_per_video": 10},
        understanding_config={"model_name": "test", "endpoint": "test"},
        visual_queries=[],
        describe_frame_fn=fake_describe,
    )

    assert len(frames) == 2
    assert frames[0]["analysis_status"] == "blocked"
    assert frames[0]["block_reason"] == "high risk"
    assert frames[1]["analysis_status"] == "ok"


def test_visual_candidates_ignore_blocked_frames(tmp_path: Path) -> None:
    video = tmp_path / "1.mp4"
    src = canonical_path(str(video))
    candidates = build_visual_candidates(
        [video],
        visual_frame_index={
            src: [
                {
                    "frame_time": 1.0,
                    "src_video": src,
                    "video_file": "1.mp4",
                    "analysis_status": "blocked",
                    "block_reason": "high risk",
                }
            ]
        },
        visual_queries=build_visual_queries(normalize_slice_profile(_profile())),
        shot_index={src: []},
        metadata_index={src: {"duration": 3.0}},
        auto_slice_config={"visual_scan_enabled": True, "visual_sample_interval_seconds": 1.0},
    )

    assert candidates == []
