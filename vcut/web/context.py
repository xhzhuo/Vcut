"""Shared runtime context for the VCut Web application."""

from __future__ import annotations

import os
import secrets
import threading
from dataclasses import dataclass, field, replace
from pathlib import Path

from vcut.web.tasks import AutoSliceTask, Task


@dataclass
class WebContext:
    inputs_dir: Path
    artifacts_dir: Path
    output_dir: Path
    auth_user: str = ""
    auth_password: str = ""
    secret_key: str = field(default_factory=lambda: secrets.token_hex(32))
    manual_tasks: dict[str, Task] = field(default_factory=dict)
    auto_slice_tasks: dict[str, AutoSliceTask] = field(default_factory=dict)
    task_lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def auth_enabled(self) -> bool:
        return bool(self.auth_user)

    @classmethod
    def from_environment(cls) -> "WebContext":
        root = Path(__file__).resolve().parents[2]
        return cls(
            inputs_dir=Path(os.getenv("VCUT_INPUTS_DIR", str(root / "inputs"))),
            artifacts_dir=Path(os.getenv("VCUT_ARTIFACTS_DIR", str(root / "artifacts"))),
            output_dir=Path(os.getenv("VCUT_OUTPUT_DIR", str(root / "output"))),
            auth_user=os.getenv("VCUT_AUTH_USER", "").strip(),
            auth_password=os.getenv("VCUT_AUTH_PASSWORD", "").strip(),
            secret_key=os.getenv("VCUT_SECRET_KEY", "").strip() or secrets.token_hex(32),
        )

    def with_overrides(self, **changes: object) -> "WebContext":
        """Return a shallow replacement while preserving task registries by default."""
        return replace(self, **changes)


_current_context = WebContext.from_environment()


def get_context() -> WebContext:
    return _current_context


def set_context(context: WebContext) -> None:
    global _current_context
    _current_context = context


__all__ = ["WebContext", "get_context", "set_context"]
