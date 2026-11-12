"""ASR provider 工厂：faster-whisper 未安装时抛 ImportError（调用方 fail-soft 处理）。"""
from __future__ import annotations

from importlib import util


def create_asr(cfg: dict):
    """按配置构造 ASR provider（cfg 为 tts 节：asr_model 指定模型尺寸）。"""
    if util.find_spec("faster_whisper") is None:
        raise ImportError("faster-whisper 未安装：uv sync --extra asr")
    from .whisper import WhisperASR
    return WhisperASR(model_size=str(cfg.get("asr_model", "base")),
                      endpoint=str(cfg.get("asr_endpoint") or ""))
