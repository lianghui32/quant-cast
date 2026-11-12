"""Edge-TTS：微软免费在线语音，自带 WordBoundary 词级时间戳（省去 ASR 对齐）。"""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

import edge_tts

from ...core.media import ffprobe_duration
from .base import SubtitleCue, SynthesisResult, TTSProvider

# SubMaker 输出的 SRT 时间格式：HH:MM:SS,mmm
_SRT_TIME = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)")


def _srt_time_to_sec(h: str, m: str, s: str, ms: str) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0


def parse_srt(content: str) -> list[SubtitleCue]:
    cues: list[SubtitleCue] = []
    for block in re.split(r"\n\s*\n", content.strip()):
        lines = [l for l in block.strip().splitlines() if l.strip()]
        if len(lines) < 2:
            continue
        time_line = lines[1] if "-->" in lines[1] else lines[0]
        if "-->" not in time_line:
            continue
        left, right = time_line.split("-->")
        t1 = _SRT_TIME.search(left)
        t2 = _SRT_TIME.search(right)
        if not t1 or not t2:
            continue
        text = " ".join(l.strip() for l in lines[2:] if l.strip()) or lines[-1].strip()
        cues.append(SubtitleCue(
            start=_srt_time_to_sec(*t1.groups()),
            end=_srt_time_to_sec(*t2.groups()),
            text=text,
        ))
    return cues


class EdgeTTS(TTSProvider):
    name = "edge_tts"

    def __init__(self, voice: str = "zh-CN-YunxiNeural", rate: str = "+0%",
                 volume: str = "+0%", pitch: str = "+0Hz"):
        self.voice = voice
        self.rate = rate
        self.volume = volume
        self.pitch = pitch

    def synthesize(self, text: str, out_path: Path, voice: str | None = None) -> SynthesisResult:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        cues = asyncio.run(self._run(text, out_path, voice or self.voice))
        duration = ffprobe_duration(out_path)
        return SynthesisResult(audio_path=str(out_path), duration=duration, cues=cues)

    async def _run(self, text: str, out_path: Path, voice: str) -> list[SubtitleCue]:
        # 显式请求 WordBoundary（edge-tts 7.x 默认 SentenceBoundary，SubMaker 会收空）
        communicate = edge_tts.Communicate(text, voice, rate=self.rate,
                                           volume=self.volume, pitch=self.pitch,
                                           boundary="WordBoundary")
        cues: list[SubtitleCue] = []
        with open(out_path, "wb") as f:
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    f.write(chunk["data"])
                elif chunk["type"] in ("WordBoundary", "SentenceBoundary"):
                    offset = _to_seconds(chunk.get("offset", 0))
                    duration = _to_seconds(chunk.get("duration", 0))
                    if duration > 0:
                        cues.append(SubtitleCue(start=offset, end=offset + duration,
                                                text=chunk.get("text", "")))
        return cues


def _to_seconds(value) -> float:
    """兼容 edge-tts 不同版本：timedelta 或 100ns tick 整数。"""
    if hasattr(value, "total_seconds"):
        return value.total_seconds()
    return float(value) / 10_000_000
