"""Manual task, progress, and shared error tests."""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path

from tests.web_test_utils import set_web_context
from vcut.web.context import get_context
from vcut.web.errors import public_pipeline_error
from vcut.web import task_progress
from vcut.web.services import manual_tasks
from vcut.web.tasks import AutoSliceTask, Task

def test_refresh_running_tasks_marks_stale_processless_task_failed(monkeypatch) -> None:
    task = Task(
        id="stale",
        brand="brand_a",
        created_at=0,
        status="running",
        stage="starting",
        progress=0,
    )
    monkeypatch.setitem(get_context().manual_tasks, task.id, task)

    try:
        task_progress.refresh_running_tasks(now=task_progress.STALE_STARTING_SECONDS + 1)

        assert task.status == "failed"
        assert task.stage == "interrupted"
        assert task.progress == 0
        assert "重新提交" in task.error
    finally:
        get_context().manual_tasks.pop(task.id, None)

def test_refresh_running_tasks_waits_for_runner_to_finalize_exited_process(monkeypatch) -> None:
    class ExitedProcess:
        returncode = 1

        def poll(self) -> int:
            return self.returncode

    task = Task(
        id="exited",
        brand="brand_a",
        created_at=0,
        status="running",
        stage="starting",
        progress=0,
        process=ExitedProcess(),
    )
    monkeypatch.setitem(get_context().manual_tasks, task.id, task)

    try:
        task_progress.refresh_running_tasks(now=20)

        assert task.status == "running"
        assert task.error == ""
        assert task.process_exit_seen_at == 20

        task_progress.refresh_running_tasks(now=20 + task_progress.STALE_STARTING_SECONDS + 1)

        assert task.status == "failed"
        assert task.error == "生成没有完成，请重新提交"
    finally:
        get_context().manual_tasks.pop(task.id, None)

def test_get_task_refreshes_stale_processless_task(monkeypatch) -> None:
    task = Task(
        id="stale_get",
        brand="brand_a",
        created_at=0,
        status="running",
        stage="starting",
        progress=0,
    )
    monkeypatch.setitem(get_context().manual_tasks, task.id, task)
    monkeypatch.setattr(task_progress.time, "time", lambda: task_progress.STALE_STARTING_SECONDS + 1)

    try:
        result = asyncio.run(manual_tasks.get_task(task.id, current_user="test"))

        assert result["status"] == "failed"
        assert result["stage"] == "interrupted"
        assert result["progress"] == 0
    finally:
        get_context().manual_tasks.pop(task.id, None)

def test_refresh_running_tasks_reconciles_auto_slice_registry() -> None:
    task = AutoSliceTask(
        id="stale_auto",
        brand="brand_a",
        created_at=0,
        status="running",
        stage="starting",
    )
    get_context().auto_slice_tasks[task.id] = task
    try:
        task_progress.refresh_running_tasks(now=task_progress.STALE_STARTING_SECONDS + 1)
        assert task.status == "failed"
        assert task.stage == "interrupted"
        assert task.error == "任务已中断，请重新提交"
    finally:
        get_context().auto_slice_tasks.pop(task.id, None)

def test_abort_running_manual_task_keeps_public_status() -> None:
    task = Task(id="abort_me", brand="brand_a", status="running")
    get_context().manual_tasks[task.id] = task
    try:
        result = asyncio.run(manual_tasks.abort_task(task.id, current_user="test"))
        assert task.abort_worker is not None
        task.abort_worker.join(timeout=2)
        payload = manual_tasks._task_dict(task)
        assert result == {"ok": True, "status": "aborting"}
        assert payload["status"] == "aborted"
        assert payload["stage"] == "aborted"
        assert payload["error"] == "剪辑已中止，后台处理已停止"
        assert task.cancel_event.is_set()
    finally:
        get_context().manual_tasks.pop(task.id, None)


def test_aborted_task_never_exposes_existing_output(tmp_path) -> None:
    output = tmp_path / "brand_a_版本01.mp4"
    output.write_bytes(b"partial-or-stale")
    task = Task(
        id="aborted_output",
        brand="brand_a",
        status="aborted",
        output_file=str(output),
    )

    assert manual_tasks._task_outputs(task) == []


def test_finish_abort_reports_failure_when_process_tree_is_not_verified(monkeypatch) -> None:
    class RunningProcess:
        def poll(self):
            return None

    task = Task(id="abort_failed", brand="brand_a", status="aborting")
    task.process = RunningProcess()
    monkeypatch.setattr(
        manual_tasks,
        "terminate_process_tree",
        lambda *_args, **_kwargs: manual_tasks.TerminationResult(
            False,
            "unverified",
            "access denied",
        ),
    )

    manual_tasks._finish_abort(task)

    assert task.status == "abort_failed"
    assert task.stage == "abort_failed"
    assert "再次中止" in task.error
    assert task.abort_error == "access denied"

