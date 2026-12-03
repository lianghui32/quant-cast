"""s2 脚本与分镜：LLM 两段式生成；LLM 不可用/输出非法时降级为本地确定性构建。"""
from __future__ import annotations

import json
from pathlib import Path
import re

from ..core.pipeline import Context
from ..core.schemas import (ALLOWED_TRANSITIONS, ArticleDoc, BlockType, CodeResult,
                            ProductInfo, Scene, SceneType, SceneVisual, Storyboard)
from ..core.capabilities import reject_fallback
from ..providers.llm import create_llm

_SENT_SPLIT = re.compile(r"(?<=[。！？!?])")


def _split_sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT_SPLIT.split(text) if s.strip()]


def _truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip("，,；;") + "…"


def _preview_code(code: str, max_lines: int) -> str:
    """截取代码预览片段；超出部分加省略注释，完整代码留给引流。"""
    lines = code.splitlines()
    if len(lines) <= max_lines:
        return code
    return "\n".join(lines[:max_lines]) + "\n# ...（完整代码进群获取）"


# ---------- 数据图表（figure 块 → chart 镜头） ----------

def _resolved_figures(article: ArticleDoc) -> list[tuple[str, str]]:
    """article 的图片块 → (绝对路径, caption)。仅保留文件实际存在的条目——
    预渲染图表是量化内容包的事实素材，缺失时宁可不进分镜（跳过并留待日志），
    也不让 compose 撞上不存在的文件。"""
    out = []
    base = Path(article.source_path).parent if article.source_path else None
    for b in article.figures:
        if not b.path:
            continue
        p = Path(b.path)
        if base and not p.is_absolute():
            p = base / p
        if p.exists():
            out.append((str(p), b.text or ""))
    return out


def _figure_narration(caption: str) -> str:
    """给兜底插入的图表镜头补一句解说，避免「静默图卡」。

    原来未认领的图会被堆在免责声明之前、且 narration 为空——观众看到一堆
    没有讲解的图匆匆闪过，这正是「太模板」的观感来源之一。这里按 caption
    生成一句自然的口播，让图出现时有人在讲它。
    """
    cap = (caption or "").strip().rstrip("。")
    if not cap:
        return "看这张图，数字都在上面。"
    return f"看这张图：{cap}。"


def _inject_figure_scenes(sb: Storyboard, article: ArticleDoc) -> Storyboard:
    """把 article 的图片块补成分镜 CHART 镜头（LLM 路径可能丢图）。

    - LLM 已经排好位置的 CHART 镜头（只写了 caption、没写路径）优先绑定真实图，
      保留它所在位置与口播——这样「讲到这张图」的镜头就在说话的地方；
    - 没被认领的图**均匀散布到正文镜头之间**（而不是全堆到片尾静默闪过），
      并补一句解说旁白，让图出现时有人在讲它；
    - 顺带剔除 LLM 编造的、指向不存在文件的 CHART 镜头（事实素材宁缺毋滥）。
    """
    figs = _resolved_figures(article)
    valid_paths = {p for p, _ in figs}

    # 1) 先认领已绑定且文件真实存在的图
    used: set[str] = set()
    for s in sb.scenes:
        if s.type == SceneType.CHART and s.visual.image_path in valid_paths:
            used.add(s.visual.image_path)
    free = [(p, cap) for p, cap in figs if p not in used]

    # 2) 把「有 caption 但没路径（或路径不存在）」的 chart 镜头就地补图
    for s in sb.scenes:
        if s.type != SceneType.CHART or s.visual.image_path in valid_paths:
            continue
        if not free:
            break
        path, fig_cap = free.pop(0)
        s.visual.image_path = path
        if not s.visual.caption:
            s.visual.caption = fig_cap
        if not (s.narration or "").strip():       # 静默图卡补解说
            s.narration = _figure_narration(s.visual.caption)
        used.add(path)

    # 3) 剩下的（真的没有图或指向坏文件）剔除
    sb.scenes = [s for s in sb.scenes
                 if s.type != SceneType.CHART or Path(s.visual.image_path).exists()]
    existing = {s.visual.image_path for s in sb.scenes if s.type == SceneType.CHART}
    add_new = [(p, cap) for p, cap in figs if p not in existing]
    if not add_new:
        return sb

    # 4) 未认领的图：均匀散布到正文镜头之间，别全堆片尾。
    #    候选落点 = 免责/总结之前的正文镜头（每张图后至少隔一个正文镜头）。
    new_scenes = [Scene(id=0, type=SceneType.CHART,
                        narration=_figure_narration(cap),
                        visual=SceneVisual(caption=cap, image_path=p))
                  for p, cap in add_new]
    tail_start = len(sb.scenes)
    for i, s in enumerate(sb.scenes):
        if s.type in (SceneType.DISCLAIMER, SceneType.SUMMARY):
            tail_start = i
            break
    body = sb.scenes[:tail_start]
    tail = sb.scenes[tail_start:]
    if len(body) <= 1:
        # 正文太短（极端情况）：退回原行为，插在收尾之前
        sb.scenes = body + new_scenes + tail
    else:
        # 把 n 张图摊到 body 的 n+1 个空隙里：第 i 个正文镜头后放第
        # round((i+1)*n/len(body)) 张之前的图，保证每张图都落在中后段、不扎堆。
        merged: list[Scene] = []
        n = len(new_scenes)
        emitted = 0
        for i, sc in enumerate(body):
            merged.append(sc)
            upto = round((i + 1) * n / len(body))
            while emitted < upto:
                merged.append(new_scenes[emitted])
                emitted += 1
        while emitted < n:                     # 余数兜底（浮点取整可能漏）
            merged.append(new_scenes[emitted])
            emitted += 1
        sb.scenes = merged + tail
    for i, s in enumerate(sb.scenes):
        s.id = i + 1
    return sb


