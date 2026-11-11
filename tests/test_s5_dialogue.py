"""s5 多音色配音测试：纯对话镜头逐句换音色、cue 说话人前缀、场景级 voice_id 直传与分配。"""
import pytest
from pathlib import Path
from types import SimpleNamespace

from quant_cast.core.config import AppConfig, load_config
from quant_cast.core.pipeline import Context
from quant_cast.core.schemas import (Scene, SceneType, SceneVisual, Storyboard,
                                     TaskState)
from quant_cast.providers.tts.base import SubtitleCue, SynthesisResult
from quant_cast.stages import s5_tts_subtitle
from quant_cast.stages.s2_script_storyboard import _build_scenes, resolve_voices


class FakeTTS:
    """合成桩：记录 (text, voice, 文件名)，返回文本长度驱动的时长与单条 cue。"""

    def __init__(self):
        self.calls = []

    def synthesize(self, text, out_path, voice=None):
        self.calls.append((text, voice, Path(out_path).name))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"fake")          # 非真实音频 → s5 探测失败走累计时长
        dur = max(0.5, len(text) * 0.1)
        return SynthesisResult(audio_path=str(out_path), duration=dur,
                               cues=[SubtitleCue(start=0.0, end=dur, text=text)])


def _ctx(tmp: Path, profile_extra: dict) -> Context:
    cfg = AppConfig({
        "paths": {"runs": "data/runs", "output": "data/output"},
        "tts": {"provider": "edge_tts"},
        "subtitle": {"max_chars_per_line": 14},
        "video": {"renderer": "ffmpeg_card"},
        "profile_data": {"voices": {"narrator": "v-narr", "hr": "v-hr", "mom": "v-mom"},
                         **profile_extra},
        "style_data": {}, "runtime": {"strict": False},
    }, "creator_story")
    sb = Storyboard(title="t", scenes=[
        Scene(id=1, type=SceneType.CHAT_DIALOGUE,      # narration 空 → 对话分音
              visual=SceneVisual(messages=[
                  {"speaker": "HR", "text": "你的期望薪资是多少？", "side": "left"},
                  {"speaker": "我", "text": "随缘，但我可以学。", "side": "right"}])),
        Scene(id=2, type=SceneType.TEXT_CARD, narration="那天HR给了我offer。"),
        Scene(id=3, type=SceneType.CHAT_DIALOGUE, narration="带旁白的对话镜头",  # 有旁白 → 不分音
              visual=SceneVisual(messages=[{"speaker": "HR", "text": "明天入职", "side": "left"}])),
    ])
    (tmp / "storyboard.json").write_text(sb.model_dump_json(), encoding="utf-8")
    return Context(config=cfg, task_dir=tmp,
                   state=TaskState(task_id="t", profile="creator_story"),
                   logger=SimpleNamespace(info=lambda *a, **k: None,
                                          warning=lambda *a, **k: None))


def test_dialogue_scene_multi_voice(monkeypatch, tmp_path):
    """纯对话镜头：逐句换音色 + 说话人前缀 + 未映射 speaker 回退 narrator。"""
    fake = FakeTTS()
    concat_calls = []
    monkeypatch.setattr(s5_tts_subtitle, "create_tts", lambda cfg: fake)
    monkeypatch.setattr(s5_tts_subtitle, "ffmpeg_concat",
                        lambda lst, out: concat_calls.append((lst.name, out.name)))

    ctx = _ctx(tmp_path, {"voice_speakers": {"HR": "hr", "我": "narrator", "老板": "mom"}})
    s5_tts_subtitle.run(ctx)
    sb = Storyboard.model_validate_json((tmp_path / "storyboard.json").read_text(encoding="utf-8"))

    # 场景1：两条消息 → 两次合成，音色按映射（HR→v-hr，我→v-narr）
    d1 = [c for c in fake.calls if c[2].startswith("seg_")]
    assert [c[1] for c in d1] == ["v-hr", "v-narr"]
    assert concat_calls, "两段对话应触发段间拼接"
    # 场景1 时长 = 累计（真实文件缺失，探测失败回退口径）
    assert sb.scenes[0].audio_duration == pytest.approx(1.0 + 0.9)
    # 场景2/3：单音色旁白（有旁白的对话镜头不分音——旁白是唯一事实）
    assert fake.calls[-1][1] == "v-narr" and fake.calls[-1][2] == "scene_03.mp3"
    # SRT：对话 cue 带说话人前缀，旁白 cue 不带
    srt = (tmp_path / "final.srt").read_text(encoding="utf-8")
    assert "HR：你的期望薪资是多少？" in srt
    assert "我：随缘，但我可以学。" in srt
    assert "那天HR给了我offer。" in srt


