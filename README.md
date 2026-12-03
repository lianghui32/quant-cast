# QuantCast — AI 短视频自动化工作流

> [!WARNING]
> **本仓库已归档（Archived，2026-12-04），停止维护。**
> 它是一个固定模板 + 硬编码规则的程序，而非会理解内容的 AI；在同样消耗 token 的前提下，
> 通用 agent 直接制作视频的效果更好。归档原因、不足之处与可复用的部分详见 **[ARCHIVE.md](ARCHIVE.md)**。
> 代码以 [MIT](LICENSE) 协议保留，欢迎 fork 取用其中仍有价值的部分（QC 门禁清单、渲染、合成封装）。

输入一篇 Markdown 文章或商品卡，自动产出可直接上传抖音的 9:16 竖屏视频：
文字讲解卡、Python 代码卡、LaTeX 公式渲染、AI 配图、数字人口播、AI 配音、词级字幕、BGM、合规质检一条龙。
同一套流水线通过 **内容 Profile** 支持量化科普、电商带货等多种内容形态。

## 核心特性

- **可编程渲染**：Pillow 静态卡片 / Remotion 动态画面双渲染器，代码即视频、可版本控制、可批量
- **音画同步**：逐场景 TTS → 真实时长回填分镜 → 画面严格按音频时间轴切换
- **内容 Profile 化**：量化科普 / 电商带货同一套流水线骨架，新增内容类型只需加 YAML + prompt 包
- **AI 素材编排**：AI 配图（ComfyUI / 通义万相）、数字人口播（HeyGen）、BGM 背景音乐 + 人声闪避
- **镜头转场池**：42 种 FFmpeg xfade 转场按 Profile 轮换（冲击镜头走专属转场），Remotion 入场动效同步对齐
- **接缝音效**：whoosh / pop / ding 程序合成免版权音效按镜头类型混入转场接缝（默认 0.25 音量，不压人声）
- **字幕样式预设**：douyin（抖音白字黑描边）/ zongyi（综艺大字加粗）/ keji（科技蓝描边）/ jianjie（极简）四套 ASS 预设按 Profile 选择，主色按背景明暗自适应
- **多角色对话配音**：creator_story 的 HR/我/妈妈各一声线，纯对话镜头逐句分音、金句卡专属强调音色
- **剪映草稿导出**：s8 随发布产出剪映草稿包（主视频/配音/BGM/字幕四轨），「AI 成片 + 剪映精修」混合流程
- **分镜编辑器**：前端可视化微调口播/文案/时长/音色/转场（字段级 PATCH + 事务留痕可回滚）+ 单卡秒级预览 + 按提示重渲染，AI 生成→人工微调→重出成片闭环
- **视觉增强**：逐场景滤镜/LUT（6 预置 + .cube）、贴纸 + Lottie 动效叠加、动效模板（翻转入场/气泡弹出/数字滚动，Remotion 专属）
- **图生视频**：illustration 配图生成动态镜头（mock/dashscope/comfyui，默认关闭 opt-in）
- **ASR 字幕校准**：faster-whisper 词级对齐纠错（opt-in，漂移超阈值才平移）
- **能力账本**：docs/capabilities/requirements.json 机器可读 + scripts/verify_capabilities.py 校验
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
  #       （configs/base.yaml 开 publish.draft: true 还会产出剪映草稿包 draft/，供剪映精修）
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
| `quant-cast capabilities [--json]` | 查看能力门控状态（真实 / mock / 会降级 / 修复建议） |
| `quant-cast context <task_id> [--stage s2_storyboard] [--json]` | 查看该阶段 Context Signal（规则 / 能力边界 / 下一步） |
| `quant-cast history <task_id> [--json]` | 查看 EditCommand 事务日志与可回滚阶段 |
| `quant-cast rollback <task_id> --to s6_compose [--dry-run]` | 回滚契约产物（或 `--undo 1` 撤销最后阶段） |
| `quant-cast capabilities --probe` | 额外做在线健康检查（只读端点） |
| `quant-cast doctor [--no-probe] [--json]` | 环境诊断：Python / FFmpeg / Provider / 端点一次查完 |
| `quant-cast mcp` | 启动 MCP stdio Server，供 Agent 客户端直接调用 |
| `quant-cast mcp --transport http --port 8765 --token xxx` | HTTP 传输，供远程 Agent / n8n 调用 |

> 亦可用 `python -m quant_cast.cli <command>` 直接调用。

## 渲染器（双实现，配置切换）

