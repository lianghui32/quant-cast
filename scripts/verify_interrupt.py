"""验证 LangGraph 人工审核 interrupt 与「拒绝发布」分支。

运行一条真实流水线（manual 审批），在 publish 前被 interrupt 暂停，
随后以 approve=False 恢复，确认最终未生成发布产物。
"""
from __future__ import annotations

import time
from pathlib import Path

from langgraph.types import Command

from quant_cast.orchestration.graph import compile_graph

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    graph = compile_graph()
    task_id = f"test_interrupt_{time.strftime('%H%M%S')}"
    thread = {"configurable": {"thread_id": task_id}}
    initial = {
        "task_id": task_id,
        "profile": "quant_sci",
        "input_path": str(ROOT / "data" / "inputs" / "sample_momentum_factor.md"),
        "approval": "manual",
    }
    interrupted = False
    for chunk in graph.stream(initial, config=thread):
        if "__interrupt__" in chunk:
            interrupted = True
            print("OK: 触发 interrupt ——", chunk["__interrupt__"][0].value.get("question"))
            break
    if not interrupted:
        print("FAIL: 未触发 interrupt")
        return

    # 以拒绝发布恢复
    graph.invoke(Command(resume={"approve": False}), config=thread)
    final_state = graph.get_state(thread).values
    print("OK: 最终 approved =", final_state.get("approved"))
    published = (ROOT / "data" / "output" / task_id).exists()
    print("OK: 拒绝发布后未产出发布物 ——", not published)
    # 但最终成片（质检后的产物）应存在于任务目录
    final_mp4 = ROOT / "data" / "runs" / task_id / "final.mp4"
    print("OK: 任务目录含 final.mp4 ——", final_mp4.exists())


if __name__ == "__main__":
    main()
