"""能力门控（Capability Gate）：先声明能力，再决定降级。

设计参照 OpenTake 的 capability-gated MCP —— 不可用的能力不上架、不静默假装成功：

* 非 strict（默认）：保持项目原有的「无 key / 无 GPU 也能离线跑通」降级策略；
* strict：任何"声明了真实 provider 却会静默退回 mock"的能力一律拒绝启动，
  阶段运行中的降级异常也不再被吞掉，直接失败并给出可操作的修复建议。

对外入口：
    inspect_capabilities(config)   能力清单（CLI / API / MCP 共用）
    enforce_capabilities(config)   流水线启动前的门禁，strict 下 fail closed
    reject_fallback(config, name, exc)  阶段内降级时调用，strict 下重新抛出
"""
from __future__ import annotations

import importlib.util
import os
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

from .config import AppConfig, PROJECT_ROOT


class CapabilityError(RuntimeError):
    """能力相关错误的基类。"""


class CapabilityUnavailable(CapabilityError):
    """strict 模式下，存在会静默降级的能力，流水线拒绝启动。"""

    def __init__(self, problems: list["CapabilityStatus"]):
        self.problems = problems
        detail = "\n".join(
            f"  - {p.name}（{p.label}）: {p.reason}"
            + (f"\n    修复：{p.remediation}" if p.remediation else "")
            for p in problems
        )
        super().__init__(
            "strict 模式已启用：以下能力不可用，拒绝静默降级为 mock。\n"
            + detail
            + "\n可关闭 strict（--no-strict / runtime.strict=false），"
              "或在 runtime.strict_capabilities 中缩小检查范围，或补齐上述凭据与依赖。"
        )


class CapabilityFailure(CapabilityError):
    """真实 provider 调用失败，strict 模式下不允许吞掉异常改走降级。"""

    def __init__(self, capability: str, exc: BaseException):
        self.capability = capability
        super().__init__(
            f"strict 模式：能力 {capability} 调用失败"
            f"（{type(exc).__name__}: {exc}），已拒绝静默降级；完整堆栈见 run.log。"
        )


@dataclass
class CapabilityStatus:
    name: str
    label: str
    provider: str
    mode: str                 # real | mock | unavailable
    degraded: bool            # 声明了真实能力，实际只会得到 mock / 占位
    reason: str
    remediation: str = ""

    @property
    def available(self) -> bool:
        """按声明正常可用（显式 mock 也算按声明工作，不算 degraded）。"""
        return not self.degraded and self.mode != "unavailable"

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["available"] = self.available
        return data


def _truthy(value: Any) -> bool:
    return bool(value) and str(value).strip().lower() not in ("", "0", "false", "none", "null")


def _importable(module: str) -> bool:
    """真实导入探测（比 find_spec 可靠：user-site 里的残留包不会被误判为可用）。"""
    try:
        __import__(module)
        return True
    except Exception:  # noqa: BLE001 - ImportError/依赖缺失/加载错误都视为不可用
        return False


def _explicit_mock(name: str, label: str, provider: str) -> CapabilityStatus:
    return CapabilityStatus(
        name=name, label=label, provider=provider, mode="mock", degraded=False,
        reason="配置显式指定 mock，属于有意选择；如需真实产出请更换 provider 并配置凭据",
    )


