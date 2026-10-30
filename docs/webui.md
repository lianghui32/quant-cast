# 前端可视化操作界面（WebUI）

## 1. 背景：命令行入口的门槛与局限

此前的视频生成以 CLI（`quant-cast run …`）为主要入口，存在以下使用门槛：

| 门槛 / 局限 | 具体表现 |
|---|---|
| 命令记忆成本高 | 需要记住 `run` / `resume` / `run-batch` / `--profile` / `--renderer` / `--from-stage` 等命令与参数，非技术人员难以使用 |
| 参数易出错 | Profile 名称、输入路径、渲染器取值需手敲，拼写错误即失败，且无即时反馈 |
| 无法"即填即生成" | 不能粘贴文本直接生成，必须先落盘成文件再传路径 |
| 结果查看割裂 | 成片、封面、分镜、QC 报告分散在 `data/output` / `data/runs` 多个目录，需手动定位 |
| 进度不可见 | CLI 只有日志输出，缺少阶段级别的可视化进度与失败定位 |
| 断点续跑不便 | 失败后需自行查 `task_id`、回想失败阶段再拼 `resume` 命令 |

为降低门槛，本项目新增一个**纯 HTML/JS 前端可视化控制台**，通过与 FastAPI 后端对接，将「参数配置 → 任务提交 → 结果展示 → 断点续跑」全流程图形化，用户通过点击与表单填写即可完成视频生成。

## 2. 启动方式

```bash
uv run uvicorn quant_cast.api.main:app --port 8000
```

浏览器打开 **http://localhost:8000/** 即可。界面为单页应用，无需 Node / npm 构建，无独立前端服务；REST API 与前端同源提供（`http://localhost:8000/…`）。

## 3. 功能说明

### 3.1 参数配置（左侧「新建任务」面板）

- **内容 Profile**：下拉选择 `quant_sci`（量化科普）或 `ecom_selling`（电商带货），选项由 `/profiles` 动态加载。
- **输入方式**：三种互斥方式，切换即时生效：
  - **粘贴文本**：直接粘贴 Markdown 文章或商品卡 JSON；
  - **选择示例**：从 `/samples` 列出的 `data/inputs/*.md|*.json` 中选择；
  - **上传文件**：选择本地 `.md` / `.json` / `.txt`，前端读取内容后以文本提交。
