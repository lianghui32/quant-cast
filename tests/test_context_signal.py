"""Context Signal 单测：规则抽取、阶段序列、prompt 注入、落盘与容错。"""
import shutil
import tempfile
from pathlib import Path

import pytest

from quant_cast.core.capabilities import capability_summary
from quant_cast.core.config import AppConfig, load_config
from quant_cast.core.context_signal import (
    STAGE_ORDER, ContextSignal, ContextSignalStore, build_signal,
)


@pytest.fixture
def tmpdir():
    """自定义临时目录：规避环境对 pytest tmp_path 清理的拦截。"""
    d = Path(tempfile.mkdtemp(prefix="qc_signal_"))
    yield d
    try:
        shutil.rmtree(d, ignore_errors=True)
    except BaseException:
        pass


def _cfg():
    return AppConfig({
        "paths": {"runs": "data/runs", "output": "data/output"},
        "llm": {"provider": "auto", "api_key": ""},
        "image": {"provider": "mock"},
        "avatar": {"provider": "mock"},
        "video": {"renderer": "ffmpeg_card", "width": 1080, "height": 1920,
                  "max_duration_sec": 90},
        "subtitle": {"max_chars_per_line": 14},
        "qc": {"sensitive_words": ["稳赚", "保本"], "require_disclaimer": True,
               "disclaimer_text": "内容仅供学习交流，不构成投资建议",
               "price_consistency": True},
        "profile_data": {
            "prompt_pack": "quant_sci",
            "script": {"max_narration_chars": 280, "hook_hint": "前 3 秒钩子：数字/反常识"},
            "scene_types": ["hook_text", "text_card"],
            "qc_rules": ["sensitive_words", "disclaimer"],
            "corner_badge": "内容由 AI 生成",
        },
        "style_data": {},
        "runtime": {"strict": False},
    }, "quant_sci")


def _signal(stage="s2_storyboard", caps=None):
    cfg = _cfg()
    return build_signal(cfg, "task_1", stage,
                        artifact_refs=["article.json"],
                        capabilities=caps or capability_summary(cfg)["capabilities"])


def test_rules_cover_profile_qc_and_runtime_constraints():
    sig = _signal()
    ids = {r.id for r in sig.rules}
    assert {"script.max_narration_chars", "script.hook_hint", "profile.scene_types",
            "profile.qc_rules", "qc.sensitive_words", "qc.require_disclaimer",
            "qc.price_consistency", "video.max_duration_sec",
            "subtitle.max_chars_per_line", "profile.corner_badge"} <= ids
    assert sig.constraints["max_narration_chars"] == 280
    assert sig.constraints["resolution"] == [1080, 1920]
    assert sig.constraints["sensitive_words"] == ["稳赚", "保本"]
    assert all(r.severity in ("must", "should", "info") for r in sig.rules)


def test_transition_pace_rule_and_qc_validation():
    """转场节奏：配置 xfade_duration 时 Signal 生成规则，QC 用同一规则核对事实。"""
    from quant_cast.core.signal_rules import validate_rules

    raw = _cfg()
    raw.raw["video"]["xfade_duration"] = 0.4
    sig = build_signal(raw, "task_1", "s6_compose")
    rule = next(r for r in sig.rules if r.id == "video.transition_pace")
    assert rule.severity == "should" and sig.constraints["xfade_duration"] == 0.4

    ok = validate_rules(sig, {"xfade_duration": 0.4})
    assert ok["violations"] == [] and ok["warnings"] == []

    slow = validate_rules(sig, {"xfade_duration": 1.2})
    assert any("video.transition_pace" in w for w in slow["warnings"])


def test_stage_sequence_and_next_stage():
    assert STAGE_ORDER[0] == "s1_parse"
    assert len(STAGE_ORDER) == 7
    s2 = _signal("s2_storyboard")
    assert s2.stage_index == 1
    assert s2.next_stage == "s3_assets"
    assert s2.role == "script"
    last = _signal("s8_publish")
    assert last.next_stage is None
    assert last.role == "publish"


def test_prompt_block_is_actionable():
    sig = _signal()
    block = sig.to_prompt_block()
    assert "Context Signal" in block
    assert "前 3 秒钩子" in block
    assert "稳赚" in block
    assert "下一步：s3_assets" in block
    assert "llm" in sig.to_agent_text() or "无 must" in sig.to_agent_text()


def test_config_prompt_auto_appends_signal_block():
    cfg = load_config("quant_sci")
    before = cfg.prompt("script_writer", max_chars=280, hook_hint="钩子",
                        title="标题", body="正文")
    sig = _signal()
    cfg.set_signal_block(sig.to_prompt_block())
    after = cfg.prompt("script_writer", max_chars=280, hook_hint="钩子",
                       title="标题", body="正文")
    assert "Context Signal" not in before
    assert after.startswith(before)
    assert "稳赚" in after
    cfg.set_signal_block("")
    assert cfg.prompt("script_writer", max_chars=280, hook_hint="钩子",
                      title="标题", body="正文") == before


def test_degraded_capabilities_are_surfaced():
    sig = _signal()
    assert "llm" in sig.unavailable_capabilities
    assert sig.capabilities["llm"] == "mock"
    assert any(r.id == "capability.degraded" for r in sig.rules)


def test_store_emit_get_all_and_latest(tmpdir):
    store = ContextSignalStore(tmpdir)
    assert store.latest() is None
    store.emit(_signal("s1_parse"))
    store.emit(_signal("s2_storyboard"))
    assert store.latest().stage == "s2_storyboard"
    assert store.get("s1_parse").stage == "s1_parse"
    assert store.get("s7_qc") is None
    assert [s.stage for s in store.all()] == ["s1_parse", "s2_storyboard"]
    payload = store.to_dict()
    assert payload["latest"]["task_id"] == "task_1"
    assert "Context Signal" in payload["agent_text"]
    assert (tmpdir / "context_signal.json").exists()


def test_store_tolerates_corrupt_json(tmpdir):
    (tmpdir / "context_signal.json").write_text("{broken", encoding="utf-8")
    assert ContextSignalStore(tmpdir).latest() is None


def test_signal_is_json_roundtrippable():
    sig = _signal()
    restored = ContextSignal.model_validate_json(sig.model_dump_json())
    assert restored.rules == sig.rules
    assert restored.constraints == sig.constraints


def test_script_tone_rule_and_hedge_warning():
    """语气规则：s2/s7 生成规则（含糊词约束）；QC 对口播含糊词出 should 提醒。"""
    from quant_cast.core.signal_rules import validate_rules

    raw = _cfg()
    raw.raw["script"] = {"tone": "抖音口播风格：短句直给，结论前置。",
                         "banned_hedges": ["可能", "我觉得"]}
    sig = build_signal(raw, "t", "s2_storyboard")
    rule = next(r for r in sig.rules if r.id == "script.tone")
    assert rule.severity == "should"
    assert sig.constraints["banned_hedges"] == ["可能", "我觉得"]

    warn = validate_rules(sig, {"tone_hedges": ["可能"], "narration_chars": 10})
    assert any("script.tone" in w for w in warn["warnings"])

    # 其他阶段不注入（语气只对脚本/分镜生成有意义）
    sig_other = build_signal(raw, "t", "s6_compose")
    assert not any(r.id == "script.tone" for r in sig_other.rules)
