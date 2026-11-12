"""Context Signal：把"该怎么剪"随工具/阶段结果主动推给 Agent / LLM / QC。

设计参照 OpenTake 的核心创新：不让 Agent 自己去读长文档，而是由软件在每个
工具响应里附带 context_signal —— 当前轨道角色、适用规则、能力边界与下一步建议。

在 QuantCast 中的落地：
* 每个 stage 执行前生成一份 Signal，落盘为
  data/runs/<task>/context_signals/<stage>.json，同时刷新 context_signal.json；
* s2 把 Signal 渲染成 prompt 块追加给 LLM（不必改 prompt 模板）；
* s7 用同一份 Signal 的规则做一致性核对（runtime.signal_enforce=true 时升级为硬门禁）；
* CLI / REST / MCP 的每个任务响应都附带 Signal，Agent 可直接照着行动。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from .config import AppConfig

SCHEMA_VERSION = "1.0"

# 阶段角色（类比 OpenTake 的 track role annotation）与阶段专属指导
STAGE_GUIDANCE: dict[str, tuple[str, str]] = {
    "s1_parse": ("parse", "把输入解析为结构化 ArticleDoc / ProductInfo / CodeResult；"
                          "事实数据（代码、运行结果、价格）必须原样保留，不得改写。"),
    "s2_storyboard": ("script", "按 Profile 允许的镜头类型编排；首镜为 3 秒钩子，末镜为合规声明；"
                                "脚本与分镜必须满足下方口播长度、禁用词、字幕与时长约束。"),
    "s3_assets": ("assets", "仅为 illustration / avatar_talking 镜头生成素材；"
                             "失败时按能力门控处理，不得静默用占位图冒充真实素材。"),
    "s5_tts": ("voice", "逐场景配音并以 WordBoundary 真实时长回填 storyboard.json 时间轴；"
                        "storyboard.json 是唯一事实源，不得另建时间轴。"),
    "s6_compose": ("compose", "按 storyboard 时间轴合成画面、烧录字幕、混合 BGM；"
                              "单行字幕长度与画面分辨率必须遵守下方约束。"),
    "s7_qc": ("qc", "逐条核对技术参数、内容合规与下方 Context Signal 规则；"
                    "任何 must 级规则不满足都要在 qc_report.json 中明确记录。"),
    "s8_publish": ("publish", "产出成片、封面与发布元数据；默认 L1 人工上传，不自动发布。"),
}

STAGE_ORDER: list[str] = list(STAGE_GUIDANCE)


class ContextRule(BaseModel):
    """一条可机读、可注入 prompt、可被 QC 校验的约束。"""
    id: str
    text: str
    severity: str = "must"      # must | should | info
    source: str = "profile"     # profile | qc | runtime | capability


class ContextSignal(BaseModel):
    """随每次阶段/工具响应一起推送的上下文信号。"""
    schema_version: str = SCHEMA_VERSION
    task_id: str
    profile: str
    stage: str
    stage_index: int
    total_stages: int
    next_stage: str | None
    role: str
    rules: list[ContextRule] = Field(default_factory=list)
    constraints: dict[str, Any] = Field(default_factory=dict)
    capabilities: dict[str, str] = Field(default_factory=dict)   # name -> mode
    unavailable_capabilities: list[str] = Field(default_factory=list)
    guidance: str = ""
    artifact_refs: list[str] = Field(default_factory=list)
    generated_at: str = ""

    def to_prompt_block(self) -> str:
        """渲染成可追加到任意 LLM prompt 末尾的约束块。"""
        lines = [
            "",
            "===== 编辑约束（Context Signal，必须遵守）=====",
            f"内容类型：{self.profile}；当前阶段：{self.stage}（{self.role}）；"
            f"下一步：{self.next_stage or '无（流水线结束）'}",
            self.guidance,
        ]
        for rule in self.rules:
            lines.append(f"- [{rule.severity}/{rule.source}] {rule.text}")
        if self.unavailable_capabilities:
            lines.append("- 以下能力当前不可用，不要假设能调用："
                         + "、".join(self.unavailable_capabilities))
        lines.append("===== 约束结束 =====")
        return "\n".join(lines)

    def to_agent_text(self) -> str:
        """给 MCP / CLI 的人类可读摘要（不依赖客户端理解 JSON）。"""
        head = (f"## Context Signal · {self.profile} · {self.stage} ({self.role})\n"
                f"下一步：{self.next_stage or '流水线结束'}\n{self.guidance}\n")
        musts = [r.text for r in self.rules if r.severity == "must"]
        body = "\n".join(f"- {t}" for t in musts) if musts else "（无 must 级约束）"
        if self.unavailable_capabilities:
            body += ("\n- [能力边界] 不可用 / 已降级："
                     + "、".join(self.unavailable_capabilities))
        return head + body


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def build_signal(config: AppConfig, task_id: str, stage: str,
                 artifact_refs: list[str] | None = None,
                 capabilities: list[dict[str, Any]] | None = None) -> ContextSignal:
    """从本次运行的配置 + Profile + 能力状态构造 Signal（纯函数，无副作用）。"""
    raw = config.raw
    profile = config.profile
    qc = raw.get("qc", {})
    video = raw.get("video", {})
    subtitle = raw.get("subtitle", {})
    script = profile.get("script", {})

    rules: list[ContextRule] = []
    constraints: dict[str, Any] = {}

    max_chars = script.get("max_narration_chars")
    if max_chars:
        constraints["max_narration_chars"] = max_chars
        rules.append(ContextRule(
            id="script.max_narration_chars", severity="must", source="profile",
            text=f"口播总字数不超过 {max_chars} 字，超长时优先删减论据而非删掉结尾声明"))
    hook_hint = script.get("hook_hint")
    if hook_hint:
        rules.append(ContextRule(id="script.hook_hint", severity="should", source="profile",
                                 text=f"开场要求：{hook_hint}"))
    scene_types = profile.get("scene_types")
    if scene_types:
        constraints["allowed_scene_types"] = list(scene_types)
        rules.append(ContextRule(
            id="profile.scene_types", severity="should", source="profile",
            text="优先使用这些镜头类型：" + "、".join(str(x) for x in scene_types)))
    qc_rules = profile.get("qc_rules")
    if qc_rules:
        constraints["profile_qc_rules"] = list(qc_rules)
        rules.append(ContextRule(
            id="profile.qc_rules", severity="must", source="qc",
            text="本 Profile 启用的质检规则：" + "、".join(str(x) for x in qc_rules)))

    words = qc.get("sensitive_words") or []
    if words:
        constraints["sensitive_words"] = list(words)
        rules.append(ContextRule(
            id="qc.sensitive_words", severity="must", source="qc",
            text="口播与字幕禁止出现敏感词：" + "、".join(str(x) for x in words)))
    if qc.get("require_disclaimer"):
        disclaimer = str(qc.get("disclaimer_text", ""))
        constraints["disclaimer_text"] = disclaimer
        rules.append(ContextRule(
            id="qc.require_disclaimer", severity="must", source="qc",
            text=f"必须包含风险提示镜头/字幕，文案含「{disclaimer[:12]}」"))
    if qc.get("price_consistency"):
        rules.append(ContextRule(
            id="qc.price_consistency", severity="must", source="qc",
            text="所有价格标注镜头的价格必须一致，划线价与展示价不得冲突"))
    if qc.get("require_drama_notice"):
        rules.append(ContextRule(
            id="qc.require_drama_notice", severity="must", source="qc",
            text="演绎声明三件套：角标 + 叠甲声明卡 + 结尾声明，缺一不可"))
    if profile.get("corner_badge"):
        constraints["corner_badge"] = str(profile["corner_badge"])
        rules.append(ContextRule(
            id="profile.corner_badge", severity="should", source="profile",
            text=f"全片角标文案：{profile['corner_badge']}"))
    if "max_duration_sec" in video:
        constraints["max_duration_sec"] = video["max_duration_sec"]
        rules.append(ContextRule(
            id="video.max_duration_sec", severity="should", source="runtime",
            text=f"成片目标时长上限 {video['max_duration_sec']} 秒"))
    if str(video.get("renderer", "ffmpeg_card")) == "ffmpeg_card":
        rules.append(ContextRule(
            id="video.effect_remotion_only", severity="info", source="runtime",
            text="动效模板（Scene.effect：card_flip/pop_in/number_roll）仅 Remotion "
                 "渲染器支持，ffmpeg_card 下将被忽略"))
    if video.get("xfade_duration"):
        constraints["xfade_duration"] = float(video["xfade_duration"])
        rules.append(ContextRule(
            id="video.transition_pace", severity="should", source="runtime",
            text=f"场景转场时长 {float(video['xfade_duration']):.2f}s，"
                 "建议不超过 0.6s（过长转场拖垮短视频节奏）"))
    if "width" in video and "height" in video:
        constraints["resolution"] = [video["width"], video["height"]]
    if subtitle.get("max_chars_per_line"):
        constraints["max_chars_per_line"] = subtitle["max_chars_per_line"]
        rules.append(ContextRule(
            id="subtitle.max_chars_per_line", severity="should", source="runtime",
            text=f"单行字幕不超过 {subtitle['max_chars_per_line']} 字，长句需拆分"))

    caps: dict[str, str] = {}
    unavailable: list[str] = []
    for item in capabilities or []:
        name = str(item.get("name", ""))
        mode = str(item.get("mode", "unknown"))
        if not name:
            continue
        caps[name] = mode
        if mode == "unavailable" or item.get("degraded"):
            unavailable.append(name)
    if unavailable:
        rules.append(ContextRule(
            id="capability.degraded", severity="info", source="capability",
            text="以下能力降级或不可用，产出可能含占位内容：" + "、".join(sorted(set(unavailable)))))

    # 口播语气：仅 s2（生成引导）与 s7（QC 校验）两阶段生成规则
    script_tone = (script.get("tone")
                   or (raw.get("script", {}) or {}).get("tone"))
    banned_hedges = list((raw.get("script", {}) or {}).get("banned_hedges") or [])
    if script_tone and stage in ("s2_storyboard", "s7_qc"):
        constraints["script_tone"] = script_tone
        constraints["banned_hedges"] = banned_hedges
        rules.append(ContextRule(
            id="script.tone", severity="should", source="runtime",
            text=f"语气要求：{script_tone}"
                 + (f" 含糊词（{'、'.join(banned_hedges)}）出现将触发提醒" if banned_hedges else "")))

    role, guidance = STAGE_GUIDANCE.get(stage, ("unknown", "按流水线契约执行当前阶段。"))
    index = STAGE_ORDER.index(stage) if stage in STAGE_ORDER else -1
    next_stage = STAGE_ORDER[index + 1] if 0 <= index < len(STAGE_ORDER) - 1 else None

    return ContextSignal(
        task_id=task_id, profile=config.profile_name, stage=stage,
        stage_index=index, total_stages=len(STAGE_ORDER), next_stage=next_stage,
        role=role, rules=rules, constraints=constraints, capabilities=caps,
        unavailable_capabilities=sorted(set(unavailable)), guidance=guidance,
        artifact_refs=list(artifact_refs or []), generated_at=_now(),
    )


class ContextSignalStore:
    """Signal 落盘与读取；每次 emit 同时刷新任务目录下的 context_signal.json。"""

    def __init__(self, task_dir: Path):
        self.task_dir = task_dir
        self.dir = task_dir / "context_signals"
        self.latest_path = task_dir / "context_signal.json"

    def emit(self, signal: ContextSignal) -> Path:
        self.dir.mkdir(parents=True, exist_ok=True)
        payload = signal.model_dump_json(indent=2)
        path = self.dir / f"{signal.stage}.json"
        path.write_text(payload, encoding="utf-8")
        self.latest_path.write_text(payload, encoding="utf-8")
        return path

    def latest(self) -> ContextSignal | None:
        return self._read(self.latest_path)

    def get(self, stage: str) -> ContextSignal | None:
        return self._read(self.dir / f"{stage}.json")

    def all(self) -> list[ContextSignal]:
        result = []
        for stage in STAGE_ORDER:
            sig = self.get(stage)
            if sig:
                result.append(sig)
        return result

    @staticmethod
    def _read(path: Path) -> ContextSignal | None:
        if not path.exists():
            return None
        try:
            return ContextSignal.model_validate(json.loads(path.read_text(encoding="utf-8")))
        except Exception:  # noqa: BLE001 - 历史产物损坏不应阻断查询
            return None

    def to_dict(self) -> dict[str, Any]:
        latest = self.latest()
        return {
            "latest": latest.model_dump() if latest else None,
            "stages": [s.model_dump() for s in self.all()],
            "agent_text": latest.to_agent_text() if latest else "",
        }
