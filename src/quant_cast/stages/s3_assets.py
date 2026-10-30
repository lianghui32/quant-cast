"""s3 素材生成：为 illustration / avatar_talking 镜头调用对应 Provider 生成素材。

- illustration：create_image → 回填 visual.image_path
- avatar_talking：create_avatar → 回填 visual.avatar_video_path
生成失败不阻断：降级为无素材（s6 渲染器会退回纯卡片）。
"""
from __future__ import annotations

from ..core.pipeline import Context
from ..core.schemas import SceneType, Storyboard
from ..providers.avatar import create_avatar
from ..providers.image import create_image


def run(ctx: Context) -> None:
    storyboard = Storyboard.model_validate_json(
        ctx.artifact("storyboard.json").read_text(encoding="utf-8"))
    assets_dir = ctx.task_dir / "assets"
    assets_dir.mkdir(exist_ok=True)

    image_cfg = ctx.config["image"]
    avatar_cfg = ctx.config["avatar"]
    width, height = ctx.config["video"]["width"], ctx.config["video"]["height"]

    for scene in storyboard.scenes:
        if scene.type == SceneType.ILLUSTRATION and scene.visual.prompt:
            out = assets_dir / f"illustration_{scene.id:02d}.png"
            try:
                create_image(image_cfg).generate(scene.visual.prompt, out, (width, height))
                scene.visual.image_path = str(out)
                ctx.logger.info("配图生成完成: 镜头 %d", scene.id)
            except Exception as exc:  # noqa: BLE001 - 降级，不阻断
                ctx.logger.warning("配图生成失败（镜头 %d）: %s", scene.id, exc)
        elif scene.type == SceneType.AVATAR_TALKING:
            out = assets_dir / f"avatar_{scene.id:02d}.mp4"
            try:
                create_avatar(avatar_cfg).generate(
                    scene.narration, out,
                    avatar_id=avatar_cfg.get("avatar_id"),
                    voice_id=scene.voice_id or avatar_cfg.get("voice_id"),
                )
                scene.visual.avatar_video_path = str(out)
                ctx.logger.info("数字人视频生成完成: 镜头 %d", scene.id)
            except Exception as exc:  # noqa: BLE001
                ctx.logger.warning("数字人生成失败（镜头 %d）: %s", scene.id, exc)

    ctx.save_json_artifact("storyboard.json", storyboard)
