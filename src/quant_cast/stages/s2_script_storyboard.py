"""s2 脚本与分镜：LLM 两段式生成；LLM 不可用/输出非法时降级为本地确定性构建。"""
from __future__ import annotations

import json
import re

from ..core.pipeline import Context
from ..core.schemas import (ArticleDoc, BlockType, ProductInfo, Scene, SceneType,
                            SceneVisual, Storyboard)
from ..providers.llm import create_llm

_SENT_SPLIT = re.compile(r"(?<=[。！？!?])")


def _split_sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT_SPLIT.split(text) if s.strip()]


def _truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip("，,；;") + "…"


# ---------- 本地确定性降级构建器（无 key / CI / LLM 输出异常时使用） ----------

def local_script(article: ArticleDoc, max_chars: int, disclaimer: str) -> str:
    sentences: list[str] = [f"{article.title}，到底是什么？一分钟讲清楚。"]
    for b in article.blocks:
        if b.type == BlockType.PARAGRAPH:
            sentences.append(_truncate(b.text, 80))
        if sum(len(s) for s in sentences) > max_chars * 0.7:
            break
    if article.formulas:
        sentences.append("屏幕上这个公式就是它的核心定义，记住这个形式就够了。")
    if article.codes:
        sentences.append("用 Python 实现只要几行，关键代码我现在放出来。")
    sentences.append("总结一下：理解原理、动手复现、再看回测，三步走。")
    sentences.append(disclaimer + "。")
    script = "".join(sentences)
    return _truncate(script, max_chars) if len(script) > max_chars else script


def local_storyboard(article: ArticleDoc, script: str, disclaimer: str,
                     cover_illustration: bool = False) -> Storyboard:
    scenes: list[Scene] = []

    def add(type_: SceneType, visual: SceneVisual) -> Scene:
        sc = Scene(id=len(scenes) + 1, type=type_, narration="", visual=visual)
        scenes.append(sc)
        return sc

    add(SceneType.HOOK_TEXT, SceneVisual(text=_truncate(article.title, 24)))
    if cover_illustration:
        add(SceneType.ILLUSTRATION,
            SceneVisual(prompt=f"{article.title}，扁平插画风格科普封面，深蓝科技感，简洁构图"))

    current_heading = "核心逻辑"
    for b in article.blocks:
        if b.type == BlockType.HEADING:
            current_heading = b.text
        elif b.type == BlockType.PARAGRAPH and len(scenes) < 4:
            add(SceneType.TEXT_CARD,
                SceneVisual(heading=_truncate(current_heading, 10), body=_truncate(b.text, 90)))
        elif b.type == BlockType.MATH and not any(s.type == SceneType.FORMULA for s in scenes):
            add(SceneType.FORMULA, SceneVisual(latex=b.text))
        elif b.type == BlockType.CODE and not any(s.type == SceneType.CODE for s in scenes):
            lines = b.text.splitlines()
            add(SceneType.CODE, SceneVisual(code=b.text, language=b.language or "python",
                                            highlight_lines=list(range(1, len(lines) + 1))[:1]))

    add(SceneType.SUMMARY, SceneVisual(points=["理解原理", "动手复现", "再看回测"]))
    add(SceneType.DISCLAIMER, SceneVisual(text=disclaimer))

    # 把脚本按句子顺序分配到各镜头：hook 拿首句，disclaimer 拿末句，其余顺序填充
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
    prompt = cfg.prompt(
        "storyboard_planner", script=script,
        formulas="\n".join(article.formulas) or "（无）", codes=codes,
        disclaimer=cfg["qc"].get("disclaimer_text", ""),
    )
    raw = create_llm(cfg["llm"]).chat(prompt)
    return _build_scenes(_extract_json(raw), article.title)


def run(ctx: Context) -> None:
    cfg = ctx.config
    max_chars = cfg.profile.get("script", {}).get("max_narration_chars", 280)
    disclaimer = cfg["qc"].get("disclaimer_text", "")
    parser = cfg.profile.get("parser", "markdown_article")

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
            ctx.logger.warning("LLM 电商脚本不可用（%s），使用本地降级构建", exc)
            script = local_ecom_script(product, max_chars, disclaimer)
        try:
            storyboard = llm_ecom_storyboard(ctx, product, script)
            ctx.logger.info("电商分镜由 LLM 生成（%d 个镜头）", len(storyboard.scenes))
        except Exception as exc:  # noqa: BLE001
            ctx.logger.warning("LLM 电商分镜不可用（%s），使用本地降级构建", exc)
            storyboard = local_ecom_storyboard(
                product, script, disclaimer,
                avatar_talking=bool(cfg.profile.get("avatar_talking")))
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
        ctx.logger.warning("LLM 脚本不可用（%s），使用本地降级构建", exc)
        script = (local_novel_script(article, max_chars)
                  if cfg.profile_name == "novel"
                  else local_script(article, max_chars, disclaimer))

    try:
        storyboard = llm_storyboard(ctx, article, script)
        ctx.logger.info("分镜由 LLM 生成（%d 个镜头）", len(storyboard.scenes))
    except Exception as exc:  # noqa: BLE001
        ctx.logger.warning("LLM 分镜不可用（%s），使用本地降级构建", exc)
        if cfg.profile_name == "novel":
            storyboard = local_novel_storyboard(
                article, script,
                cover_illustration=bool(cfg.profile.get("cover_illustration")))
        else:
            storyboard = local_storyboard(article, script, disclaimer,
                                          cover_illustration=bool(cfg.profile.get("cover_illustration")))

    (ctx.task_dir / "script.txt").write_text(script, encoding="utf-8")
    ctx.save_json_artifact("storyboard.json", storyboard)
