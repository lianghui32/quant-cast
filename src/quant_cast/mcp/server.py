"""QuantCast MCP Server：让 Agent 直接操作「文本 → 成片」流水线。

复刻 Agent-Native 视频引擎的关键设计，做成零第三方依赖、可无人值守的服务：

1. 工具化编排：run_video / submit_video / resume_task / rollback_task 等能力
   以 MCP 工具上架，Agent 不必读文档就能调用；
2. Context Signal：**每次 tools/call 响应都附带当前任务的 Context Signal**
   （_meta.contextSignal + structuredContent + 人类可读文本）；
3. 异步任务：submit_video 后台执行，stdio 主动推 notifications/progress，
   HTTP 用 get_job 轮询，支持协作式 cancel；
4. prompts / 动态资源 / 双传输：stdio 与 Streamable HTTP（可带 token）。

    uv run quant-cast mcp                          # stdio
    uv run quant-cast mcp --transport http --port 8765 --token xxx
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from typing import Any

from ..core.capabilities import capability_summary
from ..core.commands import CommandJournal
from ..core.config import PROJECT_ROOT, load_config
from ..core.context_signal import ContextSignal, ContextSignalStore, build_signal
from ..core.pipeline import STAGE_ORDER, Pipeline
from ..core.schemas import TaskState
from ..stages import REGISTRY
from .jobs import JobManager
from .transports import StdoutTransport, serve_http

SERVER_INFO = {"name": "quant-cast", "version": "0.2.0"}
DEFAULT_PROTOCOL = "2025-06-18"
SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"}

INSTRUCTIONS = (
    "QuantCast 把文章 / 商品卡 / Python 代码自动做成 9:16 竖屏成片。"
    "调用 run_video 前先用 list_capabilities 或 doctor 确认能力状态：strict=true 时，"
    "任何降级能力都会导致任务直接失败，不会产出占位内容。"
    "每次工具响应都会附带 Context Signal（contextSignal 字段），"
    "里面的 must 级规则是硬约束、能力边界是真实状态，请优先遵守。"
    "成片生成可能耗时数分钟：推荐 submit_video + get_job 轮询（stdio 还会收到进度通知），"
    "用 get_task / get_qc_report / get_run_report 查看结果，"
    "用 get_command_history / rollback_task 审计与回滚阶段。"
)

TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_profiles",
        "description": "列出可用的内容类型 Profile 及其脚本 / QC 约束",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "list_capabilities",
        "description": "查看能力门控状态：真实 / mock / 不可用，strict 下会不会阻断",
        "inputSchema": {
            "type": "object",
            "properties": {
                "profile": {"type": "string", "description": "Profile，默认 quant_sci"},
                "strict": {"type": "boolean", "description": "按 strict 预览门禁判定"},
                "probe": {"type": "boolean", "description": "额外做只读在线健康检查"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "doctor",
        "description": "环境诊断：Python / FFmpeg / Provider / 端点可达性 / Profile / strict 一次查完",
        "inputSchema": {
            "type": "object",
            "properties": {
                "profile": {"type": "string"},
                "probe": {"type": "boolean", "description": "默认 true，只探测只读端点"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "run_video",
        "description": "从文章 / 商品卡 / 粘贴文本生成完整成片（同步执行，可能耗时数分钟）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "input_path": {"type": "string", "description": "输入文件路径"},
                "input_text": {"type": "string", "description": "直接粘贴的内容"},
                "profile": {"type": "string", "description": "默认 quant_sci"},
                "strict": {"type": "boolean"},
                "renderer": {"type": "string", "enum": ["ffmpeg_card", "remotion"]},
                "task_id": {"type": "string"},
                "from_stage": {"type": "string"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "submit_video",
        "description": "异步提交生成任务，立即返回 job_id / task_id；用 get_job 轮询进度，cancel_job 取消",
        "inputSchema": {
            "type": "object",
            "properties": {
                "input_path": {"type": "string"},
                "input_text": {"type": "string"},
                "profile": {"type": "string"},
                "strict": {"type": "boolean"},
                "renderer": {"type": "string"},
                "task_id": {"type": "string"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_job",
        "description": "查询后台任务状态 / 进度 / 当前阶段 / 结果",
        "inputSchema": {
            "type": "object", "properties": {"job_id": {"type": "string"}},
            "required": ["job_id"], "additionalProperties": False,
        },
    },
    {
        "name": "cancel_job",
        "description": "请求取消后台任务（协作式：当前阶段结束后停止）",
        "inputSchema": {
            "type": "object", "properties": {"job_id": {"type": "string"}},
            "required": ["job_id"], "additionalProperties": False,
        },
    },
    {
        "name": "list_jobs",
        "description": "列出本次 Server 会话中的所有后台任务",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "resume_task",
        "description": "从失败阶段断点续跑已有任务",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
                "from_stage": {"type": "string"},
                "renderer": {"type": "string"},
            },
            "required": ["task_id"], "additionalProperties": False,
        },
    },
    {
        "name": "run_batch",
        "description": "批量生产多个输入，返回逐条结果",
        "inputSchema": {
            "type": "object",
            "properties": {
                "inputs": {"type": "array", "items": {"type": "string"}},
                "profile": {"type": "string"},
                "strict": {"type": "boolean"},
            },
            "required": ["inputs"], "additionalProperties": False,
        },
    },
    {
        "name": "get_task",
        "description": "查看任务状态、阶段进度与产物路径",
        "inputSchema": {
            "type": "object", "properties": {"task_id": {"type": "string"}},
            "required": ["task_id"], "additionalProperties": False,
        },
    },
    {
        "name": "get_context_signal",
        "description": "读取任务的 Context Signal（规则、约束、能力边界、下一步）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
                "stage": {"type": "string"},
            },
            "required": ["task_id"], "additionalProperties": False,
        },
    },
    {
        "name": "get_qc_report",
        "description": "读取质检报告（含 Context Signal 全量 must 规则核对）",
        "inputSchema": {
            "type": "object", "properties": {"task_id": {"type": "string"}},
            "required": ["task_id"], "additionalProperties": False,
        },
    },
    {
        "name": "get_run_report",
        "description": "读取完整运行审计报告 explain：能力 / Signal / 事务 / 分镜 / QC",
        "inputSchema": {
            "type": "object", "properties": {"task_id": {"type": "string"}},
            "required": ["task_id"], "additionalProperties": False,
        },
    },
    {
        "name": "get_command_history",
        "description": "读取 EditCommand 事务日志（分镜级 diff、耗时、快照、可回滚目标）",
        "inputSchema": {
            "type": "object", "properties": {"task_id": {"type": "string"}},
            "required": ["task_id"], "additionalProperties": False,
        },
    },
    {
        "name": "rollback_task",
        "description": "把任务回滚到某阶段执行之前的契约产物状态",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
                "to_stage": {"type": "string"},
                "dry_run": {"type": "boolean"},
            },
            "required": ["task_id", "to_stage"], "additionalProperties": False,
        },
    },
]

PROMPTS: list[dict[str, Any]] = [
    {"name": "generate_quant_video", "description": "从一篇 Markdown 生成量化科普短视频",
     "arguments": [{"name": "input_path", "description": "Markdown 文件路径", "required": True}]},
    {"name": "audit_last_run", "description": "审计某次运行的 Signal / QC / 事务并给出改进建议",
     "arguments": [{"name": "task_id", "description": "任务 ID", "required": True}]},
    {"name": "strict_production_check", "description": "上线前的能力门控与 fail-closed 检查",
     "arguments": [{"name": "profile", "description": "Profile", "required": False}]},
]

_BASE_RESOURCES = [
    {"uri": "quantcast://capabilities", "name": "能力门控清单",
     "mimeType": "application/json", "description": "所有能力的状态与修复建议"},
    {"uri": "quantcast://profiles", "name": "内容类型 Profile",
     "mimeType": "application/json", "description": "可用 Profile 及其脚本 / QC 约束"},
    {"uri": "quantcast://jobs", "name": "后台任务",
     "mimeType": "application/json", "description": "本次会话的异步任务与进度"},
]

_TASK_ID_RE = re.compile(r"[A-Za-z0-9_.-]{1,128}")
_TASK_RESOURCE_RE = re.compile(r"^quantcast://task/([A-Za-z0-9_.-]+)/(context|report|history)$")

# 单测直接调用 call_tool 时使用的兜底任务池（Server 实例会用自己的池）
_DEFAULT_JOBS = JobManager()


def _log(msg: str) -> None:
    print(f"[quant-cast-mcp] {msg}", file=sys.stderr, flush=True)


def _validate_task_id(task_id: str) -> str:
    if not _TASK_ID_RE.fullmatch(task_id or ""):
        raise ValueError(f"非法 task_id：{task_id!r}（只允许字母数字 _ . -）")
    return task_id


def _runs_dir(task_id: str) -> Path:
    return PROJECT_ROOT / "data" / "runs" / _validate_task_id(task_id)


def _output_dir(task_id: str) -> Path:
    return PROJECT_ROOT / "data" / "output" / _validate_task_id(task_id)


def _read_json(path: Path) -> dict:
    if not path.exists():
        raise FileNotFoundError(f"产物不存在：{path.name}（任务可能尚未跑到该阶段）")
    return json.loads(path.read_text(encoding="utf-8"))


def _profiles() -> list[dict]:
    import yaml

    result = []
    for p in sorted((PROJECT_ROOT / "configs" / "profiles").glob("*.yaml")):
        try:
            data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            data = {}
        result.append({
            "name": p.stem, "parser": data.get("parser", ""),
            "style": data.get("style", ""),
            "scene_types": data.get("scene_types", []),
            "script": data.get("script", {}),
            "qc_rules": data.get("qc_rules", []),
        })
    return result


def _config_for(args: dict) -> tuple[Any, str]:
    profile = str(args.get("profile") or "quant_sci")
    cfg = load_config(profile)
    if args.get("strict") is not None:
        cfg.runtime["strict"] = bool(args["strict"])
    if args.get("renderer"):
        cfg.raw["video"]["renderer"] = str(args["renderer"])
    return cfg, profile


def _resolve_input(args: dict) -> Path:
    text = args.get("input_text")
    if text and str(text).strip():
        task_id = args.get("task_id") or time.strftime("%Y%m%d_%H%M%S")
        suffix = ".py" if args.get("profile") == "code_demo" else ".md"
        inputs = PROJECT_ROOT / "data" / "inputs"
        inputs.mkdir(parents=True, exist_ok=True)
        path = inputs / f"mcp_{_validate_task_id(task_id)}{suffix}"
        path.write_text(str(text), encoding="utf-8")
        return path
    raw = args.get("input_path")
    if not raw:
        raise ValueError("必须提供 input_path 或 input_text")
    path = Path(str(raw))
    return path.resolve() if path.is_absolute() else (PROJECT_ROOT / path).resolve()


def _task_info(task_id: str) -> dict:
    run_dir = _runs_dir(task_id)
    if not (run_dir / "task_state.json").exists():
        raise FileNotFoundError(f"任务不存在：{task_id}")
    state = TaskState.load(run_dir)
    out_dir = _output_dir(task_id)
    video = out_dir / "final.mp4"
    if not video.exists():
        video = run_dir / "final.mp4"
    return {
        "task_id": state.task_id, "profile": state.profile,
        "stages": {k: v.value for k, v in state.stages.items()},
        "artifacts": state.artifacts, "error": state.error,
        "has_video": video.exists(), "video": str(video) if video.exists() else None,
        "has_qc": (run_dir / "qc_report.json").exists(),
        "has_report": (run_dir / "run_report.json").exists(),
        "signal_stages": [p.stem for p in sorted((run_dir / "context_signals").glob("*.json"))]
                         if (run_dir / "context_signals").is_dir() else [],
    }


def _run_pipeline_job(args: dict, job, manager: JobManager) -> dict:
    """后台执行流水线；每个阶段前更新进度并检查取消请求。"""
    cfg, _ = _config_for(args)
    input_path = _resolve_input(args)
    stages = [name for name in STAGE_ORDER if name in REGISTRY]
    wrapped = {}

    def make(name, fn, index):
        def wrapped_fn(ctx):
            if job.cancel_event.is_set():
                raise RuntimeError("任务已被取消")
            manager.update(job, progress=index / len(stages), stage=name,
                           message=f"执行阶段 {name}（{index + 1}/{len(stages)}）")
            fn(ctx)
        return wrapped_fn

    for index, name in enumerate(stages):
        wrapped[name] = make(name, REGISTRY[name], index)

    state = Pipeline(cfg, wrapped).run(input_path=input_path,
                                       task_id=args.get("task_id") or job.task_id)
    job.task_id = state.task_id
    manager.update(job, progress=1.0, stage=stages[-1] if stages else None,
                   message="全部阶段完成")
    return {k: v for k, v in _task_info(state.task_id).items() if k != "task_id"}


def call_tool(name: str, args: dict, jobs: JobManager | None = None) -> tuple[dict, str | None]:
    """执行工具；返回 (结构化结果, 关联的 task_id)。"""
    manager = jobs or _DEFAULT_JOBS
    task_id: str | None = None

    if name == "list_profiles":
        return {"profiles": _profiles()}, None

    if name == "list_capabilities":
        cfg, _ = _config_for(args)
        return capability_summary(cfg, probe=bool(args.get("probe", False))), None

    if name == "doctor":
        import shutil

        cfg, profile = _config_for(args)
        summary = capability_summary(cfg, probe=bool(args.get("probe", True)))
        return {"profile": profile, "environment": {
            "python": sys.version.split()[0],
            "ffmpeg": shutil.which("ffmpeg") or "NOT FOUND",
            "ffprobe": shutil.which("ffprobe") or "NOT FOUND",
            "profiles": [p["name"] for p in _profiles()],
            "runtime": dict(cfg.runtime),
        }, **summary}, None

    if name == "run_video":
        cfg, _ = _config_for(args)
        input_path = _resolve_input(args)
        state = Pipeline(cfg, REGISTRY).run(input_path=input_path,
                                           task_id=args.get("task_id"),
                                           from_stage=args.get("from_stage"))
        task_id = state.task_id
        return {"task_id": task_id, **{k: v for k, v in _task_info(task_id).items()
                                       if k != "task_id"}}, task_id

    if name == "submit_video":
        job = manager.submit(lambda j: _run_pipeline_job(args, j, manager),
                              task_id=args.get("task_id"), label="run_video")
        return {"job_id": job.job_id, "task_id": job.task_id, "status": job.status,
                "hint": "用 get_job 轮询；stdio 传输下还会收到 notifications/progress"}, job.task_id

    if name == "get_job":
        job = manager.get(str(args.get("job_id") or ""))
        if job is None:
            raise FileNotFoundError(f"后台任务不存在：{args.get('job_id')}")
        return job.to_dict(), job.task_id

    if name == "cancel_job":
        ok = manager.cancel(str(args.get("job_id") or ""))
        if not ok:
            raise ValueError(f"任务不存在或已结束：{args.get('job_id')}")
        return {"job_id": args["job_id"], "cancel_requested": True}, None

    if name == "list_jobs":
        return {"jobs": manager.list(), "total": len(manager.list())}, None

    if name == "resume_task":
        task_id = _validate_task_id(str(args["task_id"]))
        profile = TaskState.load(_runs_dir(task_id)).profile
        cfg, _ = _config_for({**args, "profile": profile})
        state = Pipeline(cfg, REGISTRY).run(task_id=task_id,
                                            from_stage=args.get("from_stage"))
        return {"task_id": task_id, **{k: v for k, v in _task_info(task_id).items()
                                       if k != "task_id"}}, task_id

    if name == "run_batch":
        cfg, _ = _config_for(args)
        results = []
        for raw in args.get("inputs") or []:
            path = Path(str(raw))
            path = path.resolve() if path.is_absolute() else (PROJECT_ROOT / path).resolve()
            tid = time.strftime("%Y%m%d_%H%M%S") + f"_{len(results):02d}"
            try:
                state = Pipeline(cfg, REGISTRY).run(input_path=path, task_id=tid)
                results.append({"input": str(path), "task_id": state.task_id, "status": "success"})
            except Exception as exc:  # noqa: BLE001 - 单个失败不阻断批量
                results.append({"input": str(path), "task_id": tid,
                                "status": "failed", "error": f"{type(exc).__name__}: {exc}"})
        return {"results": results, "total": len(results),
                "succeeded": sum(1 for r in results if r["status"] == "success")}, None

    if name == "get_task":
        task_id = _validate_task_id(str(args["task_id"]))
        return _task_info(task_id), task_id

    if name == "get_context_signal":
        task_id = _validate_task_id(str(args["task_id"]))
        store = ContextSignalStore(_runs_dir(task_id))
        stage = args.get("stage")
        if stage:
            sig = store.get(str(stage))
            if sig is None:
                raise FileNotFoundError(f"任务 {task_id} 没有阶段 {stage} 的 Context Signal")
            return {"stage": stage, "signal": sig.model_dump()}, task_id
        return store.to_dict(), task_id

    if name == "get_qc_report":
        task_id = _validate_task_id(str(args["task_id"]))
        return _read_json(_runs_dir(task_id) / "qc_report.json"), task_id

    if name == "get_run_report":
        task_id = _validate_task_id(str(args["task_id"]))
        return _read_json(_runs_dir(task_id) / "run_report.json"), task_id

    if name == "get_command_history":
        task_id = _validate_task_id(str(args["task_id"]))
        return CommandJournal(_runs_dir(task_id)).summary(), task_id

    if name == "rollback_task":
        task_id = _validate_task_id(str(args["task_id"]))
        plan = CommandJournal(_runs_dir(task_id)).rollback(
            str(args["to_stage"]), dry_run=bool(args.get("dry_run", False)))
        return plan, task_id

    raise ValueError(f"未知工具：{name}")


def _signal_for(task_id: str | None, profile: str | None) -> ContextSignal:
    """为每次工具响应准备 Context Signal：优先任务最新 Signal，否则给服务级 Signal。"""
    if task_id:
        try:
            sig = ContextSignalStore(_runs_dir(task_id)).latest()
            if sig:
                return sig
        except Exception:  # noqa: BLE001
            pass
    cfg = load_config(str(profile or "quant_sci"))
    return build_signal(cfg, task_id or "__server__", "s1_parse",
                        capabilities=capability_summary(cfg)["capabilities"])


def _tool_result(payload: dict, task_id: str | None, profile: str | None) -> dict:
    signal = _signal_for(task_id, profile)
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n\n" + signal.to_agent_text()
    return {
        "content": [{"type": "text", "text": text}],
        "structuredContent": {"result": payload, "contextSignal": signal.model_dump()},
        "_meta": {"contextSignal": signal.model_dump()},
    }


def _error(msg_id: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _prompt_messages(name: str, args: dict) -> dict:
    if name == "generate_quant_video":
        path = str(args.get("input_path") or "data/inputs/sample_momentum_factor.md")
        text = (f"请先用 list_capabilities 检查能力状态，再用 submit_video 以 quant_sci "
                f"Profile 处理 {path}。拿到 Signal 后说明你遵守了哪些 must 规则，"
                f"最后用 get_qc_report 与 get_run_report 汇报结果。")
    elif name == "audit_last_run":
        text = (f"请审计任务 {args.get('task_id')}：读取 get_context_signal、"
                f"get_qc_report、get_command_history、get_run_report，"
                f"指出违规规则、降级能力与可回滚阶段，并给出改进建议。")
    else:
        text = ("请对指定 Profile 执行 doctor（probe=true）与 list_capabilities(strict=true)，"
                "列出所有会阻断生产的降级能力，并给出逐项修复方案后再允许上线。")
    return {"description": name,
            "messages": [{"role": "user", "content": {"type": "text", "text": text}}]}


class MCPServer:
    """无状态 JSON-RPC 处理器（每个请求独立，便于单元测试）。"""

    def __init__(self, notifier=None):
        self.notifier = notifier
        self.jobs = JobManager(notifier)

    def _resources(self) -> list[dict]:
        resources = list(_BASE_RESOURCES)
        runs = PROJECT_ROOT / "data" / "runs"
        if runs.is_dir():
            recent = sorted((d for d in runs.iterdir() if d.is_dir()),
                            key=lambda d: d.stat().st_mtime, reverse=True)[:5]
            for d in recent:
                for kind, label in (("context", "Context Signal"),
                                    ("report", "运行审计报告"),
                                    ("history", "事务日志")):
                    resources.append({
                        "uri": f"quantcast://task/{d.name}/{kind}",
                        "name": f"{d.name} · {label}",
                        "mimeType": "application/json",
                        "description": f"任务 {d.name} 的 {label}",
                    })
        return resources

    def handle(self, msg: dict) -> dict | None:
        msg_id = msg.get("id")
        method = msg.get("method")
        if not isinstance(method, str):
            return _error(msg_id, -32600, "Invalid Request: 缺少 method")
        if msg_id is None or method.startswith("notifications/"):
            return None
        params = msg.get("params") or {}
        if not isinstance(params, dict):
            params = {}

        if method == "initialize":
            requested = params.get("protocolVersion")
            version = requested if requested in SUPPORTED_PROTOCOLS else DEFAULT_PROTOCOL
            return {"jsonrpc": "2.0", "id": msg_id, "result": {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False},
                                 "resources": {"listChanged": False},
                                 "prompts": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
                "instructions": INSTRUCTIONS,
            }}
        if method == "ping":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}
        if method == "tools/call":
            name = str(params.get("name") or "")
            args = params.get("arguments") or {}
            if not isinstance(args, dict):
                args = {}
            try:
                payload, task_id = call_tool(name, args, self.jobs)
                result = _tool_result(payload, task_id, args.get("profile"))
            except Exception as exc:  # noqa: BLE001 - 工具错误返回给 Agent，不中断连接
                _log(f"tools/call {name} 失败: {type(exc).__name__}: {exc}")
                result = {
                    "content": [{"type": "text",
                                 "text": f"工具执行失败：{type(exc).__name__}: {exc}"}],
                    "isError": True,
                }
            return {"jsonrpc": "2.0", "id": msg_id, "result": result}
        if method == "prompts/list":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {"prompts": PROMPTS}}
        if method == "prompts/get":
            name = str(params.get("name") or "")
            if name not in {p["name"] for p in PROMPTS}:
                return _error(msg_id, -32602, f"未知 prompt：{name}")
            arguments = params.get("arguments") or {}
            return {"jsonrpc": "2.0", "id": msg_id,
                    "result": _prompt_messages(name, arguments)}
        if method == "resources/list":
            return {"jsonrpc": "2.0", "id": msg_id,
                    "result": {"resources": self._resources()}}
        if method == "resources/read":
            uri = str(params.get("uri") or "")
            try:
                if uri == "quantcast://capabilities":
                    text = json.dumps(capability_summary(load_config()), ensure_ascii=False, indent=2)
                elif uri == "quantcast://profiles":
                    text = json.dumps(_profiles(), ensure_ascii=False, indent=2)
                elif uri == "quantcast://jobs":
                    text = json.dumps({"jobs": self.jobs.list()}, ensure_ascii=False, indent=2)
                else:
                    match = _TASK_RESOURCE_RE.match(uri)
                    if not match:
                        raise FileNotFoundError(f"未知资源：{uri}")
                    tid, kind = match.group(1), match.group(2)
                    run_dir = _runs_dir(tid)
                    if kind == "context":
                        payload: Any = ContextSignalStore(run_dir).to_dict()
                    elif kind == "report":
                        payload = _read_json(run_dir / "run_report.json")
                    else:
                        payload = CommandJournal(run_dir).summary()
                    text = json.dumps(payload, ensure_ascii=False, indent=2)
            except Exception as exc:  # noqa: BLE001
                return _error(msg_id, -32000, str(exc))
            return {"jsonrpc": "2.0", "id": msg_id, "result": {
                "contents": [{"uri": uri, "mimeType": "application/json", "text": text}]}}
        return _error(msg_id, -32601, f"Method not found: {method}")


def serve(transport: str = "stdio", port: int = 8765, token: str | None = None) -> None:
    """启动 MCP Server：stdio（默认）或 HTTP。"""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001 - 某些嵌入式流不支持
                pass

    if transport == "http":
        _log(f"启动 HTTP transport，端口 {port}")
        serve_http(MCPServer().handle, port=port, token=token)
        return

    out = StdoutTransport()
    server = MCPServer(notifier=out.send)
    _log(f"MCP Server 启动：{SERVER_INFO['name']} {SERVER_INFO['version']}，"
         f"工具 {len(TOOLS)} 个，prompts {len(PROMPTS)} 个")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            _log("忽略非法 JSON 输入")
            continue
        if not isinstance(msg, dict):
            continue
        response = server.handle(msg)
        if response is not None:
            out.send(response)
