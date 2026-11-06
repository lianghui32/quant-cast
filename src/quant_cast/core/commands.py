"""EditCommand 事务日志：把每个 stage 变成可审计、可撤销的命令。

设计参照 OpenTake 的 EditCommand / Undo 事务：所有变更走命令对象、逐条记录、
可回滚。QuantCast 的 storyboard.json 是唯一事实源，因此这里对其余契约类产物
（文章、脚本、分镜、字幕、QC 报告、发布元数据、运行报告、Context Signal、
task_state）做轻量快照；音视频等大二进制文件不复制，由对应 stage 重跑再生成。

每条命令还会计算**分镜级 diff**（新增/删除镜头、口播字数变化、时间轴回填），
让事务日志不只是"文件哈希变了"，而是能回答"这一阶段到底改了什么"。

产物：
    data/runs/<task>/command_journal.jsonl   每条命令一条 JSON
    data/runs/<task>/snapshots/<seq>_<stage>/   该 stage 完成后的契约文件快照
"""
from __future__ import annotations

import hashlib
import json
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

SNAPSHOT_FILES: tuple[str, ...] = (
    "article.json", "product.json", "code_result.json", "script.txt",
    "storyboard.json", "qc_report.json", "publish.json", "final.srt",
    "run_report.json", "task_state.json", "context_signal.json",
)
SNAPSHOT_DIRS: tuple[str, ...] = ("context_signals",)
DEFAULT_MAX_SNAPSHOTS = 50


class CommandError(RuntimeError):
    """事务日志 / 回滚操作失败。"""


class CommandRecord(BaseModel):
    seq: int
    stage: str
    status: str                     # done | failed | rollback
    started_at: str
    finished_at: str
    duration_ms: int
    files_before: dict[str, str] = Field(default_factory=dict)
    files_after: dict[str, str] = Field(default_factory=dict)
    changed: list[str] = Field(default_factory=list)
    storyboard_diff: dict[str, Any] | None = None
    snapshot: str | None = None
    rollback_to: str | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def _storyboard_summary(path: Path) -> dict[str, Any] | None:
    """提取分镜的可比较摘要（不解析成 Pydantic，兼容历史/半成品 JSON）。"""
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        scenes = data.get("scenes") or []
        return {
            "scene_count": len(scenes),
            "ids": [s.get("id") for s in scenes],
            "types": {str(s.get("id")): str(s.get("type", "")) for s in scenes},
            "narration_chars": sum(len(str(s.get("narration") or "")) for s in scenes),
            "timed": sum(1 for s in scenes if s.get("audio_duration")),
        }
    except Exception:  # noqa: BLE001 - 损坏产物不阻断事务记录
        return None


def diff_storyboard(before: dict | None, after: dict | None) -> dict[str, Any] | None:
    """计算两个阶段之间的分镜级差异。"""
    if before is None and after is None:
        return None
    if before is None:
        return {"change": "created", "scene_count": after["scene_count"]}
    if after is None:
        return {"change": "deleted", "scene_count": before["scene_count"]}
    added = sorted(set(after["ids"]) - set(before["ids"]), key=str)
    removed = sorted(set(before["ids"]) - set(after["ids"]), key=str)
    type_changes = [
        {"id": sid, "before": before["types"].get(str(sid)),
         "after": after["types"].get(str(sid))}
        for sid in set(before["ids"]) & set(after["ids"])
        if before["types"].get(str(sid)) != after["types"].get(str(sid))
    ]
    delta = after["narration_chars"] - before["narration_chars"]
    changed = bool(added or removed or type_changes or delta
                   or before["timed"] != after["timed"])
    return {
        "change": "updated" if changed else "unchanged",
        "scene_count": {"before": before["scene_count"], "after": after["scene_count"]},
        "narration_chars": {"before": before["narration_chars"],
                            "after": after["narration_chars"], "delta": delta},
        "scenes_added": added, "scenes_removed": removed,
        "type_changes": sorted(type_changes, key=lambda x: str(x["id"])),
        "timed_scenes": {"before": before["timed"], "after": after["timed"]},
    }


