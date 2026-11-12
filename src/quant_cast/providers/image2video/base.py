"""图生视频抽象基类。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path


class I2VProvider(ABC):
    """把静态配图生成为动态镜头的 provider 契约。"""

    name = "image2video"

    @abstractmethod
    def generate(self, image_path: Path, prompt: str, out_path: Path,
                 duration: float = 2.0) -> Path:
        """把 image_path 的静态图生成为约 duration 秒的视频，返回产物路径。

        产物规格由各 provider 自定（s6 会统一 scale/pad 到目标分辨率）。
        失败抛异常，由调用方按能力门控处理。
        """
