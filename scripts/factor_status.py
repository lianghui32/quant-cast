"""因子台账：一眼看清「哪些因子已经出过片、哪些还没有」。

这是 3500+ 因子的管理视图。数据来源（全部本地、只读）：
    Factor-Factory/data/gpzs.db      全库因子与 1y 绩效（只读打开）
    data/factors/pool.json           本地因子池（factor_pool.py 产出，可出片的候选）
    data/factors/used.json           已出片记录（factor_episode.py 出片后自动写）
    data/output/*/publish.json       成片产物（可直接点开目录）

用法（quant-cast 仓库内）：
    .venv\\Scripts\\python.exe scripts\\factor_status.py              # 总览 + 池内状态表
    .venv\\Scripts\\python.exe scripts\\factor_status.py --all        # 列出全库（分页）
    .venv\\Scripts\\python.exe scripts\\factor_status.py --used       # 只看已经出过片的
    .venv\\Scripts\\python.exe scripts\\factor_status.py --category 质量
    .venv\\Scripts\\python.exe scripts\\factor_status.py --write-md   # 另写 data/factors/因子台账.md
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FF_DIR = Path(os.environ.get("QUANT_CAST_FF_DIR", r"D:/Axm/股票助手/Factor-Factory"))
DEFAULT_DB = FF_DIR / "data" / "gpzs.db"
POOL_PATH = PROJECT_ROOT / "data" / "factors" / "pool.json"
USED_PATH = PROJECT_ROOT / "data" / "factors" / "used.json"
MD_PATH = PROJECT_ROOT / "data" / "factors" / "因子台账.md"
OUTPUT_ROOT = PROJECT_ROOT / "data" / "output"


def _connect_ro(db: Path) -> sqlite3.Connection:
    """只读打开因子库（WAL 库在只读环境下需要 immutable 回退）。

    sqlite3.connect 是惰性的，打不开要到第一次查询才报错，因此这里主动探一下。
    """
    for suffix in ("?mode=ro", "?mode=ro&immutable=1"):
        con = sqlite3.connect(f"file:{db.as_posix()}{suffix}", uri=True)
        try:
            con.execute("select 1 from factors limit 1").fetchone()
            return con
        except sqlite3.OperationalError:
            con.close()
    raise SystemExit(f"[x] 无法只读打开数据库：{db}")


def _load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def load_used() -> dict[str, dict]:
    """factor_id -> 出片记录；兼容早期「只存时间字符串」的旧格式。"""
    used: dict[str, dict] = {}
    for fid, val in _load_json(USED_PATH).items():
        used[fid] = val if isinstance(val, dict) else {"generated_at": str(val)}
    return used


def scan_outputs() -> dict[str, list[dict]]:
    """从 data/output/*/publish.json 反查出片事实（比 used.json 更权威）。

    返回 factor_id -> [{dir, title, generated_at, duration}]。
    早期成片目录名是纯时间戳、publish.json 里也没有 factor_id，这类只能靠
    used.json 关联，这里跳过。
    """
    by_factor: dict[str, list[dict]] = {}
    if not OUTPUT_ROOT.exists():
        return by_factor
    for pub in OUTPUT_ROOT.glob("*/publish.json"):
        meta = _load_json(pub)
        fid = (meta.get("factor_id") or "").strip()
        if not fid:
            continue
        by_factor.setdefault(fid, []).append({
            "dir": pub.parent.name,
            "title": meta.get("title", ""),
            "generated_at": (meta.get("generated_at") or "")[:19],
            "duration": meta.get("duration_sec"),
        })
    for lst in by_factor.values():
        lst.sort(key=lambda x: x["generated_at"], reverse=True)
    return by_factor


def load_library(db: Path) -> list[dict]:
    """全库因子 + 1y 绩效（只读）。"""
    if not db.exists():
        print(f"[x] 找不到数据库：{db}", file=sys.stderr)
        return []
    con = _connect_ro(db)
    try:
        rows = con.execute(
            """
            select f.factor_id, f.name, f.category, f.is_hidden, f.source,
                   fp.annual_return, fp.sharpe, fp.max_drawdown, fp.win_rate,
                   fp.updated_at
            from factors f
            left join factor_performance fp
                   on fp.factor_id = f.factor_id and fp.period = '1y'
            order by fp.sharpe desc, fp.annual_return desc
            """).fetchall()
    finally:
        con.close()
    return [{
        "factor_id": r[0], "name": r[1] or r[0], "category": r[2] or "",
        "is_hidden": bool(r[3]), "source": r[4] or "",
        "annual_return": r[5], "sharpe": r[6], "max_drawdown": r[7],
        "win_rate": r[8], "updated_at": r[9],
    } for r in rows]


