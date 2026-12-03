"""s8 发布产物输出：成片 + 封面 + 发布元数据（默认人工上传，L1 级）。

产物目录用**可读名字**（不再只有时间戳），方便在文件管理器里管理几十上百条视频。
**一支因子一个文件夹**：同一支因子的多个版本（介绍版/实测版…）收在同一个父目录下，
一眼就能看出哪几条是配套的一组：

    data/output/2026-11-24_通胀加速盈利/          ← 一支因子 = 一个文件夹
        因子介绍版/final.mp4 / cover.png / publish.json
        因子实测版/final.mp4 / cover.png / publish.json
        因子说明.md                             ← 这组是哪支因子、有哪些版本

分组父目录名由上游（scripts\\factor_episode.py）通过环境变量
``QUANTCAST_GROUP`` 传入；单跑 ``quant_cast.cli run`` 时不设该变量，
退回旧的平铺布局 ``data/output/<日期>_<profile>_<标题>/``，保持向后兼容。
若同名目录已存在（同一因子重复出片），自动追加 `_2`、`_3`…，绝不覆盖旧成片。
另在 data/output/index.md 维护一份总目录（时间 / 标题 / 目录 / 时长），方便翻历史。
"""
from __future__ import annotations

import json
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from ..core.config import PROJECT_ROOT
from ..core.pipeline import Context
from ..core.schemas import Storyboard

_UNSAFE = re.compile(r'[\\/:*?"<>|\s]+')

# 上游传入的分组目录名（一支因子一个文件夹）。空 = 单跑，走平铺布局。
GROUP_ENV = "QUANTCAST_GROUP"


def _slug(text: str, limit: int = 24) -> str:
    """把标题压成文件系统安全的名字（保留中文，去掉路径非法字符与空格）。"""
    cleaned = _UNSAFE.sub("", (text or "").strip())
    return cleaned[:limit] or "untitled"


def _program_of(profile: str, storyboard: Storyboard) -> str:
    """从 profile / 分镜推断节目类型，用于目录名。"""
    return _slug(profile or "video", 20)


def _unique_dir(base: Path) -> Path:
    """同名目录已存在就追加 _2/_3…，绝不覆盖已有成片。"""
    if not base.exists():
        return base
    for i in range(2, 1000):
        cand = base.with_name(f"{base.name}_{i}")
        if not cand.exists():
            return cand
    return base.with_name(f"{base.name}_{datetime.now().strftime('%H%M%S')}")


def _version_label(profile: str) -> str:
    """profile -> 中文版本名，用作分组下的子目录（如 因子介绍版/因子实测版）。"""
    return _slug(_PROFILE_LABELS.get(profile, profile), 24)


# 与 scripts/factor_episode.py 的 VARIANT_LABELS 保持一致（s8 不能反向 import scripts）
_PROFILE_LABELS = {
    "quant_sci": "因子介绍版",
    "factor_backtest": "因子实测版",
    "creator_story": "人设故事版",
    "code_demo": "代码演示版",
    "novel": "叙事版",
    "ecom_selling": "带货版",
    "factor_focus": "因子聚焦",
    "strategy_focus": "战法实测",
}


def _append_index(out_root: Path, out_dir: Path, storyboard: Storyboard,
                  duration: float, task_id: str) -> None:
    """在 data/output/index.md 追加一行（失败不影响出片）。"""
    index = out_root / "index.md"
    header = ("# 成片总目录\n\n"
              "| 生成时间 | 标题 | 目录 | 时长 | 任务 |\n"
              "|---|---|---|---|---|\n")
    try:
        if not index.exists():
            index.write_text(header, encoding="utf-8")
        rel = out_dir.relative_to(out_root).as_posix()
        row = (f"| {datetime.now().strftime('%Y-%m-%d %H:%M')} | {storyboard.title} | "
               f"[{rel}]({rel}/) | {duration:.0f}s | {task_id} |\n")
        with index.open("a", encoding="utf-8") as fh:
            fh.write(row)
    except OSError:
        pass


def _pack_meta(ctx: Context) -> dict:
    """读输入内容包旁的 meta.json（因子工厂导出），用来把「这支因子」记进 publish.json。

    有了 factor_id，scripts\\factor_status.py 才能把成片反查到因子上，
    回答「3500+ 因子哪些已经出过片」。
    """
    if not ctx.input_path:
        return {}
    meta_path = ctx.input_path.parent / "meta.json"
    if not meta_path.is_file():
        return {}
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def run(ctx: Context) -> None:
    storyboard = Storyboard.model_validate_json(
        ctx.artifact("storyboard.json").read_text(encoding="utf-8"))
    out_root = PROJECT_ROOT / ctx.config["paths"]["output"]

    # 目录名：有分组（一支因子一个文件夹）→ <分组>/<版本>/；否则 <日期>_<profile>_<标题>/
    # 重名自动加序号，不覆盖历史成片
    pack = _pack_meta(ctx)
    targets = pack.get("targets") or {}
    day = datetime.now().strftime("%Y-%m-%d")
    group_name = (os.environ.get(GROUP_ENV) or "").strip()
    if group_name:
        group_dir = out_root / _slug(group_name, 40)
        group_dir.mkdir(parents=True, exist_ok=True)
        out_dir = _unique_dir(group_dir / _version_label(ctx.config.profile_name))
    else:
        base_name = (f"{day}_{_program_of(ctx.config.profile_name, storyboard)}"
                     f"_{_slug(storyboard.title)}")
        out_dir = _unique_dir(out_root / base_name)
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

    duration = 0.0
    try:
        from ..core.media import ffprobe_duration
        duration = float(ffprobe_duration(ctx.task_dir / "final.mp4") or 0)
    except Exception:  # noqa: BLE001 - 时长只用于索引展示
        duration = 0.0

    metadata = {
        "task_id": ctx.state.task_id,
        "profile": ctx.config.profile_name,
        "title": storyboard.title,
        "hashtags": storyboard.hashtags,
        "aigc_declaration": True,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "publish_level": "L1 人工上传",
        "duration_sec": round(duration, 1),
        "files": {"video": "final.mp4", "cover": "cover.png"},
    }
    # 因子工厂内容包：把因子身份带进产物，供 factor_status.py 反查台账
    if pack:
        metadata["program"] = pack.get("program", "")
        metadata["factor_id"] = targets.get("factor_id", "")
        metadata["marketfp"] = pack.get("marketfp", "")
        metadata["pack"] = pack.get("pack", "")
    # 分组（一支因子一个文件夹）：上游据此把两版配成一组
    if group_name:
        metadata["group"] = group_dir.name
        metadata["version"] = out_dir.name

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
            ctx.logger.info("剪映草稿导出: %s（%s，%d 段，%d 条配音）",
                            info["dir"], info["mode"], info["segments"],
                            info["voice_segments"])
        except ImportError:
            ctx.logger.warning(
                "publish.draft 已开启但未安装 pyJianYingDraft（uv sync --extra draft），"
                "跳过剪映草稿导出")
        except Exception as exc:  # noqa: BLE001 - 草稿是附加产物，绝不影响成片交付
            ctx.logger.warning("剪映草稿导出失败（不影响成片）：%s", exc)

    (out_dir / "publish.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    _append_index(out_root, out_dir, storyboard, duration, ctx.state.task_id)
    ctx.logger.info("发布产物就绪: %s", out_dir)
