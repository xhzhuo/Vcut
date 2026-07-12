"""Rendered output domain tests."""

from __future__ import annotations

import asyncio

from tests.web_test_utils import set_web_context
from vcut.web.services import outputs

def test_find_edit_plan_does_not_fallback_to_latest_unrelated_plan(monkeypatch, tmp_path) -> None:
    artifacts_dir = tmp_path / "artifacts"
    brand_dir = artifacts_dir / "brand_a"
    brand_dir.mkdir(parents=True)
    (brand_dir / "edit_plan_other.json").write_text('[{"segment_id":"wrong"}]', encoding="utf-8")

    set_web_context(monkeypatch, artifacts_dir=artifacts_dir)

    assert outputs._find_edit_plan_for_video("brand_a", "renamed.mp4") is None

def test_rename_output_renames_matching_edit_plan(monkeypatch, tmp_path) -> None:
    output_dir = tmp_path / "output"
    artifacts_dir = tmp_path / "artifacts"
    brand_output = output_dir / "brand_a"
    brand_artifacts = artifacts_dir / "brand_a"
    brand_output.mkdir(parents=True)
    brand_artifacts.mkdir(parents=True)
    (brand_output / "old.mp4").write_bytes(b"video")
    (brand_artifacts / "runs" / "old").mkdir(parents=True)
    (brand_artifacts / "runs" / "old" / "edit_plan.json").write_text("[]", encoding="utf-8")

    set_web_context(monkeypatch, output_dir=output_dir)
    set_web_context(monkeypatch, artifacts_dir=artifacts_dir)

    result = asyncio.run(
        outputs.rename_output(
            "brand_a",
            "old.mp4",
            {"name": "new.mp4"},
            current_user="test",
        )
    )

    assert result == {"ok": True, "new_name": "new.mp4"}
    assert (brand_output / "new.mp4").exists()
    assert not (brand_output / "old.mp4").exists()
    assert (brand_artifacts / "runs" / "new" / "edit_plan.json").exists()
    assert not (brand_artifacts / "runs" / "old").exists()

