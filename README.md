# VCut

VCut 是一个基于 Python 3.11+ 的本地优先广告混剪初稿生成器。系统支持两条互补流程：

> 项目的产品目标、当前/目标架构、Prompt 注册表、配置默认值、质量标准、风险、实验和开发决策统一记录在 [PROJECT_CONTROL.md](PROJECT_CONTROL.md)。README 只负责安装与使用说明。

- **自动切片**：分析品牌视频并生成可人工复核的 `切片方案.auto.xlsx`。
- **手动成片**：读取确认后的 `切片方案.xlsx`，选择片段并使用 FFmpeg 生成一个或多个广告混剪版本。

自动切片不会直接覆盖正式方案或触发成片。用户在 Web 中复核并确认后，manual 流程才会读取正式方案。

## 安装与测试

```bash
python -m pip install -r requirements.txt
python -m pip install -r requirements-dev.txt
python -m pytest -q tests
```

运行时还需要 FFmpeg。仓库内置版本会被优先发现，也可以使用系统 PATH 中的 FFmpeg。

## 自动切片

准备包含视频的目录和一个 `slice_profile.json`：

```bash
python main.py --auto-slice-dir ./inputs/品牌名 --slice-profile ./inputs/品牌名/slice_profile.json --auto-slice-output ./inputs/品牌名/切片方案.auto.xlsx --group-name 品牌名
```

自动切片流程综合使用 ASR、通用视觉扫描、镜头边界和标签匹配。输出需要人工复核；Web 中确认后会复制为正式的 `切片方案.xlsx`。

## 手动成片

```bash
python main.py --manual-xlsx ./inputs/品牌名/切片方案.xlsx --manual-video-dir ./inputs/品牌名 --labels 痛点描述 产品展示 结尾CTA --manual-use-asr-llm --manual-use-understanding --manual-variants 1 --manual-goal "生成一条主题一致、产品露出自然的广告混剪初稿" --output-video ./output/品牌名/result.mp4
```

常用可选参数：

- `--manual-unique-src-video`：不同标签使用不同来源视频。
- `--manual-review-criteria`：覆盖本次任务的审核标准。
- `--config`：加载 YAML 或 JSON 配置。

## Web

```bash
uvicorn vcut.web.app:app --host 0.0.0.0 --port 8080
```

Web 提供品牌素材管理、自动切片定义与复核、manual 成片任务、提示词、审核规则和成品管理。默认目录可通过环境变量覆盖：

- `VCUT_INPUTS_DIR`
- `VCUT_ARTIFACTS_DIR`
- `VCUT_OUTPUT_DIR`

认证可通过 `VCUT_AUTH_USER`、`VCUT_AUTH_PASSWORD` 和 `VCUT_SECRET_KEY` 配置。

## 外部服务

- 豆包 Flash ASR：`DOUBAO_ASR_API_KEY`、`DOUBAO_ASR_RESOURCE_ID`、`DOUBAO_ASR_APP_ID`
- MiMo 视觉理解与策略：`MIMO_API_KEY`

API、模型和阶段级参数可以通过配置文件覆盖。顶层 `apis`、`models` 会同步到对应阶段，明确的阶段级配置优先。

## 制品结构

```text
artifacts/<brand>/
  cache/                 # 可跨任务复用的 ASR、视觉和片段缓存
  auto_slice/            # 自动切片中间结果、日志和方案
  runs/<output_stem>/    # 单次成片的 edit_plan、review、拒绝记录等

output/<brand>/          # Web/CLI 成片（显式自定义路径除外）
```

系统继续兼容旧的扁平制品路径。

## 当前边界

- 自动切片 v1 生成可复核方案，不做无人值守的一键成片。
- manual 模式选择并拼接 xlsx 已定义片段，不做片段内部的二次节奏裁剪。
- 渲染以可靠的裁剪与拼接为主，暂未提供高级转场、字幕烧录或 RAG 检索。
