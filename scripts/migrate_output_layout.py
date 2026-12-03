"""把 data/output 的旧平铺布局迁移成「一支因子一个文件夹」。

旧布局：data/output/<日期>_<profile>_<标题>/{final.mp4,cover.png,publish.json}
新布局：data/output/<日期>_<因子名>/<版本>/{...} + 因子说明.md

迁移依据是 publish.json 里的 factor_id：同 factor_id 的旧目录并进同一分组。
无 factor_id 的目录（测试夹具/非量化内容包）原样保留，不动。

用法：
    .venv\\Scripts\\python.exe scripts\\migrate_output_layout.py            # 预演（不改文件）
    .venv\\Scripts\\python.exe scripts\\migrate_output_layout.py --apply    # 真正迁移
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUT_ROOT = PROJECT_ROOT / "data" / "output"
POOL_PATH = PROJECT_ROOT / "data" / "factors" / "pool.json"

VARIANT_LABELS = {
    "quant_sci": "因子介绍版",
    "factor_backtest": "因子实测版",
    "creator_story": "人设故事版",
    "code_demo": "代码演示版",
    "novel": "叙事版",
    "ecom_selling": "带货版",
}
_UNSAFE = re.compile(r'[\\/:*?"<>|\s]+')


def _slug(text: str, limit: int = 24) -> str:
    return _UNSAFE.sub("", (text or "").strip())[:limit] or "untitled"


def _factor_names() -> dict[str, str]:
    """factor_id -> 中文名（从本地因子池读）。"""
    if not POOL_PATH.exists():
        return {}
    try:
        data = json.loads(POOL_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return {f["factor_id"]: str(f.get("name") or "")
            for f in data.get("factors", []) if f.get("factor_id")}


def _is_flat(dirname: str) -> bool:
    """旧布局目录名形如 <日期>_<profile>_<标题>。

    注意 profile 名本身含下划线（quant_sci / factor_backtest），不能用 split("_")，
    要按「日期_」前缀 + 已知 profile + 「_」依次剥离。
    """
    if not re.match(r"^\d{4}-\d{2}-\d{2}_", dirname):
        return False
    rest = dirname[11:]  # 去掉 "YYYY-MM-DD_"
    return any(rest.startswith(p + "_") for p in VARIANT_LABELS)


def main() -> int:
    ap = argparse.ArgumentParser(description="迁移 data/output 到「一支因子一个文件夹」")
    ap.add_argument("--apply", action="store_true", help="真正迁移（默认只预演）")
    args = ap.parse_args()

    if not OUT_ROOT.is_dir():
        print(f"[x] 没有输出目录：{OUT_ROOT}")
        return 1

    names = _factor_names()
    groups: dict[str, list[Path]] = {}
    skipped: list[Path] = []

    for d in sorted(p for p in OUT_ROOT.iterdir() if p.is_dir()):
        if not _is_flat(d.name):
            continue  # 已是分组目录（含 因子说明.md）或非本次迁移范围
        pub = d / "publish.json"
        if not pub.is_file():
            skipped.append(d)
            continue
        try:
            meta = json.loads(pub.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            skipped.append(d)
            continue
        fid = str(meta.get("factor_id") or "").strip()
        if not fid:
            skipped.append(d)
            continue
        day = str(meta.get("generated_at", ""))[:10] or d.name.split("_")[0]
        tail = _slug(names.get(fid, ""), 24) or _slug(fid, 24)
        groups.setdefault(f"{day}_{tail}", []).append(d)

    if not groups and not skipped:
        print("没有需要迁移的旧布局目录。")
        return 0

    for gname, dirs in sorted(groups.items()):
        print(f"\n==> {gname}/")
        for d in dirs:
            meta = json.loads((d / "publish.json").read_text(encoding="utf-8"))
            ver = VARIANT_LABELS.get(str(meta.get("profile", "")), d.name)
            print(f"    {d.name}")
            print(f"        -> {gname}/{ver}/")
            if args.apply:
                gdir = OUT_ROOT / gname
                gdir.mkdir(parents=True, exist_ok=True)
                dest = gdir / ver
                if dest.exists():
                    for i in range(2, 1000):
                        cand = gdir / f"{ver}_{i}"
                        if not cand.exists():
                            dest = cand
                            break
                shutil.move(str(d), str(dest))

    if skipped:
        print("\n跳过（无 factor_id / 非旧布局，保持原位）：")
        for d in skipped:
            print(f"    {d.name}")

    print(f"\n{'已迁移' if args.apply else '预演完成（未改动文件，加 --apply 执行）'}"
          f"：{sum(len(v) for v in groups.values())} 个目录 -> {len(groups)} 个分组")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