| 渲染器 | 说明 | 适用 |
|---|---|---|
| `ffmpeg_card`（默认） | Pillow 静态卡片 + FFmpeg，纯 Python 零 Node 依赖 | 轻薄本、无 Node 环境 |
| `remotion` | Remotion 动态画面（打字机 / 公式揭示 / 代码逐行高亮）+ AI 素材展示，Node 渲染 | 追求画面表现力 |

> 两个渲染器均支持 s3 素材：`ffmpeg_card` 完整支持配图 / 数字人视频；`remotion` 自动搬运素材到 `remotion/public/assets` 后展示。

### 镜头转场池

镜头间接缝转场由 `Scene.transition` 驱动（s2 收口分配，storyboard.json 唯一事实源）：

- **Profile 转场池**：`configs/profiles/*.yaml` 的 `transitions.pool` 按镜头轮换（如 quant_sci `[zoomin, wipeleft, slideup]`）；
- **冲击型镜头走专属转场**：hook_text/price_tag/quote_card/stat_card/system_alert/cta_end 分别对应 zoomin/slideup/circleopen/zoomin/wipedown/circleopen（含首镜 hook——Remotion 下强开场）；
- **非叠化转场自动抑制相邻段 fade**：wipe/slide/zoom 类自带硬边界，叠化族（fade/dissolve/fadeblack/fadewhite）才叠加段内淡入淡出；
- **人工微调**：直接改 storyboard.json 里某镜的 `transition`（白名单见 `core/schemas.py ALLOWED_TRANSITIONS`，42 种），显式值不会被轮换覆盖；
- 转场时长 `video.xfade_duration`（默认 0.4s，建议 ≤0.6s，超限触发 QC should 级警告）；
- Profile 未配置池时全部 fade，行为与旧版本完全一致。

### 剪映草稿导出（AI 成片 + 剪映精修）

`configs/base.yaml` 开 `publish.draft: true`（并 `uv sync --extra draft` 安装 pyJianYingDraft）后，s8 随发布产出剪映草稿：

- **轨道映射**：主视频轨（逐场景成片级素材，整段静音）+ 配音轨（逐场景 TTS 音频，butt-joint 排布）+ BGM 轨（垫乐循环铺满）+ 字幕轨（final.srt 自动导入）；
- **时间轴口径**：草稿是未收缩轴（逐镜首尾相接），字幕时间戳已按 xfade 收缩量反向还原，与逐场景素材精确对齐；每镜跨度以素材实测时长为准（视频/音频取交集）；
- **两种落点**：`publish.draft_folder` 配置剪映草稿根目录 → 草稿直接出现在剪映首页；留空 → 完整草稿包输出到 `data/output/<task>/draft/`，手动复制进剪映草稿根目录即可；
- 转场/关键帧/调色不在草稿里——那些正是留给剪映精修的部分；能力状态见 `quant_cast capabilities`（publish.draft 开启时才进入检查范围）。

### 分镜编辑器（AI 生成 → 人工微调 → 重出成片）

前端「分镜」tab 内置可视化编辑：每镜提供 预览 / 编辑 / 删除，保存后自动提示重渲起点：

- `PATCH /runs/{task_id}/storyboard`：字段级编辑（白名单：口播 / 时长 / 音色 / 转场 / visual 子字段），schema 兜底校验不通过不落盘；作为伪阶段 `edit_storyboard` 记入 EditCommand 事务日志（带快照，可用既有 rollback 回滚）；
- `POST /runs/{task_id}/preview-card`：单镜头卡片秒级渲染（不触发 LLM/TTS/合成），支持 `set_overrides` 样式点路径覆盖（同 render-one --set）；
- 重渲染复用既有 `POST /tasks/{id}/resume`：改口播/音色/时长 → 提示从 `s5_tts` 重配音；纯视觉/转场 → 从 `s6_compose` 直接重渲；
- 删除镜头自动重编号（保留至少一镜）；删除与编辑均可经事务日志回滚。

### 视觉增强（滤镜 / 贴纸 / 动效）

- **逐场景滤镜**：`Scene.filter`（grayscale/sepia/invert/warm/cool/fade 预置，或 `lut:assets/luts/xxx.cube`）；ffmpeg 用全版本通用滤镜实现，Remotion 用 CSS filter；assets/luts 由 `scripts/make_luts.py` 生成；
- **贴纸/Lottie**：`SceneVisual.overlay`（type=image 双渲染器 / type=lottie 仅 Remotion）；九宫格定位 + 缩放 + 透明度；assets/lotties 由 `scripts/make_lotties.py` 生成（弹跳圆点/扫过星标）；
- **动效模板**：`Scene.effect`（card_flip/pop_in/number_roll，Remotion 专属）；number_roll 会把 stat_card 大数字 / price_tag 价格做滚动动画；ffmpeg_card 下忽略并有 Signal info 提示。

