"""HTTP contract tests for typed Web request models."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from vcut.web.app import app
from vcut.web.context import WebContext, get_context, set_context
from vcut.web.schemas import TaskCreateRequest


@pytest.fixture
def web_client(tmp_path):
    previous = get_context()
    context = WebContext(
        inputs_dir=tmp_path / "inputs",
        artifacts_dir=tmp_path / "artifacts",
        output_dir=tmp_path / "output",
    )
    set_context(context)
    try:
        yield TestClient(app), context
    finally:
        set_context(previous)


def test_typed_brand_request_ignores_unknown_fields(web_client) -> None:
    client, context = web_client
    response = client.post("/api/brands", json={"name": "brand_a", "ignored": "value"})

    assert response.status_code == 200
    assert response.json() == {"name": "brand_a"}
    assert (context.inputs_dir / "brand_a").is_dir()


def test_missing_and_invalid_task_fields_keep_400_errors(web_client) -> None:
    client, _ = web_client

    missing = client.post("/api/tasks", json={})
    bad_variants = client.post("/api/tasks", json={"brand": "a", "labels": ["hook"], "variants": "many"})
    bad_labels = client.post("/api/tasks", json={"brand": "a", "labels": "hook"})

    assert missing.status_code == 400
    assert missing.json() == {"detail": "品牌名称 不能为空"}
    assert bad_variants.status_code == 400
    assert bad_variants.json() == {"detail": "生成版本数量必须是数字"}
    assert bad_labels.status_code == 400
    assert bad_labels.json() == {"detail": "缺少 labels 参数"}


def test_preset_model_preserves_wire_and_file_shape(web_client) -> None:
    client, context = web_client
    (context.inputs_dir / "brand_a").mkdir(parents=True)

    response = client.post(
        "/api/brands/brand_a/prompts",
        json={"name": "目标", "content": "生成广告混剪", "ignored": 1},
    )

    assert response.status_code == 200
    assert set(response.json()) == {"id", "name", "content"}
    stored = json.loads((context.inputs_dir / "brand_a" / "prompts.json").read_text(encoding="utf-8"))
    assert stored == [response.json()]


def test_invalid_typed_payloads_use_compatible_400_shape(web_client) -> None:
    client, _ = web_client

    no_body = client.post("/api/brands")
    bad_segments = client.put("/api/brands/a/auto-slice/result", json={"segments": "bad"})
    empty_preset = client.post("/api/review/criteria", json={})
    bad_feedback = client.post("/api/brands/a/outputs/a.mp4/feedback", json={"tags": "bad"})

    assert no_body.status_code == 400
    assert set(no_body.json()) == {"detail"}
    assert bad_segments.status_code == 400
    assert bad_segments.json() == {"detail": "自动切片结果不能为空"}
    assert empty_preset.status_code == 400
    assert empty_preset.json() == {"detail": "名称和内容不能为空"}
    assert bad_feedback.status_code == 400
    assert bad_feedback.json() == {"detail": "反馈内容格式不正确"}


def test_openapi_exposes_typed_payloads(web_client) -> None:
    client, _ = web_client
    schema = client.get("/openapi.json").json()

    task_schema = schema["paths"]["/api/tasks"]["post"]["requestBody"]["content"]["application/json"]["schema"]
    preset_schema = schema["paths"]["/api/review/criteria"]["post"]["requestBody"]["content"]["application/json"]["schema"]
    assert task_schema["$ref"].endswith("/TaskCreateRequest")
    assert preset_schema["$ref"].endswith("/PresetCreateRequest")
    task_model = schema["components"]["schemas"]["TaskCreateRequest"]
    assert task_model["properties"]["selection_optimizer"]["default"] is False


def test_task_request_accepts_selection_optimizer() -> None:
    body = TaskCreateRequest(selection_optimizer=True)

    assert body.selection_optimizer is True
