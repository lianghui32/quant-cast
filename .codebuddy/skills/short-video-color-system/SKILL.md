---
name: short-video-color-system
description: 抖音/剪映风短视频配色设计与校验。当需要设计或修改短视频视觉风格 YAML、字幕配色、关键词高亮色、卡片场景配色（hook/price_tag/formula/summary 等），新增内容 Profile 的风格配置，或排查"字幕看不清/画面不吸引人/完播率低"等配色问题时使用本技能。提供经数据验证的配色方案、QuantCast 配置映射表与 WCAG 对比度校验脚本。
---

# 抖音短视频配色系统（剪映风）

## Overview

为抖音 9:16 竖屏短视频设计与校验配色：关键词高亮、字幕、卡片场景三层色彩体系。
核心原则：**先保证任何背景下的可读性（白字 + 黑描边），再把颜色只给单个关键词**；
70–85% 用户静音刷视频，高对比字幕是留存的基础设施，不是装饰。

## 配色速查（按背景明暗二选一）

| 语义 | 深色底（quant_dark） | 亮色底（promo_bright） | 说明 |
|---|---|---|---|
| 正文/字幕 | 白 `#FFFFFF` + 黑描边 | 白或深灰 `#141414` + 黑描边 | 永远配描边 + 阴影 |
| 关键词高亮 | **亮黄 `#FFEB3B`** | **红 `#E63B2E`** | 深色底黄字 8.5:1 AAA、留存 +23%；**亮底禁用黄字**（黄配白底仅 1.07:1） |
| 标题/结构 | 冷蓝 `#4DA3FF` | 促销橙红 `#FF5C33` | 专业信任 / 促销氛围 |
| 风险提示 | 淡红 `#FF6B6B` | 深红 `#D93025` | 小字，合规声明/禁忌 |

强调节奏：每 5–8 秒一个高亮锚点；每句最多 1 个关键词，全片高亮 ≤3 处；单行 ≤14 字。

## 工作流

1. **确定背景明暗**——先看 `configs/styles/*.yaml` 的 `colors.background`，用 `scripts/check_contrast.py` 算亮度，再选配色列（深色列 or 亮色列）。禁止跨列取色（如在亮底上用黄字）。
2. **改 YAML**——按上方语义表设置 `colors`，只改色值不改键名（键名契约见 `references/config-mapping.md`）。
3. **同步 Remotion 主题**——`remotion/src/theme.ts` 的 `DARK`/`BRIGHT` 必须与对应 YAML 逐键同值，否则两种渲染器画面不一致。
4. **跑校验**——`uv run python scripts/check_contrast.py`（在 skill 目录下执行，自动定位项目根），全部 PASS 才算过。
5. **渲染验证**——用 CardRenderer 渲染 hook / price_tag / disclaimer 三类卡片各一张，确认高亮色在成片背景上醒目、字幕可读。

## 红线（命中任意一条即返工）

- 黄字/浅色字无黑描边；亮底上用黄字
- 红/绿作为**唯一**区分手段（色盲高危对）；红/绿大面积作主色
- 整行字幕上彩色（颜色只给单个关键词）；同一行 ≥3 种亮色
- 渐变字用于正片字幕/关键词（动态画面上对比度不可控；渐变只允许出现在标题字和片尾 Logo）
- 细体字（字重 <700）配任何颜色

## Resources

- `references/color-research.md` — 配色依据：各颜色 WCAG 对比度实测、留存/完播率数据、剪映生态观察、来源链接。被质疑"为什么用这个色"时查阅。
- `references/config-mapping.md` — 语义色 → YAML 键 → `remotion/src/theme.ts` 字段 → `s6_compose.py` 使用位置的完整映射；新增 Profile 或新场景类型时先读它。
- `scripts/check_contrast.py` — WCAG 对比度校验器：读取 `configs/styles/*.yaml`，对每个色键计算与背景的对比度并给出 PASS/FAIL 与修复建议。支持 `--styles-dir` 参数校验任意风格目录。
