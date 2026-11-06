"""run_report.json：把一次运行的「为什么这么剪」汇总成一份可审计报告。

聚合能力门控状态、全部 Context Signal、EditCommand 事务、QC 结果与分镜统计，
并生成一段人类可读的 explain 文本。供 CLI / REST / MCP / 前端控制台直接展示。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .capabilities import capability_summary
from .commands import CommandJournal
from .context_signal import ContextSignalStore

SCHEMA_VERSION = "1.0"


def _read_json(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - 损坏的中间产物不应阻断报告生成
        return None


def _storyboard_stats(task_dir: Path) -> dict[str, Any]:
    data = _read_json(task_dir / "storyboard.json")
    if not data or not isinstance(data.get("scenes"), list):
        return {}
    scenes = data["scenes"]
    narration = "".join(str(s.get("narration") or "") for s in scenes)
    durations = [float(s["audio_duration"]) for s in scenes
                 if isinstance(s.get("audio_duration"), (int, float))]
    return {
        "title": data.get("title", ""),
        "scene_count": len(scenes),
        "scene_types": sorted({str(s.get("type", "")) for s in scenes}),
        "narration_chars": len(narration),
        "timeline_seconds": round(sum(durations), 2) if durations else None,
        "has_assets": sum(1 for s in scenes
                          if (s.get("visual") or {}).get("image_path")
                          or (s.get("visual") or {}).get("avatar_video_path")),
    }


def _explain(profile: str, caps: dict, signals: dict, commands: dict,
             qc: dict | None, stats: dict, failed: bool) -> str:
    degraded = [c["name"] for c in caps["capabilities"] if c["degraded"]]
    must = signals.get("must_rules", 0)
    done = commands["counts"]["done"]
    parts = [
        f"内容类型 {profile}，共执行 {done} 个阶段" + ("（中途失败）" if failed else "，全部完成") + "。",
        f"遵循 {must} 条 must 级 Context Signal 规则，覆盖 {signals.get('stages', 0)} 个阶段。",
    ]
    if degraded:
        parts.append("降级能力：" + "、".join(degraded) + "（产出可能含占位内容）。")
    else:
        parts.append("所有能力均按声明工作，无静默降级。")
    if stats:
        parts.append(f"分镜 {stats.get('scene_count', 0)} 个镜头 / "
                     f"口播 {stats.get('narration_chars', 0)} 字"
                     + (f" / 时间轴 {stats.get('timeline_seconds')}s"
                        if stats.get("timeline_seconds") else "") + "。")
    if qc:
        checks = qc.get("checks", [])
        failed_checks = [c["name"] for c in checks if not c.get("ok")]
        parts.append(f"QC {'通过' if qc.get('pass') else '未通过'}（{len(checks)} 项检查"
                     + (f"，未通过：{'、'.join(failed_checks)}" if failed_checks else "") + "）。")
    parts.append(f"已记录 {commands['counts']['total']} 条 EditCommand，"
                 f"可回滚至 {', '.join(commands.get('rollback_targets', [])) or '无'}。")
    return "".join(parts)


def build_run_report(ctx: Any, failed: bool = False) -> dict[str, Any]:
    """从任务目录与上下文构造报告（纯读，不写文件）。"""
    task_dir = ctx.task_dir
    caps = capability_summary(ctx.config)
    store = ContextSignalStore(task_dir)
    signals = store.all()
    journal = CommandJournal(task_dir)
    summary = journal.summary()
    qc = _read_json(task_dir / "qc_report.json")
    stats = _storyboard_stats(task_dir)
    signal_meta = {
        "count": len(signals),
        "stages": [s.stage for s in signals],
        "latest_stage": signals[-1].stage if signals else None,
        "must_rules": sum(1 for r in signals[-1].rules if r.severity == "must") if signals else 0,
        "unavailable_capabilities": signals[-1].unavailable_capabilities if signals else [],
    }
    report = {
        "schema_version": SCHEMA_VERSION,
        "task_id": ctx.state.task_id,
        "profile": ctx.config.profile_name,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "status": "failed" if failed else "success",
        "runtime": dict(ctx.config.runtime),
        "strict": ctx.config.strict,
        "capabilities": caps,
        "context_signal": signal_meta,
        "commands": {
            "counts": summary["counts"],
            "rollback_targets": summary["rollback_targets"],
            "timeline": [{"seq": c.seq, "stage": c.stage, "status": c.status,
                          "duration_ms": c.duration_ms, "changed": c.changed}
                         for c in journal.history()],
        },
        "storyboard": stats,
        "qc": qc,
        "artifacts": sorted(ctx.state.artifacts.keys()),
        "error": (ctx.state.error if failed else None),
        "explain": _explain(ctx.config.profile_name, caps, signal_meta,
                            {"counts": summary["counts"],
                             "rollback_targets": summary["rollback_targets"]},
                            qc, stats, failed),
    }
    return report


def write_run_report(ctx: Any, failed: bool = False) -> Path:
    """落盘 data/runs/<task>/run_report.json（失败时也写，便于事后审计）。"""
    path = ctx.task_dir / "run_report.json"
    path.write_text(json.dumps(build_run_report(ctx, failed), ensure_ascii=False, indent=2),
                    encoding="utf-8")
    return path
