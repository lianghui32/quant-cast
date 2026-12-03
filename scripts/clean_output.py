"""清理 data/output 下的重复版本目录 —— 只搬不删，带三重保护。

背景
----
s8_publish 的 `_unique_dir()` 遇到同名目录会追加 `_2`/`_3`…，**从不覆盖**
历史成片。同一支因子重出几次就会堆出多份 `因子实测版`、`因子实测版_2`…，
需要人工清理。

上一次「人工清理」是在命令行里临时写 Remove-Item + 按 publish.json 的 mtime
排序判断新旧 —— 结果误删了正在写入的成片：出片是异步的，final.mp4 落盘最慢，
按 mtime 判断时它成了「旧的」，整个目录被当重复版本删掉。

本脚本据此做了三重保护：

1. **只搬不删**：重复目录移动到 data/output/_trash/<时间戳>/，可随时捞回。
2. **写盘保护**：目录里若存在近 `--recent-sec` 秒内被写过的文件，视为「可能正在
   出片」，跳过不动（默认 600 秒）。
3. **完整性保护**：只有 `publish.json` + `cover.png` + `final.mp4` **三件齐全**
   且 final.mp4 能被 ffprobe 读出时长的目录，才允许参与「保留/淘汰」比较。
   残缺目录（如正在写入、或曾丢失成片）一律跳过并告警。

判定规则：同一 `(分组, profile)` 下保留 final.mp4 **修改时间最新**的那份，
其余进回收站。

用法：
    .venv\\Scripts\\python.exe scripts\\clean_output.py              # 预演（默认，不动文件）
    .venv\\Scripts\\python.exe scripts\\clean_output.py --apply      # 实际执行（移动到 _trash）
    .venv\\Scripts\\python.exe scripts\\clean_output.py --apply --recent-sec 1800
    .venv\\Scripts\\python.exe scripts\\clean_output.py --restore    # 列出回收站内容
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_ROOT = PROJECT_ROOT / "data" / "output"
TRASH_ROOT = OUTPUT_ROOT / "_trash"

# 一个「完整可发布」的版本目录必须同时具备这三件
REQUIRED_FILES = ("publish.json", "cover.png", "final.mp4")

# 有内容的文件被写过多久算「可能正在出片」
DEFAULT_RECENT_SEC = 600


def _probe_duration(path: Path) -> float:
    """ffprobe 读时长；读不出（文件损坏/正在写）返回 0.0。"""
    try:
        proc = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=30,
        )
        return float((proc.stdout or "").strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0.0


def _recently_written(d: Path, recent_sec: float) -> str:
    """目录里若有文件在 recent_sec 秒内被写过，返回那个文件名，否则空串。"""
    if recent_sec <= 0:
        return ""
    cutoff = time.time() - recent_sec
    newest, newest_mtime = "", 0.0
    for f in d.rglob("*"):
        if not f.is_file():
            continue
        try:
            m = f.stat().st_mtime
        except OSError:
            continue
        if m > newest_mtime:
            newest, newest_mtime = f.name, m
    return newest if newest_mtime > cutoff else ""


def _version_key(d: Path) -> tuple[str, str]:
    """版本目录 -> (分组名, profile)。分组是上一层目录名。"""
    pub = d / "publish.json"
    profile = ""
    try:
        meta = json.loads(pub.read_text(encoding="utf-8"))
        profile = str(meta.get("profile") or "")
    except (OSError, json.JSONDecodeError):
        pass
    return d.parent.name, profile


def _collect(recent_sec: float) -> tuple[dict, list[tuple[Path, str]]]:
    """扫描 output，返回 (可比较的完整版本 {key: [条目]}, 跳过的 [(目录, 原因)])。"""
    groups: dict[tuple[str, str], list[tuple[Path, float]]] = {}
    skipped: list[tuple[Path, str]] = []

    if not OUTPUT_ROOT.is_dir():
        return groups, skipped

    for pub in sorted(OUTPUT_ROOT.rglob("publish.json")):
        d = pub.parent
        # 回收站里的东西不参与比较
        if TRASH_ROOT in d.parents:
            continue

        missing = [f for f in REQUIRED_FILES if not (d / f).is_file()]
        if missing:
            skipped.append((d, f"缺文件 {', '.join(missing)}（可能正在出片或曾丢失）"))
            continue

        hot = _recently_written(d, recent_sec)
        if hot:
            skipped.append((d, f"最近写过 {hot}，可能正在出片"))
            continue

        dur = _probe_duration(d / "final.mp4")
        if dur <= 0:
            skipped.append((d, "final.mp4 读不出时长（损坏或未写完）"))
            continue

        groups.setdefault(_version_key(d), []).append((d, (d / "final.mp4").stat().st_mtime))

    return groups, skipped


def _rel(p: Path) -> str:
    try:
        return str(p.relative_to(OUTPUT_ROOT))
    except ValueError:
        return str(p)


def _plan(groups: dict) -> tuple[list[tuple[Path, Path]], list[tuple[Path, Path]]]:
    """产出 (保留清单, 待搬清单)，每项为 (源目录, 目标目录)。"""
    keep: list[tuple[Path, Path]] = []
    move: list[tuple[Path, Path]] = []
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    for _key, items in sorted(groups.items()):
        items.sort(key=lambda x: x[1])          # 按 final.mp4 的 mtime 升序
        newest = items[-1][0]
        keep.append((newest, newest))
        for d, _m in items[:-1]:
            move.append((d, TRASH_ROOT / stamp / d.parent.name / d.name))
    return keep, move


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="清理 data/output 重复版本（只搬不删，带写盘/完整性保护）")
    ap.add_argument("--apply", action="store_true",
                    help="实际执行（移动到 _trash）；不加则只预演")
    ap.add_argument("--recent-sec", type=float, default=DEFAULT_RECENT_SEC,
                    help=f"多久内写过算「正在出片」并跳过（默认 {DEFAULT_RECENT_SEC} 秒）")
    ap.add_argument("--restore", action="store_true", help="列出回收站内容，便于手动捞回")
    args = ap.parse_args(argv)

    if args.restore:
        if not TRASH_ROOT.is_dir():
            print("回收站是空的。")
            return 0
        print(f"回收站：{TRASH_ROOT}\n")
        for batch in sorted(TRASH_ROOT.iterdir(), reverse=True):
            if not batch.is_dir():
                continue
            print(f"  [{batch.name}]")
            for d in sorted(batch.rglob("publish.json")):
                print(f"    {_rel(d.parent)}")
        print(f"\n捞回：把上面的目录移回 data/output/<分组>/ 下即可。")
        return 0

    groups, skipped = _collect(args.recent_sec)
    keep, move = _plan(groups)

    print(f"扫描：{OUTPUT_ROOT}")
    print(f"  完整版本目录 {sum(len(v) for v in groups.values())} 个"
          f"（分属 {len(groups)} 个 分组+版本 组合）\n")

    if skipped:
        print("跳过（不动）:")
        for d, why in skipped:
            print(f"  ! {_rel(d)}  —— {why}")
        print()

    if not move:
        print("没有重复版本，无需清理。")
        return 0

    print("保留（每个组合里 final.mp4 最新的一份）:")
    for k, _ in keep:
        print(f"  = {_rel(k)}")
    print("\n待搬入回收站:")
    for src, dst in move:
        print(f"  - {_rel(src)}  →  _trash/{dst.parent.name}/{dst.name}")

    if not args.apply:
        print(f"\n预演结束，未改动任何文件。实际执行请加 --apply")
        return 0

    moved = 0
    for src, dst in move:
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            dst = dst.with_name(f"{dst.name}_{datetime.now().strftime('%H%M%S')}")
        try:
            shutil.move(str(src), str(dst))
            moved += 1
        except OSError as exc:
            print(f"  [x] 搬移失败 {_rel(src)}：{exc}", file=sys.stderr)

    print(f"\n已搬移 {moved} 个目录到 {TRASH_ROOT}")
    print(f"确认无误后可删除整个 _trash；要捞回用 --restore 查看。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