def inspect_capabilities(config: AppConfig) -> list[CapabilityStatus]:
    """静态探测各能力在当前配置下的真实可用状态（不发起网络请求）。"""
    raw = config.raw
    out: list[CapabilityStatus] = []

    # —— LLM：create_llm 在无 api_key 时会静默返回 MockLLM —— #
    llm = raw.get("llm", {})
    llm_provider = str(llm.get("provider", "auto"))
    if llm_provider == "mock":
        out.append(_explicit_mock("llm", "脚本 / 分镜生成", llm_provider))
    elif _truthy(llm.get("api_key")):
        out.append(CapabilityStatus(
            "llm", "脚本 / 分镜生成", llm_provider, "real", False,
            f"已配置 API key，将调用 {llm.get('base_url', 'OpenAI 兼容端点')}（{llm.get('model', '')}）",
        ))
    else:
        out.append(CapabilityStatus(
            "llm", "脚本 / 分镜生成", llm_provider, "mock", True,
            "provider=auto/openai_compatible 但 llm.api_key 为空，create_llm 会静默返回 MockLLM，"
            "脚本与分镜将由本地确定性构建器生成",
            "在 .env 设置 LLM_API_KEY（或 llm.api_key），或显式设 llm.provider=mock",
        ))

    # —— 生图 —— #
    image = raw.get("image", {})
    image_provider = str(image.get("provider", "mock"))
    if image_provider == "mock":
        out.append(_explicit_mock("image", "AI 配图", image_provider))
    elif image_provider == "dashscope" and _truthy(image.get("dashscope_api_key")):
        out.append(CapabilityStatus(
            "image", "AI 配图", image_provider, "real", False,
            "已配置 DashScope key，illustration 镜头将调用通义万相",
        ))
    elif image_provider == "dashscope":
        out.append(CapabilityStatus(
            "image", "AI 配图", image_provider, "mock", True,
            "provider=dashscope 但 dashscope_api_key 为空，create_image 会静默返回 MockImage（占位图）",
            "在 .env 设置 DASHSCOPE_API_KEY，或显式设 image.provider=mock",
        ))
    elif image_provider == "comfyui":
        workflow = image.get("workflow_path")
        workflow_ok = bool(workflow) and (Path(workflow).is_absolute() or
                                          (PROJECT_ROOT / str(workflow)).exists())
        out.append(CapabilityStatus(
            "image", "AI 配图", image_provider,
            "real" if workflow_ok else "unavailable", not workflow_ok,
            ("ComfyUI 工作流已配置；运行时仍需 127.0.0.1:8188 服务在线" if workflow_ok
             else "image.workflow_path 未指向存在的工作流 JSON，生图将失败"),
            "" if workflow_ok else "设置 COMFYUI_WORKFLOW 指向 configs/comfyui 下的工作流 JSON",
        ))
    else:
        out.append(CapabilityStatus(
            "image", "AI 配图", image_provider, "mock", True,
            f"未知 provider={image_provider}，create_image 会退回 MockImage",
            "使用 mock / comfyui / dashscope 之一",
        ))

    # —— 数字人 —— #
    avatar = raw.get("avatar", {})
    avatar_provider = str(avatar.get("provider", "mock"))
    if avatar_provider == "mock":
        out.append(_explicit_mock("avatar", "数字人口播", avatar_provider))
    elif avatar_provider == "heygen" and _truthy(avatar.get("heygen_api_key")):
        out.append(CapabilityStatus(
            "avatar", "数字人口播", avatar_provider, "real", False,
            "已配置 HeyGen key，avatar_talking 镜头将调用真实数字人",
        ))
    else:
        out.append(CapabilityStatus(
            "avatar", "数字人口播", avatar_provider, "mock", True,
            f"provider={avatar_provider} 缺少 heygen_api_key，create_avatar 会静默返回 MockAvatar（占位视频）",
            "在 .env 设置 HEYGEN_API_KEY，或显式设 avatar.provider=mock",
        ))

    # —— TTS —— #
    tts = raw.get("tts", {})
    has_edge = importlib.util.find_spec("edge_tts") is not None
    out.append(CapabilityStatus(
        "tts", "配音 / 词级字幕", str(tts.get("provider", "edge_tts")),
        "real" if has_edge else "unavailable", not has_edge,
        ("edge-tts 已安装；语音合成需联网访问微软服务" if has_edge
         else "未安装 edge-tts，配音阶段无法生成音频"),
        "" if has_edge else "uv sync 安装 edge-tts>=7.0",
    ))

    # —— FFmpeg —— #
    ffmpeg_ok = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
    out.append(CapabilityStatus(
        "ffmpeg", "音视频合成 / 探测", "system", "real" if ffmpeg_ok else "unavailable",
        not ffmpeg_ok,
        ("ffmpeg + ffprobe 均在 PATH 中" if ffmpeg_ok else "PATH 中找不到 ffmpeg / ffprobe"),
        "" if ffmpeg_ok else "安装 FFmpeg 并加入 PATH（winget install ffmpeg）",
    ))

    # —— 渲染器 —— #
    renderer = str(raw.get("video", {}).get("renderer", "ffmpeg_card"))
    if renderer == "remotion":
        node_modules = PROJECT_ROOT / "remotion" / "node_modules"
        ok = node_modules.exists()
        out.append(CapabilityStatus(
            "renderer", "画面渲染", renderer, "real" if ok else "unavailable", not ok,
            ("Remotion 依赖已安装" if ok else "remotion/node_modules 不存在，动态渲染不可用"),
            "" if ok else "在 remotion/ 目录执行 npm install，或改用 --renderer ffmpeg_card",
        ))
    else:
        out.append(CapabilityStatus(
            "renderer", "画面渲染", renderer, "real", False,
            "Pillow 卡片 + FFmpeg 合成，无需额外依赖",
        ))

    # —— ASR 字幕校准 —— #
    tts_sec = raw.get("tts", {}) or {}
    if tts_sec.get("asr_calibration"):
        has_fw = _importable("faster_whisper")
        out.append(CapabilityStatus(
            "asr", "ASR 字幕校准", "faster-whisper",
            "real" if has_fw else "unavailable", not has_fw,
            ("faster-whisper 已安装；首次运行将下载语音模型（base ≈145MB），缓存后离线"
             if has_fw
             else "tts.asr_calibration 已开启但未安装 faster-whisper，字幕使用 TTS 原生时间戳"),
            "" if has_fw else "uv sync --extra asr 安装 faster-whisper",
        ))

    # —— 剪映草稿导出 —— #
    # 仅在 publish.draft 显式开启时进入检查范围（可选附加产物，默认关闭不影响 strict）。
    if (raw.get("publish", {}) or {}).get("draft"):
        has_pydraft = importlib.util.find_spec("pyJianYingDraft") is not None
        out.append(CapabilityStatus(
            "draft", "剪映草稿导出", "pyJianYingDraft",
            "real" if has_pydraft else "unavailable", not has_pydraft,
            ("pyJianYingDraft 已安装，s8 将随发布导出剪映草稿包" if has_pydraft
             else "publish.draft 已开启但未安装 pyJianYingDraft，s8 将跳过草稿导出"),
            "" if has_pydraft else "uv sync --extra draft 安装 pyJianYingDraft",
        ))

    return out