class CommandJournal:
    """单个任务的阶段命令日志与快照仓库。"""

    def __init__(self, task_dir: Path, max_snapshots: int = DEFAULT_MAX_SNAPSHOTS):
        self.task_dir = task_dir
        self.max_snapshots = max(0, int(max_snapshots))
        self.file = task_dir / "command_journal.jsonl"
        self.snapshots = task_dir / "snapshots"
        self._pending: dict[str, tuple[str, float, dict[str, str], dict | None]] = {}

    # ---------- 采集 ----------

    def _collect(self) -> dict[str, str]:
        found: dict[str, str] = {}
        for name in SNAPSHOT_FILES:
            p = self.task_dir / name
            if p.is_file():
                found[name] = _hash(p)
        for dname in SNAPSHOT_DIRS:
            d = self.task_dir / dname
            if d.is_dir():
                for p in sorted(d.glob("*.json")):
                    found[f"{dname}/{p.name}"] = _hash(p)
        return found

    def _make_snapshot(self, seq: int, stage: str) -> str:
        name = f"{seq:03d}_{stage}"
        dest = self.snapshots / name
        dest.mkdir(parents=True, exist_ok=True)
        for fname in SNAPSHOT_FILES:
            src = self.task_dir / fname
            if src.is_file():
                shutil.copy2(src, dest / fname)
        for dname in SNAPSHOT_DIRS:
            src_dir = self.task_dir / dname
            if src_dir.is_dir():
                out_dir = dest / dname
                out_dir.mkdir(exist_ok=True)
                for p in sorted(src_dir.glob("*.json")):
                    shutil.copy2(p, out_dir / p.name)
        return name

    def _prune_snapshots(self) -> list[str]:
        """保留最近 N 份成功快照，避免长期运行占满磁盘。"""
        if self.max_snapshots <= 0 or not self.snapshots.is_dir():
            return []
        dirs = sorted((d for d in self.snapshots.iterdir() if d.is_dir()),
                      key=lambda d: d.name)
        removed: list[str] = []
        while len(dirs) > self.max_snapshots:
            old = dirs.pop(0)
            shutil.rmtree(old, ignore_errors=True)
            removed.append(old.name)
        return removed

    # ---------- 写入 ----------

    def start(self, stage: str) -> None:
        self._pending[stage] = (
            _now(), time.perf_counter(), self._collect(),
            _storyboard_summary(self.task_dir / "storyboard.json"),
        )

    def commit(self, stage: str, status: str = "done", error: BaseException | None = None,
               **extra: Any) -> CommandRecord:
        started, t0, before, sb_before = self._pending.pop(
            stage, (_now(), time.perf_counter(), {}, None))
        after = self._collect()
        sb_after = _storyboard_summary(self.task_dir / "storyboard.json")
        seq = len(self.history()) + 1
        snapshot = self._make_snapshot(seq, stage) if status == "done" else None
        changed = sorted(
            name for name in set(before) | set(after)
            if before.get(name) != after.get(name)
        )
        rec = CommandRecord(
            seq=seq, stage=stage, status=status, started_at=started,
            finished_at=_now(), duration_ms=int((time.perf_counter() - t0) * 1000),
            files_before=before, files_after=after, changed=changed,
            storyboard_diff=diff_storyboard(sb_before, sb_after),
            snapshot=snapshot, error=f"{type(error).__name__}: {error}" if error else None,
            **extra,
        )
        self.file.parent.mkdir(parents=True, exist_ok=True)
        with self.file.open("a", encoding="utf-8") as f:
            f.write(rec.model_dump_json() + "\n")
        if snapshot:
            self._prune_snapshots()
        return rec

    def history(self) -> list[CommandRecord]:
        if not self.file.exists():
            return []
        records: list[CommandRecord] = []
        for line in self.file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                records.append(CommandRecord.model_validate_json(line))
            except Exception:  # noqa: BLE001 - 单行损坏不影响其余历史
                continue
        return records

    # ---------- 回滚 ----------

    def _plan(self, target: CommandRecord, restore_from: CommandRecord | None) -> dict[str, Any]:
        snap_name = restore_from.snapshot if restore_from else None
        src = self.snapshots / snap_name if snap_name else None
        restore: list[str] = []
        if src and src.is_dir():
            for p in sorted(src.rglob("*")):
                if p.is_file():
                    restore.append(p.relative_to(src).as_posix())
        delete = [name for name in SNAPSHOT_FILES if (self.task_dir / name).is_file()]
        for dname in SNAPSHOT_DIRS:
            d = self.task_dir / dname
            if d.is_dir():
                delete += [f"{dname}/{p.name}" for p in sorted(d.glob("*.json"))]
        return {
            "task_dir": str(self.task_dir),
            "rollback_to": target.stage,
            "restore_from": restore_from.stage if restore_from else None,
            "snapshot": snap_name,
            "snapshot_available": bool(src and src.is_dir()) if snap_name else True,
            "delete": delete,
            "restore": restore,
            "stages_after": [r.stage for r in self.history()
                            if r.status == "done" and r.seq >= target.seq],
        }

    def rollback(self, to_stage: str, dry_run: bool = False) -> dict[str, Any]:
        """回滚到 to_stage 执行之前的状态（恢复它前一条成功命令的快照）。"""
        records = self.history()
        done = [r for r in records if r.status == "done"]
        target = next((r for r in done if r.stage == to_stage), None)
        if target is None:
            raise CommandError(
                f"没有可回滚的成功阶段：{to_stage}（已成功：{[r.stage for r in done] or '无'}）")
        prev = next((r for r in reversed(done) if r.seq < target.seq), None)
        plan = self._plan(target, prev)
        if not plan["snapshot_available"]:
            raise CommandError(
                f"快照 {plan['snapshot']} 已被清理（journal_max_snapshots="
                f"{self.max_snapshots}），无法回滚到 {to_stage}；请选择更近的阶段")
        if dry_run:
            return {**plan, "applied": False}

        for rel in plan["delete"]:
            (self.task_dir / rel).unlink(missing_ok=True)

        src = self.snapshots / plan["snapshot"] if plan["snapshot"] else None
        if src and src.is_dir():
            for rel in plan["restore"]:
                dst = self.task_dir / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src / rel, dst)
        else:
            # 回到第一个阶段之前：保留任务身份，清空阶段与产物记录
            state_path = self.task_dir / "task_state.json"
            profile = "quant_sci"
            if state_path.exists():
                try:
                    profile = json.loads(state_path.read_text(encoding="utf-8")).get("profile", profile)
                except Exception:  # noqa: BLE001
                    pass
            state_path.write_text(json.dumps({
                "task_id": self.task_dir.name, "profile": profile,
                "stages": {}, "artifacts": {}, "error": None,
            }, ensure_ascii=False, indent=2), encoding="utf-8")

        seq = len(self.history()) + 1
        with self.file.open("a", encoding="utf-8") as f:
            f.write(CommandRecord(
                seq=seq, stage="rollback", status="rollback", started_at=_now(),
                finished_at=_now(), duration_ms=0,
                snapshot=plan["snapshot"], rollback_to=to_stage,
            ).model_dump_json() + "\n")
        return {**plan, "applied": True}

    def undo(self, steps: int = 1, dry_run: bool = False) -> dict[str, Any]:
        done = [r for r in self.history() if r.status == "done"]
        if not done:
            raise CommandError("没有可撤销的成功阶段")
        steps = max(1, min(steps, len(done)))
        return self.rollback(done[-steps].stage, dry_run=dry_run)

    def summary(self) -> dict[str, Any]:
        records = self.history()
        done = [r for r in records if r.status == "done"]
        return {
            "task_id": self.task_dir.name,
            "max_snapshots": self.max_snapshots,
            "commands": [r.to_dict() for r in records],
            "counts": {
                "total": len(records),
                "done": len(done),
                "failed": sum(1 for r in records if r.status == "failed"),
                "rollback": sum(1 for r in records if r.status == "rollback"),
            },
            "rollback_targets": [r.stage for r in done],
        }