def _inject_kline_scene(sb: Storyboard, cfg, article: ArticleDoc) -> Storyboard:
    """因子故事核心镜头：把「实盘案例」演成 K 线买卖点动画。

    原分镜里「最近一次触发」是一张静态 K 线图（case_kline.png），观感雷同。
    这里把它**替换**成动态交易过程镜头：K 线逐根长出 → 信号日 ▲ → 次日买入 ▲
    → 持有 N 日 → 卖出 ▼ → 标出本笔收益。

    数据由 s6 从因子工厂库只读取（逐笔明细 + 个股日线），此处只负责：
      - 决定要不要插（仅启用了 kline_anim 的 profile，如 factor_story）；
      - 找到承载它的位置（优先替换 case_kline 那张图卡，其次插在「总结/免责」前）；
      - 写一段与动画节奏匹配的解说旁白。
    """
    if not cfg.profile.get("kline_anim"):
        return sb
    factor_id = _factor_id_of(article)
    if not factor_id:
        return sb

    title = "实盘案例：K线买卖点"
    narration = (
        "光看曲线不过瘾，看几笔真实的：上面是某一次触发那只股票的K线，"
        "黄点是信号日，红点是买入，青点是卖出，中间这段就是持有区间；"
        "下面是这次窗口里的一串交易，日期、标的、持有几天、赚还是亏。"
        "这几笔不是挑出来的特例，是这支因子最近一年反复触发的缩影。"
    )
    subtitle = "K线买卖点对照"

    visual = SceneVisual(
        kline_case=True,
        kline_factor_id=factor_id,
        kline_title=title,
        kline_code_label=subtitle,
    )

    # 1) 优先就地替换「信号案例」那张图卡：位置最贴合解说上下文
    for s in sb.scenes:
        if s.type == SceneType.CHART and "case_kline" in (s.visual.image_path or ""):
            s.type = SceneType.CHART
            s.visual = visual
            s.narration = narration
            s.duration_hint = 20.0   # 动画需要足够时长演完四幕（约 4-6 笔 × 4 秒）
            return sb

    # 2) 没有案例图卡：插在「总结/免责」之前，让实盘案例落在故事线中后段
    #    （回测成绩讲完 → 实盘案例 → 边界与风险收尾），演完还有收尾缓冲。
    insert_at = len(sb.scenes)
    for i, s in enumerate(sb.scenes):
        if s.type in (SceneType.DISCLAIMER, SceneType.SUMMARY):
            insert_at = i
            break
    insert_at = max(1, insert_at)            # 片头钩子必须保住，不能插到第 0 位
    new_scene = Scene(id=0, type=SceneType.CHART, narration=narration,
                      duration_hint=20.0, visual=visual)
    sb.scenes = sb.scenes[:insert_at] + [new_scene] + sb.scenes[insert_at:]
    for i, s in enumerate(sb.scenes):
        s.id = i + 1
    return sb


def _factor_id_of(article: ArticleDoc) -> str:
    """从内容包 meta.json 取因子 id（K 线动画要知道演绎哪支因子）。"""
    if not article.source_path:
        return ""
    try:
        meta = json.loads((Path(article.source_path).parent / "meta.json")
                          .read_text(encoding="utf-8"))
        return str((meta.get("targets") or {}).get("factor_id") or "").strip()
    except (OSError, ValueError, TypeError):
        return ""


# 冲击型镜头的转场偏好：这些镜头需要「砸」出来的观感，不走轮换池。
# 冲击型镜头的转场偏好：这些镜头需要「砸」出来的观感，不走轮换池。
# 仅在 Profile 启用转场池时生效（池未配置 = 全 fade，不改变既有观感）。
IMPACT_TRANSITIONS: dict[SceneType, str] = {
    SceneType.HOOK_TEXT: "zoomin",
    SceneType.PRICE_TAG: "slideup",
    SceneType.QUOTE_CARD: "circleopen",
    SceneType.STAT_CARD: "zoomin",
    SceneType.SYSTEM_ALERT: "wipedown",
    SceneType.CTA_END: "circleopen",
}

