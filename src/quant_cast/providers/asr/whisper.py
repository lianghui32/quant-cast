"""faster-whisper ASR 封装：懒加载模型（首次运行自动下载，缓存后离线可用）。

模型下载默认走 hf-mirror.com（国内网络直连 huggingface.co 常超时）；
可用配置 tts.asr_endpoint 覆盖，置空字符串则回退官方端点。
"""
from __future__ import annotations

import os
from pathlib import Path

from .base import ASRProvider
from ...providers.tts.base import SubtitleCue


class WhisperASR(ASRProvider):
    name = "whisper"

    def __init__(self, model_size: str = "base", language: str = "zh",
                 endpoint: str = "https://hf-mirror.com"):
        self.model_size = model_size
        self.language = language
        # whisper 对中文常输出繁体；提示词偏置简体，保证与 TTS 词级 cue 可按文本对齐
        self.initial_prompt = "以下是普通话的句子。"
        self.endpoint = endpoint
        self._model = None                       # 懒加载：避免 import 即下载

    def _ensure_model(self):
        if self._model is None:
            # HF 端点必须在首次 import huggingface_hub 之前生效（其常量在导入时读取）
            if self.endpoint and "HF_ENDPOINT" not in os.environ:
                os.environ.setdefault("HF_ENDPOINT", self.endpoint)
            from faster_whisper import WhisperModel   # 未安装 → ImportError 由调用方处理
            self._model = WhisperModel(self.model_size, device="cpu",
                                       compute_type="int8")
        return self._model

    def transcribe(self, audio_path: Path) -> list[SubtitleCue]:
        model = self._ensure_model()
        segments, _info = model.transcribe(str(audio_path), word_timestamps=True,
                                           language=self.language,
                                           initial_prompt=self.initial_prompt)
        cues: list[SubtitleCue] = []
        for seg in segments:
            for w in seg.words or []:
                if w.end > w.start and w.word.strip():
                    cues.append(SubtitleCue(start=w.start, end=w.end, text=w.word))
        return cues
