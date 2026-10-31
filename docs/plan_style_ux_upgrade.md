# 落地方案：观感升级 + 工作台化

> 目标：解决两个核心痛点——「难用」（改一处要全量重跑，迭代以分钟计）和
> 「视频风格一般」（静态 PPT 感、留白严重、图表风格断裂）。
> 定位转变：从「一键全自动流水线」升级为「AI 初稿 + 秒级局部打磨的工作台」。
> 北极星指标：单条视频「改一处 → 看到效果」的时长，从分钟级缩短到秒级。

## 一、问题诊断（基于 20261031 实际成片证据）

### 难用的根因：只有「流水线」，没有「工作台」

| 现状 | 痛点 |
|---|---|
| 改一句文案 → 全流程重跑 | LLM 重新生成分镜后，之前满意的镜头也会变，越改越不确定 |
| `storyboard.json` 是单一事实源，但 UI 只读 | 想微调某镜头文字/提示词，只能改输入文件赌下一次生成 |
| 无单镜头预览 | 看某张卡片改完什么样，必须跑完整条流水线 |
| 配置编辑器是配置树 + 取色器 | 工程师视角，不是「我要改这句话/这张图」的创作者视角 |

### 观感差的根因（看 20261031_231544 卡片与代码）

1. **大面积留白**：`_new_card`（s6_compose.py:60）纯色底 + 内容居中，是「画文本」不是「做版面」；scene_01 几乎黑屏一行字
2. **图表风格断裂**：沙箱 runner（s1_parse.py:137）`savefig` 无主题，matplotlib 默认白底图直接贴深蓝底
3. **纯静态**：场景段只有 fade in/out（s6_compose.py:630-672），无缩放/位移/转场，抖音语境下即 PPT 感
4. **缺装饰细节**：无渐变底、标题条、进度指示、圆角面板承载正文——专业感靠这些堆出来
5. BGM 默认关闭；TTS 单音色无情绪（后者列 P2）

## 二、现状结论（代码调研）

| 模块 | 现状 | 对本次优化的含义 |
|---|---|---|
| `CardRenderer._new_card`（s6_compose.py:60） | 纯色背景 + logo + 合规角标 | 布局升级的唯一入口，改一处 16 种卡型全部受益 |
| `render()` handler map（s6_compose.py:91） | 16 种镜头类型已注册 | 排版微调按 handler 逐个过 |
| 场景段合成（s6_compose.py:630-672） | 每段 fade in/out + concat demuxer 硬拼 | Ken Burns / xfade 的改造点 |
| 沙箱 runner 模板（s1_parse.py:106-137） | `fig.savefig(out, bbox_inches="tight", dpi=140)`，默认主题 | 图表主题化改造点（rcParams 注入 runner 模板） |
| `core/media.py` | ffmpeg 薄封装（5 个函数） | zoompan/xfade 封装新增处 |
| `cli.py resume --from-stage` | 局部重跑已可用 | render-one 与分镜编辑器直接复用其机制 |
| WebUI `/runs/{id}/file` 内联预览 | 中间产物已可在界面查看 | 分镜编辑器有现成对接基础 |
| formula 渲染（s6_compose.py:167） | `savefig(transparent=True)` | 公式图已是透明底，证明图表主题化路径可行 |

## 三、P0 观感止血（本周量级，全部小改动）

### A. 单镜头预览 `render-one`（~60 行）

- `cli.py` 新增子命令：`quant-cast render-one <task_id> <scene_id> [--out PATH] [--set key=value]`
  读任务目录 `storyboard.json` → `CardRenderer` 单卡渲染 → 打印 PNG 路径
- 支持 `--set` 覆盖 style 键（如 `colors.background=#0B1020`），便于风格 A/B
- 不触发 LLM / TTS / 合成，纯本地 Pillow，秒级出图
- **定位：风格迭代的前置工具，P0-C 的开发效率依赖它**
- 验收：对已有任务 <2s 出单卡 PNG；无 LLM key 可用

### B. 图表深色主题化（已完成，实际 ~90 行）

- s1_parse.py runner 模板：执行用户代码前注入 rcParams 主题——
  figure 底色取风格 `background`、axes 取 `panel`（**直接填充而非透明**：卡片粘贴是
  RGBA→RGB，透明区会变黑块，填充方案同样达到「底色一致无白块」且更稳）；
  文字/刻度用 `text`/`subtext`、网格用 subtext 低对比（alpha 0.35）、
  线条色板 primary→accent→warning→subtext、基础字号 13、图例透明底、关闭 unicode_minus
