"""能力账本校验：按 requirements.json 的 evidence 跑测试，输出逐条 pass/fail。

用法：
    uv run python scripts/verify_capabilities.py            # 跑一遍，输出表格
    uv run python scripts/verify_capabilities.py --update   # 同时把结果写回账本

口径与 OpenTake 能力账本一致：verified 只代表 evidence 测试全绿（代码层验收），
"implemented" 条目的真机/真实环境缺口见各条 notes——账本不掩盖缺口。
"""
from __future__ import annotations

import datetime
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parent.parent
LEDGER = ROOT / "docs" / "capabilities" / "requirements.json"


def main() -> int:
    update = "--update" in sys.argv
    ledger = json.loads(LEDGER.read_text(encoding="utf-8"))

    evidence_files = sorted({f for e in ledger["entries"]
                             for f in e.get("evidence", []) if f.endswith(".py")})
    if not evidence_files:
        print("账本没有任何 evidence 测试文件")
        return 1

    with tempfile.TemporaryDirectory(prefix="qc_ledger_") as tmp:
        junit = Path(tmp) / "junit.xml"
        cmd = ["uv", "run", "--extra", "draft", "pytest", "-q", "--tb=no",
               "-p", "no:cacheprovider", "--junitxml", str(junit), *evidence_files]
        proc = subprocess.run(cmd, cwd=ROOT)
        results: dict[str, tuple[int, int]] = {}      # 文件 → (passed, failed)
        root = ElementTree.parse(junit).getroot()
        for case in root.iter("testcase"):
            file_key = (case.get("classname") or "").replace(".", "/") + ".py"
            passed, failed = results.get(file_key, (0, 0))
            if case.find("failure") is not None or case.find("error") is not None:
                results[file_key] = (passed, failed + 1)
            else:
                results[file_key] = (passed + 1, failed)

    # 测试文件在账本里写的是相对根的正斜杠路径；junit classname 是点分模块路径
    def outcome(rel: str) -> tuple[int, int]:
        module = rel.removesuffix(".py").replace("/", ".")
        for key in (module, rel):
            if key in results:
                return results[key]
        return (0, 0)                                  # 文件没被执行/不存在 → 记失败

    failed_entries: list[str] = []
    for entry in ledger["entries"]:
        files = entry.get("evidence", [])
        if not files:
            entry["last_status"] = "no-evidence"
            failed_entries.append(entry["id"])
            continue
        total_failed = sum(outcome(f)[1] for f in files)
        ok = total_failed == 0 and proc.returncode in (0, 1)
        entry["last_status"] = "pass" if ok else "fail"
        if not ok:
            failed_entries.append(entry["id"])
    ledger["last_verified"] = datetime.datetime.now().isoformat(timespec="seconds")

    print(f"\n{'能力 ID':24s} {'状态':10s} 结果")
    print("-" * 60)
    for entry in ledger["entries"]:
        print(f"{entry['id']:24s} {entry['status']:10s} {entry.get('last_status', '-')}")
    print("-" * 60)
    print(f"合计 {len(ledger['entries'])} 条，"
          f"失败/无证据 {len(failed_entries)}：{failed_entries or '无'}")

    if update:
        LEDGER.write_text(json.dumps(ledger, ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8")
        print("账本已更新（last_verified / last_status）")
    return 1 if failed_entries else 0


if __name__ == "__main__":
    sys.exit(main())
