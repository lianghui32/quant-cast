"""按 data/output 现有目录重建 index.md（成片总目录）。

迁移目录布局（平铺 -> 一支因子一个文件夹）后，旧索引里的路径会失效。
本脚本扫描 output 下所有含 publish.json 的目录，重新生成索引。
不删除、不移动任何成片。

用法：
    .venv\\Scripts\\python.exe scripts\\rebuild_index.py
"""
from __future__ import annotations

import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUT_ROOT = PROJECT_ROOT / "data" / "output"


def main() -> int:
    if not OUT_ROOT.is_dir():
        print(f"[x] 没有输出目录：{OUT_ROOT}")
        return 1

    rows: list[tuple[str, str, str, float, str]] = []
    for pub in OUT_ROOT.rglob("publish.json"):
        try:
            meta = json.loads(pub.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        rel = pub.parent.relative_to(OUT_ROOT).as_posix()
        gen = str(meta.get("generated_at", ""))[:16].replace("T", " ")
        rows.append((gen, str(meta.get("title", "")), rel,
                     float(meta.get("duration_sec", 0) or 0),
                     str(meta.get("task_id", ""))))

    # 按生成时间倒序（新的在上）
    rows.sort(key=lambda r: r[0], reverse=True)

    lines = ["# 成片总目录", "",
             "| 生成时间 | 标题 | 目录 | 时长 | 任务 |",
             "|---|---|---|---|---|"]
    for gen, title, rel, dur, task in rows:
        lines.append(f"| {gen} | {title} | [{rel}]({rel}/) | {dur:.0f}s | {task} |")
    lines.append("")

    (OUT_ROOT / "index.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"已重建 index.md：{len(rows)} 条成片")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
