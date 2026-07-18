"""Manual task, progress, and shared error tests."""

from __future__ import annotations

import asyncio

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
        payload = manual_tasks._task_dict(task)
        assert result == {"ok": True, "status": "aborted"}
        assert payload["status"] == "aborted"
        assert payload["stage"] == "aborted"
        assert payload["error"] == "用户中止"
    finally:
        get_context().manual_tasks.pop(task.id, None)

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
        labels=["开头", "结尾"],
        selection_optimizer=True,
        status="running",
    )

    manual_tasks._run_manual_pipeline(task)

    assert "--manual-selection-optimizer" in captured["command"]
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
        output_file=str(output_dir / "newtask.mp4"),
        artifacts_subdir="brand_a",
        variants=2,
    )
    cache_dir = brand_dir / "cache"
    run_dir = brand_dir / "runs" / "newtask"
    run_dir_002 = brand_dir / "runs" / "newtask_002"
    cache_dir.mkdir(parents=True)
    run_dir.mkdir(parents=True)
    run_dir_002.mkdir(parents=True)
    (cache_dir / "manual_segments.json").write_text("{}", encoding="utf-8")
    (cache_dir / "manual_transcripts.json").write_text("{}", encoding="utf-8")
    (run_dir / "edit_plan.json").write_text("[]", encoding="utf-8")
    (run_dir_002 / "edit_plan.json").write_text("[]", encoding="utf-8")
    (output_dir / "newtask.mp4").write_bytes(b"out")

    set_web_context(monkeypatch, artifacts_dir=artifacts_dir)
    task_progress.detect_manual_progress(task)

    assert task.status == "running"
    assert task.stage == "render"
    assert task.progress == 87

    (output_dir / "newtask_002.mp4").write_bytes(b"out")
    task_progress.detect_manual_progress(task)

    assert task.status == "done"
    assert task.stage == "complete"
    assert task.progress == 100
    outputs = manual_tasks._task_outputs(task)
    assert [item["index"] for item in outputs] == [1, 2]
    assert outputs[0]["url"] == "/api/tasks/newtask/download/1"
    assert outputs[1]["url"] == "/api/tasks/newtask/download/2"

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
