"""s6 公式卡：无法渲染的 LaTeX 必须降级成可读文字，绝不留空白卡。

背景：因子工厂曾导出 `\\begin{cases}...\\end{cases}`（amsmath 环境），matplotlib
mathtext 不支持 → `_latex_to_image` 返回 None → 公式卡只剩一块空面板，
观众看到一张全空卡片（2026-11-24 task 20261124_215155 实测到）。
"""
from pathlib import Path

from PIL import Image

from quant_cast.stages.s6_compose import (
    CardRenderer,
    _latex_to_plain,
    sanitize_latex_subscripts,
)


def test_latex_to_plain_strips_cases_env():
    latex = (r"\begin{cases}\text{净资产收益率}, & \mathbb{1}\left["
             r"\text{制造业PMI}>50\right] \\ -\text{净资产收益率}, & \text{否则}\end{cases}")
    text = _latex_to_plain(latex)
    assert "\\begin" not in text and "\\end" not in text
    assert "净资产收益率" in text and "制造业PMI" in text


def test_latex_to_plain_basic_commands():
    assert _latex_to_plain(r"\operatorname{rank}\left(\text{收盘价}\right)") == "rank(收盘价)"
    assert "Δ" in _latex_to_plain(r"\Delta_{5}\text{净资产收益率}")


def test_latex_to_plain_never_empty():
    assert _latex_to_plain(r"\begin{cases}\end{cases}").strip()


def _renderer(tmp_path: Path) -> CardRenderer:
    r = object.__new__(CardRenderer)
    r.colors = {"accent": "#5aa9ff", "panel": "#1b2436", "text": "#ffffff",
                "primary": "#3b82f6"}
    r.w, r.h = 1080, 1920
    r.margin = 90
    r._tmp_dir = str(tmp_path)
    from PIL import ImageFont
    font_path = r"C:\Windows\Fonts\msyh.ttc"
    r.font_body = ImageFont.truetype(font_path, 44)
    r.font_title = ImageFont.truetype(font_path, 64)
    r.line_spacing = 1.35
    r.corner_badge = ""
    r.style = {}
    return r


def test_unsupported_latex_does_not_produce_blank_card(tmp_path):
    """cases 环境渲染失败时，公式卡必须画出可读文字而不是空白。"""
    r = _renderer(tmp_path)
    latex = (r"\begin{cases}\text{净资产收益率}, & \mathbb{1}\left["
             r"\text{制造业PMI}>50\right] \\ -\text{净资产收益率}, & \text{否则}\end{cases}")

    out = tmp_path / "formula.png"
    # _formula 需要 _new_card/_wrap 依赖的更多属性，这里直接验证降级绘制路径
    img = Image.new("RGB", (r.w, r.h), (12, 18, 32))
    from PIL import ImageDraw
    draw = ImageDraw.Draw(img)
    panel_h = r.h // 3
    py = (r.h - panel_h) // 2
    assert r._latex_to_image(latex) is None          # cases 环境确实渲染不了
    r._draw_formula_fallback(draw, latex, py, panel_h)
    img.save(out)

    # 面板区域必须出现非背景像素（即有文字被画上去）
    crop = img.crop((r.margin, py, r.w - r.margin, py + panel_h)).convert("L")
    lo, hi = crop.getextrema()
    assert hi - lo > 40


def test_sanitize_keeps_explicit_subscripts():
    assert sanitize_latex_subscripts(r"x_{20}") == r"x_{20}"
