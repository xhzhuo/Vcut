"""Tests for shared Web runtime context, paths, and public errors."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import HTTPException

from vcut.web.context import WebContext
from vcut.web.errors import public_pipeline_error
from vcut.web.paths import (
    artifact_cache_dir,
    auto_slice_xlsx_path,
    brand_dir,
    output_search_dirs,
    validate_upload_filename,
)


def _context(tmp_path: Path) -> WebContext:
    return WebContext(
        inputs_dir=tmp_path / "inputs",
        artifacts_dir=tmp_path / "artifacts",
        output_dir=tmp_path / "output",
    )


def test_context_override_preserves_task_registries(tmp_path) -> None:
    context = _context(tmp_path)
    replaced = context.with_overrides(inputs_dir=tmp_path / "new-inputs")

    assert replaced.inputs_dir == tmp_path / "new-inputs"
    assert replaced.manual_tasks is context.manual_tasks
    assert replaced.auto_slice_tasks is context.auto_slice_tasks
    assert replaced.task_lock is context.task_lock


def test_paths_resolve_from_explicit_context(tmp_path) -> None:
    context = _context(tmp_path)

    assert brand_dir("brand_a", context) == tmp_path / "inputs" / "brand_a"
    assert artifact_cache_dir("brand_a", context) == tmp_path / "artifacts" / "brand_a" / "cache"
    assert auto_slice_xlsx_path("brand_a", context).name == "切片方案.auto.xlsx"
    assert output_search_dirs("brand_a", context) == [
        tmp_path / "output" / "brand_a",
        tmp_path / "artifacts" / "brand_a" / "outputs",
        tmp_path / "artifacts" / "brand_a",
    ]


def test_upload_validation_keeps_existing_chinese_error() -> None:
    with pytest.raises(HTTPException) as exc:
        validate_upload_filename("plan.xlsx")

    assert exc.value.status_code == 400
    assert exc.value.detail == "切片方案文件必须命名为 切片方案.xlsx 或 切片方案.auto.xlsx"


def test_public_pipeline_error_keeps_existing_classification() -> None:
    assert public_pipeline_error("Visual frame API request failed: timeout").startswith("画面扫描")
    assert "标签「结尾」" in public_pipeline_error("No more segments found for label: 结尾")
