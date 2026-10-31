# QuantCast — AI 短视频自动化工作流

输入一篇 Markdown 文章或商品卡，自动产出可直接上传抖音的 9:16 竖屏视频：
文字讲解卡、Python 代码卡、LaTeX 公式渲染、AI 配图、数字人口播、AI 配音、词级字幕、BGM、合规质检一条龙。
同一套流水线通过 **内容 Profile** 支持量化科普、电商带货等多种内容形态。

## 核心特性

- **可编程渲染**：Pillow 静态卡片 / Remotion 动态画面双渲染器，代码即视频、可版本控制、可批量
- **音画同步**：逐场景 TTS → 真实时长回填分镜 → 画面严格按音频时间轴切换
- **内容 Profile 化**：量化科普 / 电商带货同一套流水线骨架，新增内容类型只需加 YAML + prompt 包
- **AI 素材编排**：AI 配图（ComfyUI / 通义万相）、数字人口播（HeyGen）、BGM 背景音乐 + 人声闪避
- **LLM 优雅降级**：无 API key 自动切本地确定性构建器，整条流水线行为不变、始终可跑
- **断点续跑 + 质检门禁**：中间产物全 JSON 化、可复跑可审计；敏感词 / 价格一致性 / 技术规格自动质检
- **多渠道入口**：CLI / REST API / 前端可视化控制台 / Streamlit WebUI / LangGraph 人工审核 / n8n 触发分发

## 快速开始

```bash
uv sync --all-extras        # 创建 .venv 并安装全部依赖（含 api/webui/dev）
# 可选：复制 .env.example 为 .env 填入 LLM_API_KEY（DeepSeek 等 OpenAI 兼容接口）
# 不填也能跑：自动降级为本地确定性脚本/分镜构建器
uv run quant-cast run data/inputs/sample_momentum_factor.md --profile quant_sci
# 产物：data/output/<task_id>/final.mp4 + cover.png + publish.json
```