### 图生视频（可选，opt-in）

`image2video.provider`（默认 off）：illustration 配图生成动态镜头，回填 `visual.video_path`，s6 优先用视频素材。provider=mock（zoompan 缓推，零依赖）/ dashscope（按秒计费，endpoint 首跑真实 key 可能需微调）/ comfyui（工作流模板 `configs/comfyui/i2v_workflow.json` 按本机节点微调）。

### ASR 字幕校准（可选，opt-in）

`uv sync --extra asr` + `tts.asr_calibration: true` 后，s5 用 faster-whisper 对每段配音做词级对齐：首词对齐估计漂移，超过 `tts.asr_drift_threshold`（默认 0.2s）才平移字幕；校准失败自动回退 TTS 原生时间戳。首次运行自动下载模型（base ≈145MB），缓存后离线。

### 能力账本

`docs/capabilities/requirements.json` 机器可读（verified/implemented/partial/blocked 四档口径，evidence 指向测试文件）；`uv run python scripts/verify_capabilities.py [--update]` 跑 evidence 测试集并回写 last_verified。implemented 条目的真机/真实环境缺口如实写在 notes 里——账本不掩盖缺口。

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
- 接缝音效：`sfx.enabled` / `sfx.volume`（默认 0.25）——whoosh（转场接缝）、pop（price_tag/cta_end）、ding（summary）按「进入镜头」类型混入接缝点，免责镜头不加；资产为程序合成免版权素材（`scripts/make_sfx.py` 可复现），缺失时 fail-soft 跳过
- 多角色配音：`voice_speakers`（聊天框 speaker 显示名 → 音色键，**narration 为空的纯对话镜头**逐句换音色合成，字幕首行带说话人前缀）+ `voice_by_scene_type`（场景级音色，如金句卡用另一声线强调）+ LLM 分镜 `voice_id` 直传；未映射 speaker 回退 narrator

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

## Agent 原生能力（能力门控 / Context Signal / EditCommand / MCP）

借鉴「Agent-Native 视频引擎」的设计思想，但保留 Python 流水线、零新增依赖、默认行为完全不变。
所有开关集中在 `configs/base.yaml` 的 `runtime` 段：

```yaml
runtime:
  strict: false               # 能力不可用时 fail closed，拒绝静默降级
  strict_capabilities: []       # 空=检查所有会降级的能力；可缩小如 [image, avatar]
  context_signal: true          # 每阶段生成 Context Signal 并注入 LLM prompt
  signal_enforce: false         # true=Signal 的 must 规则在 s7 QC 中作为硬门禁
  journal: true                # EditCommand 事务日志与快照（支持 rollback）
```

### 1. 能力门控与 strict

`quant-cast capabilities` 会列出每个能力是 `real` / `mock` / `unavailable`，以及**"声明了真实 provider 却会静默退回 mock"**的降级项与修复建议。

开启 strict 的三种方式（优先级：环境变量 > 单次参数 > 配置）：

```bash
quant-cast capabilities --json                     # 先看当前状态
QUANT_CAST_STRICT=1 quant-cast run data/inputs/sample_momentum_factor.md -p quant_sci
quant-cast run data/inputs/sample_momentum_factor.md --strict       # 单次开启
quant-cast run data/inputs/sample_momentum_factor.md --no-strict    # 单次关闭（覆盖配置）
```
REST 侧：`GET /capabilities?strict=true` 预览；提交任务时用 `overrides: {"runtime": {"strict": true}}`。

strict 下流水线**启动前**就检查，任何降级能力直接失败并给出可操作的修复提示；阶段运行中的 LLM / 生图 / 数字人降级异常也不再被吞掉。这样不会产出"看起来成功、其实是占位图/占位配音"的成片。非 strict 则完整保留"无 key 也能离线跑通"的原行为。

### 2. Context Signal

每个 stage 执行前生成 `data/runs/<task>/context_signals/<stage>.json`，并刷新 `context_signal.json`。内容包含：轨道角色（`parse` / `script` / `assets` / `voice` / `compose` / `qc` / `publish`）、下一步阶段、从 Profile + QC + 运行时抽取的 `must`/`should` 规则、能力边界与已有产物。

