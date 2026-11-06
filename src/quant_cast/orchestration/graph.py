"""LangGraph 编排层：状态图 + checkpoint 断点续跑 + QC 条件路由 + 人工审核 interrupt。

与线性 Pipeline 的区别：
- 状态图显式建模「QC 失败 → 终止 / QC 通过 → 待审核 → 发布」的分支；
- checkpoint 落盘 SQLite，同名 thread_id 可断点续跑；
- 发布前 interrupt 暂停，等待人工批准（approval=manual）。
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Literal, Optional, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from ..core.config import PROJECT_ROOT, load_config
from ..core.pipeline import make_context
from ..core.runner import execute_stage
from ..stages import REGISTRY


class WorkflowState(TypedDict, total=False):
    task_id: str
    profile: str
    input_path: str
    approval: Literal["auto", "manual"]
    qc_pass: bool
    approved: bool
    error: str


def _make_node(stage_name: str):
    """把某个 stage 函数包装成图节点。

    与线性 Pipeline 共用 execute_stage，因此 run-graph 同样具备能力门禁、
    Context Signal、EditCommand 事务与失败记录，不再出现行为分叉。
    """
    def node(state: WorkflowState) -> dict:
        cfg = load_config(state["profile"])
        input_path = Path(state["input_path"]) if state.get("input_path") else None
        ctx = make_context(cfg, state["task_id"], input_path)
        execute_stage(ctx, stage_name, REGISTRY[stage_name])
        return {}
    node.__name__ = stage_name
    return node


def qc_node(state: WorkflowState) -> dict:
    """执行质检，失败不抛异常，而是写入状态由条件边路由。"""
    cfg = load_config(state["profile"])
    ctx = make_context(cfg, state["task_id"], Path(state["input_path"]))
    try:
        execute_stage(ctx, "s7_qc", REGISTRY["s7_qc"], record_state=False)
        return {"qc_pass": True, "error": ""}
    except Exception as exc:  # noqa: BLE001 - 转为状态，交给条件边处理
        ctx.logger.warning("QC 未通过: %s", exc)
        return {"qc_pass": False, "error": str(exc)}


def approve_node(state: WorkflowState) -> dict:
    """人工审核节点：manual 模式下暂停等待批准。"""
    if state.get("approval") == "manual":
        decision = interrupt({"question": "质检已通过，是否发布该视频？"})
        if not decision.get("approve", False):
            return {"approved": False}
    return {"approved": True}


def route_qc(state: WorkflowState) -> str:
    return "approve" if state.get("qc_pass") else "fail"


def route_approve(state: WorkflowState) -> str:
    return "publish" if state.get("approved") else "abort"


def build_graph() -> StateGraph:
    g = StateGraph(WorkflowState)
    for name in ("s1_parse", "s2_storyboard", "s3_assets", "s5_tts", "s6_compose"):
        g.add_node(name, _make_node(name))
    g.add_node("qc", qc_node)
    g.add_node("approve", approve_node)
    g.add_node("publish", _make_node("s8_publish"))
    g.add_node("fail", lambda s: s)
    g.add_node("abort", lambda s: s)

    g.add_edge(START, "s1_parse")
    g.add_edge("s1_parse", "s2_storyboard")
    g.add_edge("s2_storyboard", "s3_assets")
    g.add_edge("s3_assets", "s5_tts")
    g.add_edge("s5_tts", "s6_compose")
    g.add_edge("s6_compose", "qc")
    g.add_conditional_edges("qc", route_qc, {"approve": "approve", "fail": "fail"})
    g.add_conditional_edges("approve", route_approve, {"publish": "publish", "abort": "abort"})
    g.add_edge("publish", END)
    g.add_edge("fail", END)
    g.add_edge("abort", END)
    return g


_CHECKPOINT_DB = PROJECT_ROOT / "data" / "graph_checkpoints.db"


def _checkpointer() -> SqliteSaver:
    import sqlite3
    conn = sqlite3.connect(_CHECKPOINT_DB, check_same_thread=False)
    return SqliteSaver(conn)


def compile_graph():
    return build_graph().compile(checkpointer=_checkpointer())


def run_graph(input_path: Path, profile: str = "quant_sci",
              task_id: Optional[str] = None, approval: Literal["auto", "manual"] = "auto",
              on_approval: Optional[Callable[[], dict]] = None) -> dict:
    """运行状态图。

    manual 模式：发布前暂停，回调 on_approval 获取批准决定（返回 {"approve": bool}）。
    langgraph 1.x 通过 stream 的 __interrupt__ 分片暴露中断，而非抛异常。
    """
    import time

    task_id = task_id or time.strftime("%Y%m%d_%H%M%S")
    graph = compile_graph()
    thread = {"configurable": {"thread_id": task_id}}
    initial: WorkflowState = {"task_id": task_id, "profile": profile,
                              "input_path": str(input_path.resolve()), "approval": approval}

    for chunk in graph.stream(initial, config=thread):
        if "__interrupt__" in chunk:
            decision = on_approval() if on_approval else {"approve": True}
            graph.invoke(Command(resume=decision), config=thread)
            break

    return {"task_id": task_id, "state": graph.get_state(thread).values}
