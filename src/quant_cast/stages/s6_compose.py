"""s6 视频合成：Pillow 渲染场景卡片 → FFmpeg 逐场景合成 → 拼接 → 烧录字幕 → 响度归一。

默认渲染器为 ffmpeg_card（纯 Python + FFmpeg，轻薄本可跑）；
Remotion 渲染器为 Phase 2 的可替换实现，scene 契约不变。
"""
from __future__ import annotations

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from PIL import Image, ImageDraw, ImageFont

from ..core.config import PROJECT_ROOT
from ..core.media import ffmpeg, ffprobe_duration, has_ffmpeg_filter
from ..core.pipeline import Context
from ..core.schemas import ALLOWED_TRANSITIONS, FILTER_PRESETS, Scene, SceneType, Storyboard

_plt_rcparams_done = False


# ---------------- 卡片渲染 ----------------

class CardRenderer:
    def __init__(self, style: dict, width: int, height: int, corner_badge: str = ""):
        self.style = style
        self.w, self.h = width, height
        self.corner_badge = corner_badge   # 合规角标（如「内容含演绎成分，仅供娱乐」）
        c = style["colors"]
        self.colors = {k: v for k, v in c.items()}
        fonts = style["fonts"]
        layout = style.get("layout", {})
        self.margin = layout.get("margin", 80)
        self.font_title = ImageFont.truetype(fonts["title"], layout.get("title_size", 64))
        self.font_body = ImageFont.truetype(fonts["body"], layout.get("body_size", 40))
        self.font_mono = ImageFont.truetype(fonts["mono"], layout.get("code_size", 34))
        self.font_small = ImageFont.truetype(fonts["body"], 28)
        self.line_spacing = layout.get("line_spacing", 1.5)

    # -- 工具 --
    _NO_LINE_START = "，。：；！？、）】》%…—"  # 避头尾：这些标点不允许出现在行首

    def _wrap(self, text: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
        lines, cur = [], ""
        for ch in text:
            if ch == "\n":
                lines.append(cur)
                cur = ""
                continue
            if font.getlength(cur + ch) > max_width and cur and ch not in self._NO_LINE_START:
                lines.append(cur)
                cur = ch
            else:
                cur += ch
        if cur:
            lines.append(cur)
        return lines

    # -- 等宽字体 CJK 回退（Consolas 等无中文字形，直接画会出豆腐块）--
    _CJK_RANGES = ((0x2E80, 0x9FFF), (0xF900, 0xFAFF), (0xFF00, 0xFFEF))

    @classmethod
    def _is_cjk(cls, ch: str) -> bool:
        return any(lo <= ord(ch) <= hi for lo, hi in cls._CJK_RANGES)

    @classmethod
    def _runs_by_font(cls, text: str) -> list[tuple[bool, str]]:
        """把文本按字符类别切成连续段：[(是否CJK, run)]，供混排逐段选字体。"""
        runs: list[tuple[bool, str]] = []
        for ch in text:
            kind = cls._is_cjk(ch)
            if runs and runs[-1][0] == kind:
                runs[-1] = (kind, runs[-1][1] + ch)
            else:
                runs.append((kind, ch))
        return runs

    @classmethod
    def _mixed_length(cls, text: str, font: ImageFont.FreeTypeFont,
                      cjk_font: ImageFont.FreeTypeFont) -> float:
        """混排文本的实际像素宽度（CJK 段按回退字体计量）。"""
        return sum((cjk_font if is_cjk else font).getlength(run)
                   for is_cjk, run in cls._runs_by_font(text))

    def _cjk_font(self, size: int) -> ImageFont.FreeTypeFont:
        """与等宽字体同号的正文字体，用于 CJK 字符回退。"""
        return ImageFont.truetype(self.style["fonts"]["body"], size)

    def _draw_mixed(self, draw: ImageDraw.ImageDraw, xy: tuple[int, int], text: str,
                    font: ImageFont.FreeTypeFont, fill: str,
                    cjk_font: ImageFont.FreeTypeFont | None = None) -> None:
        """混排绘制：CJK 段用回退字体、其余用原字体，按原字体基线对齐。"""
        cjk = cjk_font or self._cjk_font(font.size)
        x, y_top = xy
        base_y = y_top + font.getmetrics()[0]
        for is_cjk, run in self._runs_by_font(text):
            f = cjk if is_cjk else font
            draw.text((x, base_y), run, font=f, fill=fill, anchor="ls")
            x += f.getlength(run)

    def _new_card(self) -> tuple[Image.Image, ImageDraw.ImageDraw]:
        # 纵向渐变底：background → panel，给纯色底增加纵深（无 panel 色则回退纯色）
        base = Image.new("RGB", (self.w, self.h), self.colors["background"])
        bottom_c = self.colors.get("panel", self.colors["background"])
        if bottom_c != self.colors["background"]:
            grad = Image.linear_gradient("L").resize((self.w, self.h))
            img = Image.composite(Image.new("RGB", (self.w, self.h), bottom_c),
                                  base, grad)
        else:
            img = base
        draw = ImageDraw.Draw(img)
        # 点阵纹理：极低对比，给背景增加质感（layout.dot_texture=false 可关闭）
        if self.style.get("layout", {}).get("dot_texture", True):
            dot = _mix_hex(bottom_c, self.colors["text"], 0.05)
            step, r = 56, 2
            for gy in range(step, self.h - 80, step):
                for gx in range(step, self.w - step + 1, step):
                    draw.ellipse([gx - r, gy - r, gx + r, gy + r], fill=dot)
        # 顶部品牌条：primary 细条贯穿，强化风格识别
        draw.rectangle([0, 0, self.w, 6], fill=self.colors["primary"])
        # 底部进度点：当前镜头 accent 高亮（render 未传进度时不画）
        if self._progress:
            idx, total = self._progress
            gap = 22
            cx = (self.w - (total - 1) * gap) / 2
            inactive = _mix_hex(bottom_c, self.colors["subtext"], 0.45)
            for i in range(total):
                on = i == idx - 1
                rr = 7 if on else 5
                draw.ellipse([cx + i * gap - rr, self.h - 52 - rr,
                              cx + i * gap + rr, self.h - 52 + rr],
                             fill=self.colors["accent"] if on else inactive)
        logo = self.style.get("logo_text", "")
        if logo:
            tw = draw.textlength(logo, font=self.font_small)
            draw.text((self.w - self.margin - tw, self.margin // 2), logo,
                      font=self.font_small, fill=self.colors["subtext"])
        # 合规角标：右上角常驻（logo 已占该行时挂到下一行），带底条保证可读
        if self.corner_badge:
            tw = draw.textlength(self.corner_badge, font=self.font_small)
            bx, by = self.w - self.margin - tw, self.margin // 2
            if logo:
                by += int(self.font_small.size * 1.8)
            draw.rounded_rectangle(
                [bx - 14, by - 6, bx + tw + 14, by + self.font_small.size + 6],
                radius=10, fill=self.colors.get("panel", self.colors["background"]))
            draw.text((bx, by), self.corner_badge, font=self.font_small,
                      fill=self.colors.get("warning", self.colors["subtext"]))
        return img, draw

    def _draw_centered(self, draw: ImageDraw.ImageDraw, lines: list[str],
                       font: ImageFont.FreeTypeFont, fill: str, y_center: int) -> None:
        line_h = int(font.size * self.line_spacing)
        y = y_center - line_h * len(lines) // 2
        for line in lines:
            tw = draw.textlength(line, font=font)
            draw.text(((self.w - tw) / 2, y), line, font=font, fill=fill)
            y += line_h

    # -- 各场景类型 --
    _progress: tuple[int, int] | None = None

    def _apply_overlay(self, card_path: Path, overlay) -> None:
        """把贴纸叠加到已渲染卡片：九宫格定位 + 缩放 + 透明度。

        lottie 类型仅 Remotion 支持（此处静默跳过）；素材缺失 fail-soft，卡片保持原样。
        """
        from PIL import Image

        if overlay.type == "lottie":
            return
        src = Path(overlay.path)
        if not src.is_absolute():
            src = PROJECT_ROOT / src
        if not src.exists():
            return
        card = Image.open(card_path).convert("RGBA")
        sticker = Image.open(src).convert("RGBA")
        sw, sh = max(1, int(sticker.width * overlay.scale)), \
            max(1, int(sticker.height * overlay.scale))
        sticker = sticker.resize((sw, sh))
        if overlay.opacity < 1.0:
            sticker.putalpha(sticker.getchannel("A").point(
                lambda a: int(a * overlay.opacity)))
        m = overlay.margin
        pos = {
            "top-left": (m, m), "top-center": ((card.width - sw) // 2, m),
            "top-right": (card.width - sw - m, m),
            "center-left": (m, (card.height - sh) // 2),
            "center": ((card.width - sw) // 2, (card.height - sh) // 2),
            "center-right": (card.width - sw - m, (card.height - sh) // 2),
            "bottom-left": (m, card.height - sh - m),
            "bottom-center": ((card.width - sw) // 2, card.height - sh - m),
            "bottom-right": (card.width - sw - m, card.height - sh - m),
        }[overlay.position]
        card.alpha_composite(sticker, dest=pos)
        card.convert("RGB").save(card_path)

    def render(self, scene: Scene, out_path: Path,
               progress: tuple[int, int] | None = None) -> None:
        self._progress = progress
        handler = {
            SceneType.HOOK_TEXT: self._hook,
            SceneType.TEXT_CARD: self._text_card,
            SceneType.FORMULA: self._formula,
            SceneType.CODE: self._code,
            SceneType.SUMMARY: self._summary,
            SceneType.DISCLAIMER: self._disclaimer,
            SceneType.PRODUCT_SHOWCASE: self._product_showcase,
            SceneType.PRICE_TAG: self._price_tag,
            SceneType.CTA_END: self._cta_end,
            SceneType.ILLUSTRATION: self._illustration,
            # —— 代码演示（code_demo）——
            SceneType.CODE_OUTPUT: self._code_output,
            SceneType.CHART: self._chart,
            # —— 人设故事（creator_story）——
            SceneType.CHAT_DIALOGUE: self._chat_dialogue,
            SceneType.SYSTEM_ALERT: self._system_alert,
            SceneType.SPLIT_SCREEN: self._split_screen,
            SceneType.QUOTE_CARD: self._quote_card,
            SceneType.STAT_CARD: self._stat_card,
        }[scene.type]
        handler(scene.visual, out_path)
        if scene.visual.overlay:
            self._apply_overlay(out_path, scene.visual.overlay)

    def _hook(self, v, out_path: Path) -> None:
        img, draw = self._new_card()
        lines = self._wrap(v.text, self.font_title, self.w - self.margin * 2 - 80)
        line_h = int(self.font_title.size * self.line_spacing)
        # 首行高亮为 accent 色；整块收入 panel 圆角面板，形成「金句板」
        pad = 48
        panel_h = len(lines) * line_h + pad * 2
        py = (self.h - panel_h) // 2 - 30
        draw.rounded_rectangle([self.margin, py, self.w - self.margin, py + panel_h],
                               radius=32, fill=self.colors["panel"])
        y = py + pad
        for i, line in enumerate(lines):
            tw = draw.textlength(line, font=self.font_title)
            draw.text(((self.w - tw) / 2, y), line, font=self.font_title,
                      fill=self.colors["accent"] if i == 0 else self.colors["text"])
            y += line_h
        draw.rectangle([(self.w - 120) / 2, py + panel_h + 30,
                        (self.w + 120) / 2, py + panel_h + 42],
                       fill=self.colors["primary"])
        img.save(out_path)

    def _text_card(self, v, out_path: Path) -> None:
        img, draw = self._new_card()
        # 标题 + 正文整体垂直居中；正文收入 panel 圆角面板，消除大片空黑
        head_lines = (self._wrap(v.heading, self.font_title, self.w - self.margin * 2)
                      if v.heading else [])
        body_lines = (self._wrap(v.body, self.font_body, self.w - self.margin * 2 - 64)
                      if v.body else [])
        line_h = int(self.font_body.size * self.line_spacing)
        panel_h = len(body_lines) * line_h + 56 if body_lines else 0
        block_h = (len(head_lines) * int(self.font_title.size * self.line_spacing)
                   + (44 if head_lines else 0) + panel_h)
        y = (self.h - block_h) // 2
        for line in head_lines:
            draw.text((self.margin, y), line, font=self.font_title,
                      fill=self.colors["primary"])
            y += int(self.font_title.size * self.line_spacing)
        if head_lines:
            draw.rectangle([self.margin, y - 4, self.margin + 100, y + 4],
                           fill=self.colors["accent"])
            y += 44
        if body_lines:
            draw.rounded_rectangle([self.margin, y, self.w - self.margin, y + panel_h],
                                   radius=24, fill=self.colors["panel"])
            ty = y + 28
            for line in body_lines:
                draw.text((self.margin + 32, ty), line, font=self.font_body,
                          fill=self.colors["text"])
                ty += line_h
        img.save(out_path)

    def _formula(self, v, out_path: Path) -> None:
        img, draw = self._new_card()
        panel_h = self.h // 3
        py = (self.h - panel_h) // 2
        draw.rounded_rectangle([self.margin, py, self.w - self.margin, py + panel_h],
                               radius=30, fill=self.colors["panel"])
        formula_img = self._latex_to_image(v.latex)
        if formula_img:
            scale = min((self.w - self.margin * 3) / formula_img.width,
                        (panel_h - 80) / formula_img.height, 3.0)
            formula_img = formula_img.resize(
                (int(formula_img.width * scale), int(formula_img.height * scale)))
            img.paste(formula_img, ((self.w - formula_img.width) // 2,
                                    py + (panel_h - formula_img.height) // 2),
                      formula_img)
        img.save(out_path)

    def _latex_to_image(self, latex: str) -> Image.Image | None:
        try:
            fig = plt.figure(figsize=(8, 2), dpi=200)
            fig.text(0.5, 0.5, f"${latex}$", ha="center", va="center",
                     fontsize=28, color=self.colors["accent"])
            buf_path = Path(self._tmp_dir) / "_formula.png"
            fig.savefig(buf_path, transparent=True, bbox_inches="tight", pad_inches=0.2)
            plt.close(fig)
            return Image.open(buf_path).convert("RGBA")
        except Exception:
            plt.close("all")
            return None

    _tmp_dir: str = "."

    def _fit_mono_font(self, lines: list[str], max_width: int) -> tuple[ImageFont.FreeTypeFont, int]:
        """代码自适应字号：最长行超出面板宽度则逐级缩小（CJK 段按回退字体计量）。"""
        size = self.font_mono.size
        mono_path = self.style["fonts"]["mono"]
        while size > 18:
            mono = ImageFont.truetype(mono_path, size)
            cjk = self._cjk_font(size)
            if all(self._mixed_length(l, mono, cjk) <= max_width for l in lines):
                return mono, size
            size -= 2
        return ImageFont.truetype(mono_path, size), size

    def _code(self, v, out_path: Path) -> None:
        img, draw = self._new_card()
        lines = v.code.splitlines() or [""]
        pad = 40
        gutter = 70  # 行号栏宽度
        max_text_w = self.w - self.margin * 2 - pad * 2 - gutter - 20
        font_mono, mono_size = self._fit_mono_font(lines, max_text_w)
        font_cjk = self._cjk_font(mono_size)
        line_h = int(mono_size * 1.6)
        panel_h = pad * 2 + line_h * len(lines) + 50
        py = (self.h - panel_h) // 2
        draw.rounded_rectangle([self.margin, py, self.w - self.margin, py + panel_h],
                               radius=24, fill=self.colors["code_bg"])
        # 窗口栏
        for i, color in enumerate(["#FF5F56", "#FFBD2E", "#27C93F"]):
            cx = self.margin + pad + i * 36
            draw.ellipse([cx, py + 24, cx + 20, py + 44], fill=color)
        draw.text((self.margin + pad + 130, py + 20), v.language,
                  font=self.font_small, fill=self.colors["subtext"])
        y = py + 70
        for idx, line in enumerate(lines, 1):
            if idx in v.highlight_lines:
                draw.rectangle([self.margin + 16, y - 4, self.w - self.margin - 16,
                                y + line_h - 8], fill=self.colors["code_highlight"])
            draw.text((self.margin + pad, y), f"{idx:>2}  ", font=font_mono,
                      fill=self.colors["subtext"])
            self._draw_mixed(draw, (self.margin + pad + gutter, y), line,
                             font_mono, self.colors["text"], font_cjk)
            y += line_h
        img.save(out_path)

    def _summary(self, v, out_path: Path) -> None:
        img, draw = self._new_card()
        # 长要点自动折行，整体垂直居中，列表收入 panel 圆角面板
        line_h = int(self.font_body.size * self.line_spacing)
        item_gap = int(self.font_body.size * self.line_spacing * 0.5)
        items = [self._wrap(p, self.font_body, self.w - self.margin * 2 - 108)
                 for p in v.points if p.strip()]
        list_h = sum(len(it) * line_h for it in items) + item_gap * max(0, len(items) - 1)
        title_h = int(self.font_title.size * 2)
        y = (self.h - title_h - list_h) // 2
        draw.text((self.margin, y), "要点回顾", font=self.font_title,
                  fill=self.colors["primary"])
        y += title_h
        if items:
            pad = 32
            draw.rounded_rectangle(
                [self.margin, y, self.w - self.margin, y + list_h + pad * 2],
                radius=24, fill=self.colors["panel"])
            y += pad
            for k, it in enumerate(items):
                draw.text((self.margin + 28, y), "▍", font=self.font_body,
                          fill=self.colors["accent"])
                for line in it:
                    draw.text((self.margin + 80, y), line, font=self.font_body,
                              fill=self.colors["text"])
                    y += line_h
                if k < len(items) - 1:
                    y += item_gap
        img.save(out_path)

    def _disclaimer(self, v, out_path: Path) -> None:
        img, draw = self._new_card()
        lines = self._wrap(v.text, self.font_small, self.w - self.margin * 2)
        # 风险提示用 warning 淡红小字（未配置该色的旧风格回退 subtext）
        self._draw_centered(draw, lines, self.font_small,
                            self.colors.get("warning", self.colors["subtext"]), self.h // 2)
        img.save(out_path)

    def _product_showcase(self, v, out_path: Path) -> None:
        img, draw = self._new_card()
        y = self.h // 6
        draw.text((self.margin, y), v.product_name, font=self.font_title,
                  fill=self.colors["primary"])
        y += int(self.font_title.size * 1.8)
        # 产品图（如有）：顶部区域等比缩放
        if v.image_path and Path(v.image_path).exists():
            try:
                pimg = Image.open(v.image_path).convert("RGBA")
                max_w = self.w - self.margin * 2
                max_h = self.h // 3
                pimg.thumbnail((max_w, max_h))
                img.paste(pimg, ((self.w - pimg.width) // 2, y), pimg)
                y += pimg.height + 40
            except Exception:
                pass
        draw.rectangle([self.margin, y - 20, self.margin + 100, y - 12],
                       fill=self.colors["accent"])
        for point in v.points:
            draw.text((self.margin, y), "√", font=self.font_body, fill=self.colors["primary"])
            draw.text((self.margin + 60, y), point, font=self.font_body,
                      fill=self.colors["text"])
            y += int(self.font_body.size * self.line_spacing * 1.25)
        img.save(out_path)

    def _price_tag(self, v, out_path: Path) -> None:
        img, draw = self._new_card()
        price = v.price or "¥??"
        draw.text((self.margin, self.h // 3 - 60), v.text or "限时优惠",
                  font=self.font_body, fill=self.colors["primary"])
        # 价格大字
        price_font = ImageFont.truetype(self.style["fonts"]["title"], 120)
        tw = draw.textlength(price, font=price_font)
        draw.text(((self.w - tw) / 2, self.h // 2 - 80), price, font=price_font,
                  fill=self.colors["accent"])
        sub_y = self.h // 2 + 90
        # 划线价（如有）：小字号原价 + 中线，营造"限时降价"对比
        if v.original_price:
            orig_font = ImageFont.truetype(self.style["fonts"]["body"], 44)
            ow = draw.textlength(v.original_price, font=orig_font)
            ox = (self.w - ow) / 2
            oy = self.h // 2 + 45
            draw.text((ox, oy), v.original_price, font=orig_font,
                      fill=self.colors["subtext"])
            draw.line([(ox, oy + orig_font.size // 2), (ox + ow, oy + orig_font.size // 2)],
                      fill=self.colors["subtext"], width=3)
            sub_y = self.h // 2 + 150
        sub = self._wrap("今日到手价 · 数量有限", self.font_small, self.w - self.margin * 2)
        self._draw_centered(draw, sub, self.font_small, self.colors["subtext"], sub_y)
        img.save(out_path)

    def _cta_end(self, v, out_path: Path) -> None:
        img, draw = self._new_card()
        panel_h = 240
        py = (self.h - panel_h) // 2
        draw.rounded_rectangle([self.margin, py, self.w - self.margin, py + panel_h],
                               radius=36, fill=self.colors["primary"])
        lines = self._wrap(v.text or "点击左下角小黄车", self.font_title,
                           self.w - self.margin * 4)
        self._draw_centered(draw, lines, self.font_title, "#FFFFFF", self.h // 2)
        img.save(out_path)

    def _illustration(self, v, out_path: Path) -> None:
        """AI 配图镜头：上部区域展示生成图，底部预留标签带。

        旧实现把图片铺到 `h - margin*3`，又在 `h - 90` 画提示词说明条，
        两者必然重叠（与 Mock 占位图自带页脚叠在一起）；且提示词会被展示两遍。
        现在改为：有图 → 图片在预留区内居中 + 底部仅一个小标签；
        无图 → 占位面板展示提示词，不再重复铺文字。
        """
        img, draw = self._new_card()
        # 底部预留标签带，图片绝不进入该区域，从布局上杜绝重叠
        tag_h = int(self.font_small.size * self.line_spacing * 2)
        area_top, area_bottom = self.margin, self.h - tag_h
        area_h = max(1, area_bottom - area_top)
        max_w = self.w - self.margin * 2

        shown = False
        if v.image_path and Path(v.image_path).exists():
            try:
                p = Image.open(v.image_path).convert("RGB")
                p.thumbnail((max_w, area_h))
                img.paste(p, ((self.w - p.width) // 2,
                              area_top + (area_h - p.height) // 2))
                shown = True
            except Exception:
                shown = False

        if shown:
            tag = "AI 配图"
            # 左对齐：底部中心区让给进度点
            draw.text((self.margin, self.h - tag_h + 10), tag,
                      font=self.font_small, fill=self.colors["subtext"])
        else:
            # 无图：占位面板 + 提示词（分镜需求可视化，便于确认）
            panel_top, panel_bottom = area_top + area_h // 5, area_top + area_h * 4 // 5
            draw.rounded_rectangle(
                [self.margin, panel_top, self.w - self.margin, panel_bottom],
                radius=28, outline=self.colors["primary"], width=3)
            label = "AI 配图（未生成）"
            tw = draw.textlength(label, font=self.font_body)
            draw.text(((self.w - tw) / 2, panel_top + 36), label,
                      font=self.font_body, fill=self.colors["primary"])
            lines = self._wrap(v.prompt or v.text or "（无提示词）",
                               self.font_small, max_w - 100)[:5]
            self._draw_centered(draw, lines, self.font_small,
                                self.colors["subtext"],
                                (panel_top + panel_bottom) // 2 + 40)
            hint = "配置 image.provider 后自动生成"
            tw = draw.textlength(hint, font=self.font_small)
            draw.text(((self.w - tw) / 2, panel_bottom - 64), hint,
                      font=self.font_small, fill=self.colors["subtext"])
        img.save(out_path)

    # -- 代码演示（code_demo）卡型 --

    def _code_output(self, v, out_path: Path) -> None:
        """运行结果文本卡：终端风面板，报错用警示色标题与正文。"""
        img, draw = self._new_card()
        title = v.heading or ("运行报错" if v.is_error else "运行输出")
        title_fill = self.colors.get("warning", self.colors["subtext"]) if v.is_error \
            else self.colors["primary"]
        y = self.h // 6
        draw.text((self.margin, y), title, font=self.font_title, fill=title_fill)
        y += int(self.font_title.size * 1.6)
        draw.rectangle([self.margin, y, self.margin + 100, y + 8],
                       fill=self.colors.get("warning", self.colors["accent"]) if v.is_error
                       else self.colors["accent"])
        y += 40

        text = (v.output_text or "").strip() or "（无输出）"
        lines = text.splitlines() or [""]
        mono, mono_size = self._fit_mono_font(lines, self.w - self.margin * 2 - 60)
        cjk = self._cjk_font(mono_size)
        line_h = int(mono_size * 1.5)
        max_lines = max(1, (self.h - y - self.margin) // line_h)
        panel_h = min(len(lines), max_lines) * line_h + 60
        draw.rounded_rectangle([self.margin, y, self.w - self.margin, y + panel_h],
                               radius=24, fill=self.colors["code_bg"])
        ty = y + 30
        body_fill = self.colors.get("warning", self.colors["text"]) if v.is_error \
            else self.colors["text"]
        for line in lines[:max_lines]:
            self._draw_mixed(draw, (self.margin + 30, ty), line, mono,
                             body_fill, cjk)
            ty += line_h
        img.save(out_path)

    def _chart(self, v, out_path: Path) -> None:
        """运行图表卡：展示 matplotlib 生成的 PNG，顶部标题 + 底部标签。"""
        img, draw = self._new_card()
        caption = v.caption or "运行图表"
        tag_h = int(self.font_small.size * self.line_spacing * 2)
        head_top = self.margin
        area_top = head_top + int(self.font_title.size * 1.8) + 20
        area_bottom = self.h - tag_h
        area_h = max(1, area_bottom - area_top)
        max_w = self.w - self.margin * 2

        shown = False
        if v.image_path and Path(v.image_path).exists():
            try:
                p = Image.open(v.image_path).convert("RGB")
                p.thumbnail((max_w, area_h))
                px, py_ = (self.w - p.width) // 2, area_top + (area_h - p.height) // 2
                corners = [p.getpixel((0, 0)), p.getpixel((p.width - 1, 0)),
                           p.getpixel((0, p.height - 1)), p.getpixel((p.width - 1, p.height - 1))]
                luma = sum(sum(c[:3]) / 3 for c in corners) / 4
                if luma > 200:  # 白底图：加深色圆角衬底，避免与暗色卡片风格断裂
                    pad = 18
                    draw.rounded_rectangle([px - pad, py_ - pad, px + p.width + pad,
                                            py_ + p.height + pad],
                                           radius=20, fill=self.colors["panel"])
                img.paste(p, (px, py_))
                shown = True
            except Exception:
                shown = False

        draw.text((self.margin, head_top), caption, font=self.font_title,
                  fill=self.colors["primary"])
        draw.rectangle([self.margin, head_top + self.font_title.size + 14,
                        self.margin + 100, head_top + self.font_title.size + 22],
                       fill=self.colors["accent"])

        if shown:
            tag = "运行图表"
            # 左对齐：底部中心区让给进度点
            draw.text((self.margin, self.h - tag_h + 10), tag,
                      font=self.font_small, fill=self.colors["subtext"])
        else:
            panel_top, panel_bottom = area_top + area_h // 5, area_top + area_h * 4 // 5
            draw.rounded_rectangle([self.margin, panel_top, self.w - self.margin, panel_bottom],
                                   radius=28, outline=self.colors["primary"], width=3)
            label = "图表未生成"
            tw = draw.textlength(label, font=self.font_body)
            draw.text(((self.w - tw) / 2, panel_top + 36), label,
                      font=self.font_body, fill=self.colors["primary"])
            hint = "代码中未调用 matplotlib，或图已为空"
            tw = draw.textlength(hint, font=self.font_small)
            draw.text(((self.w - tw) / 2, (panel_top + panel_bottom) // 2 + 20),
                      hint, font=self.font_small, fill=self.colors["subtext"])
        img.save(out_path)

    # -- 人设故事（creator_story）卡型 --

    def _bubble_body_font(self, est_height, max_height: int) -> ImageFont.FreeTypeFont:
        """对话/弹窗自适应字号：估算总高超限则逐级缩小。"""
        for size in range(self.font_body.size, 20, -4):
            font = ImageFont.truetype(self.style["fonts"]["body"], size)
            if est_height(font) <= max_height:
                return font
        return ImageFont.truetype(self.style["fonts"]["body"], 20)

    def _chat_dialogue(self, v, out_path: Path) -> None:
        """聊天框情景再现：气泡左右分侧，speaker 小标签，字号自适应防溢出。"""
        img, draw = self._new_card()
        msgs = v.messages or ([{"speaker": "", "text": v.text, "side": "left"}]
                              if v.text else [])
        top = self.margin
        if v.heading:
            draw.text((self.margin, top), v.heading, font=self.font_title,
                      fill=self.colors["primary"])
            top += int(self.font_title.size * 2.2)
        bottom = self.h - self.margin
        pad_x, pad_y, gap = 30, 20, 34
        max_text_w = int((self.w - self.margin * 2) * 0.72)

        def height_at(font) -> int:
            h = 0
            for m in msgs:
                lines = self._wrap(str(m.get("text", "")), font, max_text_w)
                if str(m.get("speaker", "")):
                    h += int(self.font_small.size * 1.6)
                h += pad_y * 2 + int(font.size * 1.4) * len(lines) + gap
            return h

        font = self._bubble_body_font(height_at, bottom - top)
        y = top + max(0, (bottom - top - height_at(font)) // 2)
        for m in msgs:
            side = str(m.get("side", "left"))
            speaker = str(m.get("speaker", ""))
            if speaker:
                sw = draw.textlength(speaker, font=self.font_small)
                sx = self.margin + 8 if side == "left" else self.w - self.margin - 8 - sw
                draw.text((sx, y), speaker, font=self.font_small,
                          fill=self.colors["subtext"])
                y += int(self.font_small.size * 1.6)
            lines = self._wrap(str(m.get("text", "")), font, max_text_w)
            bw = min(max(draw.textlength(l, font=font) for l in lines) + pad_x * 2,
                     self.w - self.margin * 2)
            bh = pad_y * 2 + int(font.size * 1.4) * len(lines)
            x1 = self.margin + 8 if side == "left" else self.w - self.margin - 8 - bw
            fill = self.colors.get("bubble_left", self.colors["panel"]) \
                if side == "left" else self.colors.get("bubble_right", self.colors["primary"])
            txt = self.colors["text"] if side == "left" else self.colors["background"]
            draw.rounded_rectangle([x1, y, x1 + bw, y + bh], radius=24, fill=fill)
            ty = y + pad_y
            for line in lines:
                draw.text((x1 + pad_x, ty), line, font=font, fill=txt)
                ty += int(font.size * 1.4)
            y += bh + gap
        img.save(out_path)

    def _system_alert(self, v, out_path: Path) -> None:
        """拟真系统弹窗：标题栏 + 正文 + 按钮排（首按钮主色，其余描边）。"""
        img, draw = self._new_card()
        title = v.alert_title or "系统提示"
        body = v.alert_body or v.text
        pad, btn_h = 50, 104
        max_body_w = self.w - self.margin * 2 - pad * 2

        def height_at(font) -> int:
            lines = self._wrap(body, font, max_body_w)
            h = 90 + 24 + int(font.size * 1.5) * len(lines) + 50
            return h + (btn_h + 40 if v.actions else 30)

        font = self._bubble_body_font(height_at, self.h - self.margin * 4)
        lines = self._wrap(body, font, max_body_w)
        panel_h = height_at(font)
        px1, py1 = self.margin, (self.h - panel_h) // 2
        pw = self.w - self.margin * 2
        draw.rounded_rectangle([px1, py1, px1 + pw, py1 + panel_h],
                               radius=28, fill=self.colors["panel"])
        # 标题栏：accent 竖条 + 标题 + 分隔线
        draw.rectangle([px1 + pad - 14, py1 + 34, px1 + pad - 2, py1 + 72],
                       fill=self.colors["accent"])
        draw.text((px1 + pad + 10, py1 + 32), title, font=self.font_body,
                  fill=self.colors["primary"])
        draw.line([(px1 + 30, py1 + 96), (px1 + pw - 30, py1 + 96)],
                  fill=self.colors["code_highlight"], width=2)
        ty = py1 + 120
        for line in lines:
            draw.text((px1 + pad, ty), line, font=font, fill=self.colors["text"])
            ty += int(font.size * 1.5)
        # 按钮排
        if v.actions:
            n = len(v.actions)
            bw = min(260, (pw - pad * 2 - (n - 1) * 30) // n)
            bh, by = 76, py1 + panel_h - btn_h + 20
            bx = px1 + (pw - (bw * n + 30 * (n - 1))) // 2
            for i, label in enumerate(v.actions):
                if i == 0:
                    draw.rounded_rectangle([bx, by, bx + bw, by + bh], radius=16,
                                           fill=self.colors["primary"])
                    fg = self.colors["background"]
                else:
                    draw.rounded_rectangle([bx, by, bx + bw, by + bh], radius=16,
                                           outline=self.colors["subtext"], width=2)
                    fg = self.colors["subtext"]
                lw = draw.textlength(label, font=self.font_body)
                draw.text((bx + (bw - lw) / 2, by + (bh - self.font_body.size) / 2),
                          label, font=self.font_body, fill=fg)
                bx += bw + 30
        img.save(out_path)

    def _split_screen(self, v, out_path: Path) -> None:
        """左右分屏对照卡：中缝分割，两侧 label 大字 + 要点列表。"""
        img, draw = self._new_card()
        cx = self.w // 2
        draw.line([(cx, self.margin), (cx, self.h - self.margin)],
                  fill=self.colors["subtext"], width=4)
        for data, color in ((v.left, "primary"), (v.right, "accent")):
            if not data:
                continue
            hx1 = self.margin if data is v.left else cx + 48
            hx2 = cx - 48 if data is v.left else self.w - self.margin
            maxw = hx2 - hx1
            y = self.h // 4
            label = str(data.get("label", ""))
            if label:
                lw = draw.textlength(label, font=self.font_title)
                draw.text((hx1 + (maxw - lw) // 2, y), label, font=self.font_title,
                          fill=self.colors[color])
                y += int(self.font_title.size * 2.2)
            for item in [str(x) for x in (data.get("lines") or [])]:
                for line in self._wrap(item, self.font_body, maxw):
                    draw.text((hx1, y), line, font=self.font_body,
                              fill=self.colors["text"])
                    y += int(self.font_body.size * self.line_spacing)
                y += 24
        img.save(out_path)

    def _quote_card(self, v, out_path: Path) -> None:
        """金句卡：近黑底居中大字，强调子行红色（情绪顶点专用，节奏最慢）。"""
        img, draw = self._new_card()
        bg = self.colors.get("quote_bg", self.colors["background"])
        if bg.lower() != self.colors["background"].lower():
            draw.rectangle([0, 0, self.w, self.h], fill=bg)
        quote = v.quote or v.text
        sub = v.quote_sub
        line_h = int(self.font_title.size * self.line_spacing)
        main_lines = self._wrap(quote, self.font_title, self.w - self.margin * 2)
        sub_lines = self._wrap(sub, self.font_title, self.w - self.margin * 2) if sub else []
        gap = 50 if sub else 0
        total = line_h * len(main_lines) + gap + line_h * len(sub_lines)
        y = self.h // 2 - total // 2
        for line in main_lines:
            tw = draw.textlength(line, font=self.font_title)
            draw.text(((self.w - tw) / 2, y), line, font=self.font_title,
                      fill=self.colors["text"])
            y += line_h
        y += gap
        for line in sub_lines:
            tw = draw.textlength(line, font=self.font_title)
            draw.text(((self.w - tw) / 2, y), line, font=self.font_title,
                      fill=self.colors.get("warning", self.colors["accent"]))
            y += line_h
        img.save(out_path)

    def _stat_card(self, v, out_path: Path) -> None:
        """数字统计卡：特大号数字 + 标签纵向排布（战绩/反转/数字钩子）。"""
        img, draw = self._new_card()
        stats = v.stats or ([{"value": v.text, "label": ""}] if v.text else [])
        big = ImageFont.truetype(self.style["fonts"]["title"], 120)
        y = self.h // 5
        if v.heading:
            draw.text((self.margin, y), v.heading, font=self.font_title,
                      fill=self.colors["primary"])
            y += int(self.font_title.size * 2)
            draw.rectangle([self.margin, y, self.margin + 100, y + 8],
                           fill=self.colors["accent"])
            y += 90
        step = min(int(big.size * 1.6),
                   (self.h - y - self.margin) // max(1, len(stats)))
        for s in stats:
            value, label = str(s.get("value", "")), str(s.get("label", ""))
            vw = draw.textlength(value, font=big)
            lw = draw.textlength(label, font=self.font_body)
            x = (self.w - vw - (30 + lw if label else 0)) / 2
            draw.text((x, y), value, font=big, fill=self.colors["accent"])
            if label:
                draw.text((x + vw + 30, y + (big.size - self.font_body.size) // 2),
                          label, font=self.font_body, fill=self.colors["text"])
            y += step
        img.save(out_path)


# ---------------- FFmpeg 合成 ----------------

_KB_SCALE = 1.15  # Ken Burns 超采样倍率：先放大再落回原分辨率，防止缓放文字发虚


def _kenburns_filter(scene_id: int, frames: int, width: int, height: int,
                     fps: int) -> str | None:
    """静卡 Ken Burns 缓推滤镜链：按镜头 id 交替 zoom-in/zoom-out/左右平移。

    smoothstep 缓动（t^2(3-2t)）避免匀速机械感；先 1.15x 超采样再输出原尺寸。
    frames 过短（<8 帧）不启用，避免跳变；avatar 真人镜头不调用本滤镜。
    """
    if frames < 8:
        return None
    sw = round(width * _KB_SCALE / 2) * 2
    sh = round(height * _KB_SCALE / 2) * 2
    last = max(1, frames - 1)
    e = f"(pow(on/{last},2)*(3-2*on/{last}))"
    amp = 0.06
    cx, cy = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    mode = scene_id % 4
    if mode == 0:
        z = f"1+{amp:.3f}*{e}"
    elif mode == 1:
        z = f"{1 + amp:.3f}-{amp:.3f}*{e}"
    elif mode == 2:
        z = "1.040"
        cx = f"(iw-ow)*on/{last}"
    else:
        z = "1.040"
        cx = f"(iw-ow)*(1-on/{last})"
    return (f"scale={sw}:{sh},"
            f"zoompan=z='{z}':x='{cx}':y='{cy}':d={frames}"
            f":s={width}x{height}:fps={fps}")


def _xfade_graph(durations: list[float], cross: float,
                 transitions: list[str] | None = None) -> tuple[str, float]:
    """xfade/acrossfade 链式 filter_complex：画面按接缝转场切换，音轨同步交叉淡化。

    第 k 个接点偏移 = sum(d[0..k-1]) - k*cross；总时长 = sum(d) - (n-1)*cross，
    音画在同一接点收缩，保证声画对齐。transitions[k-1] 为第 k 个接点（进入第 k 镜）
    的转场名，缺省 / 空值 / 非白名单值一律回退 fade。
    """
    n = len(durations)
    parts: list[str] = []
    off = 0.0
    for i in range(1, n):
        off += durations[i - 1] - cross
        # filter_complex 中所有流引用（含首对输入）都必须带方括号
        in_v = "[0:v]" if i == 1 else f"[v{i - 1}]"
        in_a = "[0:a]" if i == 1 else f"[a{i - 1}]"
        out_v = "[vout]" if i == n - 1 else f"[v{i}]"
        out_a = "[aout]" if i == n - 1 else f"[a{i}]"
        raw = transitions[i - 1] if transitions and i - 1 < len(transitions) else ""
        name = raw if raw in ALLOWED_TRANSITIONS else "fade"
        parts.append(f"{in_v}[{i}:v]xfade=transition={name}:duration={cross:.2f}"
                     f":offset={off:.3f}{out_v}")
        parts.append(f"{in_a}[{i}:a]acrossfade=d={cross:.2f}{out_a}")
    return ";".join(parts), sum(durations) - (n - 1) * cross


# 交叉淡化族：接缝转场属于该族时保留段内淡入淡出；其余转场（wipe/slide/zoom 等）
# 本身自带「硬边界切换」观感，相邻段的 fade 会把边界糊成半透明，必须抑制。
FADE_FAMILY = frozenset({"fade", "dissolve", "fadeblack", "fadewhite"})


def _joint_transitions(scenes: list[Scene]) -> list[str]:
    """各接缝的转场名（长度 = n-1）：第 k 个接缝取「进入第 k+1 镜」的转场。

    "auto"（旧 storyboard 兼容）与非白名单值视为 fade。"""
    return [(s.transition if s.transition in ALLOWED_TRANSITIONS else "fade")
            for s in scenes[1:]]


def _fade_flags(scenes: list[Scene]) -> tuple[list[bool], list[bool]]:
    """每镜的段内淡入/淡出开关：首镜淡入、末镜淡出恒开（开场/收尾软起），
    其余取决于两侧接缝的转场族——非叠化族接缝两侧不叠加 fade。"""
    joints = _joint_transitions(scenes)
    n = len(scenes)
    fade_in = [True] + [joints[i] in FADE_FAMILY for i in range(n - 1)]
    fade_out = [joints[i] in FADE_FAMILY for i in range(n - 1)] + [True]
    return fade_in, fade_out


def apply_filter_to_png(card_path: Path, filter: str) -> None:
    """单卡预览的滤镜近似（Pillow 实现，与 FILTER_PRESETS 的观感对应）。

    LUT 无 Pillow 等价实现，跳过；仅供 preview-card 使用，成片仍走 FFmpeg 滤镜。
    """
    from PIL import Image, ImageEnhance, ImageOps

    if not filter or filter.startswith("lut:"):
        return
    img = Image.open(card_path).convert("RGB")
    if filter == "grayscale":
        img = ImageOps.grayscale(img).convert("RGB")
    elif filter == "sepia":
        img = ImageOps.colorize(ImageOps.grayscale(img),
                                black=(30, 20, 5), white=(255, 240, 200),
                                mid=(205, 170, 120))
    elif filter == "invert":
        img = ImageOps.invert(img)
    elif filter == "warm":
        r, g, b = img.split()
        r = r.point(lambda x: min(255, int(x * 1.1 + 8)))
        b = b.point(lambda x: int(x * 0.92))
        img = Image.merge("RGB", (r, g, b))
    elif filter == "cool":
        r, g, b = img.split()
        r = r.point(lambda x: int(x * 0.92))
        b = b.point(lambda x: min(255, int(x * 1.1 + 8)))
        img = Image.merge("RGB", (r, g, b))
    elif filter == "fade":
        img = ImageEnhance.Color(img).enhance(0.65)
        img = ImageEnhance.Contrast(img).enhance(0.9)
    img.save(card_path)


def _filter_chain(scene: Scene, workdir: Path, logger=None) -> str:
    """场景滤镜表达式（预置名或 LUT），空串 = 无滤镜。

    LUT 文件复制进 workdir 再以纯文件名引用，规避 filter_complex 里的路径转义；
    lut3d 可用性按当前 FFmpeg 构建探测——不支持时 warn+跳过（与 BGM/SFX 的
    fail-soft 口径一致），LUT 文件缺失则抛错（编辑器写入时已校验，属于用户错误）。
    """
    import shutil
    if not scene.filter:
        return ""
    if scene.filter.startswith("lut:"):
        rel = scene.filter[4:].strip()
        src = Path(rel) if Path(rel).is_absolute() else PROJECT_ROOT / rel
        if not src.exists():
            raise FileNotFoundError(f"LUT 文件不存在: {rel}（scene.filter={scene.filter!r}）")
        if not has_ffmpeg_filter("lut3d"):
            if logger:
                logger.warning("当前 FFmpeg 构建不支持 lut3d，镜头 %d 的 LUT 滤镜已跳过",
                               scene.id)
            return ""
        dest = workdir / f"lut_{scene.id:02d}.cube"
        shutil.copy(src, dest)
        return f"lut3d={dest.name}"
    return FILTER_PRESETS[scene.filter]["ffmpeg"]


def _scene_video(ctx: Context, scene: Scene, card: Path, workdir: Path,
                 fade_in: bool = True, fade_out: bool = True) -> Path:
    duration = scene.audio_duration or scene.duration_hint
    fade = float(ctx.config["video"].get("fade_duration", 0.2))
    fade_out_start = max(0.0, duration - fade)
    fps = int(ctx.config["video"]["fps"])
    out = workdir / f"scene_{scene.id:02d}.mp4"
    # Ken Burns：单帧输入 + zoompan 生成整段；短镜头不启用时回退 -loop 静帧
    kb = _kenburns_filter(scene.id, round(duration * fps),
                          int(ctx.config["video"]["width"]),
                          int(ctx.config["video"]["height"]), fps)
    args = (["-framerate", str(fps), "-i", card.name] if kb
            else ["-loop", "1", "-framerate", str(fps), "-i", card.name])
    if scene.audio_path:
        args += ["-i", Path(scene.audio_path).name]
    else:
        args += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]
    # 统一音频规格（避免 concat 时 Non-monotonic DTS）；段内淡入淡出柔化叠化族接缝
    # （xfade 0.4s 窗口内 A 尾段淡出与 B 头段淡入互补，不会出现暗谷）；非叠化族接缝
    # （wipe/slide 等）两侧 fade 必须抑制，否则转场半程画面发灰。-t 精确控时长
    vf_parts: list[str] = []
    if kb:
        vf_parts.append(kb)
    if fade_in:
        vf_parts.append(f"fade=t=in:st=0:d={fade:.2f}")
    if fade_out:
        vf_parts.append(f"fade=t=out:st={fade_out_start:.3f}:d={fade:.2f}")
    fc = _filter_chain(scene, workdir, logger=ctx.logger)
    if fc:
        vf_parts.append(fc)
    args += ["-t", f"{duration:.3f}"]
    if vf_parts:
        args += ["-vf", ",".join(vf_parts)]
    args += ["-c:v", "libx264", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-ar", "44100", "-ac", "2", out.name]
    ffmpeg(args, cwd=workdir)
    return out


def _avatar_scene_video(ctx: Context, scene: Scene, workdir: Path,
                        fade_in: bool = True, fade_out: bool = True,
                        src_attr: str = "avatar_video_path") -> Path:
    """视频素材镜头（数字人 / 图生视频）：以生成视频为画面，叠加 TTS 旁白音频。"""
    import shutil
    duration = scene.audio_duration or scene.duration_hint
    src = Path(getattr(scene.visual, src_attr))
    local_av = workdir / f"av_{scene.id:02d}{src.suffix}"
    shutil.copy(src, local_av)
    out = workdir / f"scene_{scene.id:02d}.mp4"

    # i2v 素材时长固定（可能短于旁白），循环补齐避免画面黑尾；数字人素材与旁白等长
    args = (["-stream_loop", "-1"] if src_attr == "video_path" else [])         + ["-i", local_av.name]
    if scene.audio_path:
        shutil.copy(scene.audio_path, workdir / Path(scene.audio_path).name)
        args += ["-i", Path(scene.audio_path).name]
    else:
        args += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]
    w, h = ctx.config["video"]["width"], ctx.config["video"]["height"]
    fade = float(ctx.config["video"].get("fade_duration", 0.2))
    fade_out_start = max(0.0, duration - fade)
    vf_parts = [f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
                f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2"]
    if fade_in:
        vf_parts.append(f"fade=t=in:st=0:d={fade:.2f}")
    if fade_out:
        vf_parts.append(f"fade=t=out:st={fade_out_start:.3f}:d={fade:.2f}")
    fc = _filter_chain(scene, workdir, logger=ctx.logger)
    if fc:
        vf_parts.append(fc)
    args += ["-map", "0:v:0", "-map", "1:a:0",
             "-t", f"{duration:.3f}",
             "-vf", ",".join(vf_parts),
             "-c:v", "libx264", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-ar", "44100", "-ac", "2", out.name]
    ffmpeg(args, cwd=workdir)
    return out


def _hex_luma(color: str) -> float:
    """十六进制颜色 → 亮度（0-255），用于判断背景明暗。"""
    c = color.lstrip("#")
    try:
        r, g, b = int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
    except ValueError:
        return 0.0
    return 0.299 * r + 0.587 * g + 0.114 * b


def _mix_hex(c1: str, c2: str, t: float) -> str:
    """线性插值两个 #RRGGBB 颜色，t=0 返回 c1、t=1 返回 c2。"""
    try:
        a = [int(c1.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)]
        b = [int(c2.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)]
    except ValueError:
        return c1
    return "#%02X%02X%02X" % tuple(round(x + (y - x) * t) for x, y in zip(a, b))


# 字幕样式预设库：ASS force_style 字段集（字号/边距相对 ASS 虚拟分辨率 288）。
# 颜色为 ASS &HAABBGGRR 格式（蓝绿红序，与 RGB 相反）；primary_colour 缺省 =
# 按风格背景明暗自适应（浅底深字 / 深底白字）。预设可被 subtitle 配置的显式字段
# 逐项覆盖；字段设为 null 表示「解钉」回落自动值。
SUBTITLE_PRESETS: dict[str, dict] = {
    "douyin": {      # 抖音经典：白字粗黑描边（默认；与历史输出逐字段一致）
        "font_name": "Microsoft YaHei", "font_size": 15, "outline": 3,
        "shadow": 1, "margin_v": 30, "outline_colour": "&H80000000",
        "back_colour": "&H80000000", "border_style": 1, "alignment": 2,
    },
    "zongyi": {      # 综艺大字：更大字号加粗 + 加重描边阴影，信息冲击型（带货）
        "font_name": "Microsoft YaHei", "font_size": 18, "outline": 4,
        "shadow": 2, "margin_v": 34, "bold": 1, "outline_colour": "&H80000000",
        "back_colour": "&H80000000", "border_style": 1, "alignment": 2,
    },
    "keji": {        # 科技蓝描边：白字亮蓝描边无阴影，深色背景适用（代码/量化）
        "font_name": "Microsoft YaHei", "font_size": 15, "outline": 3,
        "shadow": 0, "margin_v": 30, "primary_colour": "&H00FFFFFF",
        "outline_colour": "&H00FF8658",              # #58A6FF（BGR 序）
        "back_colour": "&H80000000", "border_style": 1, "alignment": 2,
    },
    "jianjie": {     # 极简：细描边无阴影小字号，弱化字幕存在感（叙事/剧情）
        "font_name": "Microsoft YaHei", "font_size": 13, "outline": 1,
        "shadow": 0, "margin_v": 26, "outline_colour": "&H80000000",
        "back_colour": "&H80000000", "border_style": 1, "alignment": 2,
    },
}
DEFAULT_SUBTITLE_PRESET = "douyin"

_ASS_KEYS = {"font_name": "FontName", "font_size": "FontSize",
             "primary_colour": "PrimaryColour", "outline_colour": "OutlineColour",
             "back_colour": "BackColour", "bold": "Bold",
             "border_style": "BorderStyle", "outline": "Outline",
             "shadow": "Shadow", "alignment": "Alignment", "margin_v": "MarginV"}
_ASS_FIELD_ORDER = ("font_name", "font_size", "primary_colour", "outline_colour",
                    "back_colour", "bold", "border_style", "outline",
                    "shadow", "alignment", "margin_v")


def _subtitle_style(cfg) -> str:
    """解析字幕样式：preset 预设为基底 → subtitle 显式字段覆盖 → 主色自适应兜底。

    未知预设回退 douyin（配置笔误不阻断成片）；douyin + 默认配置与历史输出
    逐字段一致。
    """
    sub = dict(cfg["subtitle"])
    preset = SUBTITLE_PRESETS.get(str(sub.get("preset") or DEFAULT_SUBTITLE_PRESET))
    if preset is None:
        preset = SUBTITLE_PRESETS[DEFAULT_SUBTITLE_PRESET]
    style = {**preset}
    # 显式配置覆盖预设（null = 解钉回落预设/自动值，故过滤 None）
    style.update({k: v for k, v in sub.items() if k in _ASS_KEYS and v is not None})
    if "primary_colour" not in style:
        bg = cfg.style.get("colors", {}).get("background", "#000000")
        # 浅色背景自动用深色字幕，深色背景用白字（白字白底会导致字幕不可读）
        style["primary_colour"] = ("&H00141414" if _hex_luma(bg) > 128
                                   else "&H00FFFFFF")
    return ",".join(f"{_ASS_KEYS[k]}={style[k]}"
                    for k in _ASS_FIELD_ORDER if k in style)


def _concat_audio(ctx: Context, storyboard: Storyboard, workdir: Path) -> Path:
    """把各场景音频规整为 44.1k 立体声 aac 后拼接为单一音轨。"""
    import shutil
    parts: list[str] = []
    for scene in storyboard.scenes:
        out = workdir / f"a{scene.id:02d}.m4a"
        if scene.audio_path and Path(scene.audio_path).exists():
            shutil.copy(scene.audio_path, workdir / Path(scene.audio_path).name)
            ffmpeg(["-i", Path(scene.audio_path).name,
                    "-ar", "44100", "-ac", "2", "-c:a", "aac", "-b:a", "128k", out.name],
                   cwd=workdir)
        else:
            dur = scene.audio_duration or scene.duration_hint
            ffmpeg(["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
                    "-t", f"{dur:.3f}", "-c:a", "aac", "-b:a", "128k", out.name], cwd=workdir)
        parts.append(out.name)
    concat_list = workdir / "audio.txt"
    concat_list.write_text("".join(f"file '{p}'\n" for p in parts), encoding="utf-8")
    audio = workdir / "audio.m4a"
    ffmpeg(["-f", "concat", "-safe", "0", "-i", "audio.txt", "-c", "copy", audio.name],
           cwd=workdir)
    return audio


def _prepare_bgm(ctx: Context, duration: float, workdir: Path) -> Path | None:
    """若配置了 BGM 且文件存在，循环生成与成片等长的背景音轨，否则返回 None。"""
    bgm_path = ctx.config.get("bgm", {}).get("path")
    if not bgm_path:
        return None
    src = Path(bgm_path)
    if not src.is_absolute():
        # ffmpeg 子进程 cwd 会切到 workdir，相对路径必须先转绝对：
        # 优先按当前进程解析（CLI 从仓库根运行时直接命中），否则回退项目根
        src = src.resolve() if src.exists() else (PROJECT_ROOT / bgm_path)
    if not src.exists():
        ctx.logger.warning("BGM 文件不存在，跳过背景音乐: %s", bgm_path)
        return None
    out = workdir / "bgm_loop.m4a"
    ffmpeg(["-stream_loop", "-1", "-i", str(src),
            "-t", f"{duration:.3f}", "-ar", "44100", "-ac", "2",
            "-c:a", "aac", "-b:a", "128k", out.name], cwd=workdir)
    return out


# 接缝音效：进入镜头类型 → 音效名；None = 该镜头不加（免责压轴要稳，不点缀）。
# 资产为程序合成免版权素材（scripts/make_sfx.py），缺失时 fail-soft 跳过。
SFX_BY_SCENE_TYPE: dict[str, str | None] = {
    "price_tag": "pop",
    "cta_end": "pop",
    "summary": "ding",
    "disclaimer": None,
}
DEFAULT_SFX = "whoosh"          # 其余镜头接缝默认 whoosh


def _sfx_marks(storyboard: Storyboard, durations: list[float],
               shrunk: bool, cross: float) -> list[tuple[str, float]]:
    """每个接缝的音效事件（音效名, 成片时间轴秒）。

    shrunk=True 表示成片经过 xfade 收缩，接点在收缩轴上（与字幕重映射同口径）；
    否则为硬切/拼接轴（接点在累加起点）。首镜无接缝；
    <0.2s 的极早接点跳过（贴片头音效只会显吵）。
    """
    marks: list[tuple[str, float]] = []
    off = 0.0
    for i in range(1, len(durations)):
        off += durations[i - 1] - (cross if shrunk else 0.0)
        kind = SFX_BY_SCENE_TYPE.get(storyboard.scenes[i].type.value, DEFAULT_SFX)
        if kind and off > 0.2:
            marks.append((kind, off))
    return marks


def _sfx_mix_plan(sfx_marks: list[tuple[str, float]], first_input: int,
                  volume: float, logger=None) -> tuple[list[Path], list[str], list[str]]:
    """把音效事件编译为 ffmpeg 输入与 filter 链。

    返回（追加输入文件, filter 链, amix 标签）：每个事件占一个输入（资产极小），
    adelay 到接缝点。资产缺失 fail-soft：warn 后跳过该事件，绝不阻断成片。
    """
    extra: list[Path] = []
    chains: list[str] = []
    labels: list[str] = []
    for kind, sec in sfx_marks:
        src = PROJECT_ROOT / "assets" / "sfx" / f"{kind}.m4a"
        if not src.exists():
            if logger:
                logger.warning("音效资产缺失，跳过: %s", src)
            continue
        idx = first_input + len(extra)
        extra.append(src)
        chains.append(f"[{idx}:a]volume={volume:.2f},adelay={int(sec * 1000)}:all=1"
                      f"[e{len(labels)}]")
        labels.append(f"[e{len(labels)}]")
    return extra, chains, labels


def _retime_srt_for_cuts(srt_text: str, cuts: list[float], removed: float) -> str:
    """把字幕时间轴从「未收缩的累加轴」重映射到「交叉淡化后的成片轴」。

    成片在第 k 个接点前收缩了 k*removed 秒（removed = 每个接点的交叉淡化时长），
    因此新时刻 = 旧时刻 - 已发生的收缩量。cuts 必须是**未收缩轴**上的接点位置
    （第 k 个 = Σd[0..k-1]）：字幕旧时刻只有越过未收缩轴接点才算跨过该接缝，
    若误用收缩轴接点（总是偏早 k*removed 秒）会在每个接点前 k*removed 窗口内
    把字幕提前 removed 秒。
    """
    import re

    def shift(ts: str) -> str:
        h, m, rest = ts.split(":")
        s, ms = rest.split(",")
        t = int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0
        removed_before = sum(r for c, r in zip(cuts, [removed] * len(cuts)) if c <= t)
        t = max(0.0, t - removed_before)
        total = int(round(t * 1000))
        hh, total = divmod(total, 3600_000)
        mm, total = divmod(total, 60_000)
        ss, mmm = divmod(total, 1000)
        return f"{hh:02d}:{mm:02d}:{ss:02d},{mmm:03d}"

    pattern = re.compile(
        r"^(\d{2}:\d{2}:\d{2},\d{3}) --> (\d{2}:\d{2}:\d{2},\d{3})$", re.MULTILINE)
    return pattern.sub(lambda m: f"{shift(m.group(1))} --> {shift(m.group(2))}", srt_text)


def _finalize_compose(ctx: Context, video_in: Path, voice_in: Path,
                      workdir: Path, final: Path,
                      cuts: list[float] | None = None,
                      removed: float = 0.0,
                      sfx_marks: list[tuple[str, float]] | None = None) -> None:
    """烧录字幕 + （可选 BGM 人声闪避 / 接缝音效）混音 + 响度归一化 + faststart。

    cuts/removed 非空时表示成片经过 xfade 收缩，需同步重映射字幕时间轴；
    sfx_marks 为接缝音效事件（见 _sfx_marks），人声永远排在 amix 首位
    （duration=first 口径），音效在其后叠加。
    """
    srt_text = (ctx.task_dir / "final.srt").read_text(encoding="utf-8")
    if cuts:
        srt_text = _retime_srt_for_cuts(srt_text, cuts, removed)
    (workdir / "final.srt").write_text(srt_text, encoding="utf-8")
    style = _subtitle_style(ctx.config)
    bgm = _prepare_bgm(ctx, ffprobe_duration(video_in), workdir)
    vf = f"subtitles=final.srt:force_style='{style}'"
    crf = str(ctx.config["video"]["crf"])
    enc = ["-c:v", "libx264", "-crf", crf, "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart"]

    # 接缝音效：enabled 开关 + 音量（点缀宜轻）；每个事件一个输入，adelay 到接缝点
    sfx_cfg = ctx.config.get("sfx", {})
    sfx_vol = float(sfx_cfg.get("volume", 0.25))
    marks = list(sfx_marks or [])
    if marks and not sfx_cfg.get("enabled", True):
        marks = []
    sfx_paths, sfx_chains, sfx_labels = _sfx_mix_plan(
        marks, 2 + (1 if bgm else 0), sfx_vol, logger=ctx.logger)
    sfx_input_args: list[str] = []
    for p in sfx_paths:
        sfx_input_args += ["-i", str(p)]

    if bgm:
        vol = float(ctx.config.get("bgm", {}).get("volume", 0.35))
        # 人声（[1:a]）作为 sidechain 触发 BGM 闪避；闪避后压到 vol，再与人声、音效混合
        parts = ["[1:a]asplit=2[voice][sc]",
                 "[2:a][sc]sidechaincompress=threshold=0.05:ratio=6:attack=10:release=300[duck]",
                 f"[duck]volume={vol}[duckv]",
                 *sfx_chains,
                 f"[voice][duckv]{''.join(sfx_labels)}"
                 f"amix=inputs={2 + len(sfx_labels)}:duration=first:"
                 "dropout_transition=0:normalize=0[mix]",
                 "[mix]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=44100[aout]"]
        fc = ";".join(parts)
        ffmpeg(["-i", video_in.name, "-i", voice_in.name, "-i", bgm.name,
                *sfx_input_args,
                "-filter_complex", fc, "-map", "0:v:0", "-map", "[aout]",
                "-vf", vf, *enc, final.name], cwd=workdir)
    elif sfx_chains:
        # 无 BGM 但有音效：filter_complex 混音（人声首位，duration=first 口径不变）
        parts = [*sfx_chains,
                 f"[1:a]{''.join(sfx_labels)}"
                 f"amix=inputs={1 + len(sfx_labels)}:duration=first:"
                 "dropout_transition=0:normalize=0[mix]",
                 "[mix]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=44100[aout]"]
        ffmpeg(["-i", video_in.name, "-i", voice_in.name, *sfx_input_args,
                "-filter_complex", ";".join(parts), "-map", "0:v:0", "-map", "[aout]",
                "-vf", vf, *enc, final.name], cwd=workdir)
    else:
        ffmpeg(["-i", video_in.name, "-i", voice_in.name,
                "-map", "0:v:0", "-map", "1:a:0",
                "-vf", vf, "-af", "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=44100",
                *enc, final.name], cwd=workdir)


def _run_ffmpeg_cards(ctx: Context, storyboard: Storyboard, workdir: Path) -> Path:
    cfg = ctx.config
    cards_dir = ctx.task_dir / "cards"
    cards_dir.mkdir(exist_ok=True)
    renderer = CardRenderer(cfg.style, cfg["video"]["width"], cfg["video"]["height"],
                            corner_badge=str(cfg.profile.get("corner_badge", "")))
    renderer._tmp_dir = str(workdir)

    import shutil
    scene_videos: list[Path] = []
    fade_in_flags, fade_out_flags = _fade_flags(storyboard.scenes)
    total = len(storyboard.scenes)
    for si, scene in enumerate(storyboard.scenes, 1):
        idx = si - 1
        if (scene.visual.video_path
                and Path(scene.visual.video_path).exists()):
            # 图生视频镜头：以 i2v 素材为画面（scale/pad + 接缝淡变 + 滤镜），叠加旁白
            scene_videos.append(_avatar_scene_video(
                ctx, scene, workdir, src_attr="video_path",
                fade_in=fade_in_flags[idx], fade_out=fade_out_flags[idx]))
            scene.video_path = str(workdir / scene_videos[-1].name)
            continue
        if (scene.type == SceneType.AVATAR_TALKING
                and scene.visual.avatar_video_path
                and Path(scene.visual.avatar_video_path).exists()):
            scene_videos.append(_avatar_scene_video(
                ctx, scene, workdir,
                fade_in=fade_in_flags[idx], fade_out=fade_out_flags[idx]))
            scene.video_path = str(workdir / scene_videos[-1].name)
            continue
        card = cards_dir / f"scene_{scene.id:02d}.png"
        renderer.render(scene, card, progress=(si, total))
        scene.card_path = str(card)
        shutil.copy(card, workdir / card.name)
        if scene.audio_path:
            shutil.copy(scene.audio_path, workdir / Path(scene.audio_path).name)
        scene_videos.append(_scene_video(ctx, scene, card, workdir,
                                         fade_in=fade_in_flags[idx],
                                         fade_out=fade_out_flags[idx]))
        scene.video_path = str(workdir / scene_videos[-1].name)

    # 拼接：优先 xfade 交叉淡化（音轨 acrossfade 同步收缩）；段时长过短或
    # xfade 失败（时间戳/GOP 等环境问题）自动回退 concat 无损拼接
    import subprocess

    cross = float(cfg["video"].get("xfade_duration", 0.4))
    durations = [s.audio_duration or s.duration_hint for s in storyboard.scenes]
    silent = workdir / "silent.mp4"
    xfade_ok = (len(scene_videos) > 1 and cross > 0
                and min(durations) > cross * 2)
    if xfade_ok:
        graph, _ = _xfade_graph(durations, cross, _joint_transitions(storyboard.scenes))
        xargs: list[str] = []
        for p in scene_videos:
            xargs += ["-i", p.name]
        xargs += ["-filter_complex", graph, "-map", "[vout]", "-map", "[aout]",
                  "-c:v", "libx264", "-pix_fmt", "yuv420p",
                  "-c:a", "aac", "-ar", "44100", "-ac", "2", silent.name]
        try:
            ffmpeg(xargs, cwd=workdir)
        except RuntimeError:
            xfade_ok = False        # media.ffmpeg 对非零退出码抛 RuntimeError
    if not xfade_ok:
        concat_list = workdir / "concat.txt"
        concat_list.write_text(
            "".join(f"file '{p.name}'\n" for p in scene_videos), encoding="utf-8")
        ffmpeg(["-f", "concat", "-safe", "0", "-i", concat_list.name,
                "-c", "copy", silent.name], cwd=workdir)
    voice = workdir / "voice.m4a"
    ffmpeg(["-i", silent.name, "-map", "0:a:0", "-c", "copy", voice.name], cwd=workdir)

    final = ctx.task_dir / "final.mp4"
    # xfade 收缩了 (n-1)*cross 秒，字幕必须用同一时间轴重映射，否则每过接点就漂移 cross 秒。
    # 重映射的比较基准是「未收缩轴」接点（Σd[0..k-1]），收缩轴接点会偏早导致字幕提前
    cuts = [sum(durations[:i]) for i in range(1, len(durations))] if xfade_ok else None
    _finalize_compose(ctx, silent, voice, workdir, final,
                      cuts=cuts, removed=cross if xfade_ok else 0.0,
                      sfx_marks=_sfx_marks(storyboard, durations,
                                           shrunk=xfade_ok, cross=cross))
    shutil.move(workdir / final.name, final)
    return final


def _stage_remotion_assets(ctx: Context, storyboard: Storyboard,
                           remotion_dir: Path) -> int:
    """把 storyboard 引用的本地素材（配图/数字人/i2v 视频/贴纸/Lottie）复制到
    remotion/public/assets_<task_id>/（按任务隔离：并发渲染互不覆盖），
    并把对应路径改写为 staticFile 可用的相对路径。返回搬运的素材数量。"""
    import shutil
    task_id = ctx.state.task_id
    assets_dir = remotion_dir / "public" / f"assets_{task_id}"
    staged = 0
    for scene in storyboard.scenes:
        for field, prefix in (("image_path", "img"), ("avatar_video_path", "vid"),
                              ("video_path", "i2v")):
            src = getattr(scene.visual, field, "")
            if not src:
                continue
            p = Path(src)
            if not p.exists():
                setattr(scene.visual, field, "")
                continue
            assets_dir.mkdir(parents=True, exist_ok=True)
            dest = assets_dir / f"{prefix}_{scene.id:02d}_{p.name}"
            shutil.copy(p, dest)
            setattr(scene.visual, field, f"assets_{task_id}/{dest.name}")
            staged += 1
        # 贴纸 / Lottie 叠加素材（相对项目根解析）
        overlay = scene.visual.overlay
        if overlay and overlay.path:
            src = Path(overlay.path)
            if not src.is_absolute():
                src = PROJECT_ROOT / src
            if not src.exists():
                scene.visual.overlay = None
                continue
            assets_dir.mkdir(parents=True, exist_ok=True)
            dest = assets_dir / f"ovl_{scene.id:02d}_{src.name}"
            shutil.copy(src, dest)
            overlay.path = f"assets_{task_id}/{dest.name}"
            staged += 1
    if staged:
        ctx.logger.info("Remotion 素材就绪：%d 个 → remotion/public/assets_%s",
                        staged, task_id)
    return staged


def _run_remotion(ctx: Context, storyboard: Storyboard, workdir: Path) -> Path:
    """Remotion 渲染器：Node 生成动态画面轨，FFmpeg 混音 + 烧字幕。"""
    import shutil
    import subprocess

    remotion_dir = PROJECT_ROOT / "remotion"
    if not (remotion_dir / "node_modules").exists():
        raise RuntimeError("Remotion 依赖未安装：请在 remotion/ 下执行 npm install")

    # 用副本搬运素材并改写路径，避免污染任务目录里的 storyboard.json（保留绝对路径）
    remotion_sb = storyboard.model_copy(deep=True)
    _stage_remotion_assets(ctx, remotion_sb, remotion_dir)
    # 通过 meta 把分辨率 / 帧率透传给 Remotion（组件内部均为相对布局）
    video_cfg = ctx.config["video"]
    remotion_sb.meta.update({
        "width": video_cfg.get("width", 1080),
        "height": video_cfg.get("height", 1920),
        "fps": video_cfg.get("fps", 30),
    })
    # props/资产按任务命名：并发渲染互不覆盖
    props_file = remotion_dir / f"storyboard_{ctx.state.task_id}.json"
    props_file.write_text(remotion_sb.model_dump_json(indent=2), encoding="utf-8")
    silent = workdir / "remotion_silent.mp4"
    npx = shutil.which("npx") or "npx"
    ctx.logger.info("Remotion 渲染中（无声画面轨）…")
    proc = subprocess.run(
        [npx, "remotion", "render", "src/index.ts", "QuantCast", str(silent),
         f"--props={props_file}", "--concurrency=2"],
        cwd=remotion_dir, capture_output=True, text=True, encoding="utf-8",
        errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"Remotion 渲染失败:\n{proc.stderr[-2000:]}")

    audio = _concat_audio(ctx, storyboard, workdir)
    final = ctx.task_dir / "final.mp4"
    # Remotion 为 Series 硬切拼接（无收缩），音效按累加起点放
    durations = [s.audio_duration or s.duration_hint for s in storyboard.scenes]
    _finalize_compose(ctx, workdir / silent.name, audio, workdir, final,
                      sfx_marks=_sfx_marks(storyboard, durations,
                                           shrunk=False, cross=0.0))
    shutil.move(workdir / final.name, final)
    return final


def run(ctx: Context) -> None:
    storyboard = Storyboard.model_validate_json(
        ctx.artifact("storyboard.json").read_text(encoding="utf-8"))
    workdir = ctx.task_dir / "compose"
    workdir.mkdir(exist_ok=True)

    renderer_name = ctx.config["video"].get("renderer", "ffmpeg_card")
    if renderer_name == "remotion":
        final = _run_remotion(ctx, storyboard, workdir)
    else:
        final = _run_ffmpeg_cards(ctx, storyboard, workdir)

    ctx.save_json_artifact("storyboard.json", storyboard)
    ctx.logger.info("合成完成: %s（%.1f 秒）", final, ffprobe_duration(final))