def strict_scope(config: AppConfig) -> set[str] | None:
    """返回 strict 检查范围；None 表示检查全部会降级的能力。"""
    listed = config.raw.get("runtime", {}).get("strict_capabilities")
    if not isinstance(listed, Iterable) or isinstance(listed, (str, bytes)):
        return None
    names = [str(x) for x in listed]
    return set(names) if names else None


def _in_scope(config: AppConfig, name: str) -> bool:
    scope = strict_scope(config)
    return scope is None or name in scope


def enforce_capabilities(config: AppConfig) -> list[CapabilityStatus]:
    """流水线启动门禁：strict 下拒绝任何静默降级；非 strict 恒不阻断。

    返回本次检测到的问题列表（非 strict 时也可能非空，供 Context Signal 标注）。
    """
    problems = [s for s in inspect_capabilities(config)
                if (s.degraded or s.mode == "unavailable") and _in_scope(config, s.name)]
    if config.strict and problems:
        raise CapabilityUnavailable(problems)
    return problems


def reject_fallback(config: AppConfig, capability: str, exc: BaseException) -> None:
    """阶段内降级点调用：strict 且该能力在检查范围内时重新抛错。"""
    if config.strict and _in_scope(config, capability):
        raise CapabilityFailure(capability, exc) from exc


