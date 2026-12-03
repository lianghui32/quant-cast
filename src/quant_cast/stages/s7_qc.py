"""s7 质量门禁：技术检查（分辨率/时长/音轨）+ 内容检查（敏感词/风险提示）。"""
from __future__ import annotations

import json
import re
from pathlib import Path

from ..core.media import ffprobe_duration, ffprobe_streams
from ..core.pipeline import Context
from ..core.signal_rules import validate_rules
from ..core.schemas import ArticleDoc, SceneType, Storyboard

# 单字敏感词（如广告法极限词"最"）的子串匹配易误伤时间/顺序类常用词，这里维护豁免搭配
_SINGLE_CHAR_SAFE_BIGRAMS = frozenset({"最近", "最后", "最初", "最终"})

# 否定前缀：敏感词前紧跟这些字时属合规表述（如"不荐股""非荐股""禁止带单"），
# 命中即视为免责声明而非违规。
_NEGATION_PREFIXES = frozenset("不非无别勿禁没")

# 复合否定：否定词与敏感词之间可能夹"是/会/做/提供"等动词（如"不是荐股""并不会带单"）。
# 仅在否定词后 1 个动词字内豁免，避免放过"我们不做别的，荐股请私聊"这类拆分表述。
_NEGATION_LINKERS = frozenset("是会做能要提供")


def _is_negated(text: str, i: int) -> bool:
    """判断位置 i 处的敏感词是否处于否定语境（紧邻否定字，或否定字 + 一个动词字）。"""
    if i == 0:
        return False
    if text[i - 1] in _NEGATION_PREFIXES:
        return True
    return i >= 2 and text[i - 1] in _NEGATION_LINKERS and text[i - 2] in _NEGATION_PREFIXES


