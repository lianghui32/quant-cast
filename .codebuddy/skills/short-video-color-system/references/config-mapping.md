# 语义色 → 配置键 → 代码位置 映射

## 1. YAML 色键契约（configs/styles/*.yaml）

| YAML 键 | 语义 | 深色参考值 | 亮色参考值 |
|---|---|---|---|
| `background` | 卡片/画面底色，决定字幕明暗自动派生 | `#0E1420` | `#FFF6EC` |
| `panel` | 公式/代码面板衬底 | `#1A2333` | `#FFFFFF` |
| `primary` | 标题、分点序号、产品名、CTA 面板填充 | `#4DA3FF` | `#FF5C33` |
| `accent` | **关键词高亮**：hook 首行、公式、价格大字、summary  bullet、装饰条 | `#FFEB3B` | `#E63B2E` |
| `warning` | 风险提示/禁忌小字（disclaimer 场景） | `#FF6B6B` | `#D93025` |
| `text` | 正文 | `#E8EEF7` | `#2B2B2B` |
| `subtext` | 次要信息：logo、划线原价、标签 | `#9AA7BC` | `#8A8A8A` |
| `code_bg` | 代码面板背景 | `#101826` | `#FFFFFF` |
| `code_highlight` | 代码高亮行底色 | `#23344F` | `#FFF0D9` |

> 旧风格文件可能没有 `warning` 键：`s6_compose.py` 用 `.get("warning", subtext)` 回退，`SceneItem.tsx` 用 `theme.warning ?? theme.subtext` 回退。新增风格文件时应补齐该键。

## 2. YAML → remotion/src/theme.ts 字段

| YAML 键 | theme.ts 字段 |
|---|---|
| `background` | `background` |
| `panel` | `panel` |
| `primary` | `primary` |
| `accent` | `accent` |
| `warning` | `warning` |
| `text` | `text` |
| `subtext` | `subtext` |
| `code_bg` | `codeBg` |
| `code_highlight` | `codeHighlight` |

`DARK` ↔ `quant_dark.yaml`，`BRIGHT` ↔ `promo_bright.yaml`，逐键同值。改 YAML 必须同步改 theme.ts。

## 3. accent / primary 在渲染代码中的使用点

### src/quant_cast/stages/s6_compose.py（CardRenderer，ffmpeg_card 渲染器）

| 场景方法 | accent 用途 | primary 用途 |
|---|---|---|
| `_hook` | 首行大字高亮 | 底部装饰条 |
| `_text_card` | 标题下装饰条 | 标题字 |
| `_formula` | 公式颜色（matplotlib） | — |
| `_code` | —（用 code_highlight） | — |
| `_summary` | 要点 bullet `▍` | "要点回顾"标题 |
| `_disclaimer` | —（用 warning） | — |
| `_product_showcase` | 标题下装饰条 | 产品名 + `√` |
| `_price_tag` | **价格大字** | "限时优惠"引导语 |
| `_cta_end` | — | CTA 面板填充（白字） |
| `_illustration` | — | 占位面板描边/标签 |

### remotion/src/SceneItem.tsx（remotion 渲染器）

HookCard / FormulaCard / SummaryCard bullet / PriceTagCard 价格大字用 `theme.accent`；
TextCard 标题 / ProductShowcaseCard 产品名 / CtaCard 面板用 `theme.primary`；DisclaimerCard 用 `theme.warning`。

## 4. 字幕（两种渲染器共用，src/quant_cast/stages/s6_compose.py::_subtitle_style）

- ASS 烧录：`PrimaryColour` 按 `style.colors.background` 亮度自动派生（亮底 >128 → 深灰 `#141414`，深底 → 白 `#FFFFFF`），也可在 `base.yaml` 的 `subtitle.primary_colour` 显式覆盖。
- 固定配置：`OutlineColour=&H80000000`（半透明黑描边）、`BackColour=&H80000000`、`Outline=3`、`Shadow=1`、`Alignment=2`、`MarginV=30`——即"白字黑描边"安全解，**不需要也不应该为字幕配彩色**。
- 字幕关键词高亮属于"下一级需求"（ASS override tag），当前不在契约内；先用卡片级 accent 覆盖 hook/price/formula 场景。

## 5. 新增风格 Profile 的检查单

1. 复制 `quant_dark.yaml` 或 `promo_bright.yaml`，按背景明暗选配色列
2. 补齐全部 9 个色键（含 `warning`）
3. 在 `theme.ts` 增加对应 Theme 常量并在 `Video.tsx::pickTheme` 接线（如按 profile 判断）
4. 跑 `scripts/check_contrast.py --styles-dir configs/styles` 全 PASS
5. 渲染 hook / price_tag / disclaimer 三张卡片人工确认
