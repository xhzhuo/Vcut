"""Public error classification for Web pipeline tasks."""

from __future__ import annotations

import re
import logging

from vcut.web.paths import auto_slice_artifact_dir

logger = logging.getLogger(__name__)


def public_pipeline_error(raw_error: str) -> str:
    raw = str(raw_error or "").strip()
    lower = raw.lower()
    label_match = re.search(r"No (?:more )?segments? found for label: ([^\n\r]+)", raw, re.I)
    if not label_match:
        label_match = re.search(r"No more unique candidates available for label: ([^\n\r]+)", raw, re.I)
    if label_match:
        label = label_match.group(1).strip().strip("`'\"")
        return f"标签「{label}」可用素材不足。请补充这个标签的素材，或调整标签顺序后重试。"
    if "only generated" in lower and "unique plans" in lower:
        return "这次没有找到足够的合格片段组合。可以减少生成数量，调整标签顺序，或补充更多素材后重试。"
    if "source_diversity constraint infeasible" in lower:
        return "各标签的候选来源过于集中，无法满足单一来源最多占一半的混剪要求。请为来源不足的标签补充其他视频素材后重试。"
    if "selection optimizer produced no reviewer-approved plan" in lower:
        return "候选组合经过修复后仍未达到成片审核标准。请查看选片诊断，或调整标签顺序、剪辑目标和素材后重试。"
    if "video understanding api key missing" in lower or "visual frame api key missing" in lower:
        return "画面扫描没有完成：视觉理解 API Key 未配置。请检查 .env 后重试。"
    if "visual frame api" in lower or "visual scan" in lower:
        return "画面扫描暂时没有完成。请稍后重试；如果多次失败，请检查视觉模型接口或联系维护人员。"
    if any(token in lower for token in ("urlopen error", "connectionrefused", "winerror 10061", "timed out", "timeout", "request failed", "server error")):
        return "智能选片暂时没有完成。请稍后重试；如果多次失败，请联系维护人员。"
    if "unique_src_video" in lower or "different source video" in lower:
        return "可用素材不足以满足不同来源的要求。可以关闭素材不重复要求，或补充更多来源素材后重试。"
    if any(token in lower for token in ("manual xlsx not found", "no label columns found", "missing required column", "no manual segments parsed", "invalid time", "invalid time range")):
        return "切片方案文件内容无法用于生成。请确认切片方案已上传，标签列和时间范围填写完整后重试。"
    if any(token in lower for token in ("manual video dir not found", "source video", "input video does not exist", "no clips to concatenate", "edit plan is empty")):
        return "素材文件无法用于生成。请确认素材文件可以正常打开，并且切片方案中的素材名称与上传文件一致。"
    if any(token in lower for token in ("ffmpeg", "audio extraction", "concatenate", "render")):
        return "视频片段拼接没有完成。请确认素材文件可以正常打开，然后稍后重试。"
    if "llm 选片失败" in lower or "reviewer rejected" in lower:
        return "这次没有选出通过检查的片段组合。可以调整剪辑目标、标签顺序，或补充更匹配的素材后重试。"
    if any(token in lower for token in ("api", "json", "traceback", "exception", "config", "key", "token")):
        return "智能选片暂时没有完成。请稍后重试；如果多次失败，请联系维护人员。"
    return "生成没有完成。请确认素材文件可以正常打开、切片方案文件已上传，然后稍后重试。"


def write_task_error_log(brand: str, raw_error: str) -> None:
    """Preserve the historical auto-slice error.log location for task diagnostics."""
    try:
        error_path = auto_slice_artifact_dir(brand) / "error.log"
        error_path.parent.mkdir(parents=True, exist_ok=True)
        error_path.write_text(str(raw_error or ""), encoding="utf-8")
    except OSError:
        logger.exception("Failed to write task error log")


__all__ = ["public_pipeline_error", "write_task_error_log"]
