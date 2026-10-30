"""Pipeline 引擎：顺序执行、逐段把关、产物落盘、断点续跑。"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .config import AppConfig, PROJECT_ROOT
from .logging import get_logger
from .schemas import StageStatus, TaskState

STAGE_ORDER = ["s1_parse", "s2_storyboard", "s3_assets", "s5_tts",
               "s6_compose", "s7_qc", "s8_publish"]

StageFn = Callable[["Context"], None]


@dataclass
class Context:
    """阶段间共享上下文：配置 + 任务目录 + 状态。"""
    config: AppConfig
    task_dir: Path
    state: TaskState
    input_path: Path | None = None
    logger: object = field(default=None)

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
    return Context(config=config, task_dir=task_dir, state=state,
                   input_path=input_path, logger=logger)


class Pipeline:
    def __init__(self, config: AppConfig, registry: dict[str, StageFn]):
        self.config = config
        self.registry = registry

    def run(self, input_path: Path | None = None, task_id: str | None = None,
            from_stage: str | None = None) -> TaskState:
        task_id = task_id or time.strftime("%Y%m%d_%H%M%S")
        ctx = make_context(self.config, task_id, input_path)
        task_dir = ctx.task_dir
        state = ctx.state

        start_idx = STAGE_ORDER.index(from_stage) if from_stage else 0
        for stage_name in STAGE_ORDER[start_idx:]:
            if stage_name not in self.registry:
                continue
            ctx.logger.info("===== 阶段开始: %s =====", stage_name)
            try:
                self.registry[stage_name](ctx)
            except Exception as exc:  # noqa: BLE001 - 逐段把关：失败即停，指向明确
                state.stages[stage_name] = StageStatus.FAILED
                state.error = f"{stage_name}: {exc}"
                state.save(task_dir)
                ctx.logger.exception("阶段失败: %s", stage_name)
                raise
            state.stages[stage_name] = StageStatus.DONE
            state.error = None        # 阶段成功即清除上一次失败记录
            state.save(task_dir)
            ctx.logger.info("===== 阶段完成: %s =====", stage_name)
        return state
