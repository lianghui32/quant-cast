"""FastAPI REST API + 前端可视化界面入口。

提供：
- POST /videos                提交任务（粘贴文本 / 文件路径 / 渲染器 / 任意配置覆盖）
- POST /tasks/{id}/resume     断点续跑
- GET  /tasks                 任务列表
- GET  /tasks/{id}            任务状态（含阶段进度、产物可用性）
- GET  /runs                  历史产物列表（含 CLI 直接产出的任务，可浏览检查）
- GET  /runs/{id}             历史产物详情
- GET  /runs/{id}/file        读取 / 下载任务目录内的中间产物
- GET  /batches               批量生产报告
- GET  /tasks/{id}/video      成片 MP4
- GET  /tasks/{id}/cover      封面 PNG
- GET  /tasks/{id}/storyboard /qc /publish  中间产物 JSON
- GET  /profiles /samples     Profile / 示例输入
- GET  /config /defaults      完整配置树（前端表单渲染）/ 关键默认值
- GET  /capabilities          能力门控清单（strict / 降级 / 修复建议）
- GET  /tasks/{id}/context    Context Signal（阶段规则、能力边界、下一步）
- GET  /tasks/{id}/history    EditCommand 事务日志
- POST /tasks/{id}/rollback    回滚契约产物（支持 dry_run / undo）
- GET  /                      前端可视化界面（static/index.html）

启动：uv run uvicorn quant_cast.api.main:app --port 8000
"""
from __future__ import annotations

import copy
import json
import subprocess
import mimetypes
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ..core.config import PROJECT_ROOT, AppConfig, load_config
from ..core.pipeline import STAGE_ORDER, Pipeline
from ..core.schemas import TaskState
from ..stages import REGISTRY

app = FastAPI(title="QuantCast API", version="0.3.0")

# 前端即使从其他来源打开也允许调用（生产可收紧为具体域名）
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# 可选 API 令牌：设置 QUANT_CAST_API_TOKEN 后，除控制台首页外所有端点要求
# X-API-Token 头——本地单机（127.0.0.1）不必设；一旦把端口暴露到内网/公网/
# 隧道（本服务承载因子工厂会员资料），必须设置，否则任何人都可拉取资料。
@app.middleware("http")
async def _token_gate(request, call_next):
    import os

    token = os.getenv("QUANT_CAST_API_TOKEN", "").strip()
    if token and request.url.path != "/":
        provided = request.headers.get("X-API-Token", "")
        if provided != token:
            from fastapi.responses import JSONResponse

            return JSONResponse({"detail": "需要 X-API-Token"}, status_code=401)
    return await call_next(request)


# 任务表：内存 + 磁盘 JSON 持久化（零外部依赖，重启不丢状态；生产可换 Redis 队列）
TASKS: dict[str, dict] = {}
_LOCK = threading.RLock()
_ROLLBACK_LOCK = threading.RLock()   # 回滚与后台续跑互斥
_TASKS_FILE = PROJECT_ROOT / "data" / "api_tasks.json"

_STATIC_DIR = Path(__file__).parent / "static"

# 常用 edge-tts 中文音色（供前端下拉提示；实际以 tts.voice 配置为准）
_TTS_VOICES = [
    "zh-CN-XiaoxiaoNeural", "zh-CN-XiaoyiNeural", "zh-CN-YunjianNeural",
    "zh-CN-YunxiNeural", "zh-CN-YunxiaNeural", "zh-CN-YunyangNeural",
    "zh-CN-liaoning-XiaobeiNeural", "zh-CN-shaanxi-XiaoniNeural",
    "zh-HK-HiuGaaiNeural", "zh-HK-HiuMaanNeural", "zh-TW-HsiaoChenNeural",
    "zh-TW-HsiaoYuNeural",
]

_IMAGE_PROVIDERS = ["mock", "comfyui", "dashscope"]
_AVATAR_PROVIDERS = ["mock", "heygen"]


# ---------------- 路径工具 ----------------

_TASK_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


def _check_task_id(task_id: str) -> str:
    """task_id 只允许安全字符：否则「..」等值会把文件端点的基目录抬出任务区。"""
    if not _TASK_ID_RE.match(task_id or "") or task_id in (".", ".."):
        raise HTTPException(400, "非法任务 id")
    return task_id


def _runs_dir(task_id: str) -> Path:
    return PROJECT_ROOT / "data" / "runs" / task_id


def _output_dir(task_id: str) -> Path:
    return PROJECT_ROOT / "data" / "output" / task_id


def _new_task_id() -> str:
    return time.strftime("%Y%m%d_%H%M%S")


def _rel_to(base: Path, p: str) -> str | None:
    """若绝对路径 p 位于 base 内，返回其相对路径（posix 风格）；否则 None。"""
    try:
        return Path(p).resolve().relative_to(base.resolve()).as_posix()
    except Exception:  # noqa: BLE001
        return None


# ---------------- 任务表持久化 ----------------

def _persist_locked() -> None:
    _TASKS_FILE.parent.mkdir(parents=True, exist_ok=True)
    _TASKS_FILE.write_text(
        json.dumps(TASKS, ensure_ascii=False, indent=2), encoding="utf-8")


def _load_tasks() -> None:
    if _TASKS_FILE.exists():
        try:
            TASKS.update(json.loads(_TASKS_FILE.read_text(encoding="utf-8")))
        except Exception:  # noqa: BLE001 - 文件损坏不阻断服务启动
            pass


def _create_task(task_id: str, data: dict) -> None:
    with _LOCK:
        TASKS[task_id] = data
        _persist_locked()


def _update_task(task_id: str, **updates) -> None:
    with _LOCK:
        TASKS[task_id].update(updates)
        _persist_locked()


def _get_task(task_id: str) -> dict | None:
    with _LOCK:
        return dict(TASKS[task_id]) if task_id in TASKS else None


def _snapshot_tasks() -> list[dict]:
    with _LOCK:
        return [dict(t) for t in TASKS.values()]


_load_tasks()


# ---------------- 请求模型 ----------------

