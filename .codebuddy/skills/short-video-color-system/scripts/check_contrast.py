#!/usr/bin/env python3
"""WCAG 对比度校验器：检查 configs/styles/*.yaml 的配色是否满足抖音短视频可读性要求。

用法：
    uv run python check_contrast.py                    # 校验项目默认 configs/styles
    uv run python check_contrast.py --styles-dir DIR   # 校验任意风格目录

判定阈值（依据 references/color-research.md）：
    text/subtext/warning/accent 对 background  >= 4.5:1（正文级，AA）
    primary 对 background                      >= 3.0:1（大字号标题，AA Large）
额外陷阱检测：黄/浅色系 accent 出现在亮底上（黄配白底仅 1.07:1）。
退出码：全部 PASS 为 0，存在 FAIL 为 1。
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

# 脚本位于 .codebuddy/skills/<name>/scripts/，项目根目录向上 4 级
PROJECT_ROOT = Path(__file__).resolve().parents[4]

# 色键 -> (最低对比度, 说明)
CHECKS = {
    "text": (4.5, "正文"),
    "subtext": (4.5, "次要信息"),
    "accent": (4.5, "关键词高亮"),
    "warning": (4.5, "风险提示"),
    "primary": (3.0, "标题/结构（大字）"),
}


def _parse_styles(path: Path) -> dict[str, str]:
    """提取 YAML 中的十六进制颜色；无 PyYAML 时用正则回退，保持零依赖可跑。"""
    text = path.read_text(encoding="utf-8")
    colors: dict[str, str] = {}
    try:
        import yaml  # type: ignore

        data = yaml.safe_load(text) or {}
        colors = {k: str(v) for k, v in (data.get("colors") or {}).items()}
    except ImportError:
        for m in re.finditer(r'^\s{2}(\w+):\s*"(#[0-9a-fA-F]{3,8})"', text, re.M):
            colors[m.group(1)] = m.group(2)
    return colors


def _srgb_to_lin(channel: int) -> float:
    c = channel / 255.0
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def _luminance(hex_color: str) -> float:
    c = hex_color.lstrip("#")
    r, g, b = int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
    return 0.2126 * _srgb_to_lin(r) + 0.7152 * _srgb_to_lin(g) + 0.0722 * _srgb_to_lin(b)


def contrast(fg: str, bg: str) -> float:
    l1, l2 = _luminance(fg), _luminance(bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def _is_yellowish(hex_color: str) -> bool:
    """黄/浅色系：R、G 高而 B 低——亮底上的经典陷阱色。"""
    c = hex_color.lstrip("#")
    r, g, b = int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
    return r > 180 and g > 150 and b < 130


def check_file(path: Path) -> list[str]:
    """返回该风格文件的问题列表（空 = 通过）。"""
    problems: list[str] = []
    colors = _parse_styles(path)
    bg = colors.get("background")
    if not bg:
        return [f"{path.name}: 缺少 colors.background，无法校验"]

    bg_luma = _luminance(bg)
    bg_kind = "亮底" if bg_luma > 0.35 else "深色底"

    for key, (min_ratio, label) in CHECKS.items():
        fg = colors.get(key)
        if not fg:
            problems.append(f"{path.name}: 缺少 colors.{key}（{label}）")
            continue
        ratio = contrast(fg, bg)
        status = "PASS" if ratio >= min_ratio else "FAIL"
        line = f"  [{status}] {key:<9} {fg} on {bg} = {ratio:5.2f}:1（要求 ≥{min_ratio}，{label}）"
        if status == "FAIL":
            problems.append(line)
        print(line)

    accent = colors.get("accent", "")
    if _is_yellowish(accent) and bg_luma > 0.35:
        msg = (f"{path.name}: accent {accent} 是黄/浅色系却用于亮底——"
               f"黄配白底对比度仅约 1.07:1，亮底应改用红色系（如 #E63B2E）")
        problems.append(msg)
        print(f"  [FAIL] {msg}")
    print(f"  ---- {path.name}: 背景判定为{bg_kind}（亮度 {bg_luma:.3f}）")
    return problems


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # Windows 控制台中文防乱码
    except Exception:
        pass
    parser = argparse.ArgumentParser(description="短视频配色 WCAG 对比度校验")
    parser.add_argument("--styles-dir", type=Path, default=PROJECT_ROOT / "configs" / "styles",
                        help="风格 YAML 目录（默认：项目 configs/styles）")
    args = parser.parse_args()

    files = sorted(args.styles_dir.glob("*.yaml"))
    if not files:
        print(f"未找到风格文件：{args.styles_dir}")
        return 1

    all_problems: list[str] = []
    for f in files:
        print(f"\n== {f.name} ==")
        all_problems += check_file(f)

    if all_problems:
        print(f"\n共 {len(all_problems)} 个问题需要修复：")
        for p in all_problems:
            print(f"  - {p}")
        return 1
    print(f"\n全部通过（{len(files)} 个风格文件）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