前置要求：[uv](https://docs.astral.sh/uv/)（自动按 `.python-version` 管理 Python 3.12）、FFmpeg（含 libass）、中文字体（Windows 自带微软雅黑；其他系统改 `configs/styles/` 字体路径）。

## 依赖与环境管理（UV）

本项目已从 `pip` / `requirements.txt` / `virtualenv` 全面迁移至 [uv](https://docs.astral.sh/uv/)，依赖声明仍以 `pyproject.toml` 为唯一事实源，锁文件为 `uv.lock`：

| 操作 | 命令 |
|---|---|
| 安装 uv | `pip install uv` 或 [官方脚本](https://docs.astral.sh/uv/getting-started/installation/) |
| 创建环境 + 安装依赖 | `uv sync --all-extras`（生成 `.venv`） |
| 仅装核心依赖 | `uv sync` |
| 按可选分组安装 | `uv sync --extra api` / `--extra webui` / `--extra dev` |
| 在环境中执行命令 | `uv run <命令>`，如 `uv run pytest tests -q` |
| 更新 / 重建锁文件 | `uv lock`（依赖改动后自动重算 `uv.lock`） |
| 升级依赖到最新兼容版本 | `uv lock --upgrade` |

- **Python 版本**：由 `.python-version`（3.12）固定；`uv` 会自动下载匹配的解释器，无需手动装 Python。
- **锁文件**：`uv.lock` 已提交版本库，团队安装时使用 `uv sync --frozen` 可完全复现依赖。
- **遗留说明**：项目中已无 `requirements.txt`，请勿再用 `pip install -e .` 或 `virtualenv`；如仍需导出 `requirements.txt`（CI / 兼容场景），可运行 `uv export --format requirements-txt --all-extras -o requirements.txt`。
- 详细说明见 [docs/installation.md](docs/installation.md)。

## 流水线

```
s1_parse ─→ s2_storyboard ─→ s3_assets ─→ s5_tts ─→ s6_compose ─→ s7_qc ─→ s8_publish
文章解析     脚本+分镜        素材生成      配音字幕    合成         质检门禁   发布产物
```

- **断点续跑**：`python -m quant_cast.cli resume <task_id> --from-stage s6_compose`（自动沿用原 profile）
- **音画同步**：逐场景 TTS 合成 → 真实时长回填分镜 → 画面按音频时间轴驱动
- **LLM 降级**：无 API key 时自动使用本地确定性构建器，流水线行为不变
- **单一事实源**：`storyboard.json` 驱动所有后续阶段，任何中间产物都可由其重新生成

## 工程结构

- `configs/` 分层配置：base + profile（内容类型）+ style（视觉）+ prompts（版本化管理）
- `src/quant_cast/core/` 配置加载、数据契约（Pydantic）、Pipeline 引擎、FFmpeg 封装、日志
- `src/quant_cast/stages/` 七个阶段（s1–s3、s5–s8），输入输出均为 JSON 契约，可独立测试
- `src/quant_cast/providers/` LLM / TTS / 图像 / 数字人适配器，换供应商只改配置
- `src/quant_cast/orchestration/` LangGraph 状态图 + checkpoint
- `src/quant_cast/api/` FastAPI + 前端控制台（`static/index.html`）；`src/quant_cast/webui.py` Streamlit 控制台
- `data/runs/<task_id>/` 全部中间产物（article.json / storyboard.json / 音频 / 素材 / 卡片 / qc_report）

## 内容类型 Profile

```bash
# 量化科普：Markdown 文章 → 科普视频
python -m quant_cast.cli run data/inputs/sample_momentum_factor.md --profile quant_sci

# 电商带货：商品卡 JSON → 带货口播视频（黄金3秒公式 + 广告法合规 QC + 价格一致性校验）
python -m quant_cast.cli run data/inputs/sample_skincare.json --profile ecom_selling

# 人设故事：个人经历 Markdown → 聊天框/系统弹窗/分屏/金句卡混剪视频
# （合规三件套：片头角标 + 叠甲卡 + 结尾声明，QC 门禁 require_drama_notice）
python -m quant_cast.cli run data/inputs/first_video_declare.md --profile creator_story

# 代码演示：上传 .py → 沙箱运行 → 「代码卡 + 运行结果卡 + matplotlib 图表」视频
python -m quant_cast.cli run data/inputs/sample_code_demo.py --profile code_demo

# 批量生产：多个商品一次跑完，输出汇总报告
python -m quant_cast.cli run-batch data/inputs/*.json --profile ecom_selling
```

> **代码演示（code_demo）**：输入一个 Python 源文件，流水线会在独立子进程沙箱中真实运行它（默认 30s 超时、输出截断、图表数量上限），捕获 stdout/stderr 并自动收集 matplotlib 图表，再编排成「代码卡 → 运行结果卡 → 图表卡」的视频。无 LLM key 也能跑（本地确定性脚本/分镜降级）；前端控制台可直接上传 `.py` 提交。

新增内容类型 = 新增一个 profile YAML + prompt 包 +（可选）卡片渲染器，不改业务代码。

## CLI 命令速查

| 命令 | 说明 |
|---|---|
| `quant-cast profiles` | 列出可用的内容类型 Profile |
| `quant-cast run <输入> -p <profile>` | 生成视频（`--renderer` / `--task-id` / `--from-stage` 可覆盖） |
| `quant-cast resume <task_id> --from-stage <阶段>` | 断点续跑已有任务 |
| `quant-cast render-one <task_id> <scene_id>` | 单镜头预览：秒级渲染一张卡片 PNG（`--out` 自定义路径；`--set colors.background=#0B1020` 覆盖 style 键做风格 A/B），不触发 LLM / TTS / 合成 |
| `quant-cast run-batch <输入...> -p <profile> [--glob "*.json"]` | 批量生产并输出汇总报告 |
| `quant-cast run-graph <输入> -p <profile> --approval manual` | LangGraph 编排 + 发布前人工审核 |

> 亦可用 `python -m quant_cast.cli <command>` 直接调用。

## 渲染器（双实现，配置切换）

| 渲染器 | 说明 | 适用 |
|---|---|---|
| `ffmpeg_card`（默认） | Pillow 静态卡片 + FFmpeg，纯 Python 零 Node 依赖 | 轻薄本、无 Node 环境 |
| `remotion` | Remotion 动态画面（打字机 / 公式揭示 / 代码逐行高亮）+ AI 素材展示，Node 渲染 | 追求画面表现力 |

> 两个渲染器均支持 s3 素材：`ffmpeg_card` 完整支持配图 / 数字人视频；`remotion` 自动搬运素材到 `remotion/public/assets` 后展示。

```bash
# Remotion：先在 remotion/ 下 npm install（首次渲染会自动下载无头 Chrome）
python -m quant_cast.cli run data/inputs/sample_momentum_factor.md --renderer remotion
```

## AI 素材 Provider（图像 / 数字人）

适配器模式，配置切换；无 key / 无 GPU 时自动降级为 Mock，流水线始终可跑：

| 能力 | 可选 Provider | 说明 |
|---|---|---|
| 图像 | `mock` / `comfyui` / `dashscope` | ComfyUI 走 HTTP API（本机或云 GPU 实例）；通义万相走 DashScope API |
| 数字人 | `mock` / `heygen` | HeyGen 云端口播视频；本地方案需 NVIDIA GPU 故默认不启用 |

```bash
# .env 配置后即可切换
DASHSCOPE_API_KEY=xxx       # 图像走通义万相
COMFYUI_URL=http://127.0.0.1:8188   # 图像走本机/云 GPU ComfyUI
HEYGEN_API_KEY=xxx          # 数字人走 HeyGen
BGM_PATH=/path/to/bgm.mp3   # 背景音乐（可选；人声出现时自动闪避压低）
```

- 接口：`create_image(cfg)` / `create_avatar(cfg)`，均见 `providers/`
- ComfyUI 工作流模板：`configs/comfyui/illustration_workflow.json`（占位符注入 prompt/尺寸/seed）
- BGM：`bgm.path` 指向无版权音乐文件，`bgm.volume` 控制混合音量（默认 0.35）；留空则跳过

### 已接入流水线（s3 素材生成阶段）

`parse → storyboard → s3_assets → tts → compose → qc → publish`

- 量化 profile `cover_illustration: true`：钩子后自动插入 AI 配图封面
- 电商 profile `avatar_talking: true`：以数字人口播开场
- s3 阶段对 `illustration` 镜头调 `create_image`、对 `avatar_talking` 镜头调 `create_avatar`，
  回填 `image_path` / `avatar_video_path`；生成失败不阻断（s6 退回纯卡片）
- 合成端：`ffmpeg_card` 渲染器配图居中、数字人视频缩放填充 + 旁白叠音；`remotion` 渲染器的素材展示见上文「渲染器」节

## REST API + 前端控制台

启动服务后，浏览器打开 **http://localhost:8000/** 即为可视化操作界面（无需额外前端构建），REST API 同源提供：

```bash
uv run uvicorn quant_cast.api.main:app --port 8000
# 打开 http://localhost:8000/ → 可视化界面（参数配置 / 提交 / 结果展示）
```

```bash
curl -X POST http://localhost:8000/videos -H "Content-Type: application/json" \
  -d '{"input_path": "data/inputs/sample_momentum_factor.md", "profile": "quant_sci"}'
curl -X POST http://localhost:8000/videos -H "Content-Type: application/json" \
  -d '{"input_text": "# 动量因子\n...", "profile": "quant_sci", "renderer": "ffmpeg_card"}'
curl http://localhost:8000/tasks/<task_id>
curl http://localhost:8000/tasks/<task_id>/video -o final.mp4
```

| 端点 | 方法 | 说明 |
|---|---|---|
| `/` | GET | 前端可视化控制台（单页应用） |
| `/videos` | POST | 提交任务（支持 `input_path` / `input_text` / `renderer` / `overrides` 任意配置覆盖），返回 `task_id` |
| `/tasks/{task_id}/resume` | POST | 断点续跑（`from_stage` / `renderer`） |
| `/tasks` | GET | 任务列表 |
| `/tasks/{task_id}` | GET | 任务状态 + 各阶段进度 + 产物可用性 |
| `/runs` | GET | 历史产物列表（含 CLI 直接产出的任务） |
| `/runs/{task_id}` | GET | 历史产物详情 + 目录文件清单 |
| `/runs/{task_id}/file?name=` | GET | 读取 / 下载任务目录内任意中间产物 |
| `/batches` | GET | 批量生产报告 |
| `/tasks/{task_id}/video` | GET | 播放 / 下载成片 MP4 |
| `/tasks/{task_id}/cover` | GET | 封面 PNG |
| `/tasks/{task_id}/storyboard` `/qc` `/publish` | GET | 中间产物 JSON |
| `/profiles` `/samples` `/config` `/defaults` | GET | Profile / 示例 / 完整配置树 / 关键默认值 |

后台线程执行、任务表内存 + 磁盘 JSON 持久化（`data/api_tasks.json`，服务重启不丢状态；生产可换 Redis 队列）。前端界面用法详见 [docs/webui.md](docs/webui.md)。

## 自动化触发（n8n / 本地监听）

- `workflows/n8n/quantcast_trigger.json`：可导入 n8n 的工作流（监听新文件 → 调 API → 通知）
- `scripts/watch.py`：无 n8n 环境下的等价本地监听器

```bash
python scripts/watch.py --profile quant_sci            # 本进程直接跑
python scripts/watch.py --api-url http://localhost:8000 # 走 API 提交
```

## WebUI 控制台

项目提供两套可视化入口，均覆盖「参数配置 → 任务提交 → 结果展示」：

1. **前端控制台（推荐）**：`uv run uvicorn quant_cast.api.main:app --port 8000` 后打开 http://localhost:8000/ —— 纯 HTML/JS 单页应用，点击 / 表单填写即可完成视频生成，含阶段进度、成片播放、分镜 / QC / 发布信息预览、失败断点续跑（详见 [docs/webui.md](docs/webui.md)）。
2. **Streamlit 控制台（备用）**：
   ```bash
   uv run python -m streamlit run src/quant_cast/webui.py
   # 打开 http://localhost:8501：提交任务 / 进度跟踪 / 分镜与 QC 预览 / 成片播放 / 断点续跑
   ```

## LangGraph 编排（状态图 + 人工审核）

```bash
# 自动审批：QC 通过 → 直接发布
python -m quant_cast.cli run-graph data/inputs/sample_momentum_factor.md --profile quant_sci --approval auto

# 人工审核：QC 通过后暂停，交互式确认是否发布（发布前 interrupt）
python -m quant_cast.cli run-graph data/inputs/sample_momentum_factor.md --profile quant_sci --approval manual

# 无交互演示拒绝分支
python scripts/verify_interrupt.py
```

- 状态图：`parse → storyboard → tts → compose → qc → approve → publish`
- QC 条件路由：失败 → 终止；通过 → 待审核
- checkpoint 落盘 SQLite（`data/graph_checkpoints.db`），同名 `thread_id` 断点续跑
- 发布前 `interrupt` 暂停，等待人工批准（`Command(resume=...)` 恢复）

## 测试

```bash
uv run pytest tests -q
```

覆盖各阶段解析 / 分镜构建 / 数据契约 / Provider（含 HTTP Mock）/ 质检敏感词 / 字幕切分 / 素材搬运 / API 持久化等。
Remotion 侧另有类型与打包校验：`cd remotion && npx tsc --noEmit && npx remotion compositions src/index.ts`。

## 已完成能力

- **核心流水线**：解析 → 脚本/分镜 → 素材 → 配音/字幕 → 合成 → 质检 → 发布（产物全 JSON 化、断点续跑）
- **内容 Profile**：量化科普、电商带货（黄金 3 秒公式 + 广告法合规 QC + 价格一致性校验）
- **双渲染器**：`ffmpeg_card` / `remotion`，均支持 AI 配图、数字人口播、产品图、BGM 人声闪避
- **编排与入口**：LangGraph 状态图 + 人工审核 + checkpoint 断点续跑；REST API + 前端可视化控制台；Streamlit WebUI；n8n / 本地 watch 触发；批量生产
- **依赖管理**：已迁移至 uv（`uv.lock` 锁文件 + `.venv`），`uv sync` / `uv run` 一键复现环境

## 后续可选（Roadmap）

- **Manim 公式动画**：当前公式为 matplotlib / KaTeX 静态渲染，可加 3Blue1Brown 式动画公式镜头
- **ASR 字幕校准**：接入 faster-whisper 对 TTS 字幕做词级对齐纠错
- **Dify 协作画布**：脚本 / 分镜环节的低代码副本，供编导 / 运营自行调整 prompt
- **剪映草稿导出**：`pyJianYingDraft` 生成草稿，支持「AI 生成 + 人工精修」混合流程
- **生产化队列**：Redis + arq 替换内存任务表，支撑大规模批量生产
