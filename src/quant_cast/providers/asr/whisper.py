"""faster-whisper ASR 封装：懒加载模型（首次运行自动下载，缓存后离线可用）。"""
from __future__ import annotations

from pathlib import Path

from .base import ASRProvider
from ...providers.tts.base import SubtitleCue


class WhisperASR(ASRProvider):
    name = "whisper"

    def __init__(self, model_size: str = "base", language: str = "zh"):
        self.model_size = model_size
        self.language = language
        self._model = None                       # 懒加载：避免 import 即下载

    def _ensure_model(self):
        if self._model is None:
            from faster_whisper import WhisperModel   # 未安装 → ImportError 由调用方处理
            self._model = WhisperModel(self.model_size, device="cpu",
                                       compute_type="int8")
        return self._model

    def transcribe(self, audio_path: Path) -> list[SubtitleCue]:
        model = self._ensure_model()
        segments, _info = model.transcribe(str(audio_path), word_timestamps=True,
                                           language=self.language)
        cues: list[SubtitleCue] = []
        for seg in segments:
            for w in seg.words or []:
                if w.end > w.start and w.word.strip():
                    cues.append(SubtitleCue(start=w.start, end=w.end, text=w.word))
        return cues