class SubmitRequest(BaseModel):
    input_path: str | None = None       # 输入文件路径（相对项目根或绝对）
    input_text: str | None = None       # 直接粘贴的文章 / 商品卡内容
    profile: str = "quant_sci"
    task_id: str | None = None
    from_stage: str | None = None       # 从指定阶段开始，如 s6_compose
    renderer: str | None = None         # 便捷字段，等价于 overrides["video"]["renderer"]
    overrides: dict | None = None       # 任意配置覆盖（见 GET /config），深合并进本次任务配置


class ResumeRequest(BaseModel):
    from_stage: str | None = None
    renderer: str | None = None
    overrides: dict | None = None


class SaveEnvRequest(BaseModel):
    """保存到全局 .env 的字段（仅白名单内字段会被接受，其余忽略）。"""
    values: dict[str, str] = {}


class FFRequest(BaseModel):
    """因子工厂内容包：粘贴因子 id / 战法 id（或 auto 自动选题）→ 导出 + 全流水线。"""
    program: str = "factor_focus"       # factor_focus | strategy_focus
    target: str = "auto"                # 因子 id / 战法 sid / auto
    douyin_safe: bool = True            # 抖音安全模式（个股匿名化，默认开）
    task_id: str | None = None


# ---------------- 配置覆盖 ----------------

_SECRET_HINTS = ("key", "token", "secret", "password", "passwd")


def _is_secret(path: str) -> bool:
    last = path.rsplit(".", 1)[-1].lower()
    return any(h in last for h in _SECRET_HINTS)


def _coerce(value, default):
    """按默认值类型强转前端提交的覆盖值，避免字符串数值污染配置。"""
    if isinstance(default, bool):
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on")
        return bool(value)
    if isinstance(default, int):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return value
    if isinstance(default, float):
        try:
            return float(value)
        except (TypeError, ValueError):
            return value
    if isinstance(default, list):
        if isinstance(value, list):
            return value
        if isinstance(value, str):
            return [x.strip() for x in value.splitlines() if x.strip()]
        return [value]
    return value


def _merge_node(target: dict, over: dict, default: dict, prefix: str = "") -> None:
    for k, v in over.items():
        d = default.get(k) if isinstance(default, dict) else None
        if isinstance(v, dict) and isinstance(target.get(k), dict):
            _merge_node(target[k], v, d if isinstance(d, dict) else {},
                        f"{prefix}{k}.")
        else:
            target[k] = _coerce(v, d)


def _apply_overrides(config: AppConfig, overrides: dict | None) -> None:
    """把前端配置覆盖项深合并进 config.raw（仅本次任务生效，不写盘）。"""
    if not overrides:
        return
    _merge_node(config.raw, overrides, copy.deepcopy(config.raw))


# ---------------- 输入 / 产物工具 ----------------

def _to_abs(p: str) -> Path:
    """相对路径统一相对项目根解析，避免受启动目录影响。"""
    path = Path(p)
    return path.resolve() if path.is_absolute() else (PROJECT_ROOT / path).resolve()


def _resolve_input(req: SubmitRequest, task_id: str) -> str:
    """优先用粘贴文本（落盘到 data/inputs），否则用文件路径。"""
    if req.input_text and req.input_text.strip():
        inputs_dir = PROJECT_ROOT / "data" / "inputs"
        inputs_dir.mkdir(parents=True, exist_ok=True)
        # 代码演示 profile 的粘贴内容按 .py 落盘，其余按 Markdown
        suffix = ".py" if req.profile == "code_demo" else ".md"
        path = inputs_dir / f"submitted_{task_id}{suffix}"
        path.write_text(req.input_text, encoding="utf-8")
        return str(path)
    if not req.input_path:
        raise ValueError("必须提供 input_path（文件路径）或 input_text（粘贴内容）之一")
    return req.input_path


def _read_json(path: Path) -> dict:
    if not path.exists():
        raise HTTPException(404, f"产物不存在: {path.name}")
    return json.loads(path.read_text(encoding="utf-8"))


def _read_json_artifact(task_id: str, name: str) -> dict:
    return _read_json(_runs_dir(task_id) / name)


def _infer_input_path(task_id: str) -> str | None:
    """CLI 直接产出的任务没有 API 记录，从中间产物反推原始输入路径。"""
    task_dir = _runs_dir(task_id)
    for name, key in (("article.json", "source_path"), ("product.json", "source")):
        f = task_dir / name
        if f.exists():
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                if data.get(key):
                    return str(data[key])
            except Exception:  # noqa: BLE001
                pass
    return None


def _list_files(task_id: str) -> list[dict]:
    """列出任务目录（含子目录）内全部文件，用于前端文件浏览器。"""
    task_dir = _runs_dir(task_id)
    files: list[dict] = []
    if not task_dir.exists():
        return files
    for p in sorted(task_dir.rglob("*")):
        if not p.is_file() or "__pycache__" in p.parts:
            continue
        rel = p.relative_to(task_dir).as_posix()
        files.append({"name": rel, "size": p.stat().st_size})
    return files


def _artifact_info(task_id: str) -> dict:
    runs_dir = _runs_dir(task_id)
    out_dir = _output_dir(task_id)
    # 成片实际所在目录：优先 data/output（发布物料），回退 data/runs（中间产物）
    video_dir = out_dir if (out_dir / "final.mp4").exists() else runs_dir
    info = {
        "has_video": (out_dir / "final.mp4").exists() or (runs_dir / "final.mp4").exists(),
        "has_cover": (out_dir / "cover.png").exists(),
        "has_storyboard": (runs_dir / "storyboard.json").exists(),
        "has_qc": (runs_dir / "qc_report.json").exists(),
        "has_publish": (out_dir / "publish.json").exists(),
        # 本机绝对路径 + 可点击的目录链接（便于直接去文件夹取成片）
        "output_dir": str(video_dir) if video_dir.exists() else "",
        "dir_url": video_dir.as_uri() if video_dir.exists() else "",
    }
    return info


