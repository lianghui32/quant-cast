import shutil
import tempfile
import uuid
from pathlib import Path

from quant_cast.core.config import load_config
from quant_cast.core.pipeline import make_context
from quant_cast.core.schemas import Scene, SceneType, SceneVisual, Storyboard
from quant_cast.stages import REGISTRY


def test_s3_assets_generates_files():
    config = load_config("quant_sci")
    task_id = "s3test_" + uuid.uuid4().hex[:6]
    ctx = make_context(config, task_id)
    sb = Storyboard(title="t", scenes=[
        Scene(id=1, type=SceneType.ILLUSTRATION, narration="",
              visual=SceneVisual(prompt="科普封面，扁平插画")),
        Scene(id=2, type=SceneType.AVATAR_TALKING, narration="测试口播文案",
              visual=SceneVisual()),
    ])
    ctx.save_json_artifact("storyboard.json", sb)
    REGISTRY["s3_assets"](ctx)

    restored = Storyboard.model_validate_json(
        ctx.artifact("storyboard.json").read_text(encoding="utf-8"))
    img_path = restored.scenes[0].visual.image_path
    vid_path = restored.scenes[1].visual.avatar_video_path
    assert img_path and Path(img_path).exists()
    assert vid_path and Path(vid_path).exists()
