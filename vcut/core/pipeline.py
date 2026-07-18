"""Top-level pipeline entrypoint for manual and auto-slice modes."""

from __future__ import annotations

from pathlib import Path

from vcut.auto_slice.pipeline import run_auto_slice_pipeline
from vcut.core.config import load_config
from vcut.core.pipeline_manual import run_manual_pipeline
from vcut.core.pipeline_paths import (
    infer_group_from_source_paths,
    resolve_grouped_artifacts_dir,
    resolve_output_video_path,
)


def run_pipeline(
    output_video: str | None = None,
    config_path: str | None = None,
    goal: str | None = None,
    manual_xlsx: str | None = None,
    manual_video_dir: str | None = None,
    manual_labels: list[str] | None = None,
    manual_variants: int = 1,
    manual_use_asr_llm: bool = False,
    manual_use_understanding: bool = False,
    manual_goal: str | None = None,
    manual_unique_src_video: bool = False,
    manual_review_criteria: str | None = None,
    manual_selection_optimizer: bool = False,
    group_name: str | None = None,
    auto_slice_dir: str | None = None,
    slice_profile: str | None = None,
    auto_slice_output: str | None = None,
) -> None:
    """Run manual render mode or auto-slice xlsx generation mode."""
    config = load_config(config_path)
    base_artifacts_dir = Path(config["artifacts_dir"]).resolve(strict=False)

    if auto_slice_dir:
        if not slice_profile:
            raise ValueError("Auto-slice mode requires --slice-profile parameter.")
        if not auto_slice_output:
            raise ValueError("Auto-slice mode requires --auto-slice-output parameter.")
        auto_group = group_name or infer_group_from_source_paths([auto_slice_dir])
        grouped_artifacts_dir = resolve_grouped_artifacts_dir(base_artifacts_dir, auto_group)
        run_auto_slice_pipeline(
            config=config,
            video_dir=auto_slice_dir,
            profile_path=slice_profile,
            output_xlsx=auto_slice_output,
            artifacts_dir=grouped_artifacts_dir / "auto_slice",
        )
        return

    if manual_review_criteria and manual_review_criteria.strip():
        review_config = config.setdefault("strategy", {}).setdefault("review", {})
        review_config["criteria"] = manual_review_criteria.strip()
    if manual_selection_optimizer:
        optimizer_config = config.setdefault("strategy", {}).setdefault("selection_optimizer", {})
        optimizer_config["enabled"] = True

    if not manual_xlsx:
        raise ValueError("Manual mode requires --manual-xlsx parameter.")
    if not output_video:
        raise ValueError("Manual mode requires --output-video parameter.")

    labels = [str(label).strip() for label in (manual_labels or []) if str(label).strip()]
    video_dir = manual_video_dir or str(Path(manual_xlsx).resolve().parent)
    if not group_name:
        group_name = infer_group_from_source_paths([manual_xlsx, video_dir])
    artifacts_dir = resolve_grouped_artifacts_dir(base_artifacts_dir, group_name)
    resolved_output_video = resolve_output_video_path(
        output_video,
        base_artifacts_dir=base_artifacts_dir,
        grouped_artifacts_dir=artifacts_dir,
    )
    run_manual_pipeline(
        config=config,
        artifacts_dir=artifacts_dir,
        output_video=resolved_output_video,
        manual_xlsx=manual_xlsx,
        manual_video_dir=video_dir,
        manual_labels=labels,
        manual_variants=manual_variants,
        manual_use_asr_llm=manual_use_asr_llm,
        manual_use_understanding=manual_use_understanding,
        manual_goal=manual_goal or goal,
        manual_unique_src_video=manual_unique_src_video,
    )


__all__ = [
    "load_config",
    "run_pipeline",
]