def _stage_progress(task_id: str) -> dict:
    runs_dir = _runs_dir(task_id)
    if not (runs_dir / "task_state.json").exists():
        return {}
    try:
        state = TaskState.load(runs_dir)
        return {k: v.value for k, v in state.stages.items()}
    except Exception:  # noqa: BLE001
        return {}


def _decorate_storyboard(task_id: str, sb: dict) -> dict:
    """为分镜中的素材路径附加可通过 /runs/{id}/file 访问的 URL。"""
    base = _runs_dir(task_id)
    for scene in sb.get("scenes", []):
        visual = scene.get("visual") or {}
        pairs = (("card_path", "card_url"), ("image_path", "image_url"),
                 ("avatar_video_path", "avatar_url"))
        for key, url_key in pairs:
            p = scene.get(key) or visual.get(key)
            rel = _rel_to(base, p) if p else None
            if rel:
                scene[url_key] = f"/runs/{task_id}/file?name={quote(rel)}"
    return sb


def _derive_status(stages: dict, error: str | None) -> str | None:
    """从磁盘状态推断 CLI 任务的状态（API 任务则以任务表为准）。"""
    if error:
        return "failed"
    values = list(stages.values())
    if values and all(v == "done" for v in values):
        return "success"
    if "failed" in values:
        return "failed"
    return None