def test_public_pipeline_error_hides_technical_details() -> None:
    message = public_pipeline_error("OpenAI API request failed: <urlopen error [WinError 10061]>")

    assert "API" not in message
    assert "KEY" not in message.upper()
    assert "配置" not in message
    assert "维护人员" in message
    assert "智能选片" in message

def test_public_pipeline_error_explains_visual_scan_failure() -> None:
    message = public_pipeline_error("Visual frame API request failed: timed out")

    assert "画面扫描" in message
    assert "智能选片" not in message


def test_public_pipeline_error_explains_unsupported_model() -> None:
    message = public_pipeline_error(
        'Video understanding API error: {"message":"Unsupported model mimo-v2-omni"}'
    )

    assert "模型配置无效" in message
    assert "mimo-v2-omni" in message
    assert "智能选片" not in message


def test_public_pipeline_error_names_failed_visual_segment_and_reason() -> None:
    message = public_pipeline_error(
        "VISUAL_UNDERSTANDING_FAILED: "
        "segment_id=scene-03, failure_type=invalid_response, error=missing fields"
    )

    assert "画面理解失败" in message
    assert "scene-03" in message
    assert "缺少必要内容" in message


def test_public_pipeline_error_explains_goal_normalization_failure() -> None:
    message = public_pipeline_error(
        "GOAL_NORMALIZATION_FAILED: reason_code=invalid_response; detail=bad json"
    )

    assert "剪辑目标解析失败" in message
    assert "没有改用通用目标" in message
    assert "格式不正确" in message

def test_public_pipeline_error_explains_label_shortage() -> None:
    message = public_pipeline_error("No more unique candidates available for label: 结尾")

    assert "标签「结尾」" in message
    assert "素材不足" in message


def test_public_pipeline_error_explains_source_diversity_shortage() -> None:
    message = public_pipeline_error(
        "source_diversity constraint infeasible: each source may supply at most 2 of 4 labels"
    )

    assert "单一来源最多占一半" in message
    assert "补充其他视频素材" in message


def test_public_pipeline_error_explains_standard_source_infeasibility() -> None:
    message = public_pipeline_error(
        "MANUAL_SOURCE_INFEASIBLE: 来源规则不可行：多段任务的所有标签候选只能来自同一个视频"
    )

    assert "来源要求无法满足" in message
    assert "只能来自同一个视频" in message
    assert "补充其他来源素材" in message


def test_public_pipeline_error_explains_render_preflight_failure() -> None:
    message = public_pipeline_error(
        "MANUAL_EDIT_PLAN_INVALID: 渲染计划篡改了片段 p1 的时间范围"
    )

    assert "渲染前检查" in message
    assert "片段 p1" in message
    assert "任务已停止" in message


def test_public_pipeline_error_explains_render_quality_failure() -> None:
    message = public_pipeline_error(
        "RENDER_QUALITY_FAILED: 成片存在过长黑场; 成片存在过长静音"
    )

    assert "技术检查未通过" in message
    assert "过长黑场" in message
    assert "任务已停止" in message


def test_public_pipeline_error_rejects_missing_render_quality_status() -> None:
    message = public_pipeline_error(
        "RENDER_QUALITY_STATUS_MISSING: no passed report"
    )

    assert "缺少完整的成片检查结果" in message
    assert "没有标记为成功" in message


def test_public_pipeline_error_explains_clip_conversion_failure() -> None:
    message = public_pipeline_error(
        "RENDER_FAILED: Failed to normalize clip: conversion failed"
    )

    assert "转换或拼接失败" in message
    assert "没有继续使用" in message
    assert "任务已停止" in message


def test_public_pipeline_error_preserves_selection_rule_detail() -> None:
    message = public_pipeline_error(
        "LLM 选片失败：MANUAL_SELECTION_INVALID: 必需内容未出现：温和"
    )

    assert "选片检查失败" in message
    assert "必需内容未出现：温和" in message


def test_public_pipeline_error_explains_two_failed_selection_attempts() -> None:
    message = public_pipeline_error(
        "LLM 选片失败（共尝试 2 次）：Reviewer rejected both plans"
    )

    assert "首次选片" in message
    assert "一次完整重选" in message
    assert "任务已停止" in message


def test_public_pipeline_error_explains_unapproved_optimizer_result() -> None:
    message = public_pipeline_error("Selection optimizer produced no reviewer-approved plan.")

    assert "仍未达到成片审核标准" in message
    assert "查看选片诊断" in message


