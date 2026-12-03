"""列出本地因子池里「还没出过片」的因子 ID（一行一个），供 export_batch.cmd 使用。

用法：
    python scripts\\_list_todo.py [limit]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
POOL_PATH = PROJECT_ROOT / "data" / "factors" / "pool.json"
USED_PATH = PROJECT_ROOT / "data" / "factors" / "used.json"


def main() -> int:
    if not POOL_PATH.exists():
        print("[x] 没有因子池，先跑 scripts\\factor_pool.py", file=sys.stderr)
        return 1
    try:
        pool = json.loads(POOL_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[x] 因子池读不出来：{exc}", file=sys.stderr)
        return 1

    used_ids: set[str] = set()
    if USED_PATH.exists():
        try:
            used_ids = set(json.loads(USED_PATH.read_text(encoding="utf-8")).keys())
        except (OSError, json.JSONDecodeError):
            pass

    todo = [f["factor_id"] for f in pool.get("factors", [])
            if f.get("factor_id") and f["factor_id"] not in used_ids]
    if len(sys.argv) > 1:
        try:
            todo = todo[:max(0, int(sys.argv[1]))]
        except ValueError:
            pass

    for fid in todo:
        print(fid)
    print(f"[i] 待出片 {len(todo)} 支", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
