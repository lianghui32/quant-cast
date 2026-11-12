from .base import TTSProvider, SynthesisResult, SubtitleCue
from .edge_tts import EdgeTTS

__all__ = ["TTSProvider", "SynthesisResult", "SubtitleCue", "EdgeTTS", "create_tts"]


def create_tts(cfg: dict) -> TTSProvider:
    return EdgeTTS(voice=cfg.get("voice", "zh-CN-YunxiNeural"), rate=cfg.get("rate", "+0%"),
                   volume=cfg.get("volume", "+0%"), pitch=cfg.get("pitch", "+0Hz"))