def _find_sensitive_hits(text: str, words: list[str]) -> list[str]:
    """在文本中查找敏感词。

    多字词按子串匹配；单字词（如"最"）会跳过「最近/最后/最初/最终」这类
    时间/顺序语义的常见搭配，避免把正常口播误判为广告法违规；
    敏感词处于否定语境（如"不荐股""不是荐股"）属合规表述，同样豁免。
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
            if _is_negated(text, i):
                start = i + len(w)
                continue
            hits.append(w)
            start = i + len(w)
    return hits


# —— 数字保真对账（facts_consistency，移植自因子工厂 quantcast_export）——
# 契约：口播/字幕里出现的每个数值 token 必须能命中 facts.json 的 display 或
# allow 白名单（专有名词/日期豁免）。LLM 润色只许搬运数字，不许生成新数字。
# 边界规则：小数点是数字内部字符，数字 token 内不得从小数点后截断
# （否则「IC0.044」「IR2.18」会被切成「044」「18」→ 误报，或整体漏检）。
# 前置断言只排除数字/下划线/小数点，不排除字母：字母前缀（如 IC、IR、
# 第5日）后紧跟的数字仍应被完整识别，以便与 facts 里的 display 对上。
_NUM_TOKEN_RE = re.compile(
    r"(?<![0-9_.])(-\d+\.\d+%?|-\d+%|\d+\.\d+%?|\d+%|\d+)(?![A-Za-z0-9_-])"
)


def _num_value(s: str) -> float | None:
    """把展示用数值串（可能带 % / 正负号 / 尾随空格）转成 float。"""
    t = s.strip().lstrip("+-").rstrip("%").strip()
    try:
        return float(t)
    except ValueError:
        return None


def _norm_num(s: str) -> str:
    """数值归一化：100 与 100.0%、22.40% 与 22.4 视为同一个数。

    LLM 润色/口播常把 facts 里的 ``100.0%`` 说成 ``100%``、把 ``0.00`` 说成 ``0``；
    这类差异属于同一个数值，不该被判成「编造数字」。
    """
    v = _num_value(s)
    if v is None:
        return s.strip()
    return f"{v:.6f}".rstrip("0").rstrip(".") or "0"


def _scene_text(storyboard: Storyboard) -> str:
    """会出现在画面/字幕上的全部文本：narration + 关键 visual 字段。"""
    parts: list[str] = []
    for s in storyboard.scenes:
        parts.append(s.narration)
        v = s.visual
        parts.extend([v.text, v.heading, v.body, v.caption, v.output_text,
                      v.quote, v.quote_sub, v.alert_title, v.alert_body])
        parts.extend(v.points)
        parts.extend(str(st.get("value", "")) for st in v.stats)
        # 对话/分屏文本（creator_story/novel）：敏感词与数字保真同样要覆盖
        parts.extend(str(m.get("text", "")) for m in v.messages)
        parts.extend(str(x) for x in (v.left.get("lines") or []))
        parts.extend(str(x) for x in (v.right.get("lines") or []))
        parts.extend(str(v.left.get("label", "")))
        parts.extend(str(v.right.get("label", "")))
    return "".join(parts)


# A 股代码形态：sh/sz/bj 前缀 + 6 位数字（抖音安全模式禁出现在任何画面文本里）
_STOCK_CODE_RE = re.compile(r"(?<![A-Za-z0-9])(?:sh|sz|bj)\d{6}(?![A-Za-z0-9])",
                            re.IGNORECASE)


def _stock_code_hits(storyboard: Storyboard) -> list[str]:
    """成片文本里的具体股票代码（douyin_safe：个股+信号=荐股资讯）。"""
    hits = []
    for m in _STOCK_CODE_RE.finditer(_scene_text(storyboard)):
        code = m.group(0)
        if code.lower() not in {h.lower() for h in hits}:
            hits.append(code.lower())
    return hits


# 量词豁免：数字紧跟这些字时属**时间/计数口径**，不是投资结论，无需在 facts
# 登记。典型误报是「看1年期净值曲线」「持有5日」——「1」「5」在 facts 里查不到，
# 但它们是描述窗口和持有期的口径，编不编造不影响合规判断。
# 注意**不含** % 和「倍」：收益率与倍数属于投资数据，必须可溯源。
_MEASURE_WORDS = ("年", "月", "周", "日", "天", "个", "只", "笔", "次", "条", "张", "根", "档")


def _is_measure_word(text: str, pos: int) -> bool:
    """数字 token 结束位置 ``pos`` 后紧跟量词时返回 True。"""
    return text[pos:pos + 1] in _MEASURE_WORDS


def _facts_missing(storyboard: Storyboard, facts_doc: dict) -> list[str]:
    known = {_norm_num(f.get("display", "")) for f in facts_doc.get("facts", [])}
    known |= {_norm_num(a.get("token", "")) for a in facts_doc.get("allow", [])}
    text = _scene_text(storyboard)
    missing = []
    for m in _NUM_TOKEN_RE.finditer(text):
        tok = _norm_num(m.group(1))
        if not tok or tok in known:
            continue
        if _is_measure_word(text, m.end()):
            continue
        missing.append(m.group(1))
    return missing


def _load_facts(article_source: str) -> dict | None:
    """facts.json 与 article 同目录（量化内容包约定）；不存在则返回 None。"""
    if not article_source:
        return None
    p = Path(article_source).parent / "facts.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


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


def _longest_srt_line(path) -> int | None:
    """读取 s5 生成的 final.srt，返回最长字幕行字数（无字幕文件时返回 None）。"""
    if not path.exists():
        return None
    try:
        lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]
        texts = [line for line in lines if line and not line.isdigit() and "-->" not in line]
        return max((len(line) for line in texts), default=0) or None
    except Exception:  # noqa: BLE001 - 字幕损坏不阻断 QC
        return None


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

    # —— 内容检查：同时组装 Context Signal 校验所需事实，避免两套逻辑 ——
    full_text = "".join(s.narration for s in storyboard.scenes)
    banned_hedges = ((cfg.raw.get("script", {}) or {}).get("banned_hedges") or [])
    hits = list(dict.fromkeys(
        _find_sensitive_hits(full_text, cfg["qc"].get("sensitive_words", []))))
    check("sensitive_words", not hits, f"命中: {hits}" if hits else "无违规词")

    disclaimer_text = str(cfg["qc"].get("disclaimer_text", ""))
    has_disclaimer = any(disclaimer_text[:8] in s.narration or
                          disclaimer_text[:8] in s.visual.text
                          for s in storyboard.scenes)
    if cfg["qc"].get("require_disclaimer"):
        check("disclaimer", has_disclaimer, "风险提示条")

    drama_ok, drama_detail = _drama_notice(cfg, storyboard)
    if cfg["qc"].get("require_drama_notice"):
        check("drama_notice", drama_ok, drama_detail)

    prices = {s.visual.price for s in storyboard.scenes
              if s.type.value == "price_tag" and s.visual.price}
    if cfg["qc"].get("price_consistency"):
        ok = len(prices) <= 1
        check("price_consistency", ok,
              f"价格标注: {sorted(prices)}" if ok else f"价格不一致: {prices}")

    # —— 抖音安全（douyin_safe）：具体股票代码不得出现在任何画面文本 ——
    if cfg["qc"].get("douyin_safe"):
        code_hits = _stock_code_hits(storyboard)
        check("douyin_safe", not code_hits,
              "无股票代码" if not code_hits else f"出现股票代码: {code_hits[:6]}")

    # —— 数字保真（量化内容包）：facts.json 与 article 同目录时才校验 ——
    if cfg["qc"].get("facts_consistency"):
        article_src = ""
        try:
            article_src = ArticleDoc.model_validate_json(
                ctx.artifact("article.json").read_text(encoding="utf-8")).source_path
        except Exception as exc:  # noqa: BLE001 - 工件缺失/损坏则无 facts 可校验
            ctx.logger.info("facts_consistency: article.json 不可读（%s），跳过", exc)
        facts_doc = _load_facts(article_src)
        if not facts_doc:
            check("facts_consistency", True, "无 facts.json（非量化内容包），跳过")
        else:
            missing = _facts_missing(storyboard, facts_doc)
            check("facts_consistency", not missing,
                  "数字全部可溯源" if not missing else f"未登记数值: {missing[:8]}")

    # —— Context Signal：把同一份 must 规则逐条翻译为断言（默认 soft，可升级硬门禁）——
    signal = getattr(ctx, "signal", None)
    if signal is not None:
        facts = {
            "narration_chars": len(full_text),
            "sensitive_hits": hits,
            "has_disclaimer": has_disclaimer,
            "prices": prices,
            "drama_notice_ok": drama_ok,
            "max_subtitle_chars": _longest_srt_line(ctx.task_dir / "final.srt"),
            "duration": duration,
            "xfade_duration": float(cfg["video"].get("xfade_duration", 0.4)),
            "scene_types": [s.type.value for s in storyboard.scenes],
            "scene_effects": [s.effect for s in storyboard.scenes],
            "renderer": str(cfg["video"].get("renderer", "ffmpeg_card")),
            "tone_hedges": [w for w in banned_hedges if w in full_text],
            "corner_badge": bool(cfg.profile.get("corner_badge")),
        }
        result = validate_rules(signal, facts)
        report["signal_rules"] = result
        violations = result["violations"]
        detail = ("; ".join(violations) if violations else
                  f"已核对 {result['checked']} 条规则（signal@{signal.stage}）"
                  + (f"；{len(result['warnings'])} 条 should 级提示"
                     if result["warnings"] else ""))
        check("context_signal", not violations, detail, hard=bool(cfg.signal_enforce))
        if result["warnings"]:
            ctx.logger.info("Context Signal should 级提示: %s", result["warnings"])

    (ctx.task_dir / "qc_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if not report["pass"]:
        failed = [c["name"] for c in report["checks"] if not c["ok"]]
        raise RuntimeError(f"QC 未通过: {failed}")
