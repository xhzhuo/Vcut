"""Integration tests for manual xlsx-driven pipeline mode."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from openpyxl import Workbook

from vcut.core.pipeline import run_pipeline
from vcut.core.pipeline_manual import run_manual_pipeline

ZH_INDEX = "\u5e8f\u53f7"
ZH_VIDEO = "\u89c6\u9891"
ZH_PAIN = "\u75db\u70b9"
ZH_SCENE = "\u4f7f\u7528\u573a\u666f"
ZH_BENEFIT = "\u6210\u5206\u529f\u6548"
ZH_CTA = "\u673a\u5236\u53f7\u53ec"


def _fake_transcript_index(**_kwargs) -> dict:
    return {}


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
        for label in labels:
            match = next(segment for segment in segments if segment["label"] == label)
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
        "render": {"enabled": True},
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
    )

    assert called["render"] == 5  # 4 cuts + 1 concat
    assert (artifacts_dir / "cache" / "manual_segments.json").exists()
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
                segment = matches[variant_index % len(matches)]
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
        return {}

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
    )

    assert builder_calls == [2]
    assert len(rendered) == 2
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
    monkeypatch.setattr(
        "vcut.manual.strategy._select_with_llm",
        lambda segments, labels, **kwargs: [
            {"segment_id": s["segment_id"], "label": l, "reason": "ok"}
            for s, l in zip(segments[:len(labels)], labels)
        ],
    )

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
    )

    history_path = artifacts_dir / "cache" / "used_plan_signatures.txt"
    assert history_path.exists()
    assert "1_痛点_001" in history_path.read_text(encoding="utf-8")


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
    ):
        if review_log is not None:
            review_log.append(
                {
                    "status": "rejected",
                    "variant_index": variant_offset,
                    "selected_segment_ids": ["bad"],
                    "edit_plan": [],
                    "review": {"approved": False, "score": 40, "issues": ["bad bridge"]},
                }
            )
        return []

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
    assert "bad bridge" in rejected_path.read_text(encoding="utf-8")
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