def _http_probe(url: str, timeout: float, headers: dict | None = None) -> dict[str, Any]:
    """只读 GET 探测；绝不触碰任何会产生费用的生成端点。"""
    import time

    import httpx

    started = time.perf_counter()
    try:
        resp = httpx.get(url, headers=headers or {}, timeout=timeout)
        reachable = resp.status_code < 500
        return {"url": url, "reachable": reachable, "status_code": resp.status_code,
                "latency_ms": int((time.perf_counter() - started) * 1000)}
    except Exception as exc:  # noqa: BLE001 - 探测失败本身是有效结论
        return {"url": url, "reachable": False, "status_code": None,
                "latency_ms": int((time.perf_counter() - started) * 1000),
                "error": f"{type(exc).__name__}: {exc}"}


def probe_capabilities(config: AppConfig, timeout: float = 2.0) -> dict[str, Any]:
    """在线健康检查：只请求只读端点（LLM /models、ComfyUI /system_stats）。

    DashScope / HeyGen / edge-tts 不做网络探测，避免任何付费或鉴权副作用。
    """
    raw = config.raw
    probes: dict[str, Any] = {}
    skipped: list[str] = []

    llm = raw.get("llm", {})
    if _truthy(llm.get("api_key")) and str(llm.get("provider")) != "mock":
        url = str(llm.get("base_url", "")).rstrip("/") + "/models"
        probes["llm"] = _http_probe(
            url, timeout, {"Authorization": f"Bearer {llm['api_key']}"})
    else:
        skipped.append("llm（未配置 api_key 或显式 mock）")

    image = raw.get("image", {})
    if str(image.get("provider")) == "comfyui":
        url = str(image.get("comfyui_url", "")).rstrip("/") + "/system_stats"
        probes["image"] = _http_probe(url, timeout)
    else:
        skipped.append("image（非 comfyui，不探测付费端点）")

    skipped += ["avatar（HeyGen 付费端点不探测）", "tts（仅静态检查 edge-tts 包）",
                "ffmpeg（静态 PATH 检查）", "renderer（静态依赖检查）"]
    return {"timeout_seconds": timeout, "probes": probes, "skipped": skipped,
            "note": "只读探测，不发起任何生成类付费请求"}


def capability_summary(config: AppConfig, probe: bool = False) -> dict[str, Any]:
    """给 CLI / REST / MCP 共用的能力清单（含 strict 状态与修复建议）。

    probe=True 时额外做在线健康检查，并把不可达端点标为 unavailable，
    使「有 key 但服务挂了」不再被误判为 real。
    """
    statuses = inspect_capabilities(config)
    health = probe_capabilities(config) if probe else None
    if health:
        for status in statuses:
            result = health["probes"].get(status.name)
            if not result or result.get("skipped"):
                continue
            verdict = "可达" if result["reachable"] else "不可达"
            status.reason += f"；在线探测：{verdict}（{result['latency_ms']}ms，HTTP {result['status_code']}）"
            if not result["reachable"]:
                status.mode = "unavailable"
                status.degraded = True
                status.remediation = (status.remediation + "；检查网络 / 端点可达性").strip("；")

    problems = [s for s in statuses if (s.degraded or s.mode == "unavailable")
               and _in_scope(config, s.name)]
    return {
        "strict": config.strict,
        "strict_source": "env:QUANT_CAST_STRICT" if os.environ.get("QUANT_CAST_STRICT") is not None
                          else "runtime.strict",
        "strict_capabilities": sorted(strict_scope(config) or []),
        "capabilities": [s.to_dict() for s in statuses],
        "counts": {
            "total": len(statuses),
            "real": sum(1 for s in statuses if s.mode == "real"),
            "mock": sum(1 for s in statuses if s.mode == "mock"),
            "unavailable": sum(1 for s in statuses if s.mode == "unavailable"),
            "degraded": sum(1 for s in statuses if s.degraded),
        },
        "health": health,
        "blocking_problems": [s.to_dict() for s in problems],
        "would_block": bool(config.strict and problems),
    }
