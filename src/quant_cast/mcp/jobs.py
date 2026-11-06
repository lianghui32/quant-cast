"""MCP 异步任务池：把耗时数分钟的流水线放到后台，支持进度查询与协作式取消。

stdio 模式下进度通过 notifications/progress 主动推送；HTTP 模式下没有 SSE，
客户端用 get_job 轮询即可。
"""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class Job:
    job_id: str
    task_id: str
    label: str = ""
    status: str = "queued"          # queued | running | succeeded | failed | cancelled
    progress: float = 0.0
    stage: str | None = None
    message: str = ""
    result: dict | None = None
    error: str | None = None
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id, "task_id": self.task_id, "label": self.label,
            "status": self.status, "progress": round(self.progress, 3),
            "stage": self.stage, "message": self.message,
            "result": self.result, "error": self.error,
            "started_at": self.started_at, "finished_at": self.finished_at,
        }


class JobManager:
    """线程安全的任务表；fn(job) 在后台线程执行，可用 job.cancel_event 协作取消。"""

    def __init__(self, notifier: Callable[[dict], None] | None = None):
        self._notifier = notifier
        self._jobs: dict[str, Job] = {}
        self._lock = threading.RLock()

    def _notify(self, job: Job) -> None:
        if not self._notifier:
            return
        self._notifier({
            "jsonrpc": "2.0",
            "method": "notifications/progress",
            "params": {
                "job_id": job.job_id, "task_id": job.task_id,
                "status": job.status, "progress": round(job.progress, 3),
                "stage": job.stage, "message": job.message,
            },
        })

    def submit(self, fn: Callable[[Job], dict], task_id: str | None = None,
               label: str = "") -> Job:
        job_id = uuid.uuid4().hex[:12]
        task_id = task_id or (time.strftime("%Y%m%d_%H%M%S") + f"_{job_id[:4]}")
        job = Job(job_id=job_id, task_id=task_id, label=label)
        with self._lock:
            self._jobs[job_id] = job
        threading.Thread(target=self._run, args=(job, fn), daemon=True).start()
        return job

    def _run(self, job: Job, fn: Callable[[Job], dict]) -> None:
        job.status = "running"
        job.message = "开始执行"
        self._notify(job)
        try:
            job.result = fn(job)
            job.status = "cancelled" if job.cancel_event.is_set() else "succeeded"
            job.message = "已完成" if job.status == "succeeded" else "已取消"
            if job.status == "succeeded":
                job.progress = 1.0
        except Exception as exc:  # noqa: BLE001 - 后台任务错误写入 job，不中断 Server
            job.status = "failed"
            job.error = f"{type(exc).__name__}: {exc}"
            job.message = job.error
        finally:
            job.finished_at = time.time()
            self._notify(job)

    def update(self, job: Job, *, progress: float | None = None,
               stage: str | None = None, message: str | None = None) -> None:
        if progress is not None:
            job.progress = progress
        if stage is not None:
            job.stage = stage
        if message is not None:
            job.message = message
        self._notify(job)

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def cancel(self, job_id: str) -> bool:
        job = self.get(job_id)
        if job is None or job.status in ("succeeded", "failed", "cancelled"):
            return False
        job.cancel_event.set()
        job.message = "收到取消请求，将在当前阶段结束后停止"
        self._notify(job)
        return True

    def list(self) -> list[dict]:
        with self._lock:
            return [job.to_dict() for job in sorted(
                self._jobs.values(), key=lambda j: j.started_at, reverse=True)]
