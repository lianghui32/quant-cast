import pytest

"""ASR 字幕校准测试：漂移校正数学、阈值内不动、失败跳过、能力门控。"""
from pathlib import Path
from types import SimpleNamespace

from quant_cast.core.capabilities import capability_summary
from quant_cast.core.config import AppConfig
from quant_cast.core.schemas import Scene, SceneType, Storyboard
from quant_cast.providers.tts.base import SubtitleCue, SynthesisResult
from quant_cast.stages import s5_tts_subtitle


def _cues(*times: tuple[float, float, str]) -> list[SubtitleCue]:
    return [SubtitleCue(start=s, end=e, text=t) for s, e, t in times]


def test_calibrate_shifts_beyond_threshold():
    """漂移超阈值 → 整段平移；负漂移同样生效。"""
    cues = _cues((0.5, 0.8, "动量"), (0.9, 1.2, "因子"))
    asr = _cues((1.4, 1.7, "动量"), (1.8, 2.1, "因子"))
    shifted, drift = s5_tts_subtitle._calibrate_cues(cues, asr, 0.2)
    assert drift == pytest.approx(0.9)
    assert shifted[0].start == pytest.approx(1.4)

    asr_early = _cues((0.1, 0.4, "动量"), (0.5, 0.8, "因子"))
    shifted, drift = s5_tts_subtitle._calibrate_cues(cues, asr_early, 0.2)
    assert drift == pytest.approx(-0.4)
    assert shifted[0].start == pytest.approx(0.1)


def test_calibrate_within_threshold_untouched():
    """漂移在阈值内 → 不平移（避免抖动）。"""
    cues = _cues((0.5, 0.8, "动量"), (0.9, 1.2, "因子"))
    asr = _cues((0.55, 0.85, "动量"), (0.95, 1.25, "因子"))
    shifted, drift = s5_tts_subtitle._calibrate_cues(cues, asr, 0.2)
    assert drift == 0.0 and shifted == cues


def test_calibrate_text_mismatch_falls_back_to_timing():
    """文本完全对不上（繁简/分词差异）→ 首 cue 时间差兜底（语言无关，不阻断校准）。"""
    cues = _cues((0.5, 0.8, "动量"), (0.9, 1.2, "因子"))
    asr = _cues((1.5, 1.8, "完全不同"), (1.9, 2.2, "词汇"))
    shifted, drift = s5_tts_subtitle._calibrate_cues(cues, asr, 0.2)
    assert drift == pytest.approx(1.0)                      # 首 cue 起点差
    assert shifted[0].start == pytest.approx(1.5)

    asr_prefix = _cues((1.3, 1.6, "动量因子"), (1.7, 2.0, "延续"))
    shifted, drift = s5_tts_subtitle._calibrate_cues(cues, asr_prefix, 0.2)
    assert drift == pytest.approx(0.8)                      # 首词前缀「动量」命中


def test_calibrate_empty_inputs():
    assert s5_tts_subtitle._calibrate_cues([], [], 0.2) == ([], 0.0)
    cues = _cues((0.5, 0.8, "动量"))
    assert s5_tts_subtitle._calibrate_cues(cues, [], 0.2) == (cues, 0.0)


class FakeTTS:
    def __init__(self):
        self.calls = []

    def synthesize(self, text, out_path, voice=None):
        self.calls.append(text)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"fake")
        return SynthesisResult(audio_path=str(out_path), duration=2.0,
                               cues=_cues((0.0, 0.9, "原始"), (1.0, 1.9, "口播")))