def _fmt(v, digits: int = 2) -> str:
    if v is None:
        return "—"
    try:
        return f"{v:.{digits}f}"
    except (TypeError, ValueError):
        return str(v)


def merge(library: list[dict], pool: dict, used: dict, outputs: dict) -> list[dict]:
    pool_ids = {f["factor_id"]: f for f in pool.get("factors", []) if f.get("factor_id")}
    rows: list[dict] = []
    seen: set[str] = set()
    for item in library:
        fid = item["factor_id"]
        seen.add(fid)
        p = pool_ids.get(fid)
        rec = used.get(fid)
        vids = outputs.get(fid, [])
        rows.append({
            **item,
            "in_pool": p is not None,
            "pool_rank": None,
            "used": rec is not None or bool(vids),
            "last_generated": ((vids[0]["generated_at"] if vids else "")
                               or (rec or {}).get("generated_at", ""))[:19],
            "videos": vids,
        })
    # 池里有、库里查不到的（理论上不该发生）：也列出来，方便发现数据不一致
    for fid, p in pool_ids.items():
        if fid in seen:
            continue
        rec = used.get(fid)
        vids = outputs.get(fid, [])
        rows.append({
            "factor_id": fid, "name": p.get("name", fid), "category": p.get("category", ""),
            "is_hidden": None, "source": p.get("source", ""),
            "annual_return": p.get("annual_return"), "sharpe": p.get("sharpe"),
            "max_drawdown": p.get("max_drawdown"), "win_rate": p.get("win_rate"),
            "updated_at": p.get("updated_at"),
            "in_pool": True, "used": rec is not None or bool(vids),
            "last_generated": ((vids[0]["generated_at"] if vids else "")
                               or (rec or {}).get("generated_at", ""))[:19],
            "videos": vids, "missing_in_db": True,
        })
    # 池内排名（按夏普）
    rank = 0
    for r in rows:
        if r["in_pool"]:
            rank += 1
            r["pool_rank"] = rank
    return rows


def print_overview(rows: list[dict], pool: dict, used: dict) -> None:
    total = len(rows)
    hidden = sum(1 for r in rows if r["is_hidden"])
    with_perf = sum(1 for r in rows if r["sharpe"] is not None)
    in_pool = sum(1 for r in rows if r["in_pool"])
    done = sum(1 for r in rows if r["used"])
    pool_done = sum(1 for r in rows if r["in_pool"] and r["used"])
    pool_todo = in_pool - pool_done

    print("=" * 66)
    print("因子台账总览")
    print("=" * 66)
    print(f"  全库因子        {total:>6} 支（其中隐藏 {hidden} 支，导出接口不接受）")
    print(f"  有 1y 绩效      {with_perf:>6} 支")
    print(f"  本地因子池      {in_pool:>6} 支（= 当前可出片候选）")
    print(f"  已出过片        {done:>6} 支")
    if in_pool:
        print(f"  池内进度        {pool_done}/{in_pool} 已出片，还剩 {pool_todo} 支没做")
    if pool:
        print(f"  池门槛          {'、'.join(f'{k}{v}' for k, v in pool.get('criteria', {}).items())}")
        print(f"  池生成时间      {pool.get('generated_at', '—')}")
    print()


