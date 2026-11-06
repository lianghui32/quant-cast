"""Pipeline 引擎：顺序执行、逐段把关、产物落盘、断点续跑。

接入 Agent 原生能力（均可通过 runtime.* 关闭，默认不改变原有产出）：
1. 能力门控：strict 模式下拒绝任何静默降级（fail closed）；
2. Context Signal：每阶段执行前生成并推送「该怎么剪」的约束，自动注入 LLM prompt；
3. EditCommand：每阶段作为一条事务命令记录，附带契约产物快照，支持回滚；
4. run_report.json：无论成功或失败都汇总本次运行的全部可观测信息。

具体阶段执行语义统一由 core.runner.execute_stage 提供，保证 LangGraph 入口行为一致。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .capabilities import enforce_capabilities, inspect_capabilities
from .commands import CommandJournal
from .config import AppConfig, PROJECT_ROOT
from .context_signal import ContextSignal, ContextSignalStore
from .logging import get_logger
from .runner import execute_stage
from .run_report import write_run_report
from .schemas import TaskState

STAGE_ORDER = ["s1_parse", "s2_storyboard", "s3_assets", "s5_tts",
               "s6_compose", "s7_qc", "s8_publish"]

StageFn = Callable[["Context"], None]


@dataclass
class Context:
    """阶段间共享上下文：配置 + 任务目录 + 状态 + 当前 Signal / 事务日志。"""
    config: AppConfig
    task_dir: Path
    state: TaskState
    input_path: Path | None = None
    logger: object = field(default=None)
    signal: ContextSignal | None = None
    journal: CommandJournal | None = None
    signal_store: ContextSignalStore | None = None

    def artifact(self, name: str) -> Path:
        return self.task_dir / name

    def save_json_artifact(self, name: str, model) -> Path:
        path = self.artifact(name)
        path.write_text(model.model_dump_json(indent=2), encoding="utf-8")
        self.state.artifacts[name] = str(path)
        return path


def make_context(config: AppConfig, task_id: str, input_path: Path | None = None) -> Context:
    """构造阶段执行上下文（Pipeline 与 LangGraph 共用）。"""
    task_dir = PROJECT_ROOT / config["paths"]["runs"] / task_id
    task_dir.mkdir(parents=True, exist_ok=True)
    state_path = task_dir / "task_state.json"
    state = TaskState.load(task_dir) if state_path.exists() else \
        TaskState(task_id=task_id, profile=config.profile_name)
    logger = get_logger(f"run.{task_id}", task_dir / "run.log")
    journal = (CommandJournal(
        task_dir, max_snapshots=int(config.runtime.get("journal_max_snapshots", 50)))
        if config.journal_enabled else None)
    store = ContextSignalStore(task_dir) if config.context_signal_enabled else None
    return Context(config=config, task_dir=task_dir, state=state,
                   input_path=input_path, logger=logger,
                   journal=journal, signal_store=store)


class Pipeline:
    def __init__(self, config: AppConfig, registry: dict[str, StageFn]):
        self.config = config
        self.registry = registry

    def run(self, input_path: Path | None = None, task_id: str | None = None,
            from_stage: str | None = None) -> TaskState:
        task_id = task_id or time.strftime("%Y%m%d_%H%M%S")

        # 能力门控：strict 下先失败，避免产生「看起来成功、其实是占位内容」的成片
        problems = enforce_capabilities(self.config)

        ctx = make_context(self.config, task_id, input_path)
        if problems and not self.config.strict:
            ctx.logger.warning("能力降级（非 strict，允许继续）: %s",
                               ", ".join(p.name for p in problems))
        if self.config.runtime.get("probe_on_start", False):
            # 可选：启动时做一次在线健康检查，让 Context Signal 反映真实可达性
            from .capabilities import capability_summary
            cap_payload = capability_summary(self.config, probe=True)["capabilities"]
        else:
            cap_payload = [s.to_dict() for s in inspect_capabilities(self.config)]

        start_idx = STAGE_ORDER.index(from_stage) if from_stage else 0
        try:
            for stage_name in STAGE_ORDER[start_idx:]:
                if stage_name in self.registry:
                    execute_stage(ctx, stage_name, self.registry[stage_name],
                                  cap_payload, enforce=False)
        except Exception:
            write_run_report(ctx, failed=True)
            raise
        write_run_report(ctx)
        return ctx.state
