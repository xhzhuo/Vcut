# AGENTS.md

本文件为 Codex (Codex.ai/code) 在本仓库中工作时提供指引。

## 项目控制基线

- `PROJECT_CONTROL.md` 是产品目标、当前事实、正式/实验状态、Prompt、配置、质量、风险、决策和开发方向的唯一项目控制基线。
- 任何改变产品目标、工作流、Prompt、数据协议、配置默认值、CLI/Web 默认行为、制品、质量门、外部依赖、实验状态或路线图的任务，都必须在同一次修改中同步更新 `PROJECT_CONTROL.md`。
- 开发前先给出变更卡：问题与证据、目标、非目标、方案、影响范围、Prompt/配置/API/数据变化、风险、回滚和验收标准。
- 完成后给出完成报告：实际行为变化、修改文件、Prompt/配置/API/数据变化、自动化与真实素材验证、成本/耗时影响、未解决风险、回滚点和文档更新章节。
- 当前事实、正式决策、实验、计划、待决问题和已废弃方案必须明确区分；不得把尚未实现的目标写成当前能力，也不得把实验功能未经证据转为默认。

## 项目概述

VCut 是一个基于 Python 3.11+ 的本地优先广告混剪初稿生成器。当前支持两条互补流程：**auto-slice** 从原始视频生成可人工复核的候选 `切片方案.auto.xlsx`；**manual** 读取人工确认的 `切片方案.xlsx`，通过 ASR、可选视频理解、LLM 选片与审核、FFmpeg 渲染生成成片。提供 CLI 和 Web UI 两种入口，详细产品与架构事实以 `PROJECT_CONTROL.md` 为准。

## 常用命令

```bash
# 安装依赖
python -m pip install -r requirements.txt

# 运行全部测试
python -m pytest -q tests

# 运行单个测试文件
python -m pytest -q tests/test_manual_segments_strategy.py

# 自动切片（只生成待人工复核的 xlsx，不直接成片）
python main.py --auto-slice-dir ./inputs/品牌名 --slice-profile ./inputs/品牌名/slice_profile.json --auto-slice-output ./inputs/品牌名/切片方案.auto.xlsx --group-name 品牌名

# 手动模式运行
python main.py --manual-xlsx plan.xlsx --manual-video-dir ./videos --labels 开头 中间段1 中间段2 结尾 --manual-use-asr-llm --output-video out.mp4

# 手动模式（启用 ASR+LLM 和 unique_src_video）
python main.py --manual-xlsx plan.xlsx --manual-video-dir ./videos --labels "pain scene benefit cta" --manual-use-asr-llm --manual-unique-src-video --output-video out.mp4

# Web 模式（Docker 默认）
uvicorn vcut.web.app:app --host 0.0.0.0 --port 8080
```

## 架构

### 流水线流程

**自动切片** (`vcut/auto_slice/pipeline.py`)：遍历输入视频 → ASR → 镜头检测 → 通用视觉扫描 → 文本/视觉候选合并 → LLM 标签匹配 → 边界精修 → 输出待人工复核的 xlsx。自动切片不直接渲染成片。

**手动模式** (`vcut/core/pipeline_manual.py`)：加载人工确认的 xlsx 片段 → ASR → 可选视频理解 → LLM 选片与审核 → 历史组合去重 → EditPlan → FFmpeg 渲染。确定性非 LLM 选片已移除。

顶层路由在 `vcut/core/pipeline.py` 中根据是否提供 `--auto-slice-dir` 分发到 auto-slice，否则进入 manual 模式。

### 包结构 (`vcut/`)

- `core/` — `pipeline.py`（路由）、`pipeline_manual.py`、`pipeline_paths.py`（分组制品/输出路径）、`config.py`（YAML/JSON 深度合并与统一 API/模型覆盖）、`env.py`
- `auto_slice/` — 视频发现与元数据、ASR 候选、镜头检测、视觉扫描、候选合并、标签匹配、边界精修和 xlsx 输出
- `manual/` — `segments.py`（xlsx 解析）、`asr.py`（缓存 ASR）、`understanding.py`（候选视频理解）、`strategy.py`（标准选片）、`reviewer.py`、`quality.py`；当前工作区另有实验性 `optimizer.py`
- `stages/` — `asr.py`（豆包 Flash）、`strategy.py`（共享 LLM JSON 调用）、`video_edit.py`（FFmpeg 裁剪拼接）
- `io/` — `fingerprint.py`、`ffmpeg_utils.py`、`retry.py`
- `web/` — FastAPI 路由/服务、任务状态、前端页面和静态脚本

### 关键外部服务

- **豆包 Flash API**（字节跳动）— ASR。环境变量：`DOUBAO_ASR_API_KEY`、`DOUBAO_ASR_RESOURCE_ID`、`DOUBAO_ASR_APP_ID`
- **MiMo API**（小米）— 视觉理解（`mimo-v2-omni`）和策略（`mimo-v2.5-pro`）。默认环境变量：`MIMO_API_KEY`
- **FFmpeg** — 内置于 `ffmpeg/bin/`，用于音频提取、关键帧提取和最终渲染

### 配置系统

`vcut/core/config.py` 加载 YAML/JSON 配置，顶层 `apis` 和 `models` 块自动同步到各阶段设置。段级覆盖优先于顶层值。

### 制品结构

每个输入组使用 `artifacts/<group>/`：`cache/` 保存 manual ASR、视觉和片段缓存，`auto_slice/` 保存自动切片中间结果，`runs/<output_stem>/` 保存单次成片的 `edit_plan.json`、`review.json`、拒绝记录和实验优化轨迹。

### 缓存

ASR、视觉理解和自动切片视觉扫描使用来源指纹、时间范围和相关配置复用缓存；实现主要位于 `vcut/io/fingerprint.py` 及各阶段模块。

### Docker 部署

Dockerfile 基于 `python:3.11-slim`，内置 ffmpeg，暴露端口 8080，默认启动 Web 模式。数据目录：`/data/inputs`、`/data/output`、`/data/artifacts`。

## 开发规则

- 仅修改与当前任务直接相关的文件
- 如需修改已有函数签名，须先说明原因
- 优先新增模块，少改核心流水线流程
- 不硬编码绝对路径、模型路径、输出路径
- 保持 `main.py` 为轻量 CLI 入口；逻辑放在 `vcut/` 中
- **不要读取或扫描 `.gitignore` 或 `.codexignore` 中定义的文件**
- 不要写降低项目标准的fallback