# 按镜头**语义**分组的转场池（去模板化的关键）：原来所有非冲击镜头都从同一个
# 池里固定顺序轮换，看两条片子会发现转场序列一模一样。这里按镜头「讲什么」
# 分配——数据/图表用横向揭示（像翻页看数据），公式/代码用纵向下落（像推导），
# 文字卡用柔和过渡，收尾用圆形揭示。同组内再轮换，避免机械重复。
TRANSITION_BY_TYPE: dict[SceneType, tuple[str, ...]] = {
    SceneType.CHART: ("wipeleft", "smoothleft", "slideleft", "wiperight"),
    SceneType.FORMULA: ("slideup", "smoothup", "vertopen"),
    SceneType.CODE: ("wipedown", "smoothdown", "slideup"),
    SceneType.TEXT_CARD: ("dissolve", "fade", "smoothleft"),
    SceneType.SUMMARY: ("circleopen", "fade"),
    SceneType.DISCLAIMER: ("fade", "fadeblack"),
}


def resolve_transitions(storyboard: Storyboard, pool: list[str]) -> Storyboard:
    """按镜头语义给分镜分配转场（全流水线唯一分配点，s2 收口）。

    - 冲击型镜头（hook/价格/金句等）用专属转场（首镜要「砸」出来）；
    - 其余镜头按语义分组取转场（图表=横向揭示、公式=纵向下落、文字卡=柔和、
      收尾=圆形揭示），同组内轮换——避免每条片子转场序列完全相同；
    - 语义组里的转场若不在 Profile 池内，回退到池内轮换，保证池仍是最终约束；
    - 显式指定过转场的镜头不覆盖（给后续人工编辑留口子）；
    - 池为空（Profile 未启用）时 auto 全部回退 fade。
    """
    valid_pool = [t for t in pool if t in ALLOWED_TRANSITIONS]
    if not valid_pool:                       # 池未启用（或全非法）：auto 回退 fade
        for sc in storyboard.scenes:
            if sc.transition == "auto":
                sc.transition = "fade"
        return storyboard
    pool_set = set(valid_pool)
    turn = 0
    for i, sc in enumerate(storyboard.scenes):
        if sc.transition != "auto":
            continue
        impact = IMPACT_TRANSITIONS.get(sc.type)
        if impact:
            sc.transition = impact           # 冲击型无条件优先（hook 要砸出来）
            continue
        if i == 0:
            sc.transition = "fade"           # 非冲击型首镜软起
            continue
        group = TRANSITION_BY_TYPE.get(sc.type)
        cands = ([t for t in group if t in pool_set] or valid_pool) if group else valid_pool
        sc.transition = cands[turn % len(cands)]
        turn += 1
    return storyboard


def resolve_voices(storyboard: Storyboard, voices_by_type: dict[str, str]) -> Storyboard:
    """按镜头类型给分镜分配音色（s2 收口，与 resolve_transitions 同款模式）。

    - LLM 显式指定的 voice_id（非默认 narrator）优先，不覆盖；
    - 其余镜头按 voice_by_scene_type 映射取值，未声明的类型保持 narrator；
    - 映射缺省（Profile 未启用多音色）时不动任何镜头。
    """
    if not voices_by_type:
        return storyboard
    for sc in storyboard.scenes:
        if sc.voice_id == "narrator":
            sc.voice_id = voices_by_type.get(sc.type.value, "narrator")
    return storyboard


# ---------- 本地确定性降级构建器（无 key / CI / LLM 输出异常时使用） ----------

def _sections(article: ArticleDoc) -> list[tuple[str, list[Block]]]:
    """按 HEADING 把正文切成有序章节（首个 heading 前的内容归「核心逻辑」）。"""
    sections: list[tuple[str, list[Block]]] = []
    cur_head, cur = "核心逻辑", []
    for b in article.blocks:
        if b.type == BlockType.HEADING:
            if cur:
                sections.append((cur_head, cur))
            cur_head, cur = b.text, []
        else:
            cur.append(b)
    if cur:
        sections.append((cur_head, cur))
    return sections


def _section_para(blocks: list[Block], max_len: int = 90) -> str:
    """章节的段落旁白（拼接截断）；无段落返回空。"""
    paras = [b.text for b in blocks if b.type == BlockType.PARAGRAPH]
    text = " ".join(paras).strip()
    return _truncate(text, max_len) if text else ""


def _section_bridge(head: str, blocks: list[Block]) -> str:
    """纯图表/公式/代码章节的桥接旁白（避免静默死段）。"""
    kinds = {b.type for b in blocks}
    if BlockType.FIGURE in kinds:
        return f"上图就是{head}的数据图表，留意曲线的形态。"
    if BlockType.MATH in kinds:
        return f"屏幕上这个公式，就是{head}的核心。"
    if BlockType.CODE in kinds:
        return f"{head}，用代码实现只要几行。"
    return f"接下来看{head}。"


def local_script(article: ArticleDoc, max_chars: int, disclaimer: str) -> str:
    """章节化口播稿：每章一段（与 local_storyboard 的镜头旁白同源同序）。"""
    sentences: list[str] = [f"{article.title}，到底是什么？一分钟讲清楚。"]
    for head, blocks in _sections(article):
        para = _section_para(blocks, 80)
        if para:
            sentences.append(para)
        elif blocks:
            sentences.append(_section_bridge(head, blocks))
    sentences.append("总结一下：理解原理、动手复现、再看回测，三步走。")
    sentences.append(disclaimer + "。")
    script = "".join(sentences)
    return _truncate(script, max_chars) if len(script) > max_chars else script


