"""TTS 抽象基类。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from pydantic import BaseModel


class SubtitleCue(BaseModel):
    """词/句级字幕 cue，时间相对于本段音频起点（秒）。"""
    start: float
    end: float
    text: str


class SynthesisResult(BaseModel):
    audio_path: str
    duration: float
    cues: list[SubtitleCue]


class TTSProvider(ABC):
    name: str = "base"

    @abstractmethod
    def synthesize(self, text: str, out_path: Path, voice: str | None = None) -> SynthesisResult:
        """合成音频并返回时长与词级字幕 cue。"""
