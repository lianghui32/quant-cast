"""图像 Provider 抽象基类。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path


class ImageProvider(ABC):
    name = "image"

    @abstractmethod
    def generate(self, prompt: str, out_path: Path,
                 size: tuple[int, int] = (1080, 1920),
                 negative_prompt: str = "") -> Path:
        """根据提示词生成一张图，落盘到 out_path 并返回路径。

        negative_prompt：负面提示词（SD/ComfyUI 生效；不支持的 provider 忽略）。
        """