def test_dialogue_unmapped_speaker_falls_back_to_narrator(monkeypatch, tmp_path):
    """未映射 speaker（如「老板」未在映射里）→ narrator 兜底，流水线不断。"""
    fake = FakeTTS()
    monkeypatch.setattr(s5_tts_subtitle, "create_tts", lambda cfg: fake)
    monkeypatch.setattr(s5_tts_subtitle, "ffmpeg_concat", lambda lst, out: None)
    ctx = _ctx(tmp_path, {"voice_speakers": {"HR": "hr"}})   # 先建 ctx 再覆盖分镜数据
    sb = Storyboard(title="t", scenes=[
        Scene(id=1, type=SceneType.CHAT_DIALOGUE,
              visual=SceneVisual(messages=[
                  {"speaker": "老板", "text": "这个季度KPI不够。", "side": "left"}])),
    ])
    (tmp_path / "storyboard.json").write_text(sb.model_dump_json(), encoding="utf-8")
    s5_tts_subtitle.run(ctx)
    assert fake.calls[0][1] == "v-narr"


def test_no_speaker_map_keeps_single_voice(monkeypatch, tmp_path):
    """Profile 未启用 voice_speakers → 行为与旧版完全一致（messages 不触发分音）。"""
    fake = FakeTTS()
    monkeypatch.setattr(s5_tts_subtitle, "create_tts", lambda cfg: fake)
    ctx = _ctx(tmp_path, {})                    # 无 voice_speakers
    sb_obj = Storyboard(title="t", scenes=[
        Scene(id=1, type=SceneType.CHAT_DIALOGUE,
              visual=SceneVisual(messages=[{"speaker": "HR", "text": "hi", "side": "left"}])),
    ])
    (tmp_path / "storyboard.json").write_text(sb_obj.model_dump_json(), encoding="utf-8")
    s5_tts_subtitle.run(ctx)
    # narration 空且无分音 → 静默占位（旧行为），不发生任何合成
    assert fake.calls == []
    sb = Storyboard.model_validate_json((tmp_path / "storyboard.json").read_text(encoding="utf-8"))
    assert sb.scenes[0].audio_duration == sb.scenes[0].duration_hint


def test_build_scenes_voice_id_passthrough():
    """LLM 分镜 JSON 的 voice_id 直传；缺省/空值回退 narrator。"""
    sb = _build_scenes({"scenes": [
        {"type": "chat_dialogue", "voice_id": "hr",
         "visual": {"messages": [{"speaker": "HR", "text": "hi", "side": "left"}]}},
        {"type": "text_card"},
        {"type": "quote_card", "voice_id": ""},
    ]}, "t")
    assert [s.voice_id for s in sb.scenes] == ["hr", "narrator", "narrator"]


def test_resolve_voices_by_scene_type():
    """场景级音色分配：LLM 显式指定优先；映射缺省不动任何镜头。"""
    sb = Storyboard(title="t", scenes=[
        Scene(id=1, type=SceneType.QUOTE_CARD),                  # narrator → mom
        Scene(id=2, type=SceneType.QUOTE_CARD, voice_id="hr"),   # LLM 显式 → 保留
        Scene(id=3, type=SceneType.TEXT_CARD),                   # 未声明 → narrator
    ])
    resolve_voices(sb, {"quote_card": "mom"})
    assert [s.voice_id for s in sb.scenes] == ["mom", "hr", "narrator"]
    sb2 = Storyboard(title="t", scenes=[Scene(id=1, type=SceneType.QUOTE_CARD)])
    resolve_voices(sb2, {})
    assert sb2.scenes[0].voice_id == "narrator"


def test_profile_voice_config_consistency():
    """creator_story 的 voice_speakers / voice_by_scene_type 引用的音色必须已定义。"""
    cfg = load_config("creator_story")
    voices = cfg.profile["voices"]
    for vid in (cfg.profile.get("voice_speakers") or {}).values():
        assert vid in voices, f"voice_speakers 引用未定义音色 {vid}"
    for vid in (cfg.profile.get("voice_by_scene_type") or {}).values():
        assert vid in voices, f"voice_by_scene_type 引用未定义音色 {vid}"