- 主题经 `chart_theme(style)` 提取，JSON 占位符注入 `_runner.py`；
  仅作 rcParams 默认值，用户代码显式设置仍以用户为准
- 顺带修复：沙箱子进程路径改先 `.resolve()`（相对 work_dir 调用时 runner 会因 cwd
  切换找不到文件，且错误被静默吞掉）
- 兜底：s6 `_chart` 卡对边缘亮度 >200 的白底图自动加深色圆角衬底（panel 色，pad 18）
- 验收：主题化成图底色 = 风格 background ✓；白底旧图带衬底 ✓（均实卡验证）

### C. 布局升级（已完成，实际 ~170 行）

- `_new_card`（全卡型共享）：
  - 纯色底 → **纵向渐变底**（background → panel，`Image.linear_gradient` 合成；无 panel 色回退纯色）
  - **点阵纹理**（56px 网格、与文字 5% 混合的极低对比圆点，`layout.dot_texture=false` 可关）
  - **顶部品牌条**（primary 6px 贯穿）
  - **底部进度点**（当前镜头 accent 高亮 + 放大，其余与 subtext 低对比混合；
    经 `render(progress=(i, total))` 传入，合成循环与 render-one 均已接入）
- 文字卡重构（垂直居中 + 正文收入 panel 圆角面板，消除大片空黑）：
  `_hook`（金句板：panel 包裹 + 居中品牌短条）、`_text_card`（标题 + accent 下划线 + 正文面板）、
  `_summary`（要点折行 + ▍ 标记 + 面板列表）
- 底部冲突处理：`_illustration`/`_chart` 的底部标签改为左对齐，中心区让给进度点
- 其余 handler（公式/代码/图表/对话等）自动继承渐变底与进度点，排版未动
- **不做**：HTML/CSS 模板渲染器——维持 P2 评估
- 验收：hook/text_card/summary/chart 四种实卡逐张过目 ✓（渐变、纹理、进度点、面板均生效）；
  新增 2 个渲染断言测试（渐变+进度点、面板正文），2 个既有断言适配渐变底

### D. Ken Burns + xfade 微动效（已完成，实际 ~110 行）

- `_kenburns_filter`（s6 纯函数，可单测）：按镜头 id 交替四种运动（zoom-in/zoom-out/左右平移，
  幅度 1.06），smoothstep 缓动（t^2(3-2t)）避免匀速机械感；1.15x 超采样后落回原尺寸防文字发虚；
  <8 帧短镜头不启用；单帧输入 + zoompan 生成整段（避开 -loop 输入使 zoompan 每帧重置的坑）
- `_xfade_graph`（纯函数）：filter_complex 链式 xfade（0.4s，可配 `video.xfade_duration`）
  替代 concat demuxer；音轨 acrossfade 在同一接点同步收缩，声画对齐；
  总时长 = sum(d) - (n-1)*cross
- 合成循环：优先 xfade；段时长 ≤ 2*cross 或 ffmpeg 失败（SubprocessError/OSError）自动回退
  concat 无损拼接；avatar 真人镜头不参与 Ken Burns，但正常参与转场；
  既有逐卡淡入淡出保留（与 xfade 窗口互补，转场最低亮度约 87%，无暗谷）
- **实验验证**（真实 ffmpeg，2×2.5s 卡段）：xfade 成片 4.615s（期望 4.6）✓；抽帧目检：
  缓推中段文字锐利 ✓、转场中点无暗谷 ✓。过程中发现并修正 filter_complex 首对流引用缺方括号
- 验收：单测锁定 offset 数学与滤镜表达式（`test_compose_quality` 新增 2 项）；
  「成片画面在动」待第一期全流程真实成片最终确认

### E. BGM 默认开启（已完成）

- 新增 `assets/bgm/ambient_pad.m4a`：**程序合成的免版权氛围垫乐**（Am-F-C-G 和弦垫，
  32s 无缝循环，慢起慢落包络 + 立体声失谐展宽，峰值 0.25）——无第三方版权风险，随仓库分发
- `base.yaml` `bgm.path` 默认指向该资产（`${BGM_PATH:assets/bgm/ambient_pad.m4a}`，
  仍可用环境变量覆盖），volume 0.35 → 0.2（垫乐宜轻不宜抢）