def _run_detail(task_id: str, with_files: bool = False) -> dict:
    """合并 API 任务表与磁盘产物，得到单个任务的完整视图。"""
    task_dir = _runs_dir(task_id)
    task = _get_task(task_id)
    if not task_dir.exists() and not task:
        raise HTTPException(404, "任务不存在")

    entry: dict = {"task_id": task_id, "profile": None, "status": None,
                   "created_at": None, "updated_at": None, "error": None,
                   "input_path": None, "renderer": None, "stages": {}}
    if task_dir.exists():
        state_file = task_dir / "task_state.json"
        if state_file.exists():
            try:
                state = TaskState.load(task_dir)
                entry["profile"] = state.profile
                entry["stages"] = {k: v.value for k, v in state.stages.items()}
                if state.error:
                    entry["error"] = state.error
            except Exception:  # noqa: BLE001
                entry["stages"] = {}
        entry.setdefault("stages", {})
        entry["updated_at"] = datetime.fromtimestamp(
            task_dir.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
    if task:
        entry["profile"] = entry["profile"] or task.get("profile")
        entry["status"] = task.get("status")
        entry["created_at"] = task.get("created_at")
        entry["input_path"] = entry["input_path"] or task.get("input_path")
        entry["renderer"] = task.get("renderer")
        if task.get("error"):
            entry["error"] = task["error"]
    if not entry["status"]:
        entry["status"] = _derive_status(entry.get("stages", {}),
                                         entry.get("error")) or "unknown"
    if not entry["input_path"]:
        entry["input_path"] = _infer_input_path(task_id)
    entry.update(_artifact_info(task_id))
    entry["context_signal"] = _signal_meta(task_id)
    if with_files:
        entry["files"] = _list_files(task_id)
    return entry


def _run_pipeline(task_id: str, input_path: str | None, profile: str,
                  opts: dict | None = None) -> None:
    opts = opts or {}
    try:
        _update_task(task_id, status="running")
        config = load_config(profile)
        _apply_overrides(config, opts.get("overrides"))
        if opts.get("renderer"):
            config.raw.setdefault("video", {})["renderer"] = opts["renderer"]
        pipeline = Pipeline(config, REGISTRY)
        kwargs: dict = {"task_id": task_id, "from_stage": opts.get("from_stage")}
        if input_path:
            kwargs["input_path"] = _to_abs(input_path)
        pipeline.run(**kwargs)
        _update_task(task_id, status="success")
    except Exception as exc:  # noqa: BLE001
        _update_task(task_id, status="failed", error=str(exc))


# ---------------- 前端界面 ----------------

@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(_STATIC_DIR / "index.html")


# ---------------- 任务提交 / 查询 ----------------

@app.post("/videos", status_code=202)
def submit_video(req: SubmitRequest) -> dict:
    task_id = req.task_id or _new_task_id()
    existing = _get_task(task_id)
    if existing and existing["status"] in ("queued", "running"):
        raise HTTPException(409, f"任务 {task_id} 已存在且未结束")
    try:
        resolved = _resolve_input(req, task_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    opts = req.model_dump(exclude={"input_path", "input_text", "task_id"})
    _create_task(task_id, {"task_id": task_id, "profile": req.profile,
                           "input_path": resolved, "status": "queued",
                           "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                           **opts})
    threading.Thread(target=_run_pipeline,
                     args=(task_id, resolved, req.profile, opts), daemon=True).start()
    return {"task_id": task_id, "status": "queued"}


# ---------------- 因子工厂内容包（跨仓库导出 + 本流水线） ----------------

_FF_TIMEOUT_S = 900  # 首次因子绩效/信号回测可能是分钟级（B/C 各自缓存后秒回）


def _ff_dir() -> Path:
    """因子工厂仓库位置：环境变量 QUANT_CAST_FF_DIR，缺省本机开发路径。"""
    import os

    d = Path(os.getenv("QUANT_CAST_FF_DIR", "D:/Axm/股票助手/Factor-Factory"))
    if not (d / "scripts" / "export_quantcast.py").exists():
        raise HTTPException(
            400,
            f"因子工厂目录无效（{d}）：请设置环境变量 QUANT_CAST_FF_DIR 指向"
            "含 scripts/export_quantcast.py 的仓库",
        )
    return d


def _export_pack(ff_dir: Path, program: str, target: str,
                 out_root: Path, douyin_safe: bool, log_cb) -> Path:
    """子进程调因子工厂导出 CLI → 内容包目录。

    退出码契约（scripts/export_quantcast.py）：0=出包，3=空榜/无候选，4=未就绪。
    """
    args = ["uv", "run", "--directory", str(ff_dir), "python",
            "scripts/export_quantcast.py", "--program", program,
            "--target", target, "--out", str(out_root)]
    if not douyin_safe:
        args.append("--no-douyin-safe")
    proc = subprocess.run(args, capture_output=True, text=True, timeout=_FF_TIMEOUT_S,
                          encoding="utf-8", errors="replace", cwd=str(ff_dir))
    output = (proc.stdout or "") + (proc.stderr or "")
    for line in output.splitlines():
        line = line.strip()
        if line:
            log_cb(line)
    if proc.returncode == 3:
        raise ValueError("没有可导出内容（当日无新鲜信号 / 自动选题无候选）")
    if proc.returncode == 4:
        raise ValueError("数据未就绪：请先在因子工厂完成收盘同步/重算，稍后再试")
    if proc.returncode != 0:
        raise ValueError(f"导出失败（exit {proc.returncode}）：{output[-300:]}")
    m = re.search(r"内容包已写出：(.+)", proc.stdout or "")
    if not m:
        raise ValueError("导出输出中未找到内容包路径（CLI 版本不匹配？）")
    return Path(m.group(1).strip())


def _run_from_pack(task_id: str, program: str, target: str, douyin_safe: bool) -> None:
    """导出（子进程，分钟级）→ 接管给本流水线（s1-s8）。"""
    try:
        _update_task(task_id, status="exporting", error=None)
        _runs_dir(task_id).mkdir(parents=True, exist_ok=True)
        log_lines: list[str] = []

        def log_cb(line: str) -> None:
            log_lines.append(line)
            _update_task(task_id, export_log="\n".join(log_lines[-30:]))

        out_root = PROJECT_ROOT / "data" / "inputs" / "factorfactory"
        pack = _export_pack(_ff_dir(), program, target, out_root, douyin_safe, log_cb)
        article = pack / "article.md"
        if not article.exists():
            raise ValueError(f"内容包缺少 article.md：{pack}")
        _update_task(task_id, input_path=str(article),
                     input_kind="factorfactory", pack_dir=str(pack))
        _run_pipeline(task_id, str(article), "quant_sci")
    except Exception as exc:  # noqa: BLE001 - 后台失败要可见
        _update_task(task_id, status="failed",
                     error=f"[factorfactory] {exc}"[:500])


@app.post("/videos/from-factorfactory", status_code=202)
def submit_from_factorfactory(req: FFRequest) -> dict:
    if req.program not in ("factor_focus", "strategy_focus"):
        raise HTTPException(400, "program 仅支持 factor_focus / strategy_focus")
    task_id = req.task_id or _new_task_id()
    existing = _get_task(task_id)
    if existing and existing["status"] in ("queued", "running", "exporting"):
        raise HTTPException(409, f"任务 {task_id} 已存在且未结束")
    _create_task(task_id, {"task_id": task_id, "profile": "quant_sci",
                           "input_kind": "factorfactory",
                           "ff_program": req.program, "ff_target": req.target,
                           "douyin_safe": req.douyin_safe,
                           "input_path": None, "status": "queued",
                           "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
    threading.Thread(target=_run_from_pack,
                     args=(task_id, req.program, req.target, req.douyin_safe),
                     daemon=True).start()
    return {"task_id": task_id, "status": "exporting"}


# ---------------- 全局 .env 持久化 ----------------
_SAVE_ENV_ALLOW = {
    "LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL", "TTS_VOICE",
    "COMFYUI_URL", "DASHSCOPE_API_KEY", "HEYGEN_API_KEY", "BGM_PATH",
}


def _quote_env(v: str) -> str:
    """含空格/注释符/引号/等号的值用双引号包裹，避免破坏 .env 解析。"""
    if re.search(r'[\s#"\'=]', v):
        return '"' + v.replace('"', '\\"') + '"'
    return v


@app.post("/save-env", status_code=200)
def save_env(req: SaveEnvRequest) -> dict:
    """把前端高级配置里的密钥/路径持久化进全局 .env。

    仅接受白名单字段；保留原文件的注释与其它行；同名行原地更新，新字段追加到末尾。
    保存后对后续提交的任务立即生效（load_config 以 override=True 读取 .env）。
    """
    values = {k: str(v).strip() for k, v in (req.values or {}).items() if k in _SAVE_ENV_ALLOW}
    values = {k: v for k, v in values.items() if v}
    if not values:
        raise HTTPException(400, "无可保存的白名单字段（请先在高级配置填写 Key / 路径）")
    path = PROJECT_ROOT / ".env"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    seen: set[str] = set()
    out: list[str] = []
    for line in lines:
        m = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$", line)
        if m and m.group(1) in values:
            seen.add(m.group(1))
            out.append(f"{m.group(1)}={_quote_env(values[m.group(1)])}")
        else:
            out.append(line)
    for k, v in values.items():
        if k not in seen:
            out.append(f"{k}={_quote_env(v)}")
    path.write_text("\n".join(out).rstrip("\n") + "\n", encoding="utf-8")
    return {"ok": True, "saved": list(values.keys())}


@app.post("/tasks/{task_id}/resume", status_code=202)
def resume_task(task_id: str, req: ResumeRequest) -> dict:
    task = _get_task(task_id)
    if task and task["status"] in ("queued", "running"):
        raise HTTPException(409, "任务正在运行，无法续跑")
    profile = None
    input_path = None
    if task:
        profile = task.get("profile", "quant_sci")
        input_path = task.get("input_path")
    else:
        task_dir = _runs_dir(task_id)
        if not (task_dir / "task_state.json").exists():
            raise HTTPException(404, "任务不存在")
        try:
            profile = TaskState.load(task_dir).profile
        except Exception:  # noqa: BLE001
            profile = "quant_sci"
        input_path = _infer_input_path(task_id)
    opts = {"from_stage": req.from_stage, "renderer": req.renderer,
            "overrides": req.overrides}
    _create_task(task_id, {"task_id": task_id, "profile": profile,
                           "input_path": input_path, "status": "queued",
                           "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                           "error": None, "overrides": req.overrides or {},
                           "from_stage": req.from_stage, "renderer": req.renderer})
    threading.Thread(target=_run_pipeline,
                     args=(task_id, input_path, profile, opts), daemon=True).start()
    return {"task_id": task_id, "status": "queued"}


@app.get("/tasks")
def list_tasks() -> dict:
    return {"tasks": _snapshot_tasks()}


def _signal_meta(task_id: str) -> dict | None:
    """任务最新 Context Signal 摘要：让每个任务查询响应都主动推送「该怎么剪」。"""
    from ..core.context_signal import ContextSignalStore

    sig = ContextSignalStore(_runs_dir(task_id)).latest()
    if sig is None:
        return None
    return {
        "stage": sig.stage, "role": sig.role, "next_stage": sig.next_stage,
        "guidance": sig.guidance,
        "unavailable_capabilities": sig.unavailable_capabilities,
        "rules": [r.model_dump() for r in sig.rules],
        "agent_text": sig.to_agent_text(),
    }


@app.get("/tasks/{task_id}")
def get_task(task_id: str) -> dict:
    task = _get_task(task_id)
    if task is None:
        raise HTTPException(404, "任务不存在")
    task = dict(task)
    task["stages"] = _stage_progress(task_id)
    task.update(_artifact_info(task_id))
    task["context_signal"] = _signal_meta(task_id)
    return task


# ---------------- Agent 原生能力：能力门控 / Context Signal / EditCommand ----------------

@app.get("/capabilities")
def get_capabilities(profile: str = "quant_sci", strict: bool | None = None,
                     probe: bool = False) -> dict:
    """能力门控清单：真实 / mock / 不可用，以及 strict 下会阻断的能力与修复建议。"""
    from ..core.capabilities import capability_summary

    cfg = load_config(profile)
    if strict is not None:
        cfg.runtime["strict"] = strict
    return capability_summary(cfg, probe=probe)


@app.get("/tasks/{task_id}/context")
def get_task_context(task_id: str, stage: str | None = None) -> dict:
    """读取 Context Signal；省略 stage 返回最新 + 全部阶段 + agent_text。"""
    from ..core.context_signal import ContextSignalStore

    if not _runs_dir(task_id).exists():
        raise HTTPException(404, "任务不存在")
    store = ContextSignalStore(_runs_dir(task_id))
    if stage:
        sig = store.get(stage)
        if sig is None:
            raise HTTPException(404, f"任务 {task_id} 没有阶段 {stage} 的 Context Signal")
        return {"stage": stage, "signal": sig.model_dump(),
                "agent_text": sig.to_agent_text()}
    return store.to_dict()


def _journal_for(task_id: str):
    """构造与 CLI / Pipeline 使用相同快照保留策略的事务日志。"""
    from ..core.commands import DEFAULT_MAX_SNAPSHOTS, CommandJournal

    max_snapshots = DEFAULT_MAX_SNAPSHOTS
    try:
        profile = TaskState.load(_runs_dir(task_id)).profile
        max_snapshots = int(load_config(profile).runtime.get(
            "journal_max_snapshots", DEFAULT_MAX_SNAPSHOTS))
    except Exception:  # noqa: BLE001 - 老任务无状态文件时用默认值
        pass
    return CommandJournal(_runs_dir(task_id), max_snapshots=max_snapshots)


@app.get("/tasks/{task_id}/history")
def get_task_history(task_id: str) -> dict:
    """EditCommand 事务日志：每阶段耗时、分镜级 diff、快照与可回滚目标。"""
    if not _runs_dir(task_id).exists():
        raise HTTPException(404, "任务不存在")
    return _journal_for(task_id).summary()


@app.get("/tasks/{task_id}/report")
def get_run_report(task_id: str) -> dict:
    """一次运行的完整审计报告：能力 / Signal / 事务 / 分镜 / QC / explain。"""
    return _read_json_artifact(task_id, "run_report.json")


class RollbackRequest(BaseModel):
    to_stage: str | None = None
    undo: int = 0                 # >0 时撤销最近 N 个成功阶段
    dry_run: bool = False


def _do_rollback(task_id: str, req: RollbackRequest) -> dict:
    from ..core.commands import CommandError

    if not _runs_dir(task_id).exists():
        raise HTTPException(404, "任务不存在")
    active = _get_task(task_id)
    if active and active.get("status") in ("queued", "running"):
        raise HTTPException(409, "任务正在运行，无法回滚")
    if not req.to_stage and req.undo <= 0:
        raise HTTPException(400, "需指定 to_stage 或 undo")
    with _ROLLBACK_LOCK:
        journal = _journal_for(task_id)
        try:
            return (journal.undo(req.undo, req.dry_run) if req.undo
                    else journal.rollback(str(req.to_stage), req.dry_run))
        except CommandError as exc:
            raise HTTPException(400, str(exc))


@app.post("/tasks/{task_id}/rollback")
def rollback_task(task_id: str, req: RollbackRequest) -> dict:
    """把契约类产物回滚到某阶段执行之前，可配合 /tasks/{id}/resume 重跑。"""
    return _do_rollback(task_id, req)


class RollbackResumeRequest(RollbackRequest):
    from_stage: str | None = None


@app.post("/tasks/{task_id}/rollback-resume", status_code=202)
def rollback_and_resume(task_id: str, req: RollbackResumeRequest) -> dict:
    """原子化「回滚 → 从该阶段重跑」，避免两次调用之间任务状态被改动。"""
    plan = _do_rollback(task_id, req)
    if req.dry_run:
        return {"rollback": plan, "resume": None, "dry_run": True}

    from_stage = req.from_stage or req.to_stage
    profile = "quant_sci"
    try:
        profile = TaskState.load(_runs_dir(task_id)).profile
    except Exception:  # noqa: BLE001
        pass
    task = _get_task(task_id) or {}
    input_path = task.get("input_path") or _infer_input_path(task_id)
    opts = {"from_stage": from_stage}
    _create_task(task_id, {"task_id": task_id, "profile": profile,
                           "input_path": input_path, "status": "queued",
                           "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                           "error": None, "from_stage": from_stage})
    threading.Thread(target=_run_pipeline,
                     args=(task_id, input_path, profile, opts), daemon=True).start()
    return {"rollback": plan,
            "resume": {"task_id": task_id, "from_stage": from_stage, "status": "queued"}}


# ---------------- 分镜编辑器：字段级 PATCH + 单卡预览 ----------------

_SCENE_FIELDS = {"narration", "duration_hint", "voice_id", "transition", "filter",
                  "effect"}
_VISUAL_FIELDS = {"text", "heading", "body", "latex", "code", "language",
                  "highlight_lines", "points", "product_name", "price",
                  "original_price", "image_path", "prompt", "avatar_video_path",
                  "messages", "alert_title", "alert_body", "actions", "left",
                  "right", "quote", "quote_sub", "stats", "output_text",
                  "is_error", "caption", "overlay", "video_path",
                  "prompt_en", "negative_prompt"}


class StoryboardEditRequest(BaseModel):
    scene_id: int
    op: str = "update"                    # update | delete
    fields: dict[str, Any] = {}           # update: 场景字段与/或 visual 子字段


class PreviewCardRequest(BaseModel):
    scene_id: int
    set_overrides: list[str] | None = None   # style 点路径覆盖，同 render-one --set


def _resolve_project_path(rel: str) -> Path:
    """解析项目内路径（相对项目根或绝对），确保落在项目根内（防任意文件读取）。"""
    p = Path(rel)
    resolved = (p if p.is_absolute() else PROJECT_ROOT / p).resolve()
    try:
        resolved.relative_to(PROJECT_ROOT.resolve())
    except ValueError:
        raise HTTPException(400, f"路径必须位于项目目录内: {rel}")
    return resolved


def _resume_hint(changed: list[str]) -> str:
    """口播/音色/时长变更会改变时间轴，需从 s5 重跑；纯视觉变更从 s6 重渲即可。"""
    return ("s5_tts" if {"narration", "voice_id", "duration_hint"} & set(changed)
            else "s6_compose")


def _set_style_paths(style: dict, pairs: list[str]) -> None:
    """把 `a.b.c=value` 形式的样式覆盖写入 style 字典（路径/键不存在时 400）。"""
    for pair in pairs:
        if "=" not in pair:
            raise HTTPException(400, f"覆盖需 key=value 格式: {pair}")
        key, val = pair.split("=", 1)
        node = style
        keys = key.split(".")
        for k in keys[:-1]:
            if not isinstance(node.get(k), dict):
                raise HTTPException(400, f"覆盖路径不存在: {key}")
            node = node[k]
        if keys[-1] not in node:
            raise HTTPException(
                400, f"覆盖键不存在: {key}（可用键见 configs/styles/*.yaml）")
        try:
            parsed = json.loads(val)             # 数字/布尔/数组按 JSON 解析
        except ValueError:
            parsed = val                         # 其余按原始字符串
        if isinstance(node[keys[-1]], str) and not isinstance(parsed, str):
            raise HTTPException(400, f"覆盖值应为字符串: {key}")
        node[keys[-1]] = parsed


@app.patch("/runs/{task_id}/storyboard")
def patch_storyboard(task_id: str, req: StoryboardEditRequest) -> dict:
    """字段级分镜编辑（人工微调的唯一入口）：白名单校验 + EditCommand 事务留痕。

    变更写回 storyboard.json（唯一事实源），并作为一个伪阶段记入事务日志，
    可用既有 /tasks/{id}/rollback 回滚；返回 resume_from 提示重渲起点
    （口播/音色/时长变了 → s5_tts 重配音；纯视觉 → s6_compose 直接重渲）。
    """
    from pydantic import ValidationError

    from ..core.schemas import (ALLOWED_TRANSITIONS, FILTER_PRESETS,
                            Storyboard)

    _check_task_id(task_id)
    if not _runs_dir(task_id).exists():
        raise HTTPException(404, "任务不存在")
    active = _get_task(task_id)
    if active and active.get("status") in ("queued", "running"):
        raise HTTPException(409, "任务正在运行，无法编辑分镜")
    sb_file = _runs_dir(task_id) / "storyboard.json"
    if not sb_file.exists():
        raise HTTPException(404, "任务还没有 storyboard.json（先跑完 s2）")

    sb = json.loads(sb_file.read_text(encoding="utf-8"))
    scenes = sb.get("scenes") or []
    scene = next((s for s in scenes if s.get("id") == req.scene_id), None)
    if scene is None:
        raise HTTPException(404, f"分镜中不存在场景 {req.scene_id}"
                                 f"（可用：{[s.get('id') for s in scenes]}）")

    if req.op == "delete":
        if len(scenes) <= 1:
            raise HTTPException(400, "至少保留一个镜头，可改用编辑而非删除")
        sb["scenes"] = [s for s in scenes if s.get("id") != req.scene_id]
        for i, s in enumerate(sb["scenes"], 1):
            s["id"] = i                          # 重编号，保持 1..n 连续
        changed = ["scene_deleted"]
        resume_from = "s5_tts"                   # 时间轴变化，需重跑配音与合成
    elif req.op == "update":
        unknown = set(req.fields) - _SCENE_FIELDS - {"visual"}
        if unknown:
            raise HTTPException(400, f"不允许编辑的字段: {sorted(unknown)}（可用: "
                                     f"{sorted(_SCENE_FIELDS | {'visual'})}）")
        visual_fields = req.fields.get("visual") or {}
        if not isinstance(visual_fields, dict):
            raise HTTPException(400, "visual 必须是对象（dict）")
        bad_visual = set(visual_fields) - _VISUAL_FIELDS
        if bad_visual:
            raise HTTPException(400, f"不允许编辑的 visual 字段: {sorted(bad_visual)}")
        if "narration" in req.fields and not str(req.fields["narration"]).strip():
            raise HTTPException(400, "口播不能改为空（删除镜头请用 op=delete）")
        if "transition" in req.fields:
            t = str(req.fields["transition"]).strip().lower() or "auto"
            if t != "auto" and t not in ALLOWED_TRANSITIONS:
                raise HTTPException(
                    400, f"未知转场 {t!r}（可用见 core/schemas.py ALLOWED_TRANSITIONS）")
            req.fields["transition"] = t
        if "duration_hint" in req.fields:
            try:
                d = float(req.fields["duration_hint"])
            except (TypeError, ValueError):
                raise HTTPException(400, "duration_hint 必须是数字")
            if not 0.5 <= d <= 30:
                raise HTTPException(400, "duration_hint 需在 0.5–30 秒之间")
            req.fields["duration_hint"] = d
        if "filter" in req.fields:
            f = str(req.fields["filter"]).strip()
            if f.lower().startswith("lut:"):
                lut = _resolve_project_path(f[4:].strip())
                if not lut.exists():
                    raise HTTPException(400, f"LUT 文件不存在: {lut}")
            elif f and f.lower() not in FILTER_PRESETS:
                raise HTTPException(400, f"未知滤镜 {f!r}（可用见 core/schemas.FILTER_PRESETS）")
        if "overlay" in (req.fields.get("visual") or {}):
            ov = req.fields["visual"]["overlay"]
            if not isinstance(ov, dict):
                raise HTTPException(400, "overlay 必须是对象（dict）")
            opath = str(ov.get("path") or "")
            otype = str(ov.get("type") or "image")
            if otype == "image" and not opath.lower().endswith(
                    (".png", ".jpg", ".jpeg", ".webp")):
                raise HTTPException(400, "overlay type=image 需要 PNG/JPG/WEBP 贴纸"
                                         f"（当前 {opath or '空路径'}）；Lottie 动效请用 type=lottie")
            if otype == "lottie" and not opath.lower().endswith(".json"):
                raise HTTPException(400, "overlay type=lottie 需要 .json 素材"
                                         f"（当前 {opath or '空路径'}）")
            if opath:
                _resolve_project_path(opath)     # 防任意本地文件读取
        # 值级 diff：只有真正变化的键才计入 changed——SPA 全量回传时，
        # 未改动的口播不会把重渲起点误升到 s5_tts（避免全量重配音）
        changed: list[str] = []
        for key, val in req.fields.items():
            if key == "visual":
                vis = scene.setdefault("visual", {})
                for vk, vv in val.items():
                    if vis.get(vk) != vv:
                        vis[vk] = vv
                        changed.append(f"visual.{vk}")
            else:
                if scene.get(key) != val:
                    scene[key] = val
                    changed.append(key)
        if not changed:
            return {"ok": True, "seq": None, "changed": [],
                    "resume_from": "s6_compose", "noop": True}
        resume_from = _resume_hint(changed)
    else:
        raise HTTPException(400, f"未知 op={req.op}（update | delete）")

    # schema 级兜底校验（转场白名单 / 镜头枚举 / 字段类型），未通过不落盘
    try:
        Storyboard.model_validate_json(json.dumps(sb, ensure_ascii=False))
    except ValidationError as exc:
        first = exc.errors()[0]
        loc = ".".join(str(x) for x in first.get("loc", []))
        raise HTTPException(400, f"修改后的分镜未通过 schema 校验（{loc}）: {first.get('msg')}")

    journal = _journal_for(task_id)
    with _ROLLBACK_LOCK:
        journal.start("edit_storyboard")
        sb_file.write_text(json.dumps(sb, ensure_ascii=False, indent=2), encoding="utf-8")
        rec = journal.commit("edit_storyboard")
    return {"ok": True, "seq": rec.seq, "changed": changed,
            "resume_from": resume_from, "snapshot": rec.snapshot}


@app.post("/runs/{task_id}/preview-card")
def preview_card(task_id: str, req: PreviewCardRequest) -> dict:
    """单镜头卡片预览（秒级，不触发 LLM/TTS/合成）：返回 /runs/{id}/file 可访问 URL。"""
    from ..core.schemas import Storyboard
    from ..stages.s6_compose import CardRenderer

    _check_task_id(task_id)
    if not _runs_dir(task_id).exists():
        raise HTTPException(404, "任务不存在")
    active = _get_task(task_id)
    if active and active.get("status") in ("queued", "running"):
        raise HTTPException(409, "任务正在运行，无法预览")
    sb_file = _runs_dir(task_id) / "storyboard.json"
    if not sb_file.exists():
        raise HTTPException(404, "任务还没有 storyboard.json（先跑完 s2）")
    storyboard = Storyboard.model_validate_json(sb_file.read_text(encoding="utf-8"))
    scene = next((s for s in storyboard.scenes if s.id == req.scene_id), None)
    if scene is None:
        raise HTTPException(404, f"分镜中不存在场景 {req.scene_id}")

    profile = "quant_sci"
    try:
        profile = TaskState.load(_runs_dir(task_id)).profile
    except Exception:  # noqa: BLE001 - 老任务无状态文件用默认 profile
        pass
    config = load_config(profile)
    style = config.raw.setdefault("style_data", {})
    if req.set_overrides:
        _set_style_paths(style, req.set_overrides)

    out_dir = _runs_dir(task_id) / "preview"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"scene_{req.scene_id:02d}.png"
    try:
        renderer = CardRenderer(style, int(config.raw["video"]["width"]),
                                int(config.raw["video"]["height"]),
                                corner_badge=str(config.profile.get("corner_badge", "")))
        renderer.render(scene, out_path,
                        progress=(storyboard.scenes.index(scene) + 1,
                                  len(storyboard.scenes)))
        # 预览近似：把场景滤镜用 Pillow 等价实现叠到单卡上（LUT 无等价，跳过；
        # 成片仍走 FFmpeg 滤镜，观感可能有细微差别）
        from ..stages.s6_compose import apply_filter_to_png
        apply_filter_to_png(out_path, scene.filter)
    except Exception as exc:  # noqa: BLE001 - 常见为缺中文字体，给出友好报错
        raise HTTPException(400, f"单卡渲染失败: {exc}")
    return {"scene_id": req.scene_id, "url": f"/runs/{task_id}/file?name=preview/{out_path.name}"}


# ---------------- 历史产物浏览 ----------------

@app.get("/runs")
def list_runs() -> dict:
    ids: set[str] = set()
    runs_dir = PROJECT_ROOT / "data" / "runs"
    if runs_dir.exists():
        ids |= {d.name for d in runs_dir.iterdir() if d.is_dir()}
    with _LOCK:
        ids |= set(TASKS.keys())
    runs = [_run_detail(tid) for tid in ids]
    runs.sort(key=lambda r: r.get("updated_at") or r.get("created_at") or "",
              reverse=True)
    return {"runs": runs}


@app.get("/runs/{task_id}")
def get_run(task_id: str) -> dict:
    return _run_detail(task_id, with_files=True)


@app.get("/runs/{task_id}/file")
def get_run_file(task_id: str, name: str = Query(..., description="任务目录内相对路径")) \
        -> FileResponse:
    _check_task_id(task_id)
    for base in (_runs_dir(task_id), _output_dir(task_id)):
        if not base.exists():
            continue
        try:
            target = (base.resolve() / name).resolve()
            target.relative_to(base.resolve())
        except Exception:  # noqa: BLE001 - 非法路径（含越权）直接跳过
            continue
        if target.is_file():
            media = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            return FileResponse(target, media_type=media, filename=target.name)
    raise HTTPException(404, "文件不存在")


@app.get("/batches")
def list_batches() -> dict:
    out_dir = PROJECT_ROOT / "data" / "output"
    batches: list[dict] = []
    if out_dir.exists():
        for d in sorted(out_dir.glob("batch_*"), reverse=True):
            report = d / "report.json"
            if not report.exists():
                continue
            try:
                batches.append(json.loads(report.read_text(encoding="utf-8")))
            except Exception:  # noqa: BLE001
                continue
    return {"batches": batches}


# ---------------- 成片 / 封面 / 中间产物 ----------------

@app.get("/tasks/{task_id}/video")
def get_video(task_id: str) -> FileResponse:
    final = _output_dir(task_id) / "final.mp4"
    if not final.exists():
        final = _runs_dir(task_id) / "final.mp4"
    if not final.exists():
        raise HTTPException(404, "成片尚未生成")
    return FileResponse(final, media_type="video/mp4", filename=f"{task_id}.mp4")


@app.get("/tasks/{task_id}/cover")
def get_cover(task_id: str) -> FileResponse:
    cover = _output_dir(task_id) / "cover.png"
    if not cover.exists():
        raise HTTPException(404, "封面尚未生成")
    return FileResponse(cover, media_type="image/png")


@app.get("/tasks/{task_id}/storyboard")
def get_storyboard(task_id: str) -> dict:
    return _decorate_storyboard(task_id, _read_json_artifact(task_id, "storyboard.json"))


@app.get("/tasks/{task_id}/qc")
def get_qc(task_id: str) -> dict:
    return _read_json_artifact(task_id, "qc_report.json")


@app.get("/tasks/{task_id}/publish")
def get_publish(task_id: str) -> dict:
    return _read_json(_output_dir(task_id) / "publish.json")


# ---------------- 元信息 ----------------

@app.get("/profiles")
def list_profiles() -> dict:
    profiles_dir = PROJECT_ROOT / "configs" / "profiles"
    profiles = [p.stem for p in sorted(profiles_dir.glob("*.yaml"))]
    return {"profiles": profiles}


@app.get("/samples")
def list_samples() -> dict:
    inputs_dir = PROJECT_ROOT / "data" / "inputs"
    if not inputs_dir.exists():
        return {"samples": []}
    samples = [{"name": p.name, "path": str(p.relative_to(PROJECT_ROOT))}
               for p in sorted(inputs_dir.glob("*"))
               if p.suffix.lower() in (".md", ".json", ".txt", ".py")]
    return {"samples": samples}


@app.get("/config")
def get_config(profile: str = "quant_sci") -> dict:
    """返回指定 profile 的完整配置树，供前端渲染可覆盖的表单。

    敏感字段（api_key 等）的值会被抹空并列入 ``secrets``，前端留空即表示不修改；
    ``secrets_set`` 额外给出当前【已真正配置】的密钥路径，供前端显示"已配置"状态（不暴露明文）。
    """
    raw = copy.deepcopy(load_config(profile).raw)
    secrets: list[str] = []
    secrets_set: list[str] = []

    def _walk(node: dict, prefix: str) -> None:
        for k, v in list(node.items()):
            path = f"{prefix}{k}"
            if isinstance(v, dict):
                _walk(v, f"{path}.")
            elif _is_secret(path):
                # 仅当原始值非空时标记为已配置（不暴露明文）
                if isinstance(v, str) and v.strip():
                    secrets_set.append(path)
                node[k] = ""  # 值一律抹空，前端留空即表示不修改
                secrets.append(path)

    _walk(raw, "")
    return {"profile": profile, "config": raw, "secrets": secrets, "secrets_set": secrets_set}


@app.get("/defaults")
def get_defaults(profile: str = "quant_sci") -> dict:
    """返回关键配置默认值（兼容旧版前端；新前端请使用 /config）。"""
    raw = load_config(profile).raw
    return {
        "tts": {"voice": raw.get("tts", {}).get("voice"),
                "rate": raw.get("tts", {}).get("rate")},
        "video": {k: raw.get("video", {}).get(k)
                  for k in ("renderer", "fps", "crf", "fade_duration",
                            "max_duration_sec", "width", "height")},
        "bgm": {"path": raw.get("bgm", {}).get("path"),
                "volume": raw.get("bgm", {}).get("volume")},
        "subtitle": {k: raw.get("subtitle", {}).get(k)
                     for k in ("font_size", "outline")},
        "image": {"provider": raw.get("image", {}).get("provider"),
                  "providers": _IMAGE_PROVIDERS},
        "avatar": {"provider": raw.get("avatar", {}).get("provider"),
                   "providers": _AVATAR_PROVIDERS},
        "stages": STAGE_ORDER,
        "voices": _TTS_VOICES,
    }
