"""Mock 图像 Provider：无 key / 无 GPU 时生成中性视觉占位图，让流水线离线可跑。

占位图刻意保持「无文字、无假数据」：只做深色渐变 + 点阵 + 柔光几何，
避免把 prompt 或「去配置 provider」这类调试信息烧进成片。
真实配图请配 image.provider=dashscope（DASHSCOPE_API_KEY）或本地 comfyui。
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from .base import ImageProvider


class MockImage(ImageProvider):
    name = "mock"

    def generate(self, prompt: str, out_path: Path,
                 size: tuple[int, int] = (1080, 1920),
                 negative_prompt: str = "") -> Path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        w, h = size
        img = Image.new("RGB", size, (14, 21, 36))
        draw = ImageDraw.Draw(img)

        # 竖向渐变（上浅下深），与卡片主题同色系
        top, bottom = (22, 31, 51), (9, 13, 23)
        for y in range(h):
            t = y / max(h - 1, 1)
            draw.line([(0, y), (w, y)],
                      fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)))

        # 细点阵
        for x in range(36, w, 48):
            for y in range(36, h, 48):
                draw.point((x, y), fill=(30, 41, 62))

        # 柔光椭圆
        glow = Image.new("RGBA", size, (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow)
        gd.ellipse([int(w * 0.06), int(h * 0.16), int(w * 0.94), int(h * 0.58)],
                   fill=(77, 163, 255, 42))
        glow = glow.filter(ImageFilter.GaussianBlur(140))
        img = Image.alpha_composite(img.convert("RGBA"), glow)

        # 抽象几何：三层描边圆角矩形 + 一条强调色横条（不表达任何数值）
        draw = ImageDraw.Draw(img)
        cx, cy = w // 2, int(h * 0.40)
        for i, (bw, bh) in enumerate(((520, 340), (400, 250), (280, 160))):
            alpha = 90 - i * 22
            draw.rounded_rectangle([cx - bw // 2, cy - bh // 2, cx + bw // 2, cy + bh // 2],
                                   radius=28, outline=(120, 185, 255, alpha), width=3)
        draw.rounded_rectangle([cx - 90, cy + 150, cx + 90, cy + 158], radius=4,
                               fill=(255, 226, 122, 200))

        img.convert("RGB").save(out_path)
        return out_path
