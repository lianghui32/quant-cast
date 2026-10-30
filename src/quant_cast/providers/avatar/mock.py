"""Mock 数字人 Provider：用 FFmpeg 生成占位视频，离线可跑通链路。"""
from __future__ import annotations

from pathlib import Path

from ...core.media import ffmpeg
from .base import AvatarProvider


class MockAvatar(AvatarProvider):
    name = "mock"

    def generate(self, script: str, out_path: Path,
                 avatar_id: str | None = None, voice_id: str | None = None) -> Path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        duration = max(2, min(30, len(script) // 6))
        ffmpeg(["-f", "lavfi", "-i", "color=c=0x1A2333:s=1080x1920:d=2",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-t", str(duration),
                str(out_path)])
        return out_path
