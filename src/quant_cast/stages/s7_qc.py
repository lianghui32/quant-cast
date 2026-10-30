"""s7 质量门禁：技术检查（分辨率/时长/音轨）+ 内容检查（敏感词/风险提示）。"""
from __future__ import annotations

import json

from ..core.media import ffprobe_duration, ffprobe_streams
from ..core.pipeline import Context
from ..core.schemas import SceneType, Storyboard

# 单字敏感词（如广告法极限词"最"）的子串匹配易误伤时间/顺序类常用词，这里维护豁免搭配
_SINGLE_CHAR_SAFE_BIGRAMS = frozenset({"最近", "最后", "最初", "最终"})


def _find_sensitive_hits(text: str, words: list[str]) -> list[str]:
    """在文本中查找敏感词。

    多字词按子串匹配；单字词（如"最"）会跳过「最近/最后/最初/最终」这类
    时间/顺序语义的常见搭配，避免把正常口播误判为广告法违规。
    """
    hits: list[str] = []
    for w in words:
        start = 0
        while True:
            i = text.find(w, start)
            if i < 0:
                break
            if len(w) == 1 and text[i:i + 2] in _SINGLE_CHAR_SAFE_BIGRAMS:
                start = i + 1
                continue
            hits.append(w)
            start = i + len(w)
    return hits


def _drama_notice(cfg, storyboard: Storyboard) -> tuple[bool, str]:
    """演绎声明三件套检查：角标配置 + 叠甲声明卡（DISCLAIMER 镜头）+ 结尾声明。"""
    badge = str(cfg.profile.get("corner_badge", ""))
    has_card = any(s.type == SceneType.DISCLAIMER for s in storyboard.scenes)
    ending = " ".join(s.narration + s.visual.text for s in storyboard.scenes[-3:])
    has_end = any(kw in ending for kw in
                  ("仅供娱乐", "请勿模仿", "投资有风险", "不构成投资建议"))
    ok = bool(badge) and has_card and has_end
    detail = (f"角标={'有' if badge else '无'} 叠甲卡={'有' if has_card else '无'} "
              f"结尾声明={'有' if has_end else '无'}")
    return ok, detail


def run(ctx: Context) -> None:
    cfg = ctx.config
    final = ctx.task_dir / "final.mp4"
    storyboard = Storyboard.model_validate_json(
        ctx.artifact("storyboard.json").read_text(encoding="utf-8"))

    report: dict = {"checks": [], "pass": True}

    def check(name: str, ok: bool, detail: str = "", hard: bool = True) -> None:
        report["checks"].append({"name": name, "ok": ok, "detail": detail})
        if not ok and hard:
            report["pass"] = False
        ctx.logger.info("QC [%s] %s %s", "PASS" if ok else "FAIL", name, detail)

    # —— 技术检查 ——
    streams = ffprobe_streams(final)
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    audio = next((s for s in streams if s.get("codec_type") == "audio"), {})
    check("resolution",
          video.get("width") == cfg["video"]["width"] and video.get("height") == cfg["video"]["height"],
          f"{video.get('width')}x{video.get('height')}")
    duration = ffprobe_duration(final)
    check("duration", 5.0 <= duration <= cfg["video"]["max_duration_sec"] + 30,
          f"{duration:.1f}s")
    check("audio_stream", bool(audio), audio.get("codec_name", "none"))

    # —— 内容检查 ——
    full_text = "".join(s.narration for s in storyboard.scenes)
    hits = list(dict.fromkeys(
        _find_sensitive_hits(full_text, cfg["qc"].get("sensitive_words", []))))
    check("sensitive_words", not hits, f"命中: {hits}" if hits else "无违规词")

    if cfg["qc"].get("require_disclaimer"):
        has = any(cfg["qc"]["disclaimer_text"][:8] in s.narration or
                  cfg["qc"]["disclaimer_text"][:8] in s.visual.text
                  for s in storyboard.scenes)
        check("disclaimer", has, "风险提示条")

    if cfg["qc"].get("require_drama_notice"):
        # 演绎声明三件套：角标配置 + 叠甲声明卡 + 结尾声明（人设故事号合规门禁）
        ok, detail = _drama_notice(cfg, storyboard)
        check("drama_notice", ok, detail)

    if cfg["qc"].get("price_consistency"):
        prices = {s.visual.price for s in storyboard.scenes
                  if s.type.value == "price_tag" and s.visual.price}
        ok = len(prices) <= 1
        check("price_consistency", ok,
              f"价格标注: {sorted(prices)}" if ok else f"价格不一致: {prices}")

    (ctx.task_dir / "qc_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if not report["pass"]:
        failed = [c["name"] for c in report["checks"] if not c["ok"]]
        raise RuntimeError(f"QC 未通过: {failed}")
