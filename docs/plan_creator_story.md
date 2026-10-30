# 落地方案：把「脚本 → 分镜 → 配图提示词」流程沉淀进 QuantCast

> 目标：把第一期视频的手工制作流程（个人故事文案 → 20 镜分镜 → AI 配图提示词）
> 沉淀为系统能力，形成第三个内容 Profile：`creator_story`（人设故事号）。
> 参照物：`data/inputs/first_video_declare.md` + `docs/first_video_shot_list.md`

## 一、现状结论（代码调研）

架构已预留好扩展点，README 的承诺（"新增内容类型 = 加 profile YAML + prompt 包 + 可选卡片渲染器"）成立：

| 模块 | 现状 | 对本次扩展的含义 |
|---|---|---|
| s2 LLM 分镜 | `_build_scenes` 直接 `SceneType(type)` 构造，非法类型自动跳过 | **s2 代码零改动**——枚举加了新类型，prompt 里就能用 |
| profile `scene_types` | 仅声明展示，无代码校验 | 新类型自由声明即可 |
| s6 CardRenderer | `render()` 是 handler map，按 SceneType 分发 | 新镜头类型 = 新增 handler 方法 + 注册一行 |
| s3 配图 | 直接拿 `visual.prompt` 调 provider，无精修、无负面词 | 精修环节需新增 |
| ImageProvider | `generate(prompt, out_path, size)`，无负面词参数 | 需扩展签名 |
| Scene.voice_id | 已预留"多角色配音（剧本 profile）"，s5 未使用 | 多角色 TTS 是半成品，接上即可（P1） |

**差距清单**：① SceneType 缺个人叙事类镜头；② SceneVisual 缺聊天/弹窗/分屏等字段；
③ s3 无提示词精修；④ provider 不支持负面词；⑤ 无人设号 profile。

## 二、改动面清单

### P0 最小可用（做完即可复现第一期流程）

#### A. 数据契约（`core/schemas.py`，~40 行）

SceneType 新增 5 个（覆盖 20 镜里的全部新卡型）：

| 枚举 | 对应分镜 | 说明 |
|---|---|---|
| `CHAT_DIALOGUE` | S03/S04/S14 | 聊天框情景再现（气泡左右分侧、逐条弹出） |
| `SYSTEM_ALERT` | S08/S12 | 拟真系统弹窗（标题+正文+按钮排） |
| `SPLIT_SCREEN` | S11 | 左右分屏卡（机/人对照） |
| `QUOTE_CARD` | S13 | 金句卡（全黑底居中、强调子行） |
| `STAT_CARD` | S01/S02/S06/S07/S10/S19 | 数字统计卡（大数字+标签组） |

SceneVisual 新增字段（全部带默认值，旧 storyboard.json 完全兼容）：

```python
# —— 个人故事（creator_story）字段 ——
messages: list[dict] = []      # 聊天框: [{"speaker": "HR", "text": "...", "side": "left"}]
alert_title: str = ""          # 弹窗标题，如「卖出信号」
alert_body: str = ""           # 弹窗正文
actions: list[str] = []        # 弹窗按钮，如 ["执行", "忽略"]
left: dict = {}                # 分屏左栏 {"label": "机", "lines": [...]}
right: dict = {}               # 分屏右栏 {"label": "人", "lines": [...]}
quote: str = ""                # 金句主行
quote_sub: str = ""            # 金句强调子行（红色）
stats: list[dict] = []         # 数字卡: [{"value": "882", "label": "天"}]
# —— 配图提示词精修产物 ——
prompt_en: str = ""            # 英文提示词（MJ/SD 用）
negative_prompt: str = ""      # 负面提示词（SD/ComfyUI 用）
```

#### B. 渲染器（`stages/s6_compose.py`，~250 行）

CardRenderer 新增 5 个 handler（Pillow **静态卡**，动效交给剪辑/Remotion，见 P2）：

- `_chat_dialogue`：气泡列表（left 灰 / right 主题色），speaker 小标签，行数自适应
- `_system_alert`：居中模态框 + 标题栏 + 按钮排（主按钮 accent、次按钮描边）
- `_split_screen`：左右两栏 + 中缝分割线，各自 label 大字 + lines 列表
- `_quote_card`：近黑底居中金句，`quote_sub` 用 warning/accent 红强调
- `_stat_card`：`stats` 纵向排布，数字特大号、标签小字

`render()` 的 handler map 注册 5 项。颜色沿用 style YAML 现有语义色
（panel/accent/primary/subtext），quant_dark 若需气泡底色等新语义色，加键 + 默认回退。

#### C. creator_story Profile（纯配置 + prompt，零业务代码）

