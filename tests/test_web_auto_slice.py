"""Automatic slicing Web service tests."""

from __future__ import annotations

import asyncio

import pytest
from fastapi import HTTPException

from tests.web_test_utils import set_web_context, slice_profile_payload
from vcut.web.app import WEB_DIR
from vcut.web.context import get_context
from vcut.web.services import auto_slice

def test_default_slice_profile_has_one_backend_source(monkeypatch, tmp_path) -> None:
    inputs_dir = tmp_path / "inputs"
    (inputs_dir / "brand_a").mkdir(parents=True)
    set_web_context(monkeypatch, inputs_dir=inputs_dir)
    auto_slice._write_brand_slice_profile("brand_a", slice_profile_payload())

    defaults = asyncio.run(auto_slice.get_slice_profile("brand_a", defaults=True, current_user="test"))
    custom = asyncio.run(auto_slice.get_slice_profile("brand_a", defaults=False, current_user="test"))

    assert [label["name"] for label in defaults["labels"]] == ["痛点描述", "产品展示", "结尾 CTA"]
    assert len(custom["labels"]) == 1
    static_dir = WEB_DIR / "static"
    scripts = "\n".join(path.read_text(encoding="utf-8") for path in static_dir.glob("*.js"))
    assert "DEFAULT_SLICE_LABELS" not in scripts
    assert "?defaults=true" in scripts

def test_auto_slice_profile_result_and_confirm(monkeypatch, tmp_path) -> None:
    inputs_dir = tmp_path / "inputs"
    artifacts_dir = tmp_path / "artifacts"
    output_dir = tmp_path / "output"
    brand_dir = inputs_dir / "brand_a"
    brand_dir.mkdir(parents=True)
    (brand_dir / "1.mp4").write_bytes(b"video")
    set_web_context(monkeypatch, inputs_dir=inputs_dir)
    set_web_context(monkeypatch, artifacts_dir=artifacts_dir)
    set_web_context(monkeypatch, output_dir=output_dir)

    saved_profile = asyncio.run(auto_slice.save_slice_profile("brand_a", slice_profile_payload(), current_user="test"))
    assert saved_profile["labels"][0]["name"] == "痛点描述"
    assert "max_segments" not in saved_profile["labels"][0]
    assert (brand_dir / "slice_profile.json").exists()

    result = asyncio.run(
        auto_slice.save_auto_slice_result(
            "brand_a",
            {
                "segments": [
                    {
                        "video_file": "1.mp4",
                        "label": "痛点描述",
                        "start": 1.0,
                        "end": 4.0,
                        "confidence": 0.9,
                        "reason": "matched",
                    }
                ]
            },
            current_user="test",
        )
    )
    assert result["segments"][0]["label"] == "痛点描述"
    assert (brand_dir / "切片方案.auto.xlsx").exists()

    confirmed = asyncio.run(auto_slice.confirm_auto_slice_result("brand_a", {}, current_user="test"))
    assert confirmed == {"ok": True, "filename": "切片方案.xlsx"}
    assert (brand_dir / "切片方案.xlsx").exists()

    with pytest.raises(HTTPException) as exc:
        asyncio.run(auto_slice.confirm_auto_slice_result("brand_a", {}, current_user="test"))
    assert exc.value.status_code == 409

    overwritten = asyncio.run(auto_slice.confirm_auto_slice_result("brand_a", {"overwrite": True}, current_user="test"))
    assert overwritten["ok"] is True

def test_create_auto_slice_task_uses_independent_runner(monkeypatch, tmp_path) -> None:
    inputs_dir = tmp_path / "inputs"
    artifacts_dir = tmp_path / "artifacts"
    brand_dir = inputs_dir / "brand_a"
    brand_dir.mkdir(parents=True)
    (brand_dir / "1.mp4").write_bytes(b"video")
    set_web_context(monkeypatch, inputs_dir=inputs_dir)
    set_web_context(monkeypatch, artifacts_dir=artifacts_dir)
    set_web_context(monkeypatch, output_dir=tmp_path / "output")
    auto_slice._write_brand_slice_profile("brand_a", slice_profile_payload())

    class InstantThread:
        def __init__(self, target, args=(), daemon=False):
            self.target = target
            self.args = args

        def start(self):
            self.target(*self.args)

    def fake_runner(task):
        artifact_dir = auto_slice._auto_slice_artifact_dir(task.brand)
        artifact_dir.mkdir(parents=True, exist_ok=True)
        (artifact_dir / "refined_segments.json").write_text("[]", encoding="utf-8")
        (artifact_dir / "切片方案.auto.xlsx").write_bytes(b"xlsx")
        (brand_dir / "切片方案.auto.xlsx").write_bytes(b"xlsx")
        task.status = "done"
        task.stage = "complete"
        task.progress = 100

    monkeypatch.setattr(auto_slice.threading, "Thread", InstantThread)
    monkeypatch.setattr(auto_slice, "_run_auto_slice_task", fake_runner)
    get_context().auto_slice_tasks.clear()

    created = asyncio.run(auto_slice.create_auto_slice_task("brand_a", current_user="test"))
    task = asyncio.run(auto_slice.get_auto_slice_task(created["id"], current_user="test"))

    assert created["status"] == "running"
    assert task["status"] == "done"
    assert task["progress"] == 100
