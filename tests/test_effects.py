"""动效模板测试：effect 枚举校验、Signal 规则（ffmpeg_card 提示/Remotion 无提示）、Remotion 接线。"""
import importlib

import pytest
from pydantic import ValidationError

from quant_cast.core.capabilities import capability_summary
from quant_cast.core.config import AppConfig
from quant_cast.core.context_signal import build_signal
from quant_cast.core.schemas import ALLOWED_EFFECTS, Scene, SceneType
from quant_cast.core.signal_rules import validate_rules

c6 = importlib.import_module("quant_cast.stages.s6_compose")


def test_effect_validation():
    """effect 字段：合法枚举 + 大小写归一；未知名拒绝。"""
    assert Scene(id=1, type=SceneType.TEXT_CARD).effect == "none"
    assert Scene(id=1, type=SceneType.TEXT_CARD, effect="Card_Flip").effect == "card_flip"
    with pytest.raises(ValidationError):
        Scene(id=1, type=SceneType.TEXT_CARD, effect="旋转跳跃")
    assert ALLOWED_EFFECTS == frozenset({"none", "card_flip", "pop_in", "number_roll"})


def _cfg(renderer: str = "ffmpeg_card") -> AppConfig:
    return AppConfig({
        "paths": {"runs": "data/runs", "output": "data/output"},
        "video": {"renderer": renderer, "width": 1080, "height": 1920},
        "llm": {"provider": "auto", "api_key": ""},
        "image": {"provider": "mock"}, "avatar": {"provider": "mock"},
        "profile_data": {"prompt_pack": "quant_sci"}, "style_data": {},
        "runtime": {"strict": False},
    }, "quant_sci")


def test_signal_warns_effect_on_ffmpeg_card():
    """ffmpeg_card 渲染器 + 动效镜头 → info 级规则触发警告；全 none → 无警告。"""
    sig = build_signal(_cfg("ffmpeg_card"), "t1", "s6_compose")
    rule = next(r for r in sig.rules if r.id == "video.effect_remotion_only")
    assert rule.severity == "info"

    warn = validate_rules(sig, {"scene_effects": ["card_flip", "none"],
                                "renderer": "ffmpeg_card"})
    assert any("video.effect_remotion_only" in w for w in warn["warnings"])

    clean = validate_rules(sig, {"scene_effects": ["none"], "renderer": "ffmpeg_card"})
    assert not any("video.effect_remotion_only" in w for w in clean["warnings"])


def test_signal_silent_on_remotion():
    """Remotion 渲染器 → 规则本身不生成（动效合法）。"""
    sig = build_signal(_cfg("remotion"), "t1", "s6_compose")
    assert not any(r.id == "video.effect_remotion_only" for r in sig.rules)


def test_remotion_effect_wired():
    """Remotion 接线：EffectWrap/StatCard/RollingNumber 存在，types 含 effect/stats。"""
    from quant_cast.stages.s6_compose import PROJECT_ROOT

    src = (PROJECT_ROOT / "remotion" / "src" / "SceneItem.tsx").read_text(encoding="utf-8")
    for marker in ("EffectWrap", "StatCard", "RollingNumber", "card_flip",
                   "pop_in", "number_roll"):
        assert marker in src, marker
    types = (PROJECT_ROOT / "remotion" / "src" / "types.ts").read_text(encoding="utf-8")
    assert "effect?" in types and "stats?" in types