def test_manual_task_command_enables_selected_optimizer(monkeypatch, tmp_path) -> None:
    inputs_dir = tmp_path / "inputs"
    artifacts_dir = tmp_path / "artifacts"
    output_dir = tmp_path / "output"
    (inputs_dir / "brand_a").mkdir(parents=True)
    set_web_context(monkeypatch, inputs_dir=inputs_dir)
    set_web_context(monkeypatch, artifacts_dir=artifacts_dir)
    set_web_context(monkeypatch, output_dir=output_dir)
    captured = {}

    def fake_run_logged_process(_task, command, **_kwargs):
        captured["command"] = command
        return 0, []

    monkeypatch.setattr(manual_tasks, "run_logged_process", fake_run_logged_process)
    task = Task(
        id="optimized",
        brand="brand_a",
        created_at=datetime(2026, 7, 19, 15, 43, 22).timestamp(),
        labels=["开头", "结尾"],
        selection_optimizer=True,
        status="running",
    )

    manual_tasks._run_manual_pipeline(task)

    assert "--manual-selection-optimizer" in captured["command"]
    output_index = captured["command"].index("--output-video") + 1
    assert Path(captured["command"][output_index]).name == "brand_a_20260719_154322_版本01.mp4"
    assert manual_tasks._task_dict(task)["selection_optimizer"] is True

def test_select_task_output_dir_falls_back_to_artifacts(monkeypatch, tmp_path) -> None:
    output_dir = tmp_path / "output"
    artifacts_dir = tmp_path / "artifacts"
    set_web_context(monkeypatch, output_dir=output_dir)
    set_web_context(monkeypatch, artifacts_dir=artifacts_dir)
    monkeypatch.setattr(
        manual_tasks,
        "_is_writable_dir",
        lambda path: not str(path).startswith(str(output_dir)),
    )

    selected = manual_tasks._select_task_output_dir("brand_a")

    assert selected == (artifacts_dir / "brand_a" / "outputs").resolve(strict=False)
    assert selected.is_absolute()
    assert selected.exists()

def test_detect_progress_ignores_historical_edit_plan(monkeypatch, tmp_path) -> None:
    artifacts_dir = tmp_path / "artifacts"
    brand_dir = artifacts_dir / "brand_a"
    brand_dir.mkdir(parents=True)
    (brand_dir / "edit_plan_oldtask.json").write_text("[]", encoding="utf-8")
    (brand_dir / "review_oldtask.json").write_text("{}", encoding="utf-8")
    (brand_dir / "rejected_plans.jsonl").write_text('{"status":"rejected"}\n', encoding="utf-8")

    task = Task(
        id="newtask",
        brand="brand_a",
        status="running",
        stage="starting",
        progress=0,
        artifacts_subdir="brand_a",
    )

    set_web_context(monkeypatch, artifacts_dir=artifacts_dir)
    task_progress.detect_manual_progress(task)

    assert task.stage == "starting"
    assert task.progress == 0
    assert (brand_dir / "edit_plan_oldtask.json").exists()
    assert (brand_dir / "review_oldtask.json").exists()
    assert (brand_dir / "rejected_plans.jsonl").exists()

def test_detect_progress_keeps_current_task_edit_plan_at_strategy(monkeypatch, tmp_path) -> None:
    artifacts_dir = tmp_path / "artifacts"
    brand_dir = artifacts_dir / "brand_a"
    brand_dir.mkdir(parents=True)

    task = Task(
        id="newtask",
        brand="brand_a",
        created_at=0,
        status="running",
        stage="starting",
        progress=0,
        artifacts_subdir="brand_a",
    )
    cache_dir = brand_dir / "cache"
    run_dir = brand_dir / "runs" / "newtask"
    cache_dir.mkdir(parents=True)
    run_dir.mkdir(parents=True)
    (cache_dir / "manual_segments.json").write_text("{}", encoding="utf-8")
    (cache_dir / "manual_transcripts.json").write_text("{}", encoding="utf-8")
    (run_dir / "edit_plan.json").write_text("[]", encoding="utf-8")

    set_web_context(monkeypatch, artifacts_dir=artifacts_dir)
    task_progress.detect_manual_progress(task)

    assert task.stage == "strategy"
    assert task.progress == 80


