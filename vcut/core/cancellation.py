"""Cooperative cancellation checks shared by pipeline stages."""

from __future__ import annotations

import os
from pathlib import Path


CANCEL_FILE_ENV = "VCUT_CANCEL_FILE"


class PipelineCancelled(RuntimeError):
    """Raised when the Web task has requested pipeline cancellation."""


def raise_if_cancelled() -> None:
    marker = os.getenv(CANCEL_FILE_ENV, "").strip()
    if marker and Path(marker).is_file():
        raise PipelineCancelled("TASK_CANCELLED: cancellation requested")


__all__ = ["CANCEL_FILE_ENV", "PipelineCancelled", "raise_if_cancelled"]
