"""数字人口播 Provider 抽象基类。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path


class AvatarProvider(ABC):
    name = "avatar"

    @abstractmethod
    def generate(self, script: str, out_path: Path,
                 avatar_id: str | None = None, voice_id: str | None = None) -> Path:
        """由口播脚本生成数字人出镜视频，落盘到 out_path 并返回路径。"""