def test_detect_progress_tracks_visual_understanding_items(monkeypatch, tmp_path) -> None:
    artifacts_dir = tmp_path / "artifacts"
    cache_dir = artifacts_dir / "brand_a" / "cache"
    cache_dir.mkdir(parents=True)
    (cache_dir / "manual_transcripts.json").write_text("{}", encoding="utf-8")
    (cache_dir / "manual_visual_progress.json").write_text(
        '{"status":"running","current":5,"total":20,"segment_id":"scene-05"}',
        encoding="utf-8",
    )
    task = Task(
        id="newtask",
        brand="brand_a",
        created_at=0,
        status="running",
        stage="starting",
        progress=0,
        artifacts_subdir="brand_a",
        use_understanding=True,
    )

    set_web_context(monkeypatch, artifacts_dir=artifacts_dir)
    task_progress.detect_manual_progress(task)

    assert task.stage == "visual"
    assert task.progress == 44

def test_detect_progress_tracks_multiple_variant_outputs(monkeypatch, tmp_path) -> None:
    artifacts_dir = tmp_path / "artifacts"
    brand_dir = artifacts_dir / "brand_a"
    output_dir = tmp_path / "output" / "brand_a"
    brand_dir.mkdir(parents=True)
    output_dir.mkdir(parents=True)

    task = Task(
        id="newtask",
        brand="brand_a",
        created_at=0,
        status="running",
        stage="starting",
        progress=0,
        output_file=str(output_dir / "brand_a_20260719_154322_版本01.mp4"),
        artifacts_subdir="brand_a",
        variants=2,
    )
    cache_dir = brand_dir / "cache"
    run_dir = brand_dir / "runs" / "brand_a_20260719_154322_版本01"
    run_dir_002 = brand_dir / "runs" / "brand_a_20260719_154322_版本02"
    cache_dir.mkdir(parents=True)
    run_dir.mkdir(parents=True)
    run_dir_002.mkdir(parents=True)
    (cache_dir / "manual_segments.json").write_text("{}", encoding="utf-8")
    (cache_dir / "manual_transcripts.json").write_text("{}", encoding="utf-8")
    (run_dir / "edit_plan.json").write_text("[]", encoding="utf-8")
    (run_dir_002 / "edit_plan.json").write_text("[]", encoding="utf-8")
    (output_dir / "brand_a_20260719_154322_版本01.mp4").write_bytes(b"out")

    set_web_context(monkeypatch, artifacts_dir=artifacts_dir)
    task_progress.detect_manual_progress(task)

    assert task.status == "running"
    assert task.stage == "render"
    assert task.progress == 87

    (output_dir / "brand_a_20260719_154322_版本02.mp4").write_bytes(b"out")
    task_progress.detect_manual_progress(task)

    assert task.status == "running"
    assert task.stage == "render"
    assert task.progress == 95

    (run_dir / "render_quality.json").write_text(
        '{"status":"passed"}',
        encoding="utf-8",
    )
    (run_dir_002 / "render_quality.json").write_text(
        '{"status":"passed"}',
        encoding="utf-8",
    )
    task_progress.detect_manual_progress(task)

    assert task.status == "done"
    assert task.stage == "complete"
    assert task.progress == 100
    outputs = manual_tasks._task_outputs(task)
    assert [item["index"] for item in outputs] == [1, 2]
    assert [item["name"] for item in outputs] == [
        "brand_a_20260719_154322_版本01.mp4",
        "brand_a_20260719_154322_版本02.mp4",
    ]
    assert outputs[0]["url"] == "/api/tasks/newtask/download/1"
    assert outputs[1]["url"] == "/api/tasks/newtask/download/2"


def test_download_uses_readable_output_filename(monkeypatch, tmp_path) -> None:
    output_path = tmp_path / "brand_a_20260719_154322_版本01.mp4"
    output_path.write_bytes(b"video")
    task = Task(
        id="downloadable",
        brand="brand_a",
        status="done",
        output_file=str(output_path),
    )
    monkeypatch.setitem(get_context().manual_tasks, task.id, task)

    response = asyncio.run(
        manual_tasks.download_task_variant(task.id, 1, current_user="test")
    )

    assert response.filename == output_path.name

def test_cleanup_brand_artifacts_preserves_audit_records(monkeypatch, tmp_path) -> None:
    artifacts_dir = tmp_path / "artifacts"
    brand_dir = artifacts_dir / "brand_a"
    brand_dir.mkdir(parents=True)
    files = [
        "manual_segments.json",
        "manual_transcripts.json",
        "manual_visual.json",
        "edit_plan_oldtask.json",
        "review_oldtask.json",
        "rejected_plans.jsonl",
        "used_plan_signatures.txt",
    ]
    for name in files:
        (brand_dir / name).write_text("historical", encoding="utf-8")

    set_web_context(monkeypatch, artifacts_dir=artifacts_dir)
    manual_tasks._cleanup_brand_artifacts("brand_a")

    for name in files:
        assert (brand_dir / name).exists()