def local_storyboard(article: ArticleDoc, script: str, disclaimer: str,
                     cover_illustration: bool = False) -> Storyboard:
    """章节化分镜：镜头与旁白按章节同源生成——每个章节产出文字卡（章节段落
    旁白）与公式/代码/图表镜头（各自桥接旁白），音画由构造保证对齐，不再
    依赖句子顺序硬分配。script 参数保留签名兼容（旁白不再从中二次分配）。"""
    scenes: list[Scene] = []
    base = Path(article.source_path).parent if article.source_path else None
    fig_map: dict[str, tuple[str, str]] = {}
    for b in article.figures:
        if not b.path:
            continue
        p = Path(b.path)
        if base and not p.is_absolute():
            p = base / p
        if p.exists():
            fig_map[b.path] = (str(p), b.text or "")

    def add(type_: SceneType, visual: SceneVisual, narration: str = "") -> None:
        scenes.append(Scene(id=len(scenes) + 1, type=type_, narration=narration,
                            visual=visual))

    add(SceneType.HOOK_TEXT, SceneVisual(text=_truncate(article.title, 24)),
        narration=f"{article.title}，到底是什么？一分钟讲清楚。")
    if cover_illustration:
        add(SceneType.ILLUSTRATION,
            SceneVisual(prompt=f"{article.title}，扁平插画风格科普封面，深蓝科技感，简洁构图"),
            narration="先看一眼它长什么样。")

    seen_formula = seen_code = False
    for head, blocks in _sections(article):
        if any(k in head for k in ("风险提示", "免责")):
            # 免责章节由结尾的专属 DISCLAIMER 镜头承担，文字卡不再复读
            continue
        para = _section_para(blocks, 90)
        # 章节内镜头按原文块顺序排（图片在文字前时先出图，避免「上图是…」指空）
        group: list[tuple[int, SceneType, SceneVisual, str]] = []
        if para:
            first_text = next((i for i, b in enumerate(blocks)
                               if b.type in (BlockType.HEADING, BlockType.PARAGRAPH)), 0)
            group.append((first_text, SceneType.TEXT_CARD,
                          SceneVisual(heading=_truncate(head, 10), body=para), para))
        for idx, b in enumerate(blocks):
            if b.type == BlockType.MATH and not seen_formula:
                seen_formula = True
                group.append((idx, SceneType.FORMULA, SceneVisual(latex=b.text),
                              _section_bridge(head, blocks)))
            elif b.type == BlockType.CODE and not seen_code:
                seen_code = True
                lines = b.text.splitlines()
                group.append((idx, SceneType.CODE,
                              SceneVisual(code=b.text, language=b.language or "python",
                                          highlight_lines=list(range(1, len(lines) + 1))[:1]),
                              _section_bridge(head, blocks)))
            elif b.type == BlockType.FIGURE:
                hit = fig_map.get(b.path)
                if hit:
                    group.append((idx, SceneType.CHART,
                                  SceneVisual(caption=hit[1], image_path=hit[0]),
                                  _section_bridge(head, blocks)))
        group.sort(key=lambda item: item[0])
        # 章节多镜头：文字卡拿完整章节旁白，其余镜头静默展示（s5 用时长占位）
        ordered = [(t, v, n) for _i, t, v, n in group]
        if len(ordered) > 1:
            ordered = [(t, v, n if t == SceneType.TEXT_CARD else "") for t, v, n in ordered]
        for t, v, n in ordered:
            add(t, v, narration=n)

    add(SceneType.SUMMARY, SceneVisual(points=["理解原理", "动手复现", "再看回测"]),
        narration="总结一下：理解原理、动手复现、再看回测，三步走。")
    add(SceneType.DISCLAIMER, SceneVisual(text=disclaimer), narration=disclaimer + "。")
    return Storyboard(title=_truncate(article.title, 20),
                      hashtags=["量化交易", "Python", "科普"], scenes=scenes)


# ---------- 小说 / 网文：本地降级构建器（无 key 时保持叙事文风，不串成科普味） ----------

_DIALOGUE_RE = re.compile(r"^\s*([^：:]{1,10})[：:]\s*(.+)$")


def local_novel_script(article: ArticleDoc, max_chars: int) -> str:
    sentences = [f"{article.title}。这一章，我们慢慢讲。"]
    for b in article.blocks:
        if b.type == BlockType.PARAGRAPH:
            sentences.append(_truncate(b.text, 90))
        if sum(len(s) for s in sentences) > max_chars * 0.8:
            break
    sentences.append("欲知后事如何，点个关注，下集见。")
    script = "".join(sentences)
    return _truncate(script, max_chars) if len(script) > max_chars else script


