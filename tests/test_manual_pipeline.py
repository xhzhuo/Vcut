"""Integration tests for manual xlsx-driven pipeline mode."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from openpyxl import Workbook

from vcut.core.pipeline import run_pipeline
from vcut.core.pipeline_manual import run_manual_pipeline
from vcut.manual.goal import GoalNormalizationError

ZH_INDEX = "\u5e8f\u53f7"
ZH_VIDEO = "\u89c6\u9891"
ZH_PAIN = "\u75db\u70b9"
ZH_SCENE = "\u4f7f\u7528\u573a\u666f"
ZH_BENEFIT = "\u6210\u5206\u529f\u6548"
ZH_CTA = "\u673a\u5236\u53f7\u53ec"


def _fake_transcript_index(**_kwargs) -> dict:
    return {}


def _passing_render_quality(**kwargs) -> dict:
    return {
        "schema_version": 1,
        "status": "passed",
        "output_path": kwargs["output_video"],
        "issues": [],
    }


def _fake_plan_builder_for_labels(video_dir: Path):
    def _fake_build_manual_edit_plans(
        segments,
        labels,
        variants,
        use_llm=False,
        **_kwargs,
    ):
        assert use_llm is True
        selected = []
        for index, label in enumerate(labels):
            matches = [segment for segment in segments if segment["label"] == label]
            match = matches[index % len(matches)]
            selected.append(
                {
                    "segment_id": match["segment_id"],
                    "video_id": Path(match["src_video"]).name,
                    "src_video": str(Path(match["src_video"]).resolve(strict=False)),
                    "start": match["start"],
                    "end": match["end"],
                    "duration": match["duration"],
                    "reason": "llm-selected",
                    "score": 1.0,
                    "role": "clip",
                }
            )
        if selected:
            selected[0]["role"] = "hook"
            selected[-1]["role"] = "closing"
        return [selected for _ in range(max(1, int(variants)))]

    return _fake_build_manual_edit_plans


def test_run_pipeline_manual_mode_writes_artifacts_and_calls_render(monkeypatch, tmp_path) -> None:
    root = tmp_path / "manual_pipeline"
    root.mkdir(parents=True, exist_ok=True)
    video_dir = root / "videos"
    video_dir.mkdir(parents=True, exist_ok=True)
    (video_dir / "1.mp4").write_bytes(b"a")
    (video_dir / "2.mp4").write_bytes(b"b")

    xlsx_path = root / "plan.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append([ZH_INDEX, ZH_VIDEO, ZH_PAIN, ZH_SCENE, ZH_BENEFIT, ZH_CTA])
    ws.append([1, "1.mp4", "0s-5s", "5s-8s", "8s-12s", "12s-15s"])
    ws.append([2, "2.mp4", "1s-4s", "4s-7s", "7s-10s", "10s-13s"])
    wb.save(xlsx_path)

    artifacts_dir = root / "artifacts"
    config = {
        "artifacts_dir": str(artifacts_dir),
        "render": {"enabled": True, "normalize_clips": False},
    }
    called = {"render": 0}

    def fake_run_ffmpeg(command):
        called["render"] += 1
        output_path = Path(command[-1])
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"out")

    monkeypatch.setattr("vcut.stages.video_edit._run_ffmpeg", fake_run_ffmpeg)

    run_manual_pipeline(
        config=config,
        artifacts_dir=artifacts_dir,
        output_video=str(root / "out.mp4"),
        manual_xlsx=str(xlsx_path),
        manual_video_dir=str(video_dir),
        manual_labels=[ZH_PAIN, ZH_SCENE, ZH_BENEFIT, ZH_CTA],
        manual_variants=1,
        manual_use_asr_llm=True,
        manual_goal=None,
        build_transcript_index_fn=_fake_transcript_index,
        build_manual_edit_plans_fn=_fake_plan_builder_for_labels(video_dir),
        inspect_rendered_video_fn=_passing_render_quality,
    )

    assert called["render"] == 5  # 4 cuts + 1 concat
    assert (artifacts_dir / "cache" / "manual_segments.json").exists()
    analysis = json.loads(
        (artifacts_dir / "runs" / "out" / "analysis_status.json").read_text(
            encoding="utf-8"
        )
    )
    assert analysis["status"] == "success"
    assert analysis["stages"]["visual_understanding"]["status"] == "not_requested"
    assert analysis["stages"]["goal_normalization"]["status"] == "not_required"
    plan = json.loads((artifacts_dir / "runs" / "out" / "edit_plan.json").read_text(encoding="utf-8"))
    assert len(plan) == 4
    assert plan[0]["role"] == "hook"
    assert plan[-1]["role"] == "closing"


def test_manual_selection_optimizer_renders_one_winner_per_variant_and_writes_trace(tmp_path) -> None:
    root = tmp_path / "manual_optimizer_pipeline"
    video_dir = root / "videos"
    video_dir.mkdir(parents=True)
    (video_dir / "1.mp4").write_bytes(b"a")
    (video_dir / "2.mp4").write_bytes(b"b")
    xlsx_path = root / "plan.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append([ZH_INDEX, ZH_VIDEO, ZH_PAIN, ZH_SCENE])
    ws.append([1, "1.mp4", "0s-3s", "3s-6s"])
    ws.append([2, "2.mp4", "0s-3s", "3s-6s"])
    wb.save(xlsx_path)

    artifacts_dir = root / "artifacts"
    rendered = []
    builder_calls = []

    def fail_legacy_builder(**_kwargs):
        raise AssertionError("legacy builder must not run when optimizer is enabled")

    def fake_optimizer_builder(*, segments, labels, variants, optimization_log, **_kwargs):
        builder_calls.append(variants)
        plans = []
        for variant_index in range(variants):
            plan = []
            for index, label in enumerate(labels):
                matches = [item for item in segments if item["label"] == label]
                segment = matches[(variant_index + index) % len(matches)]
                plan.append(
                    {
                        "segment_id": segment["segment_id"],
                        "video_id": Path(segment["src_video"]).name,
                        "src_video": segment["src_video"],
                        "start": segment["start"],
                        "end": segment["end"],
                        "duration": segment["duration"],
                        "reason": "optimized",
                        "score": 1.0,
                        "role": "hook" if index == 0 else "closing",
                    }
                )
            optimization_log.append(
                {
                    "winner_plan_id": f"P{variant_index + 1}",
                    "winner_segment_ids": [item["segment_id"] for item in plan],
                    "edit_plan": plan,
                    "llm_call_count": 4,
                }
            )
            plans.append(plan)
        return plans

    def fake_render(**kwargs):
        rendered.append(kwargs["edit_plan"])
        Path(kwargs["output_video"]).write_bytes(b"rendered")
        return {"output_path": kwargs["output_video"]}

    run_manual_pipeline(
        config={
            "render": {"enabled": True},
            "strategy": {"selection_optimizer": {"enabled": True}},
        },
        artifacts_dir=artifacts_dir,
        output_video=str(root / "out.mp4"),
        manual_xlsx=str(xlsx_path),
        manual_video_dir=str(video_dir),
        manual_labels=[ZH_PAIN, ZH_SCENE],
        manual_variants=2,
        manual_use_asr_llm=True,
        manual_goal=None,
        build_transcript_index_fn=_fake_transcript_index,
        build_manual_edit_plans_fn=fail_legacy_builder,
        build_optimized_manual_edit_plans_fn=fake_optimizer_builder,
        render_video_fn=fake_render,
        inspect_rendered_video_fn=_passing_render_quality,
    )

    assert builder_calls == [2]
    assert len(rendered) == 2
    assert (root / "out.mp4").read_bytes() == b"rendered"
    assert (root / "out_002.mp4").read_bytes() == b"rendered"
    assert not (root / "out.partial.mp4").exists()
    trace_path = artifacts_dir / "runs" / "out" / "selection_optimization.json"
    assert trace_path.exists()
    trace = json.loads(trace_path.read_text(encoding="utf-8"))
    assert trace["winner_plan_id"] == "P1"
    assert trace["llm_call_count"] == 4
    second_trace = artifacts_dir / "runs" / "out_002" / "selection_optimization.json"
    assert json.loads(second_trace.read_text(encoding="utf-8"))["winner_plan_id"] == "P2"


def test_manual_selection_optimizer_writes_trace_when_builder_fails(tmp_path) -> None:
    root = tmp_path / "manual_optimizer_failure"
    video_dir = root / "videos"
    video_dir.mkdir(parents=True)
    (video_dir / "1.mp4").write_bytes(b"a")
    xlsx_path = root / "plan.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append([ZH_INDEX, ZH_VIDEO, ZH_PAIN])
    ws.append([1, "1.mp4", "0s-3s"])
    wb.save(xlsx_path)
    artifacts_dir = root / "artifacts"

    def fake_optimizer_builder(*, optimization_log, **_kwargs):
        optimization_log.append(
            {
                "variant_index": 0,
                "status": "failed",
                "stage": "source_feasibility",
                "source_feasibility": {"status": "infeasible"},
            }
        )
        raise RuntimeError("source_diversity constraint infeasible")

    with pytest.raises(RuntimeError, match="source_diversity"):
        run_manual_pipeline(
            config={
                "render": {"enabled": False},
                "strategy": {"selection_optimizer": {"enabled": True}},
            },
            artifacts_dir=artifacts_dir,
            output_video=str(root / "out.mp4"),
            manual_xlsx=str(xlsx_path),
            manual_video_dir=str(video_dir),
            manual_labels=[ZH_PAIN],
            manual_variants=1,
            manual_use_asr_llm=True,
            manual_goal=None,
            build_transcript_index_fn=_fake_transcript_index,
            build_optimized_manual_edit_plans_fn=fake_optimizer_builder,
        )

    trace_path = artifacts_dir / "runs" / "out" / "selection_optimization.json"
    trace = json.loads(trace_path.read_text(encoding="utf-8"))
    assert trace["status"] == "failed"
    assert trace["stage"] == "source_feasibility"
    assert "source_diversity" in trace["error"]


def test_manual_visual_failure_stops_pipeline_and_writes_analysis_status(tmp_path) -> None:
    root = tmp_path / "manual_visual_failure"
    video_dir = root / "videos"
    video_dir.mkdir(parents=True)
    (video_dir / "1.mp4").write_bytes(b"video")
    xlsx_path = root / "plan.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append([ZH_INDEX, ZH_VIDEO, ZH_PAIN])
    ws.append([1, "1.mp4", "0s-3s"])
    wb.save(xlsx_path)
    artifacts_dir = root / "artifacts"

    def fake_visual_index(**_kwargs):
        return {
            "broken-segment": {
                "analysis_status": "failed",
                "analysis_failure_type": "service_request",
                "analysis_error": "vision service timed out",
            }
        }

    def plan_builder_must_not_run(**_kwargs):
        raise AssertionError("selection must not run after visual understanding fails")

    with pytest.raises(RuntimeError, match="VISUAL_UNDERSTANDING_FAILED"):
        run_manual_pipeline(
            config={"render": {"enabled": False}},
            artifacts_dir=artifacts_dir,
            output_video=str(root / "out.mp4"),
            manual_xlsx=str(xlsx_path),
            manual_video_dir=str(video_dir),
            manual_labels=[ZH_PAIN],
            manual_variants=1,
            manual_use_asr_llm=True,
            manual_use_understanding=True,
            manual_goal=None,
            build_transcript_index_fn=_fake_transcript_index,
            build_visual_index_fn=fake_visual_index,
            build_manual_edit_plans_fn=plan_builder_must_not_run,
        )

    status_path = artifacts_dir / "runs" / "out" / "analysis_status.json"
    status = json.loads(status_path.read_text(encoding="utf-8"))
    assert status["status"] == "failed"
    assert status["stages"]["visual_understanding"]["status"] == "failed"
    assert status["stages"]["visual_understanding"]["segments"] == [
        {
            "segment_id": "broken-segment",
            "status": "failed",
            "failure_type": "service_request",
            "error": "vision service timed out",
        }
    ]
    assert status["stages"]["goal_normalization"]["status"] == "not_required"
    assert (artifacts_dir / "cache" / "manual_visual.json").exists()


def test_manual_goal_failure_stops_pipeline_and_writes_analysis_status(
    monkeypatch,
    tmp_path,
) -> None:
    root = tmp_path / "manual_goal_failure"
    video_dir = root / "videos"
    video_dir.mkdir(parents=True)
    (video_dir / "1.mp4").write_bytes(b"video")
    xlsx_path = root / "plan.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append([ZH_INDEX, ZH_VIDEO, ZH_PAIN])
    ws.append([1, "1.mp4", "0s-3s"])
    wb.save(xlsx_path)
    artifacts_dir = root / "artifacts"

    def fail_goal(*_args, **_kwargs):
        raise GoalNormalizationError("invalid_response", "response was not valid JSON")

    monkeypatch.setattr("vcut.core.pipeline_manual.normalize_goal_with_llm", fail_goal)

    with pytest.raises(GoalNormalizationError, match="invalid_response"):
        run_manual_pipeline(
            config={"render": {"enabled": False}},
            artifacts_dir=artifacts_dir,
            output_video=str(root / "out.mp4"),
            manual_xlsx=str(xlsx_path),
            manual_video_dir=str(video_dir),
            manual_labels=[ZH_PAIN],
            manual_variants=1,
            manual_use_asr_llm=True,
            manual_goal="突出产品自然露出",
            build_transcript_index_fn=_fake_transcript_index,
        )

    status_path = artifacts_dir / "runs" / "out" / "analysis_status.json"
    status = json.loads(status_path.read_text(encoding="utf-8"))
    assert status["status"] == "failed"
    assert status["stages"]["visual_understanding"]["status"] == "not_requested"
    assert status["stages"]["goal_normalization"] == {
        "goal_provided": True,
        "status": "failed",
        "reason_code": "invalid_response",
        "error": "response was not valid JSON",
    }


def test_manual_source_infeasible_stops_before_goal_and_selector(
    monkeypatch,
    tmp_path,
) -> None:
    root = tmp_path / "manual_source_infeasible"
    video_dir = root / "videos"
    video_dir.mkdir(parents=True)
    (video_dir / "1.mp4").write_bytes(b"video")
    xlsx_path = root / "plan.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append([ZH_INDEX, ZH_VIDEO, ZH_PAIN, ZH_SCENE])
    ws.append([1, "1.mp4", "0s-2s", "2s-4s"])
    wb.save(xlsx_path)

    monkeypatch.setattr(
        "vcut.core.pipeline_manual.normalize_goal_with_llm",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("goal normalization must not run when source rule is infeasible")
        ),
    )

    with pytest.raises(RuntimeError, match="MANUAL_SOURCE_INFEASIBLE"):
        run_manual_pipeline(
            config={"render": {"enabled": False}},
            artifacts_dir=root / "artifacts",
            output_video=str(root / "out.mp4"),
            manual_xlsx=str(xlsx_path),
            manual_video_dir=str(video_dir),
            manual_labels=[ZH_PAIN, ZH_SCENE],
            manual_variants=1,
            manual_use_asr_llm=True,
            manual_goal="突出产品",
            build_transcript_index_fn=_fake_transcript_index,
            build_manual_edit_plans_fn=lambda **_kwargs: (_ for _ in ()).throw(
                AssertionError("selector must not run when source rule is infeasible")
            ),
        )


def test_manual_render_preflight_rejects_changed_plan(
    tmp_path,
) -> None:
    root = tmp_path / "manual_render_preflight"
    video_dir = root / "videos"
    video_dir.mkdir(parents=True)
    (video_dir / "1.mp4").write_bytes(b"one")
    (video_dir / "2.mp4").write_bytes(b"two")
    xlsx_path = root / "plan.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append([ZH_INDEX, ZH_VIDEO, ZH_PAIN, ZH_SCENE])
    ws.append([1, "1.mp4", "0s-2s", "2s-4s"])
    ws.append([2, "2.mp4", "0s-2s", "2s-4s"])
    wb.save(xlsx_path)
    render_calls = {"count": 0}

    def changed_plan_builder(*, segments, labels, **_kwargs):
        pain = next(item for item in segments if item["label"] == labels[0])
        scene = next(
            item
            for item in segments
            if item["label"] == labels[1] and item["src_video"] != pain["src_video"]
        )
        return [
            [
                {
                    "segment_id": pain["segment_id"],
                    "src_video": pain["src_video"],
                    "start": pain["start"],
                    "end": pain["end"] - 0.5,
                    "role": "hook",
                },
                {
                    "segment_id": scene["segment_id"],
                    "src_video": scene["src_video"],
                    "start": scene["start"],
                    "end": scene["end"],
                    "role": "closing",
                },
            ]
        ]

    def fake_render(**_kwargs):
        render_calls["count"] += 1
        return {}

    with pytest.raises(RuntimeError, match="MANUAL_EDIT_PLAN_INVALID"):
        run_manual_pipeline(
            config={"render": {"enabled": True}},
            artifacts_dir=root / "artifacts",
            output_video=str(root / "out.mp4"),
            manual_xlsx=str(xlsx_path),
            manual_video_dir=str(video_dir),
            manual_labels=[ZH_PAIN, ZH_SCENE],
            manual_variants=1,
            manual_use_asr_llm=True,
            manual_goal=None,
            build_transcript_index_fn=_fake_transcript_index,
            build_manual_edit_plans_fn=changed_plan_builder,
            render_video_fn=fake_render,
        )

    assert render_calls["count"] == 0


def test_run_pipeline_manual_mode_asr_llm_uses_full_segments(monkeypatch, tmp_path) -> None:
    root = tmp_path / "manual_pipeline"
    root.mkdir(parents=True, exist_ok=True)
    video_dir = root / "videos"
    video_dir.mkdir(parents=True, exist_ok=True)
    (video_dir / "1.mp4").write_bytes(b"a")
    (video_dir / "2.mp4").write_bytes(b"b")

    xlsx_path = root / "plan.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append([ZH_INDEX, ZH_VIDEO, ZH_PAIN, ZH_SCENE])
    ws.append([1, "1.mp4", "0s-5s", "5s-8s"])
    ws.append([2, "2.mp4", "1s-4s", "4s-7s"])
    wb.save(xlsx_path)

    artifacts_dir = root / "artifacts"
    config = {
        "artifacts_dir": str(artifacts_dir),
        "render": {"enabled": False},
        "asr": {"model_name": "base"},
        "strategy": {"model_name": "x"},
    }
    captured = {"asr_segments_count": 0, "llm_used": False}

    monkeypatch.setattr("vcut.core.pipeline.load_config", lambda _: config)
    monkeypatch.setenv("DOUBAO_ASR_API_KEY", "test-key")

    def fake_transcribe_to_artifacts(video_path, transcript_json_path, transcript_srt_path, model_name="base", model=None, asr_options=None, asr_config=None):
        captured["asr_segments_count"] = captured.get("asr_segments_count", 0) + 1
        return {"segments": [{"start": 0.0, "end": 8.0, "text": "hello"}], "text": "hello", "provider": "test"}

    def fake_build_manual_edit_plans(
        segments,
        labels,
        variants,
        use_llm=False,
        llm_goal=None,
        llm_model_name=None,
        llm_api_key_env=None,
        llm_endpoint=None,
        unique_src_video=False,
        variant_offset=0,
        prior_plans=None,
        used_combinations=None,
        quality_config=None,
        review_config=None,
        review_log=None,
        structured_goal=None,
    ):
        captured["llm_used"] = use_llm
        return [
            [
                {
                    "segment_id": "x1",
                    "video_id": "1.mp4",
                    "src_video": str((video_dir / "1.mp4").resolve()),
                    "start": 0.0,
                    "end": 5.0,
                    "duration": 5.0,
                    "reason": "x",
                    "score": 1.0,
                    "role": "hook",
                }
            ]
        ]

    monkeypatch.setattr("vcut.stages.asr.transcribe_to_artifacts", fake_transcribe_to_artifacts)
    monkeypatch.setattr("vcut.manual.asr.transcribe_to_artifacts", fake_transcribe_to_artifacts)
    monkeypatch.setenv("OPENAI_API_KEY", "dummy")
    def fake_select(segments, labels, **_kwargs):
        selected = []
        for index, label in enumerate(labels):
            matches = [segment for segment in segments if segment["label"] == label]
            selected.append(dict(matches[index % len(matches)]))
        return selected

    monkeypatch.setattr("vcut.manual.strategy._select_with_llm", fake_select)

    run_pipeline(
        output_video=str(root / "out.mp4"),
        manual_xlsx=str(xlsx_path),
        manual_video_dir=str(video_dir),
        manual_labels=[ZH_PAIN, ZH_SCENE],
        manual_variants=1,
        manual_use_asr_llm=True,
    )

    assert captured["asr_segments_count"] >= 1
    assert (artifacts_dir / "cache" / "manual_segments.json").exists()


def test_run_pipeline_applies_manual_review_criteria_override(monkeypatch, tmp_path) -> None:
    captured = {}
    config = {"artifacts_dir": str(tmp_path / "artifacts"), "strategy": {"review": {}}}

    monkeypatch.setattr("vcut.core.pipeline.load_config", lambda _: config)

    def fake_run_manual_pipeline(**kwargs):
        captured["config"] = kwargs["config"]

    monkeypatch.setattr("vcut.core.pipeline.run_manual_pipeline", fake_run_manual_pipeline)

    run_pipeline(
        output_video=str(tmp_path / "out.mp4"),
        manual_xlsx=str(tmp_path / "plan.xlsx"),
        manual_video_dir=str(tmp_path),
        manual_labels=[ZH_PAIN],
        manual_review_criteria="必须检查结尾是否自然收束。",
    )

    review_config = captured["config"]["strategy"]["review"]
    assert review_config["criteria"] == "必须检查结尾是否自然收束。"


def test_run_pipeline_enables_manual_selection_optimizer(monkeypatch, tmp_path) -> None:
    captured = {}
    config = {
        "artifacts_dir": str(tmp_path / "artifacts"),
        "strategy": {"selection_optimizer": {"enabled": False}},
    }
    monkeypatch.setattr("vcut.core.pipeline.load_config", lambda _: config)

    def fake_run_manual_pipeline(**kwargs):
        captured["config"] = kwargs["config"]

    monkeypatch.setattr("vcut.core.pipeline.run_manual_pipeline", fake_run_manual_pipeline)
    run_pipeline(
        output_video=str(tmp_path / "out.mp4"),
        manual_xlsx=str(tmp_path / "plan.xlsx"),
        manual_video_dir=str(tmp_path),
        manual_labels=[ZH_PAIN],
        manual_selection_optimizer=True,
    )

    assert captured["config"]["strategy"]["selection_optimizer"]["enabled"] is True


def test_run_pipeline_manual_mode_records_signature_after_render(monkeypatch, tmp_path) -> None:
    root = tmp_path / "manual_pipeline_signature"
    root.mkdir(parents=True, exist_ok=True)
    video_dir = root / "videos"
    video_dir.mkdir(parents=True, exist_ok=True)
    (video_dir / "1.mp4").write_bytes(b"a")

    xlsx_path = root / "plan.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append([ZH_INDEX, ZH_VIDEO, ZH_PAIN])
    ws.append([1, "1.mp4", "0s-3s"])
    wb.save(xlsx_path)

    artifacts_dir = root / "artifacts"
    config = {
        "artifacts_dir": str(artifacts_dir),
        "render": {"enabled": True},
    }

    def fake_run_ffmpeg(command):
        output_path = Path(command[-1])
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"out")

    monkeypatch.setattr("vcut.stages.video_edit._run_ffmpeg", fake_run_ffmpeg)

    run_manual_pipeline(
        config=config,
        artifacts_dir=artifacts_dir,
        output_video=str(root / "out.mp4"),
        manual_xlsx=str(xlsx_path),
        manual_video_dir=str(video_dir),
        manual_labels=[ZH_PAIN],
        manual_variants=1,
        manual_use_asr_llm=True,
        manual_goal=None,
        build_transcript_index_fn=_fake_transcript_index,
        build_manual_edit_plans_fn=_fake_plan_builder_for_labels(video_dir),
        inspect_rendered_video_fn=_passing_render_quality,
    )

    history_path = artifacts_dir / "cache" / "used_plan_signatures.txt"
    assert history_path.exists()
    assert "1_痛点_001" in history_path.read_text(encoding="utf-8")
    quality = json.loads(
        (artifacts_dir / "runs" / "out" / "render_quality.json").read_text(
            encoding="utf-8"
        )
    )
    assert quality["status"] == "passed"


@pytest.mark.parametrize("failure_stage", ["render", "quality_check"])
def test_manual_pipeline_keeps_render_failure_diagnostic_and_skips_history(
    tmp_path,
    failure_stage,
) -> None:
    root = tmp_path / f"manual_pipeline_{failure_stage}_failure"
    video_dir = root / "videos"
    video_dir.mkdir(parents=True)
    (video_dir / "1.mp4").write_bytes(b"a")
    xlsx_path = root / "plan.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append([ZH_INDEX, ZH_VIDEO, ZH_PAIN])
    ws.append([1, "1.mp4", "0s-3s"])
    wb.save(xlsx_path)
    artifacts_dir = root / "artifacts"

    def fake_render(**kwargs):
        if failure_stage == "render":
            raise RuntimeError("clip conversion failed")
        Path(kwargs["output_video"]).write_bytes(b"rendered")
        return {
            "output_path": kwargs["output_video"],
            "clip_count": 1,
            "duration_estimate": 3.0,
            "adjusted_edit_plan": kwargs["edit_plan"],
        }

    def fake_quality(**kwargs):
        assert failure_stage == "quality_check"
        return {
            "schema_version": 1,
            "status": "failed",
            "stage": "quality_check",
            "output_path": kwargs["output_video"],
            "issues": [{"code": "long_black", "message": "成片存在过长黑场"}],
        }

    expected_error = "RENDER_FAILED" if failure_stage == "render" else "RENDER_QUALITY_FAILED"
    with pytest.raises(RuntimeError, match=expected_error):
        run_manual_pipeline(
            config={"render": {"enabled": True}},
            artifacts_dir=artifacts_dir,
            output_video=str(root / "out.mp4"),
            manual_xlsx=str(xlsx_path),
            manual_video_dir=str(video_dir),
            manual_labels=[ZH_PAIN],
            manual_variants=1,
            manual_use_asr_llm=True,
            manual_goal=None,
            build_transcript_index_fn=_fake_transcript_index,
            build_manual_edit_plans_fn=_fake_plan_builder_for_labels(video_dir),
            render_video_fn=fake_render,
            inspect_rendered_video_fn=fake_quality,
        )

    quality_path = artifacts_dir / "runs" / "out" / "render_quality.json"
    quality = json.loads(quality_path.read_text(encoding="utf-8"))
    assert quality["status"] == "failed"
    assert quality["stage"] == failure_stage
    assert not (artifacts_dir / "cache" / "used_plan_signatures.txt").exists()


def test_run_pipeline_manual_mode_writes_rejected_reviews_before_failure(tmp_path) -> None:
    root = tmp_path / "manual_pipeline_rejected_reviews"
    root.mkdir(parents=True, exist_ok=True)
    video_dir = root / "videos"
    video_dir.mkdir(parents=True, exist_ok=True)
    (video_dir / "1.mp4").write_bytes(b"a")

    xlsx_path = root / "plan.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append([ZH_INDEX, ZH_VIDEO, ZH_PAIN])
    ws.append([1, "1.mp4", "0s-3s"])
    wb.save(xlsx_path)

    artifacts_dir = root / "artifacts"

    def fake_build_manual_edit_plans(
        segments,
        labels,
        variants,
        use_llm=False,
        llm_goal=None,
        llm_model_name=None,
        llm_api_key_env=None,
        llm_endpoint=None,
        unique_src_video=False,
        variant_offset=0,
        prior_plans=None,
        used_combinations=None,
        quality_config=None,
        review_config=None,
        review_log=None,
        structured_goal=None,
    ):
        if review_log is not None:
            for attempt_index in (1, 2):
                review_log.append(
                    {
                        "status": "rejected",
                        "variant_index": variant_offset,
                        "attempt_index": attempt_index,
                        "stage": "reviewer",
                        "selected_segment_ids": [f"bad-{attempt_index}"],
                        "edit_plan": [],
                        "review": {
                            "approved": False,
                            "score": 40,
                            "issues": [f"bad bridge {attempt_index}"],
                        },
                        "error": f"bad bridge {attempt_index}",
                    }
                )
        raise RuntimeError("LLM 选片失败（共尝试 2 次）")

    with pytest.raises(RuntimeError):
        run_manual_pipeline(
            config={"strategy": {"review": {"enabled": True}}, "render": {"enabled": False}},
            artifacts_dir=artifacts_dir,
            output_video=str(root / "out.mp4"),
            manual_xlsx=str(xlsx_path),
            manual_video_dir=str(video_dir),
            manual_labels=[ZH_PAIN],
            manual_variants=1,
            manual_use_asr_llm=True,
            manual_goal=None,
            build_transcript_index_fn=_fake_transcript_index,
            build_manual_edit_plans_fn=fake_build_manual_edit_plans,
        )

    rejected_path = artifacts_dir / "runs" / "out" / "rejected_plans.jsonl"
    assert rejected_path.exists()
    rows = [
        json.loads(line)
        for line in rejected_path.read_text(encoding="utf-8").splitlines()
    ]
    assert [row["attempt_index"] for row in rows] == [1, 2]
    assert [row["error"] for row in rows] == ["bad bridge 1", "bad bridge 2"]


def test_pipeline_does_not_start_extra_selection_batch_after_dedup(tmp_path) -> None:
    root = tmp_path / "manual_no_extra_batch"
    video_dir = root / "videos"
    video_dir.mkdir(parents=True)
    (video_dir / "1.mp4").write_bytes(b"one")
    (video_dir / "2.mp4").write_bytes(b"two")
    xlsx_path = root / "plan.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append([ZH_INDEX, ZH_VIDEO, ZH_PAIN, ZH_SCENE])
    ws.append([1, "1.mp4", "0s-2s", "2s-4s"])
    ws.append([2, "2.mp4", "0s-2s", "2s-4s"])
    wb.save(xlsx_path)
    builder_calls = {"count": 0}

    def duplicate_builder(*, segments, labels, variants, **_kwargs):
        builder_calls["count"] += 1
        pain = next(item for item in segments if item["label"] == labels[0])
        scene = next(
            item
            for item in segments
            if item["label"] == labels[1] and item["src_video"] != pain["src_video"]
        )
        plan = [
            {
                "segment_id": pain["segment_id"],
                "src_video": pain["src_video"],
                "start": pain["start"],
                "end": pain["end"],
                "role": "hook",
            },
            {
                "segment_id": scene["segment_id"],
                "src_video": scene["src_video"],
                "start": scene["start"],
                "end": scene["end"],
                "role": "closing",
            },
        ]
        return [list(plan) for _ in range(variants)]

    with pytest.raises(RuntimeError, match="Only generated 1/2 unique plans"):
        run_manual_pipeline(
            config={"render": {"enabled": False}},
            artifacts_dir=root / "artifacts",
            output_video=str(root / "out.mp4"),
            manual_xlsx=str(xlsx_path),
            manual_video_dir=str(video_dir),
            manual_labels=[ZH_PAIN, ZH_SCENE],
            manual_variants=2,
            manual_use_asr_llm=True,
            manual_goal=None,
            build_transcript_index_fn=_fake_transcript_index,
            build_manual_edit_plans_fn=duplicate_builder,
        )

    assert builder_calls["count"] == 1


def test_run_pipeline_manual_mode_groups_outputs_by_input_folder(monkeypatch, tmp_path) -> None:
    workspace_root = tmp_path / "workspace"
    group_name = "test_brand_manual"
    group_dir = workspace_root / "inputs" / group_name
    group_dir.mkdir(parents=True, exist_ok=True)
    video_dir = group_dir
    (video_dir / "1.mp4").write_bytes(b"a")

    xlsx_path = group_dir / "鍒囩墖鏂规.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append([ZH_INDEX, ZH_VIDEO, ZH_PAIN])
    ws.append([1, "1.mp4", "0s-3s"])
    wb.save(xlsx_path)

    artifacts_dir = tmp_path / "artifacts_manual_grouped"

    config = {
        "artifacts_dir": str(artifacts_dir),
        "render": {"enabled": True},
    }
    captured: dict[str, str] = {}

    monkeypatch.setattr("vcut.core.pipeline.load_config", lambda _: config)
    monkeypatch.setattr("vcut.core.pipeline_paths.workspace_root", lambda: workspace_root)

    def fake_run_manual_pipeline(**kwargs):
        captured["output_video"] = kwargs["output_video"]
        kwargs["artifacts_dir"].mkdir(parents=True, exist_ok=True)
        (kwargs["artifacts_dir"] / "cache").mkdir(parents=True, exist_ok=True)
        (kwargs["artifacts_dir"] / "runs" / "out").mkdir(parents=True, exist_ok=True)
        (kwargs["artifacts_dir"] / "cache" / "manual_segments.json").write_text("[]", encoding="utf-8")
        (kwargs["artifacts_dir"] / "runs" / "out" / "edit_plan.json").write_text("[]", encoding="utf-8")

    monkeypatch.setattr("vcut.core.pipeline.run_manual_pipeline", fake_run_manual_pipeline)

    run_pipeline(
        output_video="artifacts/out.mp4",
        manual_xlsx=str(xlsx_path),
        manual_video_dir=str(video_dir),
        manual_labels=[ZH_PAIN],
        manual_variants=1,
        manual_use_asr_llm=True,
    )

    grouped_dir = artifacts_dir / group_name
    assert grouped_dir.exists()
    assert (grouped_dir / "cache" / "manual_segments.json").exists()
    assert (grouped_dir / "runs" / "out" / "edit_plan.json").exists()
    assert Path(captured["output_video"]) == (grouped_dir / "out.mp4").resolve(strict=False)

