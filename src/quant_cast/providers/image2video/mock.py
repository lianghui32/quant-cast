"""Mock 图生视频：对静态图做缓慢推近，产出真实可播的 mp4（无外部依赖）。"""
from __future__ import annotations

from pathlib import Path

from .base import I2VProvider


class MockI2V(I2VProvider):
    name = "mock"

    def generate(self, image_path: Path, prompt: str, out_path: Path,
                 duration: float = 2.0) -> Path:
        from ...core.media import ffmpeg

        out_path.parent.mkdir(parents=True, exist_ok=True)
        fps = 30
        frames = max(int(duration * fps), 1)
        # zoompan 由单帧生成整段缓推（与 s6 Ken Burns 同款机制），保持素材原始分辨率
        ffmpeg(["-i", str(image_path),
                "-vf", f"zoompan=z='min(zoom+0.0010,1.15)':d={frames}:fps={fps}",
                "-frames:v", str(frames),
                "-c:v", "libx264", "-pix_fmt", "yuv420p", out_path.name],
               cwd=out_path.parent)
        return out_path
