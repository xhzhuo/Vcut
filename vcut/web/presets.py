"""Small JSON-backed storage shared by editable Web presets."""

from __future__ import annotations

import json
import uuid
from pathlib import Path


class JsonPresetStore:
    """Persist ``id``/``name``/``content`` records without changing their wire shape."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> list[dict]:
        if not self.path.exists():
            return []
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return []
        if not isinstance(payload, list):
            return []
        return [item for item in payload if isinstance(item, dict)]

    def save(self, presets: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(presets, ensure_ascii=False, indent=2), encoding="utf-8")

    def create(self, name: str, content: str) -> dict:
        preset = {"id": uuid.uuid4().hex[:8], "name": name, "content": content}
        presets = self.load()
        presets.append(preset)
        self.save(presets)
        return preset

    def update(self, preset_id: str, *, name: str, content: str) -> dict | None:
        presets = self.load()
        for preset in presets:
            if preset.get("id") == preset_id:
                preset["name"] = name
                preset["content"] = content
                self.save(presets)
                return preset
        return None

    def delete(self, preset_id: str) -> None:
        self.save([preset for preset in self.load() if preset.get("id") != preset_id])


__all__ = ["JsonPresetStore"]
