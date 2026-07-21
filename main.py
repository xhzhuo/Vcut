"""CLI entrypoint for VCut."""

from __future__ import annotations

import argparse
import logging
import sys

import vcut.core.env  # noqa: F401 — load .env on import
from vcut.core.pipeline import run_pipeline


def build_parser() -> argparse.ArgumentParser:
    """Build command line argument parser."""
    parser = argparse.ArgumentParser(
        prog="vcut",
        description="VCut — manual video editing and automatic slicing.",
    )
    parser.add_argument("--output-video", default=None, help="Path to output video file for manual render mode.")
    parser.add_argument(
        "--config",
        default=None,
        help="Optional path to YAML/JSON config file.",
    )
    parser.add_argument(
        "--goal",
        default=None,
        help="Editing goal text for strategy generation.",
    )
    parser.add_argument(
        "--manual-xlsx",
        default=None,
        help="Path to manual slicing xlsx file.",
    )
    parser.add_argument(
        "--manual-video-dir",
        default=None,
        help="Directory containing source videos referenced by manual xlsx.",
    )
    parser.add_argument(
        "--labels",
        nargs="+",
        default=None,
        help="Label sequence for manual mode, e.g. pain scene benefit cta",
    )
    parser.add_argument(
        "--manual-variants",
        type=int,
        default=1,
        help="How many variants to render in manual mode.",
    )
    parser.add_argument(
        "--manual-use-asr-llm",
        action="store_true",
        help="Enable ASR + LLM selector in manual mode for coherent transcript flow.",
    )
    parser.add_argument(
        "--manual-use-understanding",
        action="store_true",
        help="Enable video understanding (MiMo vision API) for manual mode segments.",
    )
    parser.add_argument(
        "--manual-goal",
        default=None,
        help="Optional goal text for manual ASR+LLM selection.",
    )
    parser.add_argument(
        "--manual-unique-src-video",
        action="store_true",
        help="Require each label to come from a different source video.",
    )
    parser.add_argument(
        "--manual-review-criteria",
        default=None,
        help="Optional custom LLM review criteria for manual edit-plan approval.",
    )
    parser.add_argument(
        "--manual-selection-optimizer",
        action="store_true",
        help="Enable multi-proposal review and repair for manual fixed-label selection.",
    )
    parser.add_argument(
        "--group-name",
        default=None,
        help="Explicit group/brand name for artifacts directory. Overrides auto-inference.",
    )
    parser.add_argument(
        "--auto-slice-dir",
        default=None,
        help="Directory containing source videos for automatic slicing.",
    )
    parser.add_argument(
        "--slice-profile",
        default=None,
        help="Path to slice_profile.json for automatic slicing.",
    )
    parser.add_argument(
        "--auto-slice-output",
        default=None,
        help="Path to generated auto-slice xlsx file.",
    )
    return parser


def main() -> None:
    """Parse args and trigger pipeline."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s — %(message)s",
    )
    parser = build_parser()
    args = parser.parse_args(sys.argv[1:])

    if args.auto_slice_dir:
        missing = [
            name
            for name, value in (
                ("--slice-profile", args.slice_profile),
                ("--auto-slice-output", args.auto_slice_output),
            )
            if not value
        ]
        if missing:
            parser.error("auto-slice mode requires " + ", ".join(missing))
    else:
        missing = [
            name
            for name, value in (
                ("--output-video", args.output_video),
                ("--manual-xlsx", args.manual_xlsx),
                ("--labels", args.labels),
            )
            if not value
        ]
        if missing:
            parser.error("manual mode requires " + ", ".join(missing))

    run_pipeline(
        output_video=args.output_video,
        config_path=args.config,
        goal=args.goal,
        manual_xlsx=args.manual_xlsx,
        manual_video_dir=args.manual_video_dir,
        manual_labels=args.labels,
        manual_variants=args.manual_variants,
        manual_use_asr_llm=args.manual_use_asr_llm,
        manual_use_understanding=args.manual_use_understanding,
        manual_goal=args.manual_goal,
        manual_unique_src_video=args.manual_unique_src_video,
        manual_review_criteria=args.manual_review_criteria,
        manual_selection_optimizer=args.manual_selection_optimizer,
        group_name=args.group_name,
        auto_slice_dir=args.auto_slice_dir,
        slice_profile=args.slice_profile,
        auto_slice_output=args.auto_slice_output,
    )


if __name__ == "__main__":
    main()
