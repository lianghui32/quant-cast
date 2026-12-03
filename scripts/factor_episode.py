"""因子工厂 → quant-cast 成片：一条命令跑完。

当前只保留两类可发布节目（用户决定，2026-11-24）：
    B  factor_focus    因子聚焦（周更 2-3 支，90-150s）
    C  strategy_focus  战法实测（周 1 支）
节目 A（daily_signals，日更信号快报）与 D（multi_factor，盘后选股）已停用 ——
个股/择时类内容审核风险高，不再生成。

一支因子默认出**一个版本**的成片（约 2 分钟）：
    因子故事版  factor_story  一支因子讲透：钩子 / 它在赌什么 / 怎么算 / 回测战绩 / 实盘案例 / 边界风险
合并了原来的「介绍版 + 实测版」——同一支因子发两条同质视频会被抖音判为批量发布的低质内容。
旧 profile（quant_sci / factor_backtest 等）仍保留，需要时可单独出。

用法（quant-cast 仓库内）：
    .venv\\Scripts\\python.exe scripts\\factor_episode.py                    # 默认 B，自动选题，出 1 版
    .venv\\Scripts\\python.exe scripts\\factor_episode.py -t ai_f_702770f0ead8  # 指定因子
    .venv\\Scripts\\python.exe scripts\\factor_episode.py -p both            # 连出 B + C
    .venv\\Scripts\\python.exe scripts\\factor_episode.py --pack <内容包>     # 跳过导出直接出片
    .venv\\Scripts\\python.exe scripts\\factor_episode.py --profiles quant_sci,factor_backtest  # 想回旧双版时

选题来源：`data/factors/pool.json`（由 scripts\\factor_pool.py 生成，只读因子工厂库）。
自动选题优先用「最近没用过」的因子，避免连出同一支；出片记录写在
`data/factors/used.json`，scripts\\factor_status.py 可查看全部因子的出片状态。

抖音发布仍是 L1 人工上传：脚本负责把「成片 + 封面 + 文案」备齐，
自动发布需要抖音开放平台资质（L2）或浏览器 RPA（L3），默认不启用。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]     # quant-cast 仓库根
DEFAULT_FF_DIR = Path(os.environ.get("QUANT_CAST_FF_DIR", r"D:/Axm/股票助手/Factor-Factory"))
PACK_ROOT = PROJECT_ROOT / "data" / "inputs" / "factorfactory"
POOL_PATH = PROJECT_ROOT / "data" / "factors" / "pool.json"
USED_PATH = PROJECT_ROOT / "data" / "factors" / "used.json"

ENV = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}

SUPPORTED = {"factor_focus": "B 因子聚焦", "strategy_focus": "C 战法实测"}
DISABLED = {
    "daily_signals": "A 每日信号快报",
    "multi_factor": "D 盘后选股",
    "auto": "auto（已废弃，请在 B/C 中选一个）",
}

# 默认一支因子只出一版：factor_story（因子故事版，约 2 分钟）。
# 此前默认出「介绍版 + 实测版」两条同质视频，被抖音判定为批量发布的低质内容；
# 现在合并为一条，把「原理介绍 + 回测战绩 + 实盘案例」讲成一支完整的故事线。
# `--profiles` 可换/加别的版本（仍保留旧 profile 供需要时单独出）。
VARIANT_LABELS = {
    "factor_story": "因子故事版",
    "quant_sci": "因子介绍版",
    "factor_backtest": "因子实测版",
    "creator_story": "人设故事版",
    "code_demo": "代码演示版",
    "novel": "叙事版",
    "ecom_selling": "带货版",
}
DEFAULT_PROFILES = ("factor_story",)


def _python_of(root: Path) -> Path:
    for cand in (root / ".venv" / "Scripts" / "python.exe", root / ".venv" / "bin" / "python"):
        if cand.exists():
            return cand
    return Path(sys.executable)


def _run(argv: list[str], cwd: Path, env: dict | None = None) -> tuple[int, str]:
    print(f"    $ {' '.join(str(a) for a in argv)}", flush=True)
    proc = subprocess.run(argv, cwd=str(cwd), env=env or ENV, capture_output=True,
                          text=True, encoding="utf-8", errors="replace")
    out = (proc.stdout or "") + (proc.stderr or "")
    for line in out.splitlines():
        print("    " + line, flush=True)
    return proc.returncode, out


# ---------------------------------------------------------------- 出片记录（已生成过哪些）
def _load_used() -> dict[str, dict]:
    """factor_id -> {generated_at, out_dir, title}（兼容早期只存时间字符串的格式）。"""
    if not USED_PATH.exists():
        return {}
    try:
        raw = json.loads(USED_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    used: dict[str, dict] = {}
    for fid, val in raw.items():
        if isinstance(val, dict):
            used[fid] = val
        else:  # 旧格式：直接是时间字符串
            used[fid] = {"generated_at": str(val)}
    return used


def mark_used(factor_id: str, *, out_dir: Path | None = None,
              title: str = "", name: str = "") -> None:
    used = _load_used()
    used[factor_id] = {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "name": name or used.get(factor_id, {}).get("name", ""),
        "title": title or used.get(factor_id, {}).get("title", ""),
        "out_dir": str(out_dir) if out_dir else used.get(factor_id, {}).get("out_dir", ""),
    }
    USED_PATH.parent.mkdir(parents=True, exist_ok=True)
    USED_PATH.write_text(json.dumps(used, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------- 本地因子池选题
def pick_from_pool() -> dict | None:
    """从本地因子池挑一支因子：优先没用过的，其次最久没用过的。"""
    if not POOL_PATH.exists():
        print(f"[!] 没有本地因子池：{POOL_PATH}\n"
              f"    先跑 .venv\\Scripts\\python.exe scripts\\factor_pool.py 生成。", file=sys.stderr)
        return None
    try:
        data = json.loads(POOL_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[x] 因子池读不出来：{exc}", file=sys.stderr)
        return None
    factors = [f for f in data.get("factors", []) if f.get("factor_id")]
    if not factors:
        print(f"[x] 因子池是空的：{POOL_PATH}", file=sys.stderr)
        return None

    used = _load_used()
    best = min(range(len(factors)),
               key=lambda i: (used.get(factors[i]["factor_id"], {}).get("generated_at", ""), i))
    f = factors[best]
    rec = used.get(f["factor_id"])
    state = "新" if not rec else f"上次 {rec.get('generated_at', '')[:10]}"
    print(f"    选题（本地因子池 {len(factors)} 支，{state}）：{f['name']} "
          f"年化 {f.get('annual_return')}% 夏普 {f.get('sharpe')} → {f['factor_id']}")
    return f


# ---------------------------------------------------------------- 信号队列 / 导出
def drain_signal_queue(ff_dir: Path) -> int:
    """本机没有 gpzs-signals.timer 时，手动排空「今日信号」队列（单因子约 10-60s）。"""
    drainer = ff_dir / "scripts" / "refresh_fresh_signals.py"
    if not drainer.exists():
        print(f"[!] 找不到信号队列排空脚本：{drainer}", file=sys.stderr)
        return 2
    print("    「今日信号」队列积压（本机没装 gpzs-signals.timer），先手动排空一轮…")
    code, _ = _run([str(_python_of(ff_dir)), "scripts/refresh_fresh_signals.py",
                    "--once", "--limit", "4"], ff_dir)
    return code


def export_pack(ff_dir: Path, program: str, target: str) -> tuple[Path | None, int]:
    if not (ff_dir / "scripts" / "export_quantcast.py").exists():
        print(f"[x] 找不到 Factor-Factory 导出脚本：{ff_dir}", file=sys.stderr)
        return None, 2
    PACK_ROOT.mkdir(parents=True, exist_ok=True)

    for attempt in (1, 2):
        print(f"==> 因子工厂导出内容包（program={program} target={target}）")
        code, out = _run([
            str(_python_of(ff_dir)), "scripts/export_quantcast.py",
            "--program", program, "--target", target, "--out", str(PACK_ROOT),
        ], ff_dir)

        if code == 3:
            print(f"    {SUPPORTED[program]}：今日空榜，跳过（正常情况）。")
            return None, 0
        if code == 4:
            # 因子缺少信号缓存时，导出会入队并等后台生成器；本机没有定时器就永远等不到。
            if attempt == 1 and ("后台生成器未在运行" in out or "信号生成失败" in out):
                drain_signal_queue(ff_dir)
                continue
            print("[!] 数据未就绪：先跑因子工厂的数据同步/因子计算，再重试。", file=sys.stderr)
            return None, 4
        if code != 0:
            low = out.lower()
            if "readonly database" in low or "unable to open database file" in low:
                print("[!] 因子工厂的 SQLite 打不开/只读：确认 data\\gpzs.db 没被独占、"
                      "导出进程对仓库目录有写权限（-wal/-shm 需要可写）。\n"
                      "    若本进程跑在受限终端/沙箱里（子进程无法写 D: 盘的数据目录），"
                      "请在普通终端直接运行本脚本，或手动导出内容包后加 --pack 只做后段出片。",
                      file=sys.stderr)
            if program == "strategy_focus" and "上架战法" in out:
                print("[!] 因子工厂里还没有可用的战法：先在 Factor-Factory 创建战法并跑通回测，"
                      "再生成节目 C。本次跳过 C。", file=sys.stderr)
                return None, 0
            print(f"[x] 导出失败（退出码 {code}）", file=sys.stderr)
            return None, code or 1

        # 包名确定（rev-<市场指纹>_<节目>_<因子>），复跑覆盖同一目录、mtime 不变，
        # 所以优先从日志取路径，取不到再回退到最新目录。
        hits = re.findall(r"内容包已写出[:：]\s*(.+)", out)
        pack = Path(hits[-1].strip()) if hits else None
        if pack is None or not pack.exists():
            dirs = sorted(PACK_ROOT.glob("rev-*"), key=lambda p: p.stat().st_mtime, reverse=True)
            pack = dirs[0] if dirs else None
        if pack is None or not (pack / "article.md").exists():
            print(f"[x] 没找到内容包：{PACK_ROOT}", file=sys.stderr)
            return None, 1
        return pack, 0

    return None, 4


def _read_pack_meta(pack: Path) -> dict:
    """读内容包旁的 meta.json（因子工厂导出），拿 factor_id 等身份信息。"""
    p = pack / "meta.json"
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _slug(text: str, limit: int = 24) -> str:
    """压成文件系统安全的名字（保留中文，去路径非法字符与空格）。"""
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "", (text or "").strip())
    return cleaned[:limit] or "untitled"


def _group_name(pack: Path, factor_id: str, picked_name: str = "") -> str:
    """分组目录名：<日期>_<因子名>（查不到中文名就用 factor_id）。

    同一支因子的多个版本会落到同一分组下，方便在文件管理器里成组查看。
    """
    day = datetime.now().strftime("%Y-%m-%d")
    name = (picked_name or "").strip()
    if not name and factor_id:
        # 从本地因子池查中文名（--pack 模式没有 picked_name）
        try:
            data = json.loads(POOL_PATH.read_text(encoding="utf-8"))
            for f in data.get("factors", []):
                if f.get("factor_id") == factor_id:
                    name = str(f.get("name") or "").strip()
                    break
        except (OSError, json.JSONDecodeError):
            pass
    tail = _slug(name, 24) or _slug(factor_id, 24) or _slug(pack.name, 24)
    return f"{day}_{tail}"


def _write_group_note(pack: Path, group: str, factor_id: str = "") -> None:
    """在分组根目录写「因子说明.md」：这组是哪支因子、含哪些版本、怎么发。

    扫描分组下所有含 publish.json 的子目录（含历次重复出片的 _2/_3），
    保证说明文件始终反映该分组的完整内容，而不是只有本次产出。
    """
    out_root = PROJECT_ROOT / "data" / "output"
    group_dir = out_root / _slug(group, 40)
    if not group_dir.is_dir():
        return
    meta0 = _read_pack_meta(pack)
    fid = factor_id or str((meta0.get("targets") or {}).get("factor_id") or "")
    # 分组下每个版本子目录 = 一次产出；按目录名排序，稳定可读
    rows: list[tuple[str, str, float, str, str]] = []
    for ver_dir in sorted(p for p in group_dir.iterdir() if p.is_dir()):
        pub = ver_dir / "publish.json"
        if not pub.is_file():
            continue
        try:
            meta = json.loads(pub.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        label = VARIANT_LABELS.get(str(meta.get("profile", "")), ver_dir.name)
        rows.append((label, str(meta.get("title", "")),
                     float(meta.get("duration_sec", 0) or 0),
                     ver_dir.name, str(meta.get("task_id", ""))))
    lines = [f"# {group.split('_', 1)[-1]}", ""]
    if fid:
        lines += [f"- 因子 ID：`{fid}`", ""]
    lines += ["## 本组版本", "",
              "| 版本 | 标题 | 时长 | 目录 | 任务 |",
              "|---|---|---|---|---|"]
    for label, title, dur, dirname, task in rows:
        lines.append(f"| {label} | {title} | {dur:.0f}s | "
                     f"[{dirname}]({dirname}/) | {task} |")
    lines += ["", "> 同组各版是同一支因子的不同讲法；默认只出一版（因子故事版），"
              "如需多版请**先都看完再挑一条发**，别同时发（同质内容会互相抢流量）。", ""]
    try:
        (group_dir / "因子说明.md").write_text("\n".join(lines), encoding="utf-8")
    except OSError:
        pass


def render(pack: Path, profile: str, group: str = "") -> tuple[Path | None, int]:
    label = VARIANT_LABELS.get(profile, profile)
    print(f"==> quant-cast 出片 [{label}]（profile={profile}，约 3-5 分钟）")
    env = {**ENV}
    if group:
        # 让 s8 把产物落到 <group>/<版本>/ 下：一支因子的多版收进同一文件夹
        env["QUANTCAST_GROUP"] = group
    code, out = _run([sys.executable, "-m", "quant_cast.cli", "run",
                      str(pack / "article.md"), "--profile", profile], PROJECT_ROOT, env)
    if code != 0:
        print(f"[x] 流水线失败（退出码 {code}）", file=sys.stderr)
        return None, code or 1
    m = re.findall(r"任务目录[:：]\s*(.+)", out)
    if not m:
        print("[x] 没能从日志里解析出任务目录", file=sys.stderr)
        return None, 1
    task_id = Path(m[-1].strip()).name
    # s8 把成片写到「可读名」目录。分组布局下是 <group>/<版本>/（多一层），
    # 旧布局是 <日期>_<profile>_<标题>/。以 publish.json 的 task_id 为准递归找。
    out_root = PROJECT_ROOT / "data" / "output"
    out_dir = None
    if out_root.exists():
        cands = sorted(out_root.rglob("publish.json"),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        for pub in cands:
            try:
                meta = json.loads(pub.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if meta.get("task_id") == task_id:
                out_dir = pub.parent
                break
    if out_dir is None:
        legacy = out_root / task_id
        out_dir = legacy if (legacy / "publish.json").exists() else None
    if out_dir is None:
        print(f"[x] 没找到 publish.json（任务 {task_id}）", file=sys.stderr)
        return None, 1
    return out_dir, 0


def report(out_dir: Path, *, label: str = "") -> dict:
    meta = json.loads((out_dir / "publish.json").read_text(encoding="utf-8"))
    tags = " ".join("#" + t for t in meta.get("hashtags", []))
    head = f"\n成片就绪{('（' + label + '）') if label else ''} —— 抖音发这条："
    print(head)
    print(f"  目录   : {out_dir}")
    print(f"  视频   : {out_dir / 'final.mp4'}")
    print(f"  封面   : {out_dir / 'cover.png'}")
    print(f"  标题   : {meta.get('title', '')}")
    print(f"  话题   : {tags}")
    print(f"  AIGC   : 发布时勾选「内容由 AI 生成」（aigc_declaration={meta.get('aigc_declaration')}）")
    print(f"  等级   : {meta.get('publish_level', '')}（人工上传到 creator.douyin.com）")
    return meta


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="因子工厂 → quant-cast → 抖音待上传产物（仅节目 B/C，默认一支因子出两版）")
    ap.add_argument("-p", "--program", default="factor_focus",
                    help="factor_focus(B, 默认) | strategy_focus(C) | both(连出 B+C)")
    ap.add_argument("-t", "--target", default="auto",
                    help="因子/战法 id；auto=B 从本地因子池自动选题、C 由因子工厂自动选题")
    ap.add_argument("--profiles", default=",".join(DEFAULT_PROFILES),
                    help=f"要出的画风版本，逗号分隔（默认 {'+'.join(VARIANT_LABELS.get(p, p) for p in DEFAULT_PROFILES)}；"
                         f"可选 {'/'.join(VARIANT_LABELS)}）")
    ap.add_argument("--profile", default="", help="只出一个版本时用（等价 --profiles <name>）")
    ap.add_argument("--ff-dir", default=str(DEFAULT_FF_DIR), help="Factor-Factory 仓库路径")
    ap.add_argument("--pack", default="", help="已有内容包目录：跳过导出，直接出片")
    ap.add_argument("--no-run", action="store_true", help="只导出内容包，不出片")
    ap.add_argument("--open", action="store_true", help="结束后打开输出目录")
    args = ap.parse_args(argv)

    if args.program in DISABLED:
        print(f"[x] 节目 {args.program}（{DISABLED[args.program]}）已停用：\n"
              f"    这类个股/择时内容审核风险高，按你的决定只出 B(factor_focus) 与 C(strategy_focus)。",
              file=sys.stderr)
        return 2
    if args.program not in SUPPORTED and args.program != "both":
        print(f"[x] 不认识的节目：{args.program}（可选 {', '.join(SUPPORTED)}、both）", file=sys.stderr)
        return 2

    raw_profiles = args.profile or args.profiles
    profiles = [p.strip() for p in raw_profiles.split(",") if p.strip()]
    if not profiles:
        profiles = list(DEFAULT_PROFILES)
    unknown = [p for p in profiles if p not in VARIANT_LABELS]
    if unknown:
        print(f"[x] 不认识的画风版本：{', '.join(unknown)}"
              f"（可选 {', '.join(VARIANT_LABELS)}）", file=sys.stderr)
        return 2

    programs = ["factor_focus", "strategy_focus"] if args.program == "both" else [args.program]
    ff_dir = Path(args.ff_dir)
    pack = Path(args.pack) if args.pack else None
    if pack is not None and not (pack / "article.md").exists():
        print(f"[x] 内容包里没有 article.md：{pack}", file=sys.stderr)
        return 2

    results: list[tuple[str, str, Path]] = []
    for program in programs:
        print(f"\n========== {SUPPORTED[program]} ==========")
        picked_name = ""
        if pack is not None:
            cur_pack = pack
            print(f"    跳过导出，使用已有内容包（{cur_pack.name}）")
        else:
            target = args.target
            if target == "auto" and program == "factor_focus":
                picked = pick_from_pool()
                if not picked:
                    return 3
                target = picked["factor_id"]
                picked_name = picked.get("name", "")
            cur_pack, code = export_pack(ff_dir, program, target)
            if cur_pack is None:
                if code:
                    return code
                continue  # 空榜/战法缺失：跳过这一集，继续下一集

        print(f"    内容包: {cur_pack}")
        if args.no_run:
            print("    已按 --no-run 只导出，不出片。")
            continue

        # 一支因子一个文件夹：先定分组名（<日期>_<因子名或id>），各版本落到它下面。
        pack_meta = _read_pack_meta(cur_pack)
        fid_hint = str((pack_meta.get("targets") or {}).get("factor_id") or "")
        group = _group_name(cur_pack, fid_hint, picked_name)
        print(f"    产物分组: data/output/{group}/（各版本一个子目录）")

        # 一支因子出多个版本：同一内容包依次跑多个 profile（画风/文案/配音都不同）。
        program_results: list[tuple[str, Path, dict]] = []
        for i, profile in enumerate(profiles, 1):
            label = VARIANT_LABELS.get(profile, profile)
            if len(profiles) > 1:
                print(f"\n---- 版本 {i}/{len(profiles)}：{label}（{profile}）----")
            out_dir, code = render(cur_pack, profile, group)
            if out_dir is None:
                if len(profiles) > 1 and i < len(profiles):
                    print(f"[!] 版本 {i}（{label}）失败，继续出后面的版本…", file=sys.stderr)
                    continue
                return code
            meta = report(out_dir, label=label)
            results.append((program, label, out_dir))
            program_results.append((label, out_dir, meta))

            # 记录「这支因子已经出过片」：选题轮转 + 状态查询都靠它。
            # factor_id 以 publish.json 为准（s8 从内容包 meta.json 抄过来的），
            # 比推断更可靠——导出会自己改选 target（如信号缓存缺失时换一支）。
            fid = (meta.get("factor_id") or "").strip()
            if fid:
                mark_used(fid, out_dir=out_dir, title=meta.get("title", ""),
                          name=picked_name)

        # 一组出完后，在分组根目录写「因子说明.md」：一眼看清哪两版是一对。
        if program_results:
            _write_group_note(cur_pack, group, fid_hint)

    if args.no_run:
        return 0
    if not results:
        print("\n[!] 本次没有产出成片（见上面的跳过原因）。", file=sys.stderr)
        return 0

    print("\n========== 汇总 ==========")
    for program, label, out_dir in results:
        print(f"  {SUPPORTED[program]:<10} {label:<8} {out_dir}")
    if len(results) > 1:
        print(f"\n共 {len(results)} 条成片。多个版本都看完再挑一条发，别同时发（同质内容会互相抢流量）。")

    if args.open:
        target_dir = results[-1][2]
        if sys.platform.startswith("win"):
            os.startfile(str(target_dir))  # noqa: S606
        else:
            subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", str(target_dir)])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
