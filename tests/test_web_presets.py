"""Prompt and review-criteria preset tests."""

from __future__ import annotations

import asyncio

from fastapi.testclient import TestClient

from tests.web_test_utils import set_web_context
from vcut.manual.review_defaults import DEFAULT_REVIEW_CRITERIA_ITEMS_ZH
from vcut.web.app import app
from vcut.web.services import presets

def test_default_review_criteria_api_returns_chinese_default() -> None:
    result = asyncio.run(presets.default_review_criteria(current_user="test"))

    assert result["criteria"] == DEFAULT_REVIEW_CRITERIA_ITEMS_ZH
    assert "相邻片段在台词" in result["criteria"]
    assert "你是短视频剪辑方案" not in result["criteria"]

def test_global_review_criteria_presets(monkeypatch, tmp_path) -> None:
    set_web_context(monkeypatch, inputs_dir=tmp_path / "inputs")

    items = asyncio.run(presets.list_global_review_criteria(current_user="test"))
    assert items[0]["id"] == "__default__"
    assert items[0]["content"] == DEFAULT_REVIEW_CRITERIA_ITEMS_ZH

    created = asyncio.run(
        presets.create_review_criteria(
            {"name": "严格结尾审核", "content": "结尾必须自然收束。"},
            current_user="test",
        )
    )
    assert created["name"] == "严格结尾审核"

    updated = asyncio.run(
        presets.update_review_criteria(
            created["id"],
            {"name": "严格结尾审核", "content": "结尾必须自然收束，且不能突然换人物。"},
            current_user="test",
        )
    )
    assert "不能突然换人物" in updated["content"]

    asyncio.run(presets.delete_review_criteria(created["id"], current_user="test"))
    items = asyncio.run(presets.list_global_review_criteria(current_user="test"))
    assert [item["id"] for item in items] == ["__default__"]

def test_global_review_criteria_http_route(monkeypatch, tmp_path) -> None:
    set_web_context(monkeypatch, auth_user="")
    set_web_context(monkeypatch, inputs_dir=tmp_path / "inputs")

    client = TestClient(app)
    response = client.get("/api/review/criteria")

    assert response.status_code == 200
    assert response.json()[0]["id"] == "__default__"

def test_prompt_presets_keep_existing_wire_and_file_shape(monkeypatch, tmp_path) -> None:
    inputs_dir = tmp_path / "inputs"
    (inputs_dir / "brand_a").mkdir(parents=True)
    set_web_context(monkeypatch, inputs_dir=inputs_dir)

    created = asyncio.run(
        presets.create_prompt(
            "brand_a",
            {"name": "春节广告", "content": "生成春节广告混剪"},
            current_user="test",
        )
    )
    assert set(created) == {"id", "name", "content"}

    updated = asyncio.run(
        presets.update_prompt(
            "brand_a",
            created["id"],
            {"content": "生成春节品牌广告混剪"},
            current_user="test",
        )
    )
    assert updated["name"] == "春节广告"
    assert updated["content"] == "生成春节品牌广告混剪"
    assert presets._load_prompts("brand_a") == [updated]

    asyncio.run(presets.delete_prompt("brand_a", created["id"], current_user="test"))
    assert presets._load_prompts("brand_a") == []
