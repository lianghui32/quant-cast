"""Mock 图像 Provider：无 key / 无 GPU 时生成占位图，让流水线离线可跑。"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .base import ImageProvider


class MockImage(ImageProvider):
    name = "mock"

    def generate(self, prompt: str, out_path: Path,
                 size: tuple[int, int] = (1080, 1920),
                 negative_prompt: str = "") -> Path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        img = Image.new("RGB", size, (30, 34, 48))
        draw = ImageDraw.Draw(img)
        font = None
        for fp in ("C:/Windows/Fonts/msyh.ttc", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
            try:
                font = ImageFont.truetype(fp, 36)
                break
            except Exception:
                continue
        draw.rectangle([40, size[1] // 2 - 90, size[0] - 40, size[1] // 2 + 90],
                       outline=(77, 163, 255), width=4)
        if font:
            import textwrap
            lines = textwrap.wrap(prompt, 14)[:4]
            y = size[1] // 2 - 70
            for line in lines:
                draw.text((60, y), line, font=font, fill=(232, 238, 247))
                y += 52
        draw.text((40, size[1] - 80), "[MockImage] 占位配图 · 配置真实 provider 后替换",
                  font=font, fill=(154, 167, 188))
        img.save(out_path)
        return out_path