```
configs/profiles/creator_story.yaml        # parser: markdown_article / prompt_pack / style / 合规
configs/prompts/creator_story/
  script_writer.j2                         # 人设号口播脚本规则
  storyboard_planner.j2                    # 分镜规则 + 新镜头类型 JSON schema
  image_prompt_refiner.j2                  # 配图提示词精修（见 D）
```

prompt 包内容 = 把 `first_video_shot_list.md` 的手工经验写成规则，例如：

- script_writer：钩子数字化（882 天/43 场）、对话原样还原、叠甲段位置、结尾放话 + 关注引导
- storyboard_planner：
  - 新类型使用时机——**聊天框**用于对话还原、**系统弹窗**用于系统/软件信号、
    **金句卡**用于情绪顶点（全片最多 1 个）、**数字卡**用于战绩与反转、**分屏**用于对照
  - 节奏——4-10 秒/镜、20 镜左右、前 3 秒钩子
  - 输出 JSON schema（含新 visual 字段示例）
- qc：sensitive_words + `disclaimer_text: 本视频含演绎成分，仅供娱乐…`

#### D. s3 配图提示词精修（`stages/s3_assets.py` + providers，~80 行）

- s3 逻辑：illustration 镜头若 `prompt` 非空且 `prompt_en` 为空 → 调 LLM 用
  `image_prompt_refiner.j2` 精修，产出 `{prompt_zh, prompt_en, negative_prompt}` 回填；
  LLM 不可用/输出非法 → 降级原样使用现有 prompt，**不阻断**（与全流水线降级策略一致）
- provider 按 prompt 字段取用：dashscope（万相/即梦系）用中文 `prompt`；
  comfyui（SD 系）用英文 `prompt_en` + `negative_prompt`
- `ImageProvider.generate` 加可选参数 `negative_prompt: str = ""`；
  comfyui 工作流模板已支持占位符注入，加一个 negative 占位符即可

### P1 增强（建议本期一并做，改动都很小）

| 项 | 改动 | 规模 |
|---|---|---|
| 片头角标 | `_new_card` 已有右上角 logo_text 机制 → profile 加 `corner_badge` 透传 | ~10 行 |
| 多角色 TTS | s5 按 `scene.voice_id` 从 `voices` map 取音色（narrator/hr/mom…） | ~15 行 |
| QC 演绎声明规则 | s7 检查"角标+叠甲卡+结尾声明"三件套（正则级） | ~30 行 |

> 多角色 TTS 说明：聊天框镜头的口播是"HR：…我：…"对话体。P1 先做**单音色整段读**（现状已可跑），
> 按角色分行配音涉及 narration 结构约定（如 `speaker: text` 行格式），改动面中等，可放 P1.5。

### P2 远期（本期不做）

- Remotion 动效组件：数字滚动、气泡弹出、卡片翻转、下坠折线（ffmpeg_card 只出静态卡）
- creator_story 专属本地降级构建器（无 key 时文风不降级为量化味）
- 配图风格模板库（每类镜头默认风格词）

## 三、测试与验收

- 新增测试：5 个新渲染 handler 冒烟渲染（产 PNG 不抛异常）；s3 精修降级路径（mock LLM）；
  creator_story profile 加载 + prompt 模板变量齐全
- 全量回归：`uv run pytest tests -q`（本机不跑，推 GitHub 走 CI 验证）
- 端到端验收：`uv run quant-cast run data/inputs/first_video_declare.md --profile creator_story`
  （有 key：人工核对分镜 JSON 是否用上新卡型；无 key：确认降级可跑通不崩）

## 四、工作量分层

| 层 | 内容 | 规模 |
|---|---|---|
| P0-A | schemas.py 契约扩展 | ~40 行 |
| P0-B | 5 个渲染 handler | ~250 行 |
| P0-C | profile YAML + 3 个 prompt 模板 | ~150 行配置 |
| P0-D | s3 精修 + provider 负面词 | ~80 行 |
| 测试 | 3 处增量 | ~150 行 |
| P1 | 角标 / 多角色 TTS / QC 规则 | 各 10-30 行 |

## 五、风险与说明

1. **无 LLM key 的降级文风**：creator_story 降级走通用 `local_storyboard`，产出是量化科普味的
   text_card 系——能跑但文风不符。主路径是 LLM，P0 接受；专属降级构建器放 P2。
2. **新类型兼容性**：`_build_scenes` 对非法类型"单镜头跳过"，新枚举加入后旧 prompt 包不受影响；
   旧 storyboard.json 反序列化不受影响（新字段全有默认值）。
3. **静态卡 ≠ 动效**：P0 的聊天框/弹窗是静态呈现（一次画完），"逐条弹出/点击碎裂"等动效
   靠后期剪辑或 P2 的 Remotion 组件，与第一期手工流程的分工一致。