def test_s5_calibration_integration(monkeypatch, tmp_path):
    """开启校准：FakeASR 判定漂移 → SRT 时间轴平移；校准异常 → 回退 TTS 时间戳。"""
    from types import SimpleNamespace

    from quant_cast.core.config import AppConfig
    from quant_cast.core.pipeline import Context
    from quant_cast.core.schemas import TaskState

    class FakeTTS:
        def synthesize(self, text, out_path, voice=None):
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(b"fake")
            return SynthesisResult(audio_path=str(out_path), duration=2.0,
                                   cues=_cues((0.0, 0.9, "原始"), (1.0, 1.9, "口播")))

    class FakeASR:
        def transcribe(self, audio_path):
            return _cues((0.9, 1.8, "原始"), (1.9, 2.8, "口播"))     # 判定 +0.9s 漂移

    sb = Storyboard(title="t", scenes=[
        Scene(id=1, type=SceneType.TEXT_CARD, narration="原始口播。")])
    (tmp_path / "storyboard.json").write_text(sb.model_dump_json(), encoding="utf-8")

    cfg = AppConfig({
        "paths": {}, "tts": {"provider": "edge_tts", "asr_calibration": True,
                             "asr_drift_threshold": 0.2},
        "subtitle": {"max_chars_per_line": 14},
        "video": {"renderer": "ffmpeg_card"},
        "profile_data": {"voices": {"narrator": "v-narr"}}, "style_data": {},
        "runtime": {"strict": False},
    }, "quant_sci")
    ctx = Context(config=cfg, task_dir=tmp_path,
                  state=TaskState(task_id="t", profile="quant_sci"),
                  logger=SimpleNamespace(info=lambda *a, **k: None,
                                         warning=lambda *a, **k: None))
    monkeypatch.setattr(s5_tts_subtitle, "create_tts", lambda cfg: FakeTTS())
    monkeypatch.setattr(s5_tts_subtitle, "create_asr", lambda cfg: FakeASR())
    s5_tts_subtitle.run(ctx)

    srt = (tmp_path / "final.srt").read_text(encoding="utf-8")
    assert "00:00:00,900 -->" in srt          # TTS 0.0 + 漂移 0.9


def test_s5_calibration_failure_falls_back(monkeypatch, tmp_path):
    """校准器抛异常 → 警告并回退 TTS 原生时间戳（成片不中断）。"""
    from types import SimpleNamespace

    from quant_cast.core.config import AppConfig
    from quant_cast.core.pipeline import Context
    from quant_cast.core.schemas import TaskState

    class FakeTTS:
        def synthesize(self, text, out_path, voice=None):
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(b"fake")
            return SynthesisResult(audio_path=str(out_path), duration=2.0,
                                   cues=_cues((0.0, 0.9, "原始"), (1.0, 1.9, "口播")))

    class BrokenASR:
        def transcribe(self, audio_path):
            raise RuntimeError("模型不可用")

    sb = Storyboard(title="t", scenes=[
        Scene(id=1, type=SceneType.TEXT_CARD, narration="原始口播。")])
    (tmp_path / "storyboard.json").write_text(sb.model_dump_json(), encoding="utf-8")
    cfg = AppConfig({
        "paths": {}, "tts": {"provider": "edge_tts", "asr_calibration": True},
        "subtitle": {"max_chars_per_line": 14},
        "video": {"renderer": "ffmpeg_card"},
        "profile_data": {"voices": {"narrator": "v-narr"}}, "style_data": {},
        "runtime": {"strict": False},
    }, "quant_sci")
    ctx = Context(config=cfg, task_dir=tmp_path,
                  state=TaskState(task_id="t", profile="quant_sci"),
                  logger=SimpleNamespace(info=lambda *a, **k: None,
                                         warning=lambda *a, **k: None))
    monkeypatch.setattr(s5_tts_subtitle, "create_tts", lambda cfg: FakeTTS())
    monkeypatch.setattr(s5_tts_subtitle, "create_asr", lambda cfg: BrokenASR())
    s5_tts_subtitle.run(ctx)
    srt = (tmp_path / "final.srt").read_text(encoding="utf-8")
    assert "00:00:00,000 -->" in srt          # 未平移


def test_capability_asr_gate(monkeypatch):
    """asr_calibration 开启 → 出现 asr 条目；探测口径用 _importable（固定注入，
    不受本机 user-site 残留包干扰）。"""
    import quant_cast.core.capabilities as caps

    cfg = AppConfig({
        "paths": {}, "video": {"renderer": "ffmpeg_card"},
        "tts": {"provider": "edge_tts", "asr_calibration": True},
        "llm": {"provider": "auto", "api_key": ""}, "image": {"provider": "mock"},
        "avatar": {"provider": "mock"}, "profile_data": {}, "style_data": {},
        "runtime": {"strict": False},
    }, "quant_sci")

    monkeypatch.setattr(caps, "_importable", lambda name: False)
    summary = capability_summary(cfg)
    asr = next(c for c in summary["capabilities"] if c["name"] == "asr")
    assert asr["mode"] == "unavailable" and "uv sync --extra asr" in asr["remediation"]

    monkeypatch.setattr(caps, "_importable", lambda name: True)
    summary = capability_summary(cfg)
    asr = next(c for c in summary["capabilities"] if c["name"] == "asr")
    assert asr["mode"] == "real" and asr["degraded"] is False

    cfg.raw["tts"]["asr_calibration"] = False
    summary = capability_summary(cfg)
    assert not any(c["name"] == "asr" for c in summary["capabilities"])
