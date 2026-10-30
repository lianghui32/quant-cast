"""s1 内容解析：Markdown 文章 → 结构化 ArticleDoc（标题/段落/代码/公式）。"""
from __future__ import annotations

import json
import re

from ..core.pipeline import Context
from ..core.schemas import ArticleDoc, Block, BlockType, ProductInfo

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_CODE_FENCE = re.compile(r"^```(\w*)\s*$")
_MATH_BLOCK = re.compile(r"^\$\$\s*$")
_INLINE_MATH = re.compile(r"\$([^$\n]+)\$")


def parse_markdown(text: str) -> ArticleDoc:
    blocks: list[Block] = []
    title = ""
    para_buf: list[str] = []
    in_code, code_lang, code_buf = False, "", []
    in_math, math_buf = False, []

    def flush_para() -> None:
        if para_buf:
            joined = " ".join(l.strip() for l in para_buf).strip()
            if joined:
                blocks.append(Block(type=BlockType.PARAGRAPH, text=joined))
            para_buf.clear()

    for raw in text.splitlines():
        line = raw.rstrip()
        fence = _CODE_FENCE.match(line)
        if fence:
            if in_code:
                blocks.append(Block(type=BlockType.CODE, text="\n".join(code_buf),
                                    language=code_lang or "python"))
                code_buf, in_code = [], False
            else:
                flush_para()
                in_code, code_lang = True, fence.group(1)
            continue
        if in_code:
            code_buf.append(raw.rstrip("\n"))
            continue
        if _MATH_BLOCK.match(line):
            if in_math:
                blocks.append(Block(type=BlockType.MATH, text="\n".join(math_buf).strip()))
                math_buf, in_math = [], False
            else:
                flush_para()
                in_math = True
            continue
        if in_math:
            math_buf.append(line)
            continue

        heading = _HEADING.match(line)
        if heading:
            flush_para()
            level, htext = len(heading.group(1)), heading.group(2).strip()
            if level == 1 and not title:
                title = htext
            blocks.append(Block(type=BlockType.HEADING, text=htext, level=level))
            continue
        if not line.strip():
            flush_para()
            continue
        # 行内公式 $...$ 提取为独立 math 块；段落文本剥离公式记号，避免污染 LLM prompt
        for m in _INLINE_MATH.finditer(line):
            blocks.append(Block(type=BlockType.MATH, text=m.group(1).strip()))
        para_buf.append(_INLINE_MATH.sub("", line))
    flush_para()

    if not title:
        title = next((b.text for b in blocks if b.type == BlockType.HEADING), "未命名主题")
    return ArticleDoc(title=title, blocks=blocks)


def parse_product_card(text: str) -> ProductInfo:
    """解析商品卡 JSON（也可容忍纯 Markdown 键值列表，便于运营手工填写）。"""
    try:
        return ProductInfo.model_validate_json(text)
    except Exception:
        # 退化：简单 `键: 值` 文本
        data: dict[str, object] = {"selling_points": []}
        for line in text.splitlines():
            if ":" in line or "：" in line:
                k, _, v = line.partition(":" if ":" in line else "：")
                k, v = k.strip(), v.strip()
                if k in ("name", "price", "original_price", "target_audience", "image_path"):
                    data[k] = v
                elif k in ("selling_points", "卖点"):
                    data.setdefault("selling_points", []).append(v)  # type: ignore[union-attr]
        return ProductInfo(**data)


def run(ctx: Context) -> None:
    if not ctx.input_path or not ctx.input_path.exists():
        raise FileNotFoundError(f"输入文件不存在: {ctx.input_path}")
    text = ctx.input_path.read_text(encoding="utf-8")
    parser = ctx.config.profile.get("parser", "markdown_article")

    if parser == "product_card":
        product = parse_product_card(text)
        product.source = str(ctx.input_path)
        ctx.save_json_artifact("product.json", product)
        ctx.logger.info("商品卡解析完成：%s（卖点 %d 条）", product.name,
                        len(product.selling_points))
        return

    article = parse_markdown(text)
    article.source_path = str(ctx.input_path)
    ctx.save_json_artifact("article.json", article)
    ctx.logger.info("解析完成：%d 个块（公式 %d，代码 %d）",
                    len(article.blocks), len(article.formulas), len(article.codes))
