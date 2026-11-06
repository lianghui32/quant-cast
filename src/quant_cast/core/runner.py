"""统一阶段执行器：Pipeline 与 LangGraph 共用同一套执行语义。

任何阶段（无论由线性流水线还是状态图驱动）都会依次经过：
    能力门禁 → Context Signal 推送 → 事务开始 → stage 调用 → 事务提交 / 失败记录

这样两条入口不会出现「run 有门禁和 Signal、run-graph 没有」的行为分叉。
"""
from __future__ import annotations

from typing import Any, Callable

from .capabilities import enforce_capabilities, inspect_capabilities
from .context_signal import build_signal
from .schemas import StageStatus

StageFn = Callable[[Any], None]


def execute_stage(ctx: Any, stage_name: str, stage_fn: StageFn,
                   cap_payload: list[dict] | None = None,
                   *, enforce: bool = True, record_state: bool = True) -> None:
    """执行单个阶段并落地全部可观测性产物。

    enforce=False 用于 Pipeline（它已在启动前统一检查过，避免重复探测）；
    record_state=False 用于 LangGraph 的 QC 节点（QC 失败由条件边路由，
    不应把 task_state.json 写成 failed）。
    """
    config = ctx.config
    if enforce:
        enforce_capabilities(config)

    caps = cap_payload
    if caps is None:
        caps = [s.to_dict() for s in inspect_capabilities(config)]

    store = ctx.signal_store
    if store:
        signal = build_signal(
            config, ctx.state.task_id, stage_name,
            artifact_refs=sorted(ctx.state.artifacts.keys()), capabilities=caps,
        )
        store.emit(signal)
        ctx.signal = signal
        config.set_signal_block(signal.to_prompt_block())
    else:
        ctx.signal = None
        config.set_signal_block("")

    journal = ctx.journal
    if journal:
        journal.start(stage_name)
    ctx.logger.info("===== 阶段开始: %s =====", stage_name)
    try:
        stage_fn(ctx)
    except Exception as exc:  # noqa: BLE001 - 逐段把关：失败即停，指向明确
        if record_state:
            ctx.state.stages[stage_name] = StageStatus.FAILED
            ctx.state.error = f"{stage_name}: {exc}"
            ctx.state.save(ctx.task_dir)
        if journal:
            journal.commit(stage_name, "failed", exc)
        ctx.logger.exception("阶段失败: %s", stage_name)
        raise
    if record_state:
        ctx.state.stages[stage_name] = StageStatus.DONE
        ctx.state.error = None
        ctx.state.save(ctx.task_dir)
    if journal:
        journal.commit(stage_name, "done")
    ctx.logger.info("===== 阶段完成: %s =====", stage_name)
