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
from ..core.media import ffmpeg, ffprobe_duration
from ..core.pipeline import Context
from ..core.schemas import Scene, SceneType, Storyboard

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

    def _new_card(self) -> tuple[Image.Image, ImageDraw.ImageDraw]:
        img = Image.new("RGB", (self.w, self.h), self.colors["background"])
        draw = ImageDraw.Draw(img)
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
    def render(self, scene: Scene, out_path: Path) -> None:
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

    def _hook(self, v, out_path: Path) -> None:
        img, draw = self._new_card()
        lines = self._wrap(v.text, self.font_title, self.w - self.margin * 2)
        # 首行高亮为 accent 色，营造视觉冲击
        line_h = int(self.font_title.size * self.line_spacing)
        y = self.h // 2 - line_h * len(lines) // 2
        for i, line in enumerate(lines):
            tw = draw.textlength(line, font=self.font_title)
            draw.text(((self.w - tw) / 2, y), line, font=self.font_title,
                      fill=self.colors["accent"] if i == 0 else self.colors["text"])
            y += line_h
        draw.rectangle([self.margin, y + 30, self.margin + 120, y + 42], fill=self.colors["primary"])
        img.save(out_path)

    def _text_card(self, v, out_path: Path) -> None:
        img, draw = self._new_card()
        y = self.h // 4
        if v.heading:
            draw.text((self.margin, y), v.heading, font=self.font_title,
                      fill=self.colors["primary"])
            y += int(self.font_title.size * 2)
            draw.rectangle([self.margin, y, self.margin + 100, y + 8],
                           fill=self.colors["accent"])
            y += 60
        for line in self._wrap(v.body, self.font_body, self.w - self.margin * 2):
            draw.text((self.margin, y), line, font=self.font_body, fill=self.colors["text"])
            y += int(self.font_body.size * self.line_spacing)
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
        """代码自适应字号：最长行超出面板宽度则逐级缩小。"""
        size = self.font_mono.size
        mono_path = self.style["fonts"]["mono"]
        while size > 18:
            font = ImageFont.truetype(mono_path, size)
            if all(font.getlength(l) <= max_width for l in lines):
                return font, size
            size -= 2
        return ImageFont.truetype(mono_path, size), size

    def _code(self, v, out_path: Path) -> None:
        img, draw = self._new_card()
        lines = v.code.splitlines() or [""]
        pad = 40
        gutter = 70  # 行号栏宽度
        max_text_w = self.w - self.margin * 2 - pad * 2 - gutter - 20
        font_mono, mono_size = self._fit_mono_font(lines, max_text_w)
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
            draw.text((self.margin + pad + gutter, y), line, font=font_mono,
                      fill=self.colors["text"])
            y += line_h
        img.save(out_path)

    def _summary(self, v, out_path: Path) -> None:
        img, draw = self._new_card()
        y = self.h // 3
        draw.text((self.margin, y), "要点回顾", font=self.font_title,
                  fill=self.colors["primary"])
        y += int(self.font_title.size * 2)
        for point in v.points:
            draw.text((self.margin, y), "▍", font=self.font_body, fill=self.colors["accent"])
            draw.text((self.margin + 50, y), point, font=self.font_body,
                      fill=self.colors["text"])
            y += int(self.font_body.size * self.line_spacing * 1.3)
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
            tw = draw.textlength(tag, font=self.font_small)
            draw.text(((self.w - tw) / 2, self.h - tag_h + 10), tag,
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
        line_h = int(mono_size * 1.5)
        max_lines = max(1, (self.h - y - self.margin) // line_h)
        panel_h = min(len(lines), max_lines) * line_h + 60
        draw.rounded_rectangle([self.margin, y, self.w - self.margin, y + panel_h],
                               radius=24, fill=self.colors["code_bg"])
        ty = y + 30
        body_fill = self.colors.get("warning", self.colors["text"]) if v.is_error \
            else self.colors["text"]
        for line in lines[:max_lines]:
            draw.text((self.margin + 30, ty), line, font=mono, fill=body_fill)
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
                img.paste(p, ((self.w - p.width) // 2,
                              area_top + (area_h - p.height) // 2))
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
            tw = draw.textlength(tag, font=self.font_small)
            draw.text(((self.w - tw) / 2, self.h - tag_h + 10), tag,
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

def _scene_video(ctx: Context, scene: Scene, card: Path, workdir: Path) -> Path:
    duration = scene.audio_duration or scene.duration_hint
    fade = float(ctx.config["video"].get("fade_duration", 0.2))
    fade_out_start = max(0.0, duration - fade)
    out = workdir / f"scene_{scene.id:02d}.mp4"
    args = ["-loop", "1", "-framerate", str(ctx.config["video"]["fps"]),
            "-i", card.name]
    if scene.audio_path:
        args += ["-i", Path(scene.audio_path).name]
    else:
        args += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]
    # 统一音频规格（避免 concat 时 Non-monotonic DTS）；淡入淡出消除场景硬切；-t 精确控时长
    args += ["-t", f"{duration:.3f}",
             "-vf", f"fade=t=in:st=0:d={fade:.2f},"
                    f"fade=t=out:st={fade_out_start:.3f}:d={fade:.2f}",
             "-c:v", "libx264", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-ar", "44100", "-ac", "2", out.name]
    ffmpeg(args, cwd=workdir)
    return out


def _avatar_scene_video(ctx: Context, scene: Scene, workdir: Path) -> Path:
    """数字人镜头：以生成的数字人视频为画面，叠加 TTS 旁白音频。"""
    import shutil
    duration = scene.audio_duration or scene.duration_hint
    src = Path(scene.visual.avatar_video_path)
    local_av = workdir / f"av_{scene.id:02d}{src.suffix}"
    shutil.copy(src, local_av)
    out = workdir / f"scene_{scene.id:02d}.mp4"

    args = ["-i", local_av.name]
    if scene.audio_path:
        shutil.copy(scene.audio_path, workdir / Path(scene.audio_path).name)
        args += ["-i", Path(scene.audio_path).name]
    else:
        args += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]
    w, h = ctx.config["video"]["width"], ctx.config["video"]["height"]
    fade = float(ctx.config["video"].get("fade_duration", 0.2))
    fade_out_start = max(0.0, duration - fade)
    args += ["-map", "0:v:0", "-map", "1:a:0",
             "-t", f"{duration:.3f}",
             "-vf", f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
                    f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,"
                    f"fade=t=in:st=0:d={fade:.2f},"
                    f"fade=t=out:st={fade_out_start:.3f}:d={fade:.2f}",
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


def _subtitle_style(cfg) -> str:
    sub = cfg["subtitle"]
    bg = cfg.style.get("colors", {}).get("background", "#000000")
    # 浅色背景自动用深色字幕，深色背景用白字（白字白底会导致字幕不可读）
    primary = sub.get("primary_colour",
                      "&H00141414" if _hex_luma(bg) > 128 else "&H00FFFFFF")
    return (f"FontName=Microsoft YaHei,FontSize={sub.get('font_size', 15)},"
            f"PrimaryColour={primary},OutlineColour=&H80000000,"
            f"BackColour=&H80000000,BorderStyle=1,"
            f"Outline={sub.get('outline', 3)},Shadow={sub.get('shadow', 1)},"
            f"Alignment=2,MarginV={sub.get('margin_v', 30)}")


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
    if not src.exists():
        ctx.logger.warning("BGM 文件不存在，跳过背景音乐: %s", bgm_path)
        return None
    out = workdir / "bgm_loop.m4a"
    ffmpeg(["-stream_loop", "-1", "-i", str(src),
            "-t", f"{duration:.3f}", "-ar", "44100", "-ac", "2",
            "-c:a", "aac", "-b:a", "128k", out.name], cwd=workdir)
    return out


def _finalize_compose(ctx: Context, video_in: Path, voice_in: Path,
                      workdir: Path, final: Path) -> None:
    """烧录字幕 + （可选 BGM 人声闪避）混音 + 响度归一化 + faststart。"""
    import shutil
    shutil.copy(ctx.task_dir / "final.srt", workdir / "final.srt")
    style = _subtitle_style(ctx.config)
    bgm = _prepare_bgm(ctx, ffprobe_duration(video_in), workdir)
    vf = f"subtitles=final.srt:force_style='{style}'"
    crf = str(ctx.config["video"]["crf"])
    enc = ["-c:v", "libx264", "-crf", crf, "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart"]

    if bgm:
        vol = float(ctx.config.get("bgm", {}).get("volume", 0.35))
        # 人声（[1:a]）作为 sidechain 触发 BGM 闪避；闪避后压到 vol，再与人声混合
        fc = ("[1:a]asplit=2[voice][sc];"
              "[2:a][sc]sidechaincompress=threshold=0.05:ratio=6:attack=10:release=300[duck];"
              f"[duck]volume={vol}[duckv];"
              "[voice][duckv]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[mix];"
              "[mix]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=44100[aout]")
        ffmpeg(["-i", video_in.name, "-i", voice_in.name, "-i", bgm.name,
                "-filter_complex", fc, "-map", "0:v:0", "-map", "[aout]",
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
    for scene in storyboard.scenes:
        if (scene.type == SceneType.AVATAR_TALKING
                and scene.visual.avatar_video_path
                and Path(scene.visual.avatar_video_path).exists()):
            scene_videos.append(_avatar_scene_video(ctx, scene, workdir))
            scene.video_path = str(workdir / scene_videos[-1].name)
            continue
        card = cards_dir / f"scene_{scene.id:02d}.png"
        renderer.render(scene, card)
        scene.card_path = str(card)
        shutil.copy(card, workdir / card.name)
        if scene.audio_path:
            shutil.copy(scene.audio_path, workdir / Path(scene.audio_path).name)
        scene_videos.append(_scene_video(ctx, scene, card, workdir))
        scene.video_path = str(workdir / scene_videos[-1].name)

    # 无损拼接视频（-c copy，各场景编码参数一致），再提取人声轨统一交给收尾
    concat_list = workdir / "concat.txt"
    concat_list.write_text(
        "".join(f"file '{p.name}'\n" for p in scene_videos), encoding="utf-8")
    silent = workdir / "silent.mp4"
    ffmpeg(["-f", "concat", "-safe", "0", "-i", concat_list.name,
            "-c", "copy", silent.name], cwd=workdir)
    voice = workdir / "voice.m4a"
    ffmpeg(["-i", silent.name, "-map", "0:a:0", "-c", "copy", voice.name], cwd=workdir)

    final = ctx.task_dir / "final.mp4"
    _finalize_compose(ctx, silent, voice, workdir, final)
    shutil.move(workdir / final.name, final)
    return final


def _stage_remotion_assets(ctx: Context, storyboard: Storyboard, remotion_dir: Path) -> int:
    """把 storyboard 引用的本地素材（配图/数字人视频）复制到 remotion/public/assets，
    并把对应路径改写为 staticFile 可用的相对路径。返回搬运的素材数量。"""
    import shutil
    assets_dir = remotion_dir / "public" / "assets"
    staged = 0
    for scene in storyboard.scenes:
        for field in ("image_path", "avatar_video_path"):
            src = getattr(scene.visual, field, "")
            if not src:
                continue
            p = Path(src)
            if not p.exists():
                setattr(scene.visual, field, "")
                continue
            assets_dir.mkdir(parents=True, exist_ok=True)
            dest = assets_dir / f"scene_{scene.id:02d}_{p.name}"
            shutil.copy(p, dest)
            setattr(scene.visual, field, f"assets/{dest.name}")
            staged += 1
    if staged:
        ctx.logger.info("Remotion 素材就绪：%d 个 → remotion/public/assets", staged)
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
    props_file = remotion_dir / "storyboard.json"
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
    _finalize_compose(ctx, workdir / silent.name, audio, workdir, final)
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
