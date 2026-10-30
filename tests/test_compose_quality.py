import numpy as np
import pytest

from quant_cast.core.config import load_config
from quant_cast.core.schemas import Scene, SceneType, SceneVisual
from quant_cast.stages.s6_compose import CardRenderer, _hex_luma, _subtitle_style


def test_hex_luma():
    assert _hex_luma("#000000") == 0.0
    assert _hex_luma("#FFFFFF") == 255.0
    assert _hex_luma("#0E1420") < 128      # 深色背景
    assert _hex_luma("#FFF6EC") > 128      # 浅色背景


def test_subtitle_colour_adapts_to_background():
    dark = load_config("quant_sci")        # quant_dark 背景 #0E1420（深）
    bright = load_config("ecom_selling")   # promo_bright 背景 #FFF6EC（浅）
    assert "&H00FFFFFF" in _subtitle_style(dark)     # 深背景 → 白字
    assert "&H00141414" in _subtitle_style(bright)   # 浅背景 → 深字
    # 抖音大字幕：粗描边 + 阴影
    assert "Outline=3" in _subtitle_style(dark)
    assert "Shadow=1" in _subtitle_style(bright)


def _renderer(w: int = 720, h: int = 1280) -> CardRenderer:
    try:
        return CardRenderer(load_config("quant_sci").style, w, h)
    except Exception:  # noqa: BLE001 - 缺中文字体的环境跳过渲染类测试
        pytest.skip("缺少配置的中文字体，跳过卡片渲染测试")


def test_illustration_image_never_enters_caption_band(tmp_path):
    """回归：插画卡片图片不得侵入底部标签带（旧实现说明条与配图重叠）。"""
    from PIL import Image

    src = tmp_path / "src.png"
    Image.new("RGB", (720, 1280), (255, 0, 0)).save(src)   # 纯红，便于检测越界

    renderer = _renderer()
    scene = Scene(id=1, type=SceneType.ILLUSTRATION,
                  visual=SceneVisual(prompt="动量因子科普封面", image_path=str(src)))
    out = tmp_path / "card.png"
    renderer.render(scene, out)

    card = Image.open(out).convert("RGB")
    w, h = card.size
    tag_h = int(renderer.font_small.size * renderer.line_spacing * 2)
    band = np.asarray(card.crop((0, h - tag_h, w, h)))
    top = np.asarray(card.crop((0, 0, w, h - tag_h)))
    red = np.array((255, 0, 0), dtype=np.uint8)
    # 标签带内只允许背景色与标签文字，绝不出现图片像素（纯红）
    assert not (band == red).all(axis=-1).any()
    # 图片本身确实被渲染进了上部区域
    assert (top == red).all(axis=-1).any()


def test_illustration_without_image_falls_back_to_panel(tmp_path):
    """无配图时应渲染占位面板（含提示词），且不抛异常。"""
    renderer = _renderer()
    scene = Scene(id=1, type=SceneType.ILLUSTRATION,
                  visual=SceneVisual(prompt="未生成时的提示词"))
    out = tmp_path / "card.png"
    renderer.render(scene, out)
    assert out.exists() and out.stat().st_size > 0
