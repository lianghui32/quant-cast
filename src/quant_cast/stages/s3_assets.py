"""s3 素材生成：为 illustration / avatar_talking 镜头调用对应 Provider 生成素材。

- illustration：提示词精修（LLM 可用时产出 中文/英文/负面词 三件套）→ create_image
- avatar_talking：create_avatar → 回填 visual.avatar_video_path
生成失败不阻断：降级为无素材（s6 渲染器会退回纯卡片）。

提示词精修策略（image_prompt_refiner 模板存在于 prompt 包时启用）：
- prompt 非空且 prompt_en 为空 → LLM 精修产出 {prompt_zh, prompt_en, negative_prompt} 回填
- LLM 不可用/输出非法 → 原样使用现有 prompt，不阻断
- provider 取词：comfyui（SD 系）用英文 prompt_en + negative_prompt；
  其余（dashscope 万相等）用精修后的中文 prompt
"""
from __future__ import annotations

import json

from ..core.capabilities import reject_fallback
from ..core.pipeline import Context
from ..core.schemas import SceneType, Storyboard
from ..providers.avatar import create_avatar
from ..providers.image import create_image
from ..providers.llm import create_llm
from .s2_script_storyboard import _extract_json


def run(ctx: Context) -> None:
    storyboard = Storyboard.model_validate_json(
        ctx.artifact("storyboard.json").read_text(encoding="utf-8"))
    assets_dir = ctx.task_dir / "assets"
    assets_dir.mkdir(exist_ok=True)

    cfg = ctx.config
    image_cfg = cfg["image"]
    avatar_cfg = cfg["avatar"]
    width, height = cfg["video"]["width"], cfg["video"]["height"]
    use_en = image_cfg.get("provider") == "comfyui"   # SD 系用英文提示词 + 负面词

    for scene in storyboard.scenes:
        if scene.type == SceneType.ILLUSTRATION and scene.visual.prompt:
            # —— 提示词精修（模板缺失/LLM 不可用则跳过，原词直出）——
            try:
                raw = create_llm(cfg["llm"]).chat(cfg.prompt(
                    "image_prompt_refiner",
                    prompt=scene.visual.prompt, narration=scene.narration))
                data = _extract_json(raw)
                if str(data.get("prompt_zh") or "").strip():
                    scene.visual.prompt = str(data["prompt_zh"]).strip()
                scene.visual.prompt_en = str(data.get("prompt_en") or "").strip()
                scene.visual.negative_prompt = str(data.get("negative_prompt") or "").strip()
                ctx.logger.info("配图提示词精修完成: 镜头 %d", scene.id)
            except Exception as exc:  # noqa: BLE001 - 精修是增强项，失败不阻断
                ctx.logger.warning("配图提示词精修跳过（镜头 %d）: %s", scene.id, exc)

            out = assets_dir / f"illustration_{scene.id:02d}.png"
            gen_prompt = (scene.visual.prompt_en or scene.visual.prompt) if use_en \
                else scene.visual.prompt
            negative = scene.visual.negative_prompt if use_en else ""
            try:
                create_image(image_cfg).generate(gen_prompt, out, (width, height),
                                                 negative_prompt=negative)
                scene.visual.image_path = str(out)
                ctx.logger.info("配图生成完成: 镜头 %d", scene.id)
            except Exception as exc:  # noqa: BLE001 - 非 strict 下降级，不阻断
                # strict 重抛前先落盘：已付费生成的其他镜头产物不能随异常丢失
                ctx.save_json_artifact("storyboard.json", storyboard)
                reject_fallback(cfg, "image", exc)
                ctx.logger.warning("配图生成失败（镜头 %d）: %s", scene.id, exc)

            # —— 图生视频（可选）：provider=off 时跳过；配图失败则无源可转 ——
            i2v_cfg = cfg.get("image2video", {}) or {}
            if i2v_cfg.get("provider", "off") != "off" and scene.visual.image_path:
                try:
                    from ..providers.image2video import create_image2video
                    vout = assets_dir / f"i2v_{scene.id:02d}.mp4"
                    create_image2video(i2v_cfg, width, height).generate(
                        Path(scene.visual.image_path),
                        scene.visual.prompt or scene.narration,
                        vout, duration=float(i2v_cfg.get("duration", 2.0)))
                    scene.visual.video_path = str(vout)
                    ctx.logger.info("图生视频镜头 %d: %s", scene.id, vout)
                except Exception as exc:  # noqa: BLE001 - 失败保留静态配图，不阻断
                    # strict 重抛前先落盘（protect 已有产物）
                    ctx.save_json_artifact("storyboard.json", storyboard)
                    reject_fallback(cfg, "image2video", exc)
                    ctx.logger.warning("图生视频失败（镜头 %d）: %s", scene.id, exc)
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
                ctx.save_json_artifact("storyboard.json", storyboard)
                reject_fallback(cfg, "avatar", exc)
                ctx.logger.warning("数字人生成失败（镜头 %d）: %s", scene.id, exc)

    ctx.save_json_artifact("storyboard.json", storyboard)