def print_table(rows: list[dict], *, only_used: bool, category: str, limit: int,
                show_all: bool) -> None:
    sel = rows
    if only_used:
        sel = [r for r in sel if r["used"]]
    elif not show_all:
        sel = [r for r in sel if r["in_pool"]]
    if category:
        sel = [r for r in sel if category in r["category"]]
    if not sel:
        print("（没有符合条件的因子）")
        return

    print(f"{'#':>3} {'状态':<4} {'因子':<20} {'类别':<6} {'年化%':>7} {'夏普':>6} "
          f"{'回撤%':>7} {'最近出片':<12} 目录")
    print("-" * 118)
    for i, r in enumerate(sel[:limit], 1):
        mark = "✔ 已出" if r["used"] else ("☐ 待做" if r["in_pool"] else "  全库")
        vid = r["videos"][0]["dir"] if r["videos"] else ""
        last = r["last_generated"][:10] or "—"
        print(f"{i:>3} {mark:<4} {r['name'][:20]:<20} {r['category'][:6]:<6} "
              f"{_fmt(r['annual_return']):>7} {_fmt(r['sharpe']):>6} "
              f"{_fmt(r['max_drawdown']):>7} {last:<12} {vid}")
    if len(sel) > limit:
        print(f"… 共 {len(sel)} 条，只显示前 {limit} 条（用 --limit 调大）")


def write_markdown(rows: list[dict], pool: dict, path: Path) -> None:
    in_pool = [r for r in rows if r["in_pool"]]
    done = [r for r in in_pool if r["used"]]
    todo = [r for r in in_pool if not r["used"]]
    lines = [
        "# 因子台账（本地）",
        "",
        f"- 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}",
        f"- 全库因子：{len(rows)} 支；有 1y 绩效：{sum(1 for r in rows if r['sharpe'] is not None)} 支",
        f"- 本地因子池：{len(in_pool)} 支（可出片候选）",
        f"- 池内已出片 **{len(done)}** 支，待做 **{len(todo)}** 支",
        "",
        "## 待出片（池内）",
        "",
        "| # | 因子 | 类别 | 年化% | 夏普 | 回撤% | 因子 ID |",
        "|---|---|---|---|---|---|---|",
    ]
    for i, r in enumerate(todo, 1):
        lines.append(f"| {i} | {r['name']} | {r['category']} | {_fmt(r['annual_return'])} | "
                     f"{_fmt(r['sharpe'])} | {_fmt(r['max_drawdown'])} | `{r['factor_id']}` |")
    lines += ["", "## 已出片", ""]
    if done:
        lines += ["| 因子 | 最近出片 | 时长 | 成片目录 |", "|---|---|---|---|"]
        for r in done:
            v = r["videos"][0] if r["videos"] else {}
            dur = f"{v.get('duration') or 0:.0f}s" if v else "—"
            lines.append(f"| {r['name']} | {r['last_generated'][:10] or '—'} | {dur} | "
                         f"`{v.get('dir', '—')}` |")
    else:
        lines.append("（还没有成片）")
    lines += ["", "## 怎么用", "",
              "```cmd",
              ":: 看状态（默认只看池内）",
              ".venv\\Scripts\\python.exe scripts\\factor_status.py",
              ":: 看全库 / 只看已出片",
              ".venv\\Scripts\\python.exe scripts\\factor_status.py --all --limit 200",
              ".venv\\Scripts\\python.exe scripts\\factor_status.py --used",
              ":: 出一支（自动挑池内最久没做过的）",
              ".venv\\Scripts\\python.exe scripts\\factor_episode.py",
              "```", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="因子台账：哪些因子已经出过片")
    ap.add_argument("--db", default=str(DEFAULT_DB), help="gpzs.db 路径")
    ap.add_argument("--all", action="store_true", dest="show_all", help="列出全库（含非池内）")
    ap.add_argument("--used", action="store_true", help="只看已经出过片的")
    ap.add_argument("--category", default="", help="按类别过滤")
    ap.add_argument("--limit", type=int, default=40, help="最多显示多少行")
    ap.add_argument("--write-md", action="store_true", help="另写 data/factors/因子台账.md")
    args = ap.parse_args(argv)

    pool = _load_json(POOL_PATH)
    used = load_used()
    outputs = scan_outputs()
    library = load_library(Path(args.db))
    if not library and not pool:
        return 1
    rows = merge(library, pool, used, outputs)
    print_overview(rows, pool, used)
    print_table(rows, only_used=args.used, category=args.category,
                limit=args.limit, show_all=args.show_all)
    if args.write_md:
        MD_PATH.parent.mkdir(parents=True, exist_ok=True)
        write_markdown(rows, pool, MD_PATH)
        print(f"\n台账已写出：{MD_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
