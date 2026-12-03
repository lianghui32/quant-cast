"""把 Factor-Factory 里「合适的因子」筛出来，落到本地的因子池（只读，不改库）。

用法（quant-cast 仓库内）：
    .venv\\Scripts\\python.exe scripts\\factor_pool.py                 # 默认门槛，写 data/factors/
    .venv\\Scripts\\python.exe scripts\\factor_pool.py --min-mono 0.7 --top 15

产出：
    data/factors/pool.json     —— 机器可读（factor_episode.py -t auto 从这里选题）
    data/factors/因子短名单.md  —— 人工审阅用（表格 + 每支因子的核心指标）

筛选维度（全部基于 factor_performance 的 1y 周期 + qa_json 分档单调性）：
    年化收益、夏普、最大回撤、胜率、IC、IR、净值序列长度（样本完整度）、分档单调性。
若 factor_signal_backtest 里有该因子的信号回测缓存（top_pct/holding），
额外并入笔数、胜率、盈亏比、单笔超额，并可要求「单笔超额 > 0」才入池。
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FF_DIR = Path(os.environ.get("QUANT_CAST_FF_DIR", r"D:/Axm/股票助手/Factor-Factory"))
DEFAULT_DB = FF_DIR / "data" / "gpzs.db"
OUT_DIR = PROJECT_ROOT / "data" / "factors"


def _connect_ro(db: Path) -> sqlite3.Connection:
    """只读打开因子库。

    库可能是 WAL 模式：在只读目录/文件系统上，`mode=ro` 需要创建 `-shm`
    而失败（`unable to open database file`）；`immutable=1` 不建任何辅助文件，
    对本脚本「只看已有数据」的用途没有副作用。
    sqlite3.connect 是惰性的，所以这里主动探一次再返回。
    """
    for suffix in ("?mode=ro", "?mode=ro&immutable=1"):
        con = sqlite3.connect(f"file:{db.as_posix()}{suffix}", uri=True)
        try:
            con.execute("select 1 from factors limit 1").fetchone()
            return con
        except sqlite3.OperationalError:
            con.close()
    raise SystemExit(f"[x] 无法只读打开数据库：{db}")


def _monotonicity(qa_json: str | None) -> float | None:
    if not qa_json:
        return None
    try:
        return (json.loads(qa_json).get("monotonicity") or {}).get("monotonicity")
    except Exception:
        return None


def _signal_metrics(con: sqlite3.Connection) -> dict[str, dict]:
    """factor_id -> 信号回测指标（有缓存才有）。"""
    out: dict[str, dict] = {}
    try:
        rows = con.execute(
            "select factor_id, top_pct, holding, metrics_json, computed_at "
            "from factor_signal_backtest").fetchall()
    except sqlite3.Error:
        return out
    for fid, top, hold, mj, at in rows:
        try:
            m = json.loads(mj or "{}")
        except Exception:
            continue
        out[fid] = {
            "top_pct": top,
            "holding": hold,
            "trades": m.get("trades"),
            "win_rate": m.get("win_rate"),
            "payoff": m.get("payoff"),
            "excess_avg": m.get("excess_avg"),
            "computed_at": at,
        }
    return out


def build_pool(db: Path, *, period: str, min_annual: float, min_sharpe: float,
               max_drawdown: float, min_win_rate: float, min_nav: int,
               min_mono: float, require_excess: bool) -> list[dict]:
    con = _connect_ro(db)
    try:
        rows = con.execute(
            """
            select fp.factor_id, f.name, f.category, f.source,
                   fp.annual_return, fp.sharpe, fp.max_drawdown, fp.win_rate,
                   fp.ic_mean, fp.ir, length(fp.nav_series) as nav_len,
                   fp.qa_json, fp.updated_at
            from factor_performance fp
            left join factors f on f.factor_id = fp.factor_id
            where fp.period = ?
              and fp.annual_return >= ? and fp.sharpe >= ?
              and fp.max_drawdown >= ? and fp.win_rate >= ?
              and length(fp.nav_series) >= ?
            """,
            (period, min_annual, min_sharpe, -abs(max_drawdown), min_win_rate, min_nav),
        ).fetchall()
        hidden_ids = {
            row[0] for row in con.execute(
                "select factor_id from factors where is_hidden = 1")
        }
        sig = _signal_metrics(con)
    finally:
        con.close()

    picked: list[dict] = []
    hidden_skipped: list[str] = []
    seen: dict[tuple, str] = {}
    for (fid, name, cat, src, ar, sharpe, mdd, wr, ic, ir, nav_len, qa, upd) in rows:
        # 因子工厂的导出接口只接受 is_hidden=0 的因子（quantcast_export.py:768/1264），
        # 隐藏因子（多为 perf-transfer 批量迁移产物）无法出片，先剔掉。
        if fid in hidden_ids:
            hidden_skipped.append(name or fid)
            continue
        mono = _monotonicity(qa)
        if min_mono > 0 and (mono is None or mono < min_mono):
            continue
        item = {
            "factor_id": fid,
            "name": name or fid,
            "category": cat or "",
            "source": src or "",
            "annual_return": ar,
            "sharpe": sharpe,
            "max_drawdown": mdd,
            "win_rate": wr,
            "ic_mean": ic,
            "ir": ir,
            "nav_len": nav_len,
            "monotonicity": mono,
            "updated_at": upd,
        }
        s = sig.get(fid)
        if s:
            item["signal"] = s
            if require_excess and (s.get("excess_avg") is None or s["excess_avg"] <= 0):
                continue
        elif require_excess:
            continue  # 要求超额为正时，没缓存的一律不收（宁缺毋滥）
        sig_key = (round(ar, 2), round(sharpe, 2), round(mdd, 2), round(wr, 2))
        if sig_key in seen:
            item["dup_of"] = seen[sig_key]
        else:
            seen[sig_key] = fid
        picked.append(item)

    picked.sort(key=lambda x: (-(x["sharpe"] or 0), -(x["annual_return"] or 0)))
    return picked, hidden_skipped


def _fmt(v, digits: int = 2) -> str:
    if v is None:
        return "—"
    try:
        return f"{v:.{digits}f}"
    except (TypeError, ValueError):
        return str(v)


def write_markdown(pool: list[dict], meta: dict, path: Path, top: int) -> None:
    lines = [
        "# 因子短名单（本地因子池）",
        "",
        f"- 生成时间：{meta['generated_at']}",
        f"- 数据源：`{meta['db']}`（只读打开，未改库）",
        f"- 样本：{meta['period']} 期 · 最新更新 {meta['latest_updated_at']}",
        "- 门槛：" + "、".join(f"{k}={v}" for k, v in meta["criteria"].items()),
        f"- 入池：**{len(pool)}** 支（下表展示前 {min(top, len(pool))} 支，按夏普排序）",
    ]
    if meta.get("hidden_skipped"):
        lines.append(f"- 已剔除隐藏因子 {len(meta['hidden_skipped'])} 支：因子工厂导出接口只接受 "
                     f"`is_hidden=0` 的因子，隐藏因子无法出片")
    lines += [
        "",
        "| # | 因子 | 类别 | 年化% | 夏普 | 回撤% | 胜率% | IC | IR | 单调性 | 信号回测 |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for i, f in enumerate(pool[:top], 1):
        sig = f.get("signal")
        sig_txt = (f"{sig['trades']} 笔 / 胜率 {_fmt((sig['win_rate'] or 0) * 100, 1)}% / "
                   f"超额 {_fmt((sig['excess_avg'] or 0) * 100)}%" if sig else "未缓存")
        dup = " (近似重复)" if f.get("dup_of") else ""
        lines.append(
            f"| {i} | {f['name']}{dup} | {f['category']} | {_fmt(f['annual_return'])} | "
            f"{_fmt(f['sharpe'])} | {_fmt(f['max_drawdown'])} | {_fmt(f['win_rate'])} | "
            f"{_fmt(f['ic_mean'], 3)} | {_fmt(f['ir'])} | {_fmt(f['monotonicity'], 3)} | {sig_txt} |")
    lines += [
        "",
        "## 怎么用",
        "",
        "```cmd",
        ":: 出一支「因子聚焦」视频（自动从本池选题，优先用久未用过的因子）",
        ".venv\\Scripts\\python.exe scripts\\factor_episode.py -p factor_focus -t auto",
        ":: 指定某支因子",
        ".venv\\Scripts\\python.exe scripts\\factor_episode.py -p factor_focus -t <factor_id>",
        ":: 刷新本池（因子工厂更新指标后重跑）",
        ".venv\\Scripts\\python.exe scripts\\factor_pool.py",
        "```",
        "",
        "> 说明：`signal` 列「未缓存」表示该因子没跑过信号回测缓存，不代表不好；"
        "要求严格时可加 `--require-excess` 只保留信号回测单笔超额为正的因子。",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="筛选本地因子池（只读 Factor-Factory 库）")
    ap.add_argument("--db", default=str(DEFAULT_DB), help="gpzs.db 路径")
    ap.add_argument("--out-dir", default=str(OUT_DIR), help="输出目录")
    ap.add_argument("--period", default="1y", choices=["1y", "6m", "3m", "all"])
    ap.add_argument("--min-annual", type=float, default=15.0, help="年化收益下限（%%）")
    ap.add_argument("--min-sharpe", type=float, default=1.5, help="夏普下限")
    ap.add_argument("--max-drawdown", type=float, default=20.0, help="最大回撤上限（%%，取绝对值）")
    ap.add_argument("--min-win-rate", type=float, default=52.0, help="胜率下限（%%）")
    ap.add_argument("--min-nav", type=int, default=1000, help="净值序列最少点数（样本完整度）")
    ap.add_argument("--min-mono", type=float, default=0.6,
                    help="分档单调性下限（0~1，0=不过滤）")
    ap.add_argument("--require-excess", action="store_true",
                    help="只保留信号回测单笔超额为正的因子（未缓存的会被剔除）")
    ap.add_argument("--top", type=int, default=30, help="Markdown 里展示前 N 支")
    args = ap.parse_args(argv)

    db = Path(args.db)
    if not db.exists():
        print(f"[x] 找不到数据库：{db}", file=sys.stderr)
        return 2

    pool, hidden_skipped = build_pool(
        db, period=args.period, min_annual=args.min_annual,
        min_sharpe=args.min_sharpe, max_drawdown=args.max_drawdown,
        min_win_rate=args.min_win_rate, min_nav=args.min_nav,
        min_mono=args.min_mono, require_excess=args.require_excess)
    if not pool:
        print("[!] 没有因子满足门槛：放宽 --min-annual / --min-sharpe / --min-mono 后重试。",
              file=sys.stderr)
        return 3

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    meta = {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "db": str(db),
        "period": args.period,
        "latest_updated_at": max((f["updated_at"] or "") for f in pool),
        "criteria": {
            "年化>=": args.min_annual,
            "夏普>=": args.min_sharpe,
            "回撤>=": -abs(args.max_drawdown),
            "胜率>=": args.min_win_rate,
            "净值点>=": args.min_nav,
            "单调性>=": args.min_mono,
            "只收超额为正": args.require_excess,
        },
        "count": len(pool),
        "hidden_skipped": hidden_skipped,
    }
    (out_dir / "pool.json").write_text(
        json.dumps({**meta, "factors": pool}, ensure_ascii=False, indent=2), encoding="utf-8")
    write_markdown(pool, meta, out_dir / "因子短名单.md", args.top)

    print(f"因子池已写出：{out_dir / 'pool.json'}（{len(pool)} 支）")
    print(f"人工名单      ：{out_dir / '因子短名单.md'}")
    print(f"数据源        ：{db}（只读）")
    if hidden_skipped:
        print(f"已剔除隐藏因子 {len(hidden_skipped)} 支（因子工厂导出接口不收 is_hidden=1）："
              f"{'、'.join(hidden_skipped[:5])}{'…' if len(hidden_skipped) > 5 else ''}")
    print("\n前 10 支（按夏普）：")
    for i, f in enumerate(pool[:10], 1):
        print(f"  {i:2d}. {f['name']:<18} 年化 {_fmt(f['annual_return']):>6}%  "
              f"夏普 {_fmt(f['sharpe']):>5}  回撤 {_fmt(f['max_drawdown']):>7}%  "
              f"单调性 {_fmt(f['monotonicity'], 3)}  {f['factor_id']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