- **LLM 自动获得约束**：`AppConfig.prompt()` 把 Signal 渲染成约束块追加到所有 `.j2` 模板输出，无需改模板；
- **QC 共用同一份规则**：s7 新增 `context_signal` 检查项（口播长度、风险提示），`runtime.signal_enforce: true` 时升级为硬门禁；
- **查询**：`quant-cast context <task_id> --json`、`GET /tasks/{id}/context`、`GET /tasks/{id}`（附带摘要）；
- **MCP**：每次 `tools/call` 都返回 `_meta.contextSignal` + `structuredContent.contextSignal` + 人类可读摘要。

思路是"软件主动把该怎么做推给 Agent"，而不是让 Agent 自己去读长文档。

### 3. EditCommand 事务与回滚

每阶段作为一条命令写入 `command_journal.jsonl`，并在 `snapshots/<seq>_<stage>/` 保存契约类产物（`article` / `script` / `storyboard` / `qc` / `publish` / `task_state` / signals）快照。音视频等大文件不复制，重跑阶段即可再生成。

```bash
quant-cast history <task_id>
quant-cast rollback <task_id> --to s6_compose --dry-run   # 预览将删除/恢复的文件
quant-cast rollback <task_id> --to s6_compose            # 实际回滚
quant-cast resume <task_id> --from-stage s6_compose       # 从该阶段重跑
quant-cast rollback <task_id> --undo 1                    # 撤销最后一个成功阶段
```
REST 侧：`GET /tasks/{id}/history`、`POST /tasks/{id}/rollback`（`{"to_stage": "s6_compose", "dry_run": true}`）。

### 4. MCP Server（stdio，零第三方依赖）

```bash
uv run quant-cast mcp
```

客户端配置（Claude Desktop / Cursor / Cline 等）：

```json
{
  "mcpServers": {
    "quant-cast": {
      "command": "uv",
      "args": ["run", "quant-cast", "mcp"],
      "cwd": "<项目根目录>"
    }
  }
}
```

上架 10 个工具：`list_profiles` / `list_capabilities` / `run_video` / `resume_task` / `run_batch` / `get_task` / `get_context_signal` / `get_qc_report` / `get_command_history` / `rollback_task`；2 个资源：`quantcast://capabilities`、`quantcast://profiles`。

典型 Agent 流程：`list_capabilities`（strict 下先补齐 key）→ `run_video` → `get_qc_report` → 不合规则 `get_command_history` → `rollback_task` → `resume_task`。`run_video` 同步执行，成片生成可能耗时数分钟；`task_id` 与输入路径均做了校验，工具错误以 `isError` 返回而不中断连接。

## Agent 原生能力 · 进阶（全入口一致）

第二轮把上一章的四层能力补到**所有入口**，并补齐可观测性与安全边界。

### 统一执行器

`core/runner.py::execute_stage` 是唯一的阶段执行入口，`Pipeline.run` 与 LangGraph
的 `_make_node` / `qc_node` 都走它，因此 `run` 与 `run-graph` 现在同样具备能力门禁、
Context Signal、事务日志与失败记录；QC 节点传 `record_state=False`，保留
「QC 失败由条件边路由」的原语义。

### 全量规则校验与运行报告

- `core/signal_rules.py::validate_rules` 把 Signal 的每条 `must` 规则翻译成断言
  （口播长度、敏感词、风险提示、价格一致性、演绎声明、镜头类型、字幕行长、时长、
  角标），`should` 级只记 warning。s7 新增 `qc_report.json → signal_rules`，
  `runtime.signal_enforce: true` 时升级为硬门禁。
- 每次运行（成功或失败）都生成 `data/runs/<task>/run_report.json`：能力状态、全部
  Signal、EditCommand 时间线、分镜统计、QC 结果与一段 `explain` 自然语言，回答
  「这次为什么这么剪」。查询：`GET /tasks/{id}/report`、MCP `get_run_report`、
  控制台「运行报告」标签页。

### 事务层增强

- **分镜级 diff**：每条 `CommandRecord` 增加 `storyboard_diff`（新增/删除镜头、口播
  字数 delta、镜头类型变化、时间轴回填数），不再只有文件哈希。
- **快照保留**：`runtime.journal_max_snapshots`（默认 50）自动清理旧快照；目标快照
  已被清理时回滚会明确报错，而不是静默失败。
