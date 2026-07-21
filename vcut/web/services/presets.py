"""Goal prompt and review-criteria preset domain service."""

from __future__ import annotations

from pathlib import Path

from fastapi import Depends, HTTPException

from vcut.manual.review_defaults import DEFAULT_REVIEW_CRITERIA_ITEMS_ZH
from vcut.web.context import get_context
from vcut.web.dependencies import get_current_user
from vcut.web.paths import brand_dir as _brand_dir, validate_brand_name as _validate_brand_name
from vcut.web.presets import JsonPresetStore

def _load_prompts(brand: str) -> list[dict]:
    return JsonPresetStore(_brand_dir(brand) / "prompts.json").load()


def _save_prompts(brand: str, prompts: list[dict]) -> None:
    JsonPresetStore(_brand_dir(brand) / "prompts.json").save(prompts)


async def list_prompts(brand: str, current_user: str = Depends(get_current_user)):
    brand = _validate_brand_name(brand)
    return _load_prompts(brand)


async def create_prompt(brand: str, body: dict, current_user: str = Depends(get_current_user)):
    brand = _validate_brand_name(brand)
    name = body.get("name", "").strip()
    content = body.get("content", "").strip()
    if not name or not content:
        raise HTTPException(status_code=400, detail="名称和内容不能为空")
    return JsonPresetStore(_brand_dir(brand) / "prompts.json").create(name, content)


async def update_prompt(brand: str, pid: str, body: dict, current_user: str = Depends(get_current_user)):
    brand = _validate_brand_name(brand)
    store = JsonPresetStore(_brand_dir(brand) / "prompts.json")
    current = next((item for item in store.load() if item.get("id") == pid), None)
    if current is not None:
        name = str(body.get("name", current.get("name", ""))).strip()
        content = str(body.get("content", current.get("content", ""))).strip()
        return store.update(pid, name=name, content=content)
    raise HTTPException(status_code=404, detail="Prompt 不存在")


async def delete_prompt(brand: str, pid: str, current_user: str = Depends(get_current_user)):
    brand = _validate_brand_name(brand)
    JsonPresetStore(_brand_dir(brand) / "prompts.json").delete(pid)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Review criteria presets
# ---------------------------------------------------------------------------
def _review_criteria_path() -> Path:
    return get_context().inputs_dir / "review_criteria.json"


def _load_global_review_criteria_presets() -> list[dict]:
    return JsonPresetStore(_review_criteria_path()).load()


def _save_global_review_criteria_presets(presets: list[dict]) -> None:
    JsonPresetStore(_review_criteria_path()).save(presets)


def _review_criteria_response() -> list[dict]:
    return [
        {
            "id": "__default__",
            "name": "默认 Review 标准",
            "content": DEFAULT_REVIEW_CRITERIA_ITEMS_ZH,
            "readonly": True,
        }
    ] + _load_global_review_criteria_presets()


async def default_review_criteria(current_user: str = Depends(get_current_user)):
    return {"criteria": DEFAULT_REVIEW_CRITERIA_ITEMS_ZH}


async def list_global_review_criteria(current_user: str = Depends(get_current_user)):
    return _review_criteria_response()


async def create_review_criteria(body: dict, current_user: str = Depends(get_current_user)):
    name = str(body.get("name", "")).strip()
    content = str(body.get("content", "")).strip()
    if not name or not content:
        raise HTTPException(status_code=400, detail="名称和内容不能为空")
    return JsonPresetStore(_review_criteria_path()).create(name, content)


async def update_review_criteria(pid: str, body: dict, current_user: str = Depends(get_current_user)):
    if pid == "__default__":
        raise HTTPException(status_code=400, detail="默认 Review 标准不能修改")
    store = JsonPresetStore(_review_criteria_path())
    current = next((item for item in store.load() if item.get("id") == pid), None)
    if current is not None:
        name = str(body.get("name", current.get("name", ""))).strip()
        content = str(body.get("content", current.get("content", ""))).strip()
        if not name or not content:
            raise HTTPException(status_code=400, detail="名称和内容不能为空")
        return store.update(pid, name=name, content=content)
    raise HTTPException(status_code=404, detail="Review 标准不存在")


async def delete_review_criteria(pid: str, current_user: str = Depends(get_current_user)):
    if pid == "__default__":
        raise HTTPException(status_code=400, detail="默认 Review 标准不能删除")
    JsonPresetStore(_review_criteria_path()).delete(pid)
    return {"ok": True}


async def list_brand_review_criteria(brand: str, current_user: str = Depends(get_current_user)):
    _validate_brand_name(brand)
    return _review_criteria_response()

