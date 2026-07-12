"""Shared fixtures/helpers for Web domain tests."""

from __future__ import annotations

from vcut.web import context as web_context


def set_web_context(monkeypatch, **changes):
    context = web_context.get_context().with_overrides(**changes)
    monkeypatch.setattr(web_context, "_current_context", context)
    return context


def slice_profile_payload() -> dict:
    return {
        "labels": [
            {
                "name": "痛点描述",
                "intent": "找到痛点片段",
                "positive_criteria": ["有问题描述"],
                "negative_criteria": ["不要产品展示"],
                "boundary_rules": {"start": "从痛点开始", "end": "解决方案前结束"},
                "duration": {"min_seconds": 2, "max_seconds": 8},
                "max_segments": 2,
            }
        ]
    }


__all__ = ["set_web_context", "slice_profile_payload"]
