import shutil
import tempfile
from pathlib import Path

from quant_cast.core.config import load_config
from quant_cast.core.logging import get_logger
from quant_cast.core.pipeline import Context
from quant_cast.core.schemas import Scene, SceneType, SceneVisual, Storyboard, TaskState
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
        assert sb.scenes[0].visual.image_path == "assets/scene_01_cover.png"
        assert sb.scenes[1].visual.avatar_video_path == "assets/scene_02_avatar.mp4"
        assert (remotion_dir / "public" / "assets" / "scene_01_cover.png").exists()
        assert (remotion_dir / "public" / "assets" / "scene_02_avatar.mp4").exists()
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
