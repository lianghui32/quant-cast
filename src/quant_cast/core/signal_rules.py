"""把 Context Signal 的 must 规则翻译成可执行断言。

Signal 本身只是「推送给 LLM / Agent 的约束文本」；本模块让同一份规则在 QC 阶段
被真正逐条核对，实现「LLM 与 QC 共用同一份上下文」而不是两套逻辑。

facts 由 s7 用已计算好的事实组装（避免重复实现敏感词豁免、价格一致性等逻辑）：
    narration_chars / sensitive_hits / has_disclaimer / prices /
    drama_notice_ok / max_subtitle_chars / resolution / duration / scene_types
"""
from __future__ import annotations

from typing import Any

from .context_signal import ContextSignal


def validate_rules(signal: ContextSignal, facts: dict[str, Any]) -> dict[str, Any]:
    """逐条核对规则，返回 must 级违规、should 级警告与已核对数量。"""
    violations: list[str] = []
    warnings: list[str] = []
    checked = 0

    for rule in signal.rules:
        rid, severity = rule.id, rule.severity
        if rid in ("profile.qc_rules", "capability.degraded"):
            continue                      # 元规则：描述性质，不构成可判定断言
        target = violations if severity == "must" else warnings
        checked += 1

        if rid == "script.max_narration_chars":
            limit = signal.constraints.get("max_narration_chars")
            chars = facts.get("narration_chars", 0)
            if limit and chars > int(limit) * 1.5:
                target.append(f"{rid}: 口播 {chars} 字，超出上限 {limit} 字的 1.5 倍")
        elif rid == "script.hook_hint":
            if facts.get("scene_types") and str(facts["scene_types"][0]) not in (
                    "hook_text", "hook"):
                target.append(f"{rid}: 首镜不是钩子镜头（{facts['scene_types'][0]}）")
        elif rid == "profile.scene_types":
            allowed = set(signal.constraints.get("allowed_scene_types") or [])
            unknown = [t for t in (facts.get("scene_types") or []) if allowed and t not in allowed]
            if unknown:
                target.append(f"{rid}: 出现 Profile 未声明的镜头类型 {sorted(set(unknown))}")
        elif rid == "qc.sensitive_words":
            hits = facts.get("sensitive_hits") or []
            if hits:
                target.append(f"{rid}: 命中敏感词 {hits}")
        elif rid == "qc.require_disclaimer":
            if facts.get("has_disclaimer") is False:
                target.append(f"{rid}: 缺少风险提示镜头/字幕")
        elif rid == "qc.price_consistency":
            prices = facts.get("prices") or set()
            if len(prices) > 1:
                target.append(f"{rid}: 价格标注不一致 {sorted(prices)}")
        elif rid == "qc.require_drama_notice":
            if facts.get("drama_notice_ok") is False:
                target.append(f"{rid}: 演绎声明三件套不完整")
        elif rid == "profile.corner_badge":
            if facts.get("corner_badge") is False:
                target.append(f"{rid}: 未配置角标")
        elif rid == "video.max_duration_sec":
            limit = signal.constraints.get("max_duration_sec")
            duration = facts.get("duration")
            if limit and duration and duration > int(limit) + 30:
                target.append(f"{rid}: 成片 {duration:.1f}s 超出上限 {limit}s")
        elif rid == "script.tone":
            hedges = [w for w in (facts.get("tone_hedges") or []) if w]
            if hedges:
                target.append(f"{rid}: 口播出现含糊词 {hedges}（自信短句风格建议删改）")
        elif rid == "video.effect_remotion_only":
            effects = [e for e in (facts.get("scene_effects") or [])
                       if e not in ("none", "", None)]
            if effects:
                target.append(f"{rid}: {sorted(set(effects))} 动效在 ffmpeg_card 下"
                              "不生效（需 remotion 渲染器）")
        elif rid == "video.transition_pace":
            xfade = facts.get("xfade_duration")
            if xfade and float(xfade) > 0.6:
                target.append(f"{rid}: 转场时长 {float(xfade):.2f}s 超过 0.6s 建议")
        elif rid == "subtitle.max_chars_per_line":
            limit = signal.constraints.get("max_chars_per_line")
            longest = facts.get("max_subtitle_chars")
            if limit and longest and longest > int(limit) * 1.5:
                target.append(f"{rid}: 字幕最长行 {longest} 字，超过 {limit} 字")

    return {"violations": violations, "warnings": warnings, "checked": checked}
