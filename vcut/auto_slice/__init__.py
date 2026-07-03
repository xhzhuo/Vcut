"""Automatic slicing helpers for generating manual-compatible xlsx plans."""

from vcut.auto_slice.pipeline import run_auto_slice_pipeline
from vcut.auto_slice.profile import DEFAULT_SLICE_PROFILE, normalize_slice_profile

__all__ = [
    "DEFAULT_SLICE_PROFILE",
    "normalize_slice_profile",
    "run_auto_slice_pipeline",
]
