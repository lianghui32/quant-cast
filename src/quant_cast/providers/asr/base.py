"""ASR 转写抽象基类。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from ...providers.tts.base import SubtitleCue


class ASRProvider(ABC):
    """语音转写 provider 契约（返回词级时间戳，时间相对音频起点）。"""

    name = "asr"

    @abstractmethod
    def transcribe(self, audio_path: Path) -> list[SubtitleCue]:
        """转写音频为词级 cue 列表（按时间升序）。"""