def local_novel_storyboard(article: ArticleDoc, script: str,
                           cover_illustration: bool = False) -> Storyboard:
    scenes: list[Scene] = []

    def add(type_: SceneType, visual: SceneVisual) -> Scene:
        sc = Scene(id=len(scenes) + 1, type=type_, narration="", visual=visual)
        scenes.append(sc)
        return sc

    add(SceneType.HOOK_TEXT, SceneVisual(text=_truncate(article.title, 24)))
    if cover_illustration:
        add(SceneType.ILLUSTRATION,
            SceneVisual(prompt=f"{article.title}，电影感小说插画，深色调，氛围光影，无文字"))

    for b in article.blocks:
        if b.type != BlockType.PARAGRAPH or len(scenes) >= 12:
            continue
        text = b.text
        messages = [{"speaker": m.group(1), "text": m.group(2), "side": "left"}
                    for line in text.splitlines()
                    if (m := _DIALOGUE_RE.match(line))]
        # 对话占比过半则做成聊天框卡，否则做叙事文字卡
        if messages and len(messages) >= max(1, len(text.splitlines()) // 2):
            add(SceneType.CHAT_DIALOGUE,
                SceneVisual(heading=_truncate(article.title, 10), messages=messages))
        else:
            add(SceneType.TEXT_CARD,
                SceneVisual(heading=_truncate(article.title, 10), body=_truncate(text, 90)))

    add(SceneType.CTA_END, SceneVisual(text="下集见，点个关注不迷路"))

    sentences = _split_sentences(script)
    if sentences:
        scenes[0].narration = sentences[0]
        scenes[-1].narration = sentences[-1] if len(sentences) > 1 else ""
        middle = sentences[1:-1] if len(sentences) > 2 else []
        targets = scenes[1:-1]
        if targets and middle:
            per = max(1, (len(middle) + len(targets) - 1) // len(targets))
            for i, sc in enumerate(targets):
                sc.narration = "".join(middle[i * per:(i + 1) * per])
    return Storyboard(title=_truncate(article.title, 20),
                      hashtags=["小说", "短视频", "追更"], scenes=scenes)


# ---------- 电商带货：本地降级构建器 ----------

def local_ecom_script(product: ProductInfo, max_chars: int, disclaimer: str) -> str:
    points = product.selling_points or [product.name]
    audience = product.target_audience or "你"
    sentences = [
        f"{audience}是不是还在为「{points[0]}」烦恼？别划走，一分钟讲清楚。",
        f"这款{product.name}，{points[0]}，{points[1] if len(points) > 1 else '上手就见效'}。",
    ]
    if len(points) > 2:
        sentences.append(f"更关键的是{points[2]}，用过的人都懂。")
    if product.price:
        sentences.append(f"今天只要{product.price}，数量有限。")
    sentences.append("想要的，点击左下角小黄车。")
    sentences.append(disclaimer + "。")
    script = "".join(sentences)
    return _truncate(script, max_chars) if len(script) > max_chars else script


def local_ecom_storyboard(product: ProductInfo, script: str, disclaimer: str,
                          avatar_talking: bool = False) -> Storyboard:
    scenes: list[Scene] = []

    def add(type_: SceneType, visual: SceneVisual) -> Scene:
        sc = Scene(id=len(scenes) + 1, type=type_, narration="", visual=visual)
        scenes.append(sc)
        return sc

    hook = _truncate(f"{product.name}：{product.selling_points[0]}" if product.selling_points
                     else product.name, 24)
    if avatar_talking:
        add(SceneType.AVATAR_TALKING, SceneVisual(text=hook))
    else:
        add(SceneType.HOOK_TEXT, SceneVisual(text=hook))
    add(SceneType.PRODUCT_SHOWCASE,
        SceneVisual(product_name=product.name,
                    points=product.selling_points[:3],
                    image_path=product.image_path))
    if len(product.selling_points) > 1:
        add(SceneType.TEXT_CARD,
            SceneVisual(heading="核心卖点", body=product.selling_points[1]))
    add(SceneType.PRICE_TAG, SceneVisual(price=product.price or "¥??",
                                         original_price=product.original_price or "",
                                         text="限时优惠"))
    add(SceneType.CTA_END, SceneVisual(text="点击左下角小黄车"))

    sentences = _split_sentences(script)
    if sentences:
        scenes[0].narration = sentences[0]
        scenes[-1].narration = sentences[-1] if len(sentences) > 1 else ""
        middle = sentences[1:-1] if len(sentences) > 2 else []
        targets = scenes[1:-1]
        if targets and middle:
            per = max(1, (len(middle) + len(targets) - 1) // len(targets))
            for i, sc in enumerate(targets):
                sc.narration = "".join(middle[i * per:(i + 1) * per])
    return Storyboard(title=_truncate(product.name, 20),
                      hashtags=["好物分享", "带货", "购物"], scenes=scenes)


def llm_ecom_script(ctx: Context, product: ProductInfo) -> str:
    cfg = ctx.config
    prompt = cfg.prompt(
        "script_writer",
        max_chars=cfg.profile.get("script", {}).get("max_narration_chars", 200),
        hook_hint=cfg.profile.get("script", {}).get("hook_hint", ""),
        name=product.name,
        points="、".join(product.selling_points) or "（无）",
        price=product.price or "（未提供）",
        audience=product.target_audience or "（未提供）",
    )
    return create_llm(cfg["llm"]).chat(prompt)


def llm_ecom_storyboard(ctx: Context, product: ProductInfo, script: str) -> Storyboard:
    raw = create_llm(ctx.config["llm"]).chat(ctx.config.prompt(
        "storyboard_planner", name=product.name, price=product.price or "（未提供）",
        script=script))
    return _build_scenes(_extract_json(raw), product.name)


# ---------- 代码演示（code_demo）：本地降级构建器 + LLM 路径 ----------

def local_code_script(result: CodeResult, max_chars: int,
                      cta_text: str = "") -> str:
    """无 key 时的确定性口播：突出策略效果惊艳。配置 cta_text 时结尾引流。"""
    title = result.title or "Python 策略"
    sentences = [f"{title}，收益曲线长这样，是不是有点东西？"]
    if result.exit_code != 0:
        sentences.append("这次回测跑报错了，先看错误信息。")
    else:
        if result.stdout.strip():
            sentences.append("关键数据直接看输出，一目了然。")
        if result.figures:
            sentences.append("这张收益曲线，就是策略的核心竞争力。")
        sentences.append("策略逻辑其实就几行，重点是参数和入场时机。")
    if cta_text.strip():
        sentences.append(cta_text + "。")
    script = "".join(sentences)
    return _truncate(script, max_chars) if len(script) > max_chars else script


def local_code_storyboard(result: CodeResult, script: str,
                          cta_text: str = "",
                          code_preview_lines: int = 30) -> Storyboard:
    """确定性分镜：钩子 → 结果卡 → 图表卡 → 代码预览卡（可选引流 CTA）。"""
    scenes: list[Scene] = []

    def add(type_: SceneType, visual: SceneVisual) -> Scene:
        sc = Scene(id=len(scenes) + 1, type=type_, narration="", visual=visual)
        scenes.append(sc)
        return sc

    title = result.title or "Python 策略"
    add(SceneType.HOOK_TEXT, SceneVisual(text=_truncate(title, 24)))
    # 结果优先：先展示运行输出与图表，突出策略效果
    if result.exit_code != 0:
        add(SceneType.CODE_OUTPUT,
            SceneVisual(heading="运行报错",
                        output_text=result.stderr or result.stdout or "（无输出）",
                        is_error=True))
    else:
        if result.stdout.strip():
            add(SceneType.CODE_OUTPUT,
                SceneVisual(heading="运行结果", output_text=result.stdout))
        for i, fig in enumerate(result.figures):
            add(SceneType.CHART,
                SceneVisual(caption=f"策略收益曲线 {i + 1}" if len(result.figures) > 1 else "策略收益曲线",
                            image_path=fig))
    # 代码卡只展示预览片段（截断）
    preview = _preview_code(result.code, code_preview_lines)
    add(SceneType.CODE, SceneVisual(code=preview, language="python", highlight_lines=[1]))
    if cta_text.strip():
        add(SceneType.CTA_END, SceneVisual(text=cta_text))

    sentences = _split_sentences(script)
    if sentences:
        scenes[0].narration = sentences[0]
        scenes[-1].narration = sentences[-1] if len(sentences) > 1 else ""
        middle = sentences[1:-1] if len(sentences) > 2 else []
        targets = scenes[1:-1]
        if targets and middle:
            per = max(1, (len(middle) + len(targets) - 1) // len(targets))
            for i, sc in enumerate(targets):
                sc.narration = "".join(middle[i * per:(i + 1) * per])
    return Storyboard(title=_truncate(title, 20),
                      hashtags=["量化策略", "Python", "知识付费"], scenes=scenes)


def llm_code_script(ctx: Context, result: CodeResult) -> str:
    cfg = ctx.config
    cta = cfg.profile.get("script", {}).get("cta_text", "")
    cta_instruction = (f"结尾必须明确引导：{cta}"
                       if cta.strip() else
                       "结尾自然收尾，不要引导加群/付费，不要在视频里出现任何引流话术")
    prompt = cfg.prompt(
        "script_writer",
        max_chars=cfg.profile.get("script", {}).get("max_narration_chars", 280),
        hook_hint=cfg.profile.get("script", {}).get("hook_hint", ""),
        cta_instruction=cta_instruction,
        title=result.title,
        code=result.code[:2000],
        output=result.stdout[:1200] or "（无输出）",
        error=result.stderr[:800] or "（无报错）",
        figures="、".join(f"图表 {i + 1}" for i in range(len(result.figures))) or "（无图表）",
    )
    return create_llm(cfg["llm"]).chat(prompt)


def llm_code_storyboard(ctx: Context, result: CodeResult, script: str) -> Storyboard:
    cta = ctx.config.profile.get("script", {}).get("cta_text", "")
    cta_val = cta if cta.strip() else "（视频内不引流，自然收尾即可）"
    raw = create_llm(ctx.config["llm"]).chat(ctx.config.prompt(
        "storyboard_planner", script=script, code=result.code[:2000],
        output=result.stdout[:1200] or "（无输出）",
        error=result.stderr[:800] or "（无报错）",
        cta=cta_val,
        figures="、".join(f"图表 {i + 1}" for i in range(len(result.figures))) or "（无图表）"))
    sb = _build_scenes(_extract_json(raw), result.title)
    # 事实数据强制回填：代码 / 运行输出 / 图表路径一律用沙箱产出的真实值，
    # 防止 LLM 在复述分镜时改写代码（含数据集路径）或编造输出；代码卡只展示预览片段。
    preview_lines = int(ctx.config.profile.get("script", {}).get("code_preview_lines", 30))
    fig_iter = iter(result.figures)
    for sc in sb.scenes:
        if sc.type == SceneType.CODE:
            sc.visual.code = _preview_code(result.code, preview_lines)
            sc.visual.language = "python"
        elif sc.type == SceneType.CODE_OUTPUT:
            sc.visual.output_text = (result.stderr or result.stdout) \
                if result.exit_code != 0 else result.stdout
            sc.visual.is_error = result.exit_code != 0
        elif sc.type == SceneType.CHART:
            sc.visual.image_path = next(fig_iter, "")
    # 未配置引流文案时，移除 LLM 可能擅自生成的 CTA 镜头（引流放评论区）
    if not cta.strip():
        sb.scenes = [s for s in sb.scenes if s.type != SceneType.CTA_END]
    return sb


# ---------- LLM 路径 ----------

def _extract_json(text: str) -> dict:
    """从 LLM 输出中稳健提取 JSON。

    用 JSONDecoder.raw_decode 从每个 ``{`` 处尝试解析，兼容：
    markdown 前后缀、```json 代码块、嵌套花括号（代码片段含 ``}`` 等）。
    """
    decoder = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch != "{":
            continue
        try:
            obj, _ = decoder.raw_decode(text[i:])
            return obj
        except json.JSONDecodeError:
            continue
    raise ValueError("LLM 输出中未找到合法 JSON")


def _build_scenes(data: dict, default_title: str) -> Storyboard:
    """把 LLM 分镜 JSON 转为 Storyboard：过滤非法镜头类型/字段，空结果抛异常触发降级。"""
    raw_scenes = data.get("scenes")
    if not isinstance(raw_scenes, list) or not raw_scenes:
        raise ValueError("LLM 分镜输出缺少 scenes 列表")
    scenes: list[Scene] = []
    for s in raw_scenes:
        if not isinstance(s, dict):
            continue
        try:
            visual = s.get("visual") or {}
            scenes.append(Scene(
                id=len(scenes) + 1,
                type=SceneType(s.get("type")),
                narration=str(s.get("narration") or ""),
                voice_id=str(s.get("voice_id") or "narrator") or "narrator",
                visual=SceneVisual.model_validate(visual),
            ))
        except Exception:  # noqa: BLE001 - 单个非法镜头跳过，由下方空校验兜底
            continue
    if not scenes:
        raise ValueError("LLM 分镜输出无合法镜头")
    return Storyboard(title=str(data.get("title") or default_title)[:20],
                      hashtags=list(data.get("hashtags") or []), scenes=scenes)


def llm_script(ctx: Context, article: ArticleDoc) -> str:
    cfg = ctx.config
    prompt = cfg.prompt(
        "script_writer",
        max_chars=cfg.profile.get("script", {}).get("max_narration_chars", 280),
        hook_hint=cfg.profile.get("script", {}).get("hook_hint", ""),
        title=article.title,
        body=_truncate(article.plain_text, 2000),
    )
    return create_llm(cfg["llm"]).chat(prompt)


def llm_storyboard(ctx: Context, article: ArticleDoc, script: str) -> Storyboard:
    cfg = ctx.config
    codes = "\n\n".join(f"```{c.language}\n{c.text}\n```" for c in article.codes) or "（无）"
    figures = "\n".join(
        f"- 图表 {i}：{b.text or '（无说明）'}" for i, b in enumerate(article.figures, 1)
    ) or "（无）"
    prompt = cfg.prompt(
        "storyboard_planner", script=script,
        formulas="\n".join(article.formulas) or "（无）", codes=codes,
        figures=figures,
        disclaimer=cfg["qc"].get("disclaimer_text", ""),
    )
    raw = create_llm(cfg["llm"]).chat(prompt)
    return _build_scenes(_extract_json(raw), article.title)


def run(ctx: Context) -> None:
    cfg = ctx.config
    max_chars = cfg.profile.get("script", {}).get("max_narration_chars", 280)
    disclaimer = cfg["qc"].get("disclaimer_text", "")
    parser = cfg.profile.get("parser", "markdown_article")
    # 转场池：Profile 级优先，回退全局 video.transition_pool；空池 = 全 fade（兼容旧行为）
    pool = list(cfg.profile.get("transitions", {}).get("pool")
                or cfg["video"].get("transition_pool") or [])
    # 多音色：镜头类型 → 音色键映射（LLM 显式 voice_id 优先；缺省不动任何镜头）
    voices_by_type = dict(cfg.profile.get("voice_by_scene_type") or {})

    # —— 代码演示分支 ——
    if parser == "code_file":
        result = CodeResult.model_validate_json(
            ctx.artifact("code_result.json").read_text(encoding="utf-8"))
        cta_text = cfg.profile.get("script", {}).get("cta_text", "")
        preview_lines = int(cfg.profile.get("script", {}).get("code_preview_lines", 30))
        try:
            script = llm_code_script(ctx, result)
            if not script.strip():
                raise ValueError("LLM 返回空脚本")
            ctx.logger.info("代码脚本由 LLM 生成（%d 字）", len(script))
        except Exception as exc:  # noqa: BLE001
            reject_fallback(cfg, "llm", exc)   # strict 下拒绝降级
            ctx.logger.warning("LLM 代码脚本不可用（%s），使用本地降级构建", exc)
            script = local_code_script(result, max_chars, cta_text=cta_text)
        try:
            storyboard = llm_code_storyboard(ctx, result, script)
            ctx.logger.info("代码分镜由 LLM 生成（%d 个镜头）", len(storyboard.scenes))
        except Exception as exc:  # noqa: BLE001
            reject_fallback(cfg, "llm", exc)
            ctx.logger.warning("LLM 代码分镜不可用（%s），使用本地降级构建", exc)
            storyboard = local_code_storyboard(result, script, cta_text=cta_text,
                                               code_preview_lines=preview_lines)
        storyboard = resolve_transitions(storyboard, pool)
        storyboard = resolve_voices(storyboard, voices_by_type)
        (ctx.task_dir / "script.txt").write_text(script, encoding="utf-8")
        ctx.save_json_artifact("storyboard.json", storyboard)
        return

    # —— 电商带货分支 ——
    if parser == "product_card":
        product = ProductInfo.model_validate_json(
            ctx.artifact("product.json").read_text(encoding="utf-8"))
        try:
            script = llm_ecom_script(ctx, product)
            if not script.strip():
                raise ValueError("LLM 返回空脚本")
            ctx.logger.info("电商脚本由 LLM 生成（%d 字）", len(script))
        except Exception as exc:  # noqa: BLE001
            reject_fallback(cfg, "llm", exc)
            ctx.logger.warning("LLM 电商脚本不可用（%s），使用本地降级构建", exc)
            script = local_ecom_script(product, max_chars, disclaimer)
        try:
            storyboard = llm_ecom_storyboard(ctx, product, script)
            ctx.logger.info("电商分镜由 LLM 生成（%d 个镜头）", len(storyboard.scenes))
        except Exception as exc:  # noqa: BLE001
            reject_fallback(cfg, "llm", exc)
            ctx.logger.warning("LLM 电商分镜不可用（%s），使用本地降级构建", exc)
            storyboard = local_ecom_storyboard(
                product, script, disclaimer,
                avatar_talking=bool(cfg.profile.get("avatar_talking")))
        storyboard = resolve_transitions(storyboard, pool)
        storyboard = resolve_voices(storyboard, voices_by_type)
        (ctx.task_dir / "script.txt").write_text(script, encoding="utf-8")
        ctx.save_json_artifact("storyboard.json", storyboard)
        return

    # —— 量化科普分支 ——
    article = ArticleDoc.model_validate_json(ctx.artifact("article.json").read_text(encoding="utf-8"))
    script, storyboard = "", None
    try:
        script = llm_script(ctx, article)
        if not script.strip():
            raise ValueError("LLM 返回空脚本")
        ctx.logger.info("脚本由 LLM 生成（%d 字）", len(script))
    except Exception as exc:  # noqa: BLE001 - 明确降级策略
        reject_fallback(cfg, "llm", exc)
        ctx.logger.warning("LLM 脚本不可用（%s），使用本地降级构建", exc)
        script = (local_novel_script(article, max_chars)
                  if cfg.profile_name == "novel"
                  else local_script(article, max_chars, disclaimer))

    try:
        storyboard = llm_storyboard(ctx, article, script)
        ctx.logger.info("分镜由 LLM 生成（%d 个镜头）", len(storyboard.scenes))
    except Exception as exc:  # noqa: BLE001
        reject_fallback(cfg, "llm", exc)
        ctx.logger.warning("LLM 分镜不可用（%s），使用本地降级构建", exc)
        if cfg.profile_name == "novel":
            storyboard = local_novel_storyboard(
                article, script,
                cover_illustration=bool(cfg.profile.get("cover_illustration")))
        else:
            storyboard = local_storyboard(article, script, disclaimer,
                                          cover_illustration=bool(cfg.profile.get("cover_illustration")))

    # 数据图表镜头：article 的 figure 块强制入镜（LLM 可能丢图），并剔除指向
    # 不存在文件的 CHART 镜头——事实素材宁缺毋滥
    storyboard = _inject_figure_scenes(storyboard, article)
    # 实测版核心镜头：把「最近一次信号案例」演成 K 线买卖点动画，取代静态图卡。
    storyboard = _inject_kline_scene(storyboard, cfg, article)
    storyboard = resolve_transitions(storyboard, pool)
    storyboard = resolve_voices(storyboard, voices_by_type)
    (ctx.task_dir / "script.txt").write_text(script, encoding="utf-8")
    ctx.save_json_artifact("storyboard.json", storyboard)