- **渲染器**：下拉选择 `ffmpeg_card`（纯 Python，默认）或 `remotion`（动态画面，需 Node 环境）。
- **高级配置（完整配置覆盖）**：点击「⚙ 高级配置」打开配置编辑器，可覆盖**全部配置项**——编辑器由 `GET /config` 动态渲染当前 Profile 的完整配置树，因此任何 `configs/base.yaml`、`configs/profiles/*.yaml`、`configs/styles/*.yaml` 中的参数都在界面上可改，新增配置项也自动出现在界面上：

  | 分组 | 覆盖范围 |
  |---|---|
  | LLM 大模型 | `provider`（auto/mock/openai_compatible）、`base_url`、`model`、`timeout`、`api_key` |
  | 配音 TTS | `provider`、`voice` 音色、`rate` 语速 |
  | 图像生成 | `provider`（mock/comfyui/dashscope）、`comfyui_url`、`workflow_path`、`output_node`、`model`、`dashscope_api_key` |
  | 数字人 | `provider`（mock/heygen）、`heygen_api_key`、`avatar_id`、`voice_id` |
  | 背景音乐 | `path`、`volume` |
  | 视频参数 | `width`/`height` 分辨率、`fps`、`crf`、`fade_duration`、`max_duration_sec` |
  | 字幕样式 | `font_size`、`outline`、`shadow`、`margin_v`、`max_chars_per_line` |
  | 质检规则 | `sensitive_words` 词表、`require_disclaimer`、`disclaimer_text`、`price_consistency` |
  | Profile 内容 | `parser`、`prompt_pack`、`style`、`scene_types`、`cover_illustration`、`avatar_talking`、`script.max_narration_chars`、`script.hook_hint`、`voices` |
  | 视觉风格 | `colors.*`（带取色器）、`fonts.*`、`layout.*`、`logo_text` |

  - 输入框占位提示即为当前默认值；修改过的字段会高亮并计数（按钮上显示徽标），支持一键「重置」。
  - **类型自适应**：数字→数字输入、布尔→开关、列表→多行文本（每行一项）、密钥→密码框、十六进制色值→取色器。
  - **安全**：密钥类字段（`api_key` 等）的值在接口层脱敏，前端留空即表示不修改；只有显式填写才会提交。
  - 覆盖仅对本次任务生效，**不修改 `configs/` 文件`。
  - `paths`（目录配置）与 `video.renderer`（由上方渲染器下拉统一控制）不在编辑器内，避免与表单重复。
  - 自定义分辨率对两个渲染器均生效：`ffmpeg_card` 直接按配置渲染，`remotion` 通过 props 透传（组件内部为相对布局）。
- 点击 **「开始生成」** 提交任务。

### 3.2 任务提交与进度跟踪（右侧「任务与历史产物」）

- 提交成功后，新任务出现在列表中，带状态徽标：⏳ 排队中 / 🔄 生成中 / ✅ 完成 / ❌ 失败 / · 未完成。
- 顶部筛选条可按 **全部 / 进行中 / 已完成 / 失败** 过滤；列表每 5 秒自动刷新，选中任务的详情每 2 秒轮询。
- 列表项显示 Profile、状态、阶段完成度（如 `3/7 阶段`）与最后更新时间。
- 详情区展示七阶段进度条（解析 → 分镜 → 素材 → 配音 → 合成 → 质检 → 发布），实时高亮完成 / 失败阶段。

### 3.3 结果展示（右侧详情区）

- **成片播放**：内嵌 `<video>` 播放器在线预览，右上角「下载成片」可直接保存 MP4。
- **封面**：显示发布封面 PNG，可点击查看原图。
- **分镜**：逐镜头展示编号、类型、时间轴、音频时长、价格 / 语言等附加信息与口播文本，并**直接渲染镜头卡片图、配图与数字人视频**。
- **QC 报告**：逐项展示技术 / 内容检查结论（分辨率、时长、音轨、敏感词、风险提示、价格一致性）。
- **发布信息**：标题、话题标签、发布级别、AIGC 声明、生成时间。
- **中间产物**：以网格形式列出任务目录下全部文件（音频 / 卡片 / 素材 / 日志 / JSON），图片与视频**内联预览**，其余提供下载链接——无需打开文件管理器即可检查任何中间产物。
- **批量生产报告**：列表下方展开可查看 `data/output/batch_*/report.json`，点击其中的任务 ID 可直接跳转详情。

### 3.4 历史产物浏览

左侧列表**合并展示全部历史任务**：既包含通过本界面 / API 提交的任务，也包含直接用 CLI（`quant-cast run` / `run-batch`）产出的任务——后者此前在界面上完全不可见。点击任意任务即可查看其完整状态、分镜、QC、发布信息与全部中间文件。CLI 任务的原始输入路径会从 `article.json` / `product.json` 自动反推。

### 3.5 断点续跑

任务失败时详情区自动出现「断点续跑」栏：

- 下拉选择从哪个阶段续跑（如 `s6_compose`）；
- 点击「开始续跑」后，后端从指定阶段重新执行，沿用原 Profile 与输入，无需重新上传；
- 续跑成功后状态与错误提示会自动清零（不再残留历史错误）。

## 4. 与后端的对接

前端通过 REST API 与现有后端逻辑对接，关键端点：

| 端点 | 方法 | 前端用途 |
|---|---|---|
| `/profiles` | GET | 填充 Profile 下拉 |
| `/samples` | GET | 填充示例下拉 |
| `/config` | GET | 当前 Profile 完整配置树（密钥脱敏），驱动配置编辑器 |
| `/defaults` | GET | 关键默认值（兼容保留） |
| `/videos` | POST | 提交任务（`input_text` / `input_path` / `renderer` / `overrides` 任意配置覆盖） |
| `/tasks` | GET | 任务列表轮询 |
| `/runs` | GET | 历史产物列表（API + CLI 任务合并） |
| `/runs/{id}` | GET | 详情 + 阶段进度 + 产物可用性 + 文件清单 |
| `/runs/{id}/file?name=` | GET | 中间产物的内联预览与下载（含路径越权防护） |
| `/batches` | GET | 批量生产报告 |
| `/tasks/{id}/video` `/cover` | GET | 播放成片 / 展示封面 |
| `/tasks/{id}/storyboard` `/qc` `/publish` | GET | 展示中间产物（分镜中的素材会附加可访问 URL） |
| `/tasks/{id}/resume` | POST | 断点续跑（支持 CLI 产出的任务） |

后端在 FastAPI（`src/quant_cast/api/main.py`）中实现，任务以后台线程执行、状态内存 + 磁盘 JSON 持久化（`data/api_tasks.json`）；前端源码位于 `src/quant_cast/api/static/index.html`。

## 5. 其他入口

- **Streamlit 控制台**（备用）：`uv run python -m streamlit run src/quant_cast/webui.py` → http://localhost:8501。
- **CLI**：高级批量场景仍可用 `uv run quant-cast run …` / `run-batch …`（见 [README.md](../README.md)）。
