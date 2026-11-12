"""贴纸/Lottie 叠加测试：OverlaySpec 校验、Pillow 合成像素断言、lottie 资产与 Remotion 接线。"""
import json
from pathlib import Path

import pytest

from quant_cast.core.schemas import OverlaySpec

try:
    from quant_cast.stages.s6_compose import CardRenderer
except Exception:  # noqa: BLE001 - 缺依赖时卡渲染测试自动跳过
    CardRenderer = None


def test_overlay_spec_validation():
    """OverlaySpec：九宫格/类型枚举与 scale/opacity 边界。"""
    o = OverlaySpec(type="image", path="assets/stickers/x.png", position="center")
    assert o.position == "center" and o.scale == 1.0 and o.opacity == 1.0
    o = OverlaySpec(type="lottie", path="assets/lotties/bounce_dot.json", scale=0.5,
                    opacity=0.5)
    assert o.type == "lottie"
    with pytest.raises(Exception):
        OverlaySpec(type="video", path="x.mp4")          # 非法类型
    with pytest.raises(Exception):
        OverlaySpec(position="middle-center")            # 非九宫格
    with pytest.raises(Exception):
        OverlaySpec(scale=5.0)                           # 超界
    with pytest.raises(Exception):
        OverlaySpec(opacity=1.5)                         # 超界


def _renderer():
    from quant_cast.core.config import load_config
    try:
        return CardRenderer(load_config("quant_sci").style, 720, 1280)
    except Exception:  # noqa: BLE001
        pytest.skip("缺少配置的中文字体，跳过贴纸合成测试")


def test_overlay_composite_pixel(tmp_path):
    """Pillow 合成：贴纸像素出现在九宫格指定位置，透明度生效。"""
    import numpy as np
    from PIL import Image

    renderer = _renderer()
    scene_card = tmp_path / "card.png"
    scene = type("S", (), {"visual": type("V", (), {"overlay": None})()})()  # 占位不触发
    from quant_cast.core.schemas import Scene, SceneType, SceneVisual
    scene = Scene(id=1, type=SceneType.TEXT_CARD,
                  visual=SceneVisual(heading="贴纸测试"))
    renderer.render(scene, scene_card)

    sticker = tmp_path / "sticker.png"
    Image.new("RGBA", (100, 100), (255, 0, 0, 255)).save(sticker)   # 纯红不透明贴纸

    overlay = OverlaySpec(type="image", path=str(sticker), position="bottom-right",
                          margin=20)
    renderer._apply_overlay(scene_card, overlay)

    card = np.asarray(Image.open(scene_card).convert("RGB"))
    # 右下角（距边 20px，贴纸中心）应为纯红
    y, x = 1280 - 20 - 50, 720 - 20 - 50
    assert tuple(card[y, x]) == (255, 0, 0)
    # 中心不受影响（贴纸在右下角）
    assert tuple(card[400, 360]) != (255, 0, 0)


def test_overlay_lottie_and_missing_fail_soft(tmp_path):
    """lottie 类型 ffmpeg_card 跳过；素材缺失 fail-soft，两种情况卡片都保持原样。"""
    import numpy as np
    from PIL import Image

    renderer = _renderer()
    from quant_cast.core.schemas import Scene, SceneType, SceneVisual
    scene = Scene(id=1, type=SceneType.TEXT_CARD, visual=SceneVisual(heading="测试"))
    card = tmp_path / "card.png"
    renderer.render(scene, card)
    before = np.asarray(Image.open(card).convert("RGB"))

    lottie = OverlaySpec(type="lottie", path="assets/lotties/bounce_dot.json")
    renderer._apply_overlay(card, lottie)
    missing = OverlaySpec(type="image", path="assets/stickers/none.png")
    renderer._apply_overlay(card, missing)

    after = np.asarray(Image.open(card).convert("RGB"))
    assert (before == after).all()


def test_lottie_assets_valid():
    """预置 Lottie 资产存在且为合法 JSON（含必需的 fr/w/h/op/layers 字段）。"""
    from quant_cast.stages.s6_compose import PROJECT_ROOT

    for name in ("bounce_dot", "star_sweep"):
        p = PROJECT_ROOT / "assets" / "lotties" / f"{name}.json"
        assert p.exists(), f"缺少 {p}"
        data = json.loads(p.read_text(encoding="utf-8"))
        for key in ("fr", "w", "h", "op", "layers"):
            assert key in data, f"{name} 缺少 {key}"


def test_remotion_lottie_wired():
    """@remotion/lottie 已安装且 SceneItem 已接线（npm 依赖失败时跳过提示）。"""
    from quant_cast.stages.s6_compose import PROJECT_ROOT

    pkg = PROJECT_ROOT / "remotion" / "node_modules" / "@remotion" / "lottie"
    if not pkg.exists():
        pytest.skip("@remotion/lottie 未安装（npm install 失败），跳过接线断言")
    src = (PROJECT_ROOT / "remotion" / "src" / "SceneItem.tsx").read_text(encoding="utf-8")
    assert "LottieFromPath" in src and "@remotion/lottie" in src
    assert "overlay" in (PROJECT_ROOT / "remotion" / "src" / "types.ts").read_text(encoding="utf-8")
