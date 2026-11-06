"""能力门控（Capability Gate）单测：降级识别、strict fail-closed、作用域与修复建议。"""
import pytest

from quant_cast.core.capabilities import (
    CapabilityFailure,
    CapabilityUnavailable,
    capability_summary,
    enforce_capabilities,
    inspect_capabilities,
    reject_fallback,
)
from quant_cast.core.config import AppConfig, load_config


def _cfg(**runtime):
    return AppConfig({
        "paths": {"runs": "data/runs", "output": "data/output"},
        "llm": {"provider": "auto", "api_key": "", "base_url": "http://fake",
                "model": "fake-model"},
        "image": {"provider": "mock"},
        "avatar": {"provider": "mock"},
        "tts": {"provider": "edge_tts"},
        "video": {"renderer": "ffmpeg_card", "width": 1080, "height": 1920,
                  "max_duration_sec": 90},
        "subtitle": {"max_chars_per_line": 14},
        "qc": {"sensitive_words": ["稳赚"], "require_disclaimer": True,
               "disclaimer_text": "内容仅供学习交流"},
        "profile_data": {"script": {"max_narration_chars": 280, "hook_hint": "前 3 秒钩子"},
                         "scene_types": ["hook_text"], "qc_rules": ["sensitive_words"]},
        "style_data": {},
        "runtime": {"strict": False, "context_signal": True, "journal": True, **runtime},
    }, "quant_sci")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("QUANT_CAST_STRICT", raising=False)


def _by_name(cfg, name):
    return next(s for s in inspect_capabilities(cfg) if s.name == name)


def test_detects_silent_llm_degradation():
    cfg = _cfg()
    llm = _by_name(cfg, "llm")
    assert llm.mode == "mock"
    assert llm.degraded is True
    assert llm.available is False
    assert "LLM_API_KEY" in llm.remediation


def test_explicit_mock_is_not_degraded():
    cfg = _cfg()
    assert _by_name(cfg, "image").mode == "mock"
    assert _by_name(cfg, "image").degraded is False
    assert _by_name(cfg, "image").available is True


def test_real_provider_with_key_is_ready():
    cfg = _cfg()
    cfg.raw["llm"]["api_key"] = "sk-test"
    assert _by_name(cfg, "llm").mode == "real"
    assert _by_name(cfg, "llm").degraded is False


def test_non_strict_never_blocks():
    cfg = _cfg()
    problems = enforce_capabilities(cfg)
    assert any(p.name == "llm" for p in problems)
    assert cfg.strict is False


def test_strict_fails_closed():
    cfg = _cfg(strict=True)
    with pytest.raises(CapabilityUnavailable) as exc:
        enforce_capabilities(cfg)
    assert any(p.name == "llm" for p in exc.value.problems)
    assert "LLM_API_KEY" in str(exc.value)


def test_env_overrides_config(monkeypatch):
    cfg = _cfg(strict=False)
    assert cfg.strict is False
    monkeypatch.setenv("QUANT_CAST_STRICT", "1")
    assert cfg.strict is True
    with pytest.raises(CapabilityUnavailable):
        enforce_capabilities(cfg)


def test_strict_scope_can_narrow_checks():
    cfg = _cfg(strict=True, strict_capabilities=["image"])
    assert enforce_capabilities(cfg) == []       # llm 降级但不在检查范围


def test_explicit_mock_passes_strict_scope():
    cfg = _cfg(strict=True, strict_capabilities=["llm"])
    cfg.raw["llm"]["provider"] = "mock"
    assert enforce_capabilities(cfg) == []


def test_reject_fallback_only_in_strict():
    cfg = _cfg()
    reject_fallback(cfg, "llm", RuntimeError("timeout"))      # 非 strict：不抛
    cfg.runtime["strict"] = True
    with pytest.raises(CapabilityFailure) as exc:
        reject_fallback(cfg, "llm", RuntimeError("timeout"))
    assert exc.value.capability == "llm"
    assert "timeout" in str(exc.value)


def test_summary_shape_and_counts():
    summary = capability_summary(_cfg())
    assert summary["strict"] is False
    assert set(summary["counts"]) == {"total", "real", "mock", "unavailable", "degraded"}
    assert summary["counts"]["total"] == len(summary["capabilities"])
    assert all({"name", "mode", "degraded", "reason", "available"} <= set(c)
               for c in summary["capabilities"])


def test_base_yaml_runtime_defaults_are_backward_compatible():
    cfg = load_config("quant_sci")
    assert cfg.strict is False
    assert cfg.journal_enabled is True
    assert cfg.context_signal_enabled is True
    assert cfg.signal_enforce is False
    assert cfg.signal_block == ""
