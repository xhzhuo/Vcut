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
    if "unsupported model" in lower:
        model_match = re.search(r"Unsupported model\s+([\w.\-]+)", raw, re.I)
        model = model_match.group(1) if model_match else "当前模型"
        return f"模型配置无效：接口不支持「{model}」。请更新模型配置后重新生成。"
    if "manual_source_infeasible" in lower:
        if "严格来源唯一" in raw:
            return "来源要求无法满足：现有素材不能为每个标签分配不同的视频来源。请补充其他来源素材后重试。"
        return "来源要求无法满足：多段任务的候选素材只能来自同一个视频。请补充其他来源素材后重试。"
    if "manual_edit_plan_invalid" in lower:
        detail_match = re.search(r"MANUAL_EDIT_PLAN_INVALID:\s*([^\n\r]+)", raw, re.I)
        detail = detail_match.group(1).strip()[:72] if detail_match else "选片结果已发生变化"
        return f"渲染前检查失败：{detail}。任务已停止。"
    if "manual_selection_invalid" in lower:
        detail_match = re.search(r"MANUAL_SELECTION_INVALID:\s*([^\n\r]+)", raw, re.I)
        detail = detail_match.group(1).strip()[:72] if detail_match else "选片结果不符合规则"
        return f"选片检查失败：{detail}。请调整素材后重试。"
    if "visual_understanding_failed" in lower:
        segment_ids = re.findall(r"segment_id=([^,;\n\r]+)", raw, re.I)
        shown_ids = [segment_id.strip()[:24] for segment_id in segment_ids[:3]]
        segment_text = "、".join(shown_ids) or "未知片段"
        if len(segment_ids) > 3:
            segment_text += f"等 {len(segment_ids)} 个片段"
        if "failure_type=invalid_segment" in lower:
            reason = "素材路径或时间范围不完整"
        elif "failure_type=clip_extraction" in lower:
            reason = "对应素材无法读取或截取"
        elif "failure_type=missing_credential" in lower:
            reason = "画面理解所需的访问凭证未设置"
        elif "failure_type=invalid_response" in lower:
            reason = "画面分析结果缺少必要内容或格式不正确"
        elif "failure_type=service_request" in lower:
            reason = "画面理解服务请求失败"
        else:
            reason = "画面分析过程中发生异常"
        return f"画面理解失败（片段：{segment_text}）：{reason}。请修正后重新生成。"
    if "goal_normalization_failed" in lower:
        reason_match = re.search(r"reason_code=([^;\n\r]+)", raw, re.I)
        reason_code = reason_match.group(1).strip().lower() if reason_match else "unknown"
        if reason_code == "missing_credential":
            reason = "目标理解所需的访问凭证未设置"
        elif reason_code == "invalid_response":
            reason = "模型返回的目标分析内容不完整或格式不正确"
        elif reason_code == "service_request":
            reason = "目标理解服务请求失败"
        else:
            reason = "目标分析过程中发生异常"
        return f"剪辑目标解析失败：{reason}。系统没有改用通用目标，请修正后重新生成。"
    if "video understanding api key missing" in lower or "visual frame api key missing" in lower:
        return "画面扫描没有完成：视觉理解 API Key 未配置。请检查 .env 后重试。"
    if "visual frame api" in lower or "visual scan" in lower:
        return "画面扫描暂时没有完成。请稍后重试；如果多次失败，请检查视觉模型接口或联系维护人员。"
    if "render_quality_failed" in lower:
        detail_match = re.search(r"RENDER_QUALITY_FAILED:\s*([^\n\r]+)", raw, re.I)
        detail = detail_match.group(1).strip()[:96] if detail_match else "成片没有通过技术检查"
        return f"视频已经生成，但技术检查未通过：{detail}。任务已停止，请查看成片检查记录。"
    if "render_quality_status_missing" in lower:
        return "视频生成流程结束，但缺少完整的成片检查结果。任务没有标记为成功，请查看成片检查记录。"
    if "render_failed" in lower:
        return "视频片段转换或拼接失败。任务已停止，没有继续使用转换失败的原片段。请检查素材和渲染记录。"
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
    if "llm 选片失败" in lower and "共尝试 2 次" in raw:
        return "首次选片和一次完整重选都没有通过检查。任务已停止，请根据失败原因调整素材或目标后重试。"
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
