import shutil
import tempfile
from pathlib import Path

from quant_cast.core.config import load_config
from quant_cast.core.logging import get_logger
from quant_cast.core.pipeline import Context
from quant_cast.core.schemas import (OverlaySpec, Scene, SceneType, SceneVisual,
                                     Storyboard, TaskState)
from quant_cast.stages.s6_compose import _stage_remotion_assets


def _make_ctx():
    config = load_config("quant_sci")
    return Context(config=config, task_dir=Path(tempfile.mkdtemp()),
                   state=TaskState(task_id="t", profile="quant_sci"),
                   logger=get_logger("test_remotion"))


def test_stage_remotion_assets_rewrites_paths():
    ctx = _make_ctx()
    work = Path(tempfile.mkdtemp(prefix="qc_rt_"))
    try:
        remotion_dir = work / "remotion"
        remotion_dir.mkdir()
        (work / "cover.png").write_bytes(b"PNG")
        (work / "avatar.mp4").write_bytes(b"MP4")
        sb = Storyboard(title="t", scenes=[
            Scene(id=1, type=SceneType.ILLUSTRATION,
                  visual=SceneVisual(image_path=str(work / "cover.png"), prompt="x")),
            Scene(id=2, type=SceneType.AVATAR_TALKING,
                  visual=SceneVisual(avatar_video_path=str(work / "avatar.mp4"))),
        ])
        assert _stage_remotion_assets(ctx, sb, remotion_dir) == 2
        # per-task 隔离：素材目录与改写路径带任务 id，并发渲染互不覆盖
        assert sb.scenes[0].visual.image_path == "assets_t/img_01_cover.png"
        assert sb.scenes[1].visual.avatar_video_path == "assets_t/vid_02_avatar.mp4"
        assert (remotion_dir / "public" / "assets_t" / "img_01_cover.png").exists()
        assert (remotion_dir / "public" / "assets_t" / "vid_02_avatar.mp4").exists()
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_stage_remotion_assets_missing_file_cleared():
    ctx = _make_ctx()
    work = Path(tempfile.mkdtemp(prefix="qc_rt_"))
    try:
        remotion_dir = work / "remotion"
        remotion_dir.mkdir()
        sb = Storyboard(title="t", scenes=[
            Scene(id=1, type=SceneType.ILLUSTRATION,
                  visual=SceneVisual(image_path=str(work / "missing.png"))),
        ])
        assert _stage_remotion_assets(ctx, sb, remotion_dir) == 0
        assert sb.scenes[0].visual.image_path == ""
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_stage_remotion_assets_overlay_and_i2v(tmp_path):
    """overlay（贴纸/Lottie）与 i2v 视频同样搬运；素材缺失时 overlay 置空 fail-soft。"""
    from PIL import Image

    ctx = _make_ctx()
    remotion_dir = tmp_path / "remotion"
    remotion_dir.mkdir()
    sticker = tmp_path / "sticker.png"
    Image.new("RGBA", (60, 60), (255, 0, 0, 255)).save(sticker)
    clip = tmp_path / "i2v.mp4"
    clip.write_bytes(b"MP4")
    sb = Storyboard(title="t", scenes=[
        Scene(id=1, type=SceneType.ILLUSTRATION,
              visual=SceneVisual(prompt="x", video_path=str(clip),
                                 overlay=OverlaySpec(type="image", path=str(sticker),
                                                     position="top-left"))),
        Scene(id=2, type=SceneType.ILLUSTRATION,
              visual=SceneVisual(prompt="y",
                                 overlay=OverlaySpec(type="image",
                                                     path=str(tmp_path / "none.png")))),
    ])
    assert _stage_remotion_assets(ctx, sb, remotion_dir) == 2   # i2v + 贴纸；缺失的不算
    assert sb.scenes[0].visual.video_path == "assets_t/i2v_01_i2v.mp4"
    assert sb.scenes[0].visual.overlay.path == "assets_t/ovl_01_sticker.png"
    assert sb.scenes[1].visual.overlay is None                  # 缺失 → 置空
    assert (remotion_dir / "public" / "assets_t" / "i2v_01_i2v.mp4").exists()
