"""s8 发布产物输出：成片 + 封面 + 发布元数据（默认人工上传，L1 级）。"""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from ..core.config import PROJECT_ROOT
from ..core.pipeline import Context
from ..core.schemas import Storyboard


def run(ctx: Context) -> None:
    storyboard = Storyboard.model_validate_json(
        ctx.artifact("storyboard.json").read_text(encoding="utf-8"))
    out_dir = PROJECT_ROOT / ctx.config["paths"]["output"] / ctx.state.task_id
    out_dir.mkdir(parents=True, exist_ok=True)

    shutil.copy(ctx.task_dir / "final.mp4", out_dir / "final.mp4")
    first_card = next((s.card_path for s in storyboard.scenes if s.card_path), None)
    if first_card and Path(first_card).exists():
        shutil.copy(first_card, out_dir / "cover.png")
    else:
        # 无卡片（如 remotion 渲染器 / 数字人开场）时，从成片首帧截取封面
        from ..core.media import ffmpeg
        ffmpeg(["-i", str(ctx.task_dir / "final.mp4"), "-frames:v", "1",
                "-q:v", "2", str(out_dir / "cover.png")])

    metadata = {
        "task_id": ctx.state.task_id,
        "profile": ctx.config.profile_name,
        "title": storyboard.title,
        "hashtags": storyboard.hashtags,
        "aigc_declaration": True,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "publish_level": "L1 人工上传",
        "files": {"video": "final.mp4", "cover": "cover.png"},
    }

    # 剪映草稿导出（可选能力，publish.draft 显式开启；附加产物，失败不阻断发布）
    publish_cfg = ctx.config.get("publish", {})
    if publish_cfg.get("draft"):
        try:
            from ..exporters.jianying_draft import build_draft
            info = build_draft(
                storyboard, ctx.task_dir, out_dir,
                video_cfg=dict(ctx.config["video"]),
                bgm_cfg=dict(ctx.config.get("bgm", {}) or {}),
                draft_folder=str(publish_cfg.get("draft_folder") or ""),
                task_id=ctx.state.task_id)
            metadata["files"]["draft"] = "draft/draft_content.json"
            ctx.logger.info("剪映草稿导出: %s（%s，%d 段，%s）",
                            info["dir"], info["mode"], info["segments"],
                            "字幕已还原未收缩轴" if info["subtitle_unshrunk"] else "字幕原轴")
        except ImportError:
            ctx.logger.warning(
                "publish.draft 已开启但未安装 pyJianYingDraft（uv sync --extra draft），"
                "跳过剪映草稿导出")
        except Exception as exc:  # noqa: BLE001 - 草稿是附加产物，绝不影响成片交付
            ctx.logger.warning("剪映草稿导出失败（不影响成片）：%s", exc)

    (out_dir / "publish.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    ctx.logger.info("发布产物就绪: %s", out_dir)
