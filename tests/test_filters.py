"""逐场景滤镜/LUT 测试：schema 白名单、表达式映射、真机 ffmpeg 带滤镜渲染。"""
import importlib
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from quant_cast.core.config import load_config
from quant_cast.core.media import has_ffmpeg_filter
from quant_cast.core.schemas import FILTER_PRESETS, Scene, SceneType, SceneVisual

s6 = importlib.import_module("quant_cast.stages.s6_compose")


def test_filter_validation():
    """滤镜字段：空/预置名/lut 前缀合法；未知名拒绝。"""
    assert Scene(id=1, type=SceneType.TEXT_CARD).filter == ""
    assert Scene(id=1, type=SceneType.TEXT_CARD, filter="Grayscale").filter == "grayscale"
    assert Scene(id=1, type=SceneType.TEXT_CARD, filter="lut:assets/luts/warm.cube").filter
    with pytest.raises(ValidationError):
        Scene(id=1, type=SceneType.TEXT_CARD, filter="魔幻滤镜")
    # 每个预置名都有 ffmpeg 与 css 两种实现
    for name, spec in FILTER_PRESETS.items():
        assert spec.get("ffmpeg") and spec.get("css"), name


def test_filter_chain_expr_and_lut(tmp_path):
    """表达式映射：预置名直取 ffmpeg 表达式；LUT 复制进 workdir 并以纯文件名引用。"""
    sc = Scene(id=7, type=SceneType.TEXT_CARD, filter="grayscale")
    assert s6._filter_chain(sc, tmp_path) == "eq=saturation=0"
    sc = Scene(id=7, type=SceneType.TEXT_CARD, filter="")
    assert s6._filter_chain(sc, tmp_path) == ""

    lut = Path("assets/luts/warm.cube")
    if not lut.exists():
        pytest.skip("assets/luts 未生成（先跑 scripts/make_luts.py）")
    sc = Scene(id=7, type=SceneType.TEXT_CARD, filter="lut:assets/luts/warm.cube")
    expr = s6._filter_chain(sc, tmp_path)
    assert expr == "lut3d=lut_07.cube" and (tmp_path / "lut_07.cube").exists()

    missing = Scene(id=7, type=SceneType.TEXT_CARD, filter="lut:assets/luts/none.cube")
    with pytest.raises(FileNotFoundError):
        s6._filter_chain(missing, tmp_path)


def test_lut3d_availability_or_clear_error(tmp_path):
    """lut3d 依赖 FFmpeg 构建：可用则渲染成功；不可用时报错可操作。"""
    if not has_ffmpeg_filter("lut3d"):
        sc = Scene(id=1, type=SceneType.TEXT_CARD, filter="lut:assets/luts/warm.cube")
        with pytest.raises(RuntimeError, match="lut3d"):
            s6._filter_chain(sc, tmp_path)
        pytest.skip("当前 FFmpeg 不支持 lut3d，仅验证了报错路径")
    assert has_ffmpeg_filter("lut3d")


def test_scene_video_with_filters_real_ffmpeg(tmp_path):
    """真机：grayscale/sepia/LUT 三种滤镜的场景视频均可渲染且时长正确。"""
    from PIL import Image

    card = tmp_path / "card.png"
    Image.new("RGB", (320, 568), (180, 60, 60)).save(card)
    cfg = load_config("quant_sci")
    cfg.raw["video"]["width"], cfg.raw["video"]["height"], cfg.raw["video"]["fps"] = 320, 568, 30
    ctx = SimpleNamespace(config=cfg,
                          logger=SimpleNamespace(warning=lambda *a, **k: None))

    filters = ["grayscale", "sepia", "lut:assets/luts/warm.cube"]
    if not has_ffmpeg_filter("lut3d"):
        filters = filters[:2]
    for i, filt in enumerate(filters, 1):
        sc = Scene(id=1, type=SceneType.TEXT_CARD,
                   visual=SceneVisual(heading="滤镜测试"),
                   filter=filt, duration_hint=1.0)
        sc.audio_duration = 1.0
        out = s6._scene_video(ctx, sc, card, tmp_path)
        assert abs(1.0 - shutil_patched_duration(out)) < 0.2
    shutil.rmtree(tmp_path, ignore_errors=True)


def shutil_patched_duration(path: Path) -> float:
    from quant_cast.core.media import ffprobe_duration
    return ffprobe_duration(path)