- **并发安全**：`POST /tasks/{id}/rollback` 拒绝 `queued/running` 任务（409）并加锁；
  新增 `POST /tasks/{id}/rollback-resume` 原子化「回滚 → 从该阶段重跑」，支持
  `dry_run` 预览。

### 在线健康探测

`quant-cast doctor` / `GET /capabilities?probe=true` / MCP `doctor` 与
`list_capabilities(probe=true)` 会做**只读**端点探测（LLM `/models`、ComfyUI
`/system_stats`，2 秒超时）；DashScope / HeyGen / edge-tts 不探测，避免任何付费
副作用。不可达端点会标成 `unavailable` 并给出修复建议。设置
`runtime.probe_on_start: true` 可让每次运行前探测一次并把结果注入 Signal。

### MCP 进阶

- **异步**：`submit_video` 后台执行并立即返回 `job_id`，`get_job` 轮询、
  `cancel_job` 协作式取消、`list_jobs` 列表；stdio 模式每个阶段主动推送
  `notifications/progress`。同步的 `run_video` 仍保留。
- **prompts**：`prompts/list` / `prompts/get` 提供 3 个预置工作流提示词。
- **动态资源**：`quantcast://task/{id}/context|report|history` + `quantcast://jobs`。
- **HTTP transport**：`quant-cast mcp --transport http --port 8765 --token xxx`，默认
  只绑 `127.0.0.1`，带 `X-QuantCast-Token` 鉴权，另有 `/healthz` 探活。工具共 16 个。

### 前端控制台

左栏新增严格模式开关与能力门控面板（随 Profile / strict 实时刷新）；任务详情新增
「Context Signal」「事务 / 回滚」「运行报告」三个标签页，回滚按钮走事件委托并带
4 秒缓存，避免 2 秒轮询反复重绘。提交任务时 strict 通过 `overrides.runtime.strict`
下发，不会污染高级配置的修改计数。

## 测试

```bash
uv run --extra dev pytest tests -q
```

覆盖各阶段解析 / 分镜构建 / 数据契约 / Provider（含 HTTP Mock）/ 质检敏感词 / 字幕切分 / 素材搬运 / API 持久化，以及新增的能力门控、Context Signal、EditCommand 事务、MCP 协议与 Pipeline 集成。
Remotion 侧另有类型与打包校验：`cd remotion && npx tsc --noEmit && npx remotion compositions src/index.ts`。

## 已完成能力

- **核心流水线**：解析 → 脚本/分镜 → 素材 → 配音/字幕 → 合成 → 质检 → 发布（产物全 JSON 化、断点续跑）
- **内容 Profile**：量化科普、电商带货（黄金 3 秒公式 + 广告法合规 QC + 价格一致性校验）
- **双渲染器**：`ffmpeg_card` / `remotion`，均支持 AI 配图、数字人口播、产品图、BGM 人声闪避
- **编排与入口**：LangGraph 状态图 + 人工审核 + checkpoint 断点续跑；REST API + 前端可视化控制台；Streamlit WebUI；n8n / 本地 watch 触发；批量生产
- **Agent 原生能力**：能力门控 strict fail-closed、每阶段 Context Signal（自动注入 LLM / 全量 must 规则共用 QC / MCP 每次响应携带）、EditCommand 事务（分镜级 diff + 快照回滚）、零依赖 MCP Server（16 工具 + prompts + stdio/HTTP 双传输 + 异步任务）
- **可观测与一致性**：统一 `execute_stage` 让 Pipeline 与 LangGraph 行为一致；`run_report.json` 汇总「为什么这么剪」；`doctor` 在线健康检查；前端控制台可查看 Signal / 事务 / 运行报告并一键回滚
- **依赖管理**：已迁移至 uv（`uv.lock` 锁文件 + `.venv`），`uv sync` / `uv run` 一键复现环境

## 后续可选（Roadmap）

- **Manim 公式动画**：当前公式为 matplotlib / KaTeX 静态渲染，可加 3Blue1Brown 式动画公式镜头
- **Dify 协作画布**：脚本 / 分镜环节的低代码副本，供编导 / 运营自行调整 prompt
- **生产化队列**：Redis + arq 替换内存任务表，支撑大规模批量生产

> 已完成（自 Roadmap 毕业）：ASR 字幕校准（opt-in，见 ASR 字幕校准小节）、剪映草稿导出（见剪映草稿导出小节）、多音色 TTS、转场库、接缝音效、字幕预设、分镜编辑器。