- 人声闪避逻辑不变；`_prepare_bgm` 相对路径增加项目根回退解析（不依赖进程工作目录）
- **顺带修复配置插值 bug**：`.env` 中 `BGM_PATH=`（存在但为空）会让 `${BGM_PATH:默认}`
  解析成空串——`_expand_env` 改为"空串视同未设置"，对全部带默认值的环境变量生效
- 验收：19 个目标测试全绿（含新增 BGM 资产断言）；听感待真实成片确认

## 四、P1 工作台化（解决「难用」主痛点）

### A. 分镜编辑器（前端 ~250 行 + 后端 ~60 行）

- 后端：`PATCH /runs/{task_id}/storyboard`——Pydantic 校验后覆写 `storyboard.json`，
  并将 s6 之后的产物标记失效（提示需重渲染）
- 前端：分镜详情区加「编辑」模式（文案/heading/stats/messages 等字段表单化，按 SceneType 显隐）
  → 保存 → 「从 s6 重渲染」按钮（复用现有 `/tasks/{id}/resume`）
- 验收：改一处文案 → 重渲 → 5 镜规模 <1min 出新成片，LLM 阶段不重跑、不动

### B. 单卡预览进 WebUI（~40 行）

- 后端：`POST /runs/{task_id}/preview-card`（scene_id + 可选 overrides）→ 返回 PNG URL
- 前端：分镜列表每镜加「预览」按钮，弹层展示，支持改 style 即时刷新
- 验收：不离开界面完成「改样式 → 看单卡」

### C. 音效点缀（~50 行，可选）

- 预置 2-3 个无版权音效（whoosh 等），xfade 转场处 amix 混入
- 验收：转场不突兀，音量不压人声

## 五、P2 远期（P0/P1 验收后按需启动）

| 项 | 触发条件 |
|---|---|
| Remotion 动效组件（数字滚动/气泡弹出/卡片翻转） | 静态卡 + 缓推仍不满足表现力时 |
| 剪映草稿导出（pyJianYingDraft） | 确认走「AI 初稿 + 人工精修」混合流程时 |
| 多音色 · 情绪化 TTS | creator_story 对话体分角色配音需求确认时 |
| HTML/CSS 卡片渲染器（无头 Chrome 截图） | P0-C 布局升级后版面表达仍不够时 |

## 六、测试与验收

- 新增测试：render-one 冒烟（样例 storyboard 出 PNG 不抛异常）；runner 主题注入断言（fig facecolor 非白）；
  zoompan/xfade 参数与总时长单测；storyboard PATCH 校验（非法字段拒绝、s6 后产物失效标记）
- 全量回归：`uv run pytest tests -q`（本机不跑，推 GitHub 走 CI）；重点关注 `test_compose_quality`
- 端到端观感验收：code_demo + creator_story 各跑一条 → 逐镜 render-one 过目 → 出成片；
  与 20261031 成片对比确认「不再像 PPT」

## 七、风险与对策

1. **xfade 改造合成管线**：concat demuxer → filter_complex，段间重叠要计入总时长——先在单测锁时长断言
2. **Ken Burns 放大文字发虚**：渲染分辨率放大再落回；若仍明显，仅对配图/图表镜头启用缓推
3. **图表主题只影响未显式设样的图**：rcParams 天然是默认值语义，用户显式设置优先，符合预期
4. **`_new_card` 动了全部卡型**：render-one 全卡型逐张过目后再合入，避免回归

## 八、工作量分层

| 项 | 内容 | 规模 |
|---|---|---|
| P0-A | render-one 子命令 | ~60 行 |
| P0-B | 图表主题化 + 白底兜底 | ~40 行 |
| P0-C | 渐变底/标题条/进度点/圆角面板 | ~150 行 |
| P0-D | zoompan + xfade | ~80 行 |
| P0-E | BGM 默认化 | ~10 行 |
| P1-A | 分镜编辑器（前后端） | ~310 行 |
| P1-B | 单卡预览 UI | ~40 行 |
| 测试 | 4 处增量 | ~200 行 |

> 执行顺序建议：P0-A → P0-B（先行，为 C 提供迭代工具）→ P0-C → P0-D → P0-E → P1。
> P0 全部完成后跑一次真实成片对比，再决定 P1 优先级与 P2 取舍。
