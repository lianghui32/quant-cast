"""s1 内容解析：Markdown 文章 → 结构化 ArticleDoc（标题/段落/代码/公式）；
Python 源码 → 沙箱运行 → CodeResult（代码 + stdout + matplotlib 图表）。"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from ..core.pipeline import Context
from ..core.schemas import ArticleDoc, Block, BlockType, CodeResult, ProductInfo

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_CODE_FENCE = re.compile(r"^```(\w*)\s*$")
_MATH_BLOCK = re.compile(r"^\$\$\s*$")
_INLINE_MATH = re.compile(r"\$([^$\n]+)\$")
_FIGURE = re.compile(r"^!\[([^\]]*)\]\(([^)]+)\)\s*$")  # ![caption](path) 独立成行


def parse_markdown(text: str) -> ArticleDoc:
    blocks: list[Block] = []
    title = ""
    para_buf: list[str] = []
    in_code, code_lang, code_buf = False, "", []
    in_math, math_buf = False, []

    def flush_para() -> None:
        if para_buf:
            joined = " ".join(l.strip() for l in para_buf).strip()
            if joined:
                blocks.append(Block(type=BlockType.PARAGRAPH, text=joined))
            para_buf.clear()

    for raw in text.splitlines():
        line = raw.rstrip()
        fence = _CODE_FENCE.match(line)
        if fence:
            if in_code:
                blocks.append(Block(type=BlockType.CODE, text="\n".join(code_buf),
                                    language=code_lang or "python"))
                code_buf, in_code = [], False
            else:
                flush_para()
                in_code, code_lang = True, fence.group(1)
            continue
        if in_code:
            code_buf.append(raw.rstrip("\n"))
            continue
        if _MATH_BLOCK.match(line):
            if in_math:
                blocks.append(Block(type=BlockType.MATH, text="\n".join(math_buf).strip()))
                math_buf, in_math = [], False
            else:
                flush_para()
                in_math = True
            continue
        if in_math:
            math_buf.append(line)
            continue

        fig = _FIGURE.match(line)
        if fig:
            # 预渲染数据图表卡（caption, 相对 article 的路径）：量化内容包用
            # 它把真实数据图带进视频，避免 LLM 在分镜时改写数字来源
            flush_para()
            blocks.append(Block(type=BlockType.FIGURE, text=fig.group(1).strip(),
                                path=fig.group(2).strip()))
            continue
        heading = _HEADING.match(line)
        if heading:
            flush_para()
            level, htext = len(heading.group(1)), heading.group(2).strip()
            if level == 1 and not title:
                title = htext
            blocks.append(Block(type=BlockType.HEADING, text=htext, level=level))
            continue
        if not line.strip():
            flush_para()
            continue
        # 行内公式 $...$ 提取为独立 math 块；段落文本剥离公式记号，避免污染 LLM prompt
        for m in _INLINE_MATH.finditer(line):
            blocks.append(Block(type=BlockType.MATH, text=m.group(1).strip()))
        para_buf.append(_INLINE_MATH.sub("", line))
    flush_para()

    if not title:
        title = next((b.text for b in blocks if b.type == BlockType.HEADING), "未命名主题")
    return ArticleDoc(title=title, blocks=blocks)


def parse_product_card(text: str) -> ProductInfo:
    """解析商品卡 JSON（也可容忍纯 Markdown 键值列表，便于运营手工填写）。"""
    try:
        return ProductInfo.model_validate_json(text)
    except Exception:
        # 退化：简单 `键: 值` 文本
        data: dict[str, object] = {"selling_points": []}
        for line in text.splitlines():
            if ":" in line or "：" in line:
                k, _, v = line.partition(":" if ":" in line else "：")
                k, v = k.strip(), v.strip()
                if k in ("name", "price", "original_price", "target_audience", "image_path"):
                    data[k] = v
                elif k in ("selling_points", "卖点"):
                    data.setdefault("selling_points", []).append(v)  # type: ignore[union-attr]
        return ProductInfo(**data)


# ---------- Python 代码沙箱运行（code_demo） ----------

_RUNNER_TEMPLATE = '''\
import io, json, os, sys, traceback
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

code_path, result_path = sys.argv[1], sys.argv[2]
fig_dir = os.path.join(os.path.dirname(result_path), "figures")
os.makedirs(fig_dir, exist_ok=True)

# 图表主题化：注入风格配色作为 rcParams 默认值（用户代码显式设置仍以用户为准）
theme = json.loads(r"""__THEME_JSON__""")
if theme:
    from matplotlib import cycler as _cycler
    plt.rcParams.update({
        "figure.facecolor": theme["figure_facecolor"],
        "savefig.facecolor": theme["figure_facecolor"],
        "axes.facecolor": theme["axes_facecolor"],
        "text.color": theme["text"],
        "axes.labelcolor": theme["text"],
        "xtick.color": theme["subtext"],
        "ytick.color": theme["subtext"],
        "axes.edgecolor": theme["grid"],
        "grid.color": theme["grid"],
        "grid.alpha": 0.35,
        "axes.grid": True,
        "axes.prop_cycle": _cycler("color", theme["series"]),
        "font.size": theme["base_size"],
        "legend.framealpha": 0.0,
        "legend.edgecolor": theme["grid"],
        "axes.unicode_minus": False,
    })

out_buf, err_buf = io.StringIO(), io.StringIO()
sys.stdout, sys.stderr = out_buf, err_buf
exit_code = 0

try:
    with open(code_path, encoding="utf-8") as f:
        source = f.read()
    exec(compile(source, code_path, "exec"), {"__name__": "__main__"})
except SystemExit as e:
    exit_code = 0 if e.code is None else int(e.code or 0)
except Exception:
    exit_code = 1
    traceback.print_exc()

sys.stdout, sys.stderr = sys.__stdout__, sys.__stderr__

figs = []
for num in plt.get_fignums():
    fig = plt.figure(num)
    if not fig.get_axes():
        continue
    out = os.path.join(fig_dir, f"fig_{num:02d}.png")
    try:
        fig.savefig(out, bbox_inches="tight", dpi=140)
        figs.append(os.path.basename(out))
    except Exception:
        pass

with open(result_path, "w", encoding="utf-8") as f:
    json.dump({"stdout": out_buf.getvalue(), "stderr": err_buf.getvalue(),
               "exit_code": exit_code, "figures": figs}, f, ensure_ascii=False)
'''


def _extract_title_from_code(code: str, fallback: str) -> str:
    """从代码顶部注释 / docstring 提取标题，失败退回文件名。"""
    for line in code.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        m = re.match(r"^#+\s*(.+)$", stripped)
        if m:
            return m.group(1).strip()[:20]
        m = re.match(r'^["\']{1,3}(.+?)["\']{1,3}$', stripped)
        if m and m.group(1).strip():
            return m.group(1).strip()[:20]
        break
    return fallback


def chart_theme(style: dict) -> dict:
    """从风格配置提取图表主题：暗色卡片上的图表不再默认白底刺眼。

    figure 底色取风格 background、axes 取 panel（直接填充而非透明，
    避免 RGBA→RGB 粘贴时透明区变黑块）；只生成 rcParams 默认值，
    用户代码显式设置的样式仍以用户为准。
    """
    colors = style.get("colors", {})
    if not colors.get("background"):
        return {}
    series = [c for k in ("primary", "accent", "warning", "subtext")
              if (c := colors.get(k))]
    return {
        "figure_facecolor": colors["background"],
        "axes_facecolor": colors.get("panel") or colors["background"],
        "text": colors.get("text", "#E8EEF7"),
        "subtext": colors.get("subtext", "#8FA0B8"),
        "grid": colors.get("subtext", "#8FA0B8"),
        "series": series or ["#4C9EFF"],
        "base_size": 13,
    }


def run_python_code(code: str, work_dir: Path, timeout: int = 30,
                    cwd: Path | None = None,
                    theme: dict | None = None) -> CodeResult:
    """在独立子进程沙箱运行用户代码，捕获 stdout/stderr 与 matplotlib 图表。

    安全边界：子进程隔离 + 超时 + 输出/图表数量截断；任何失败都不抛异常，
    以 exit_code / stderr 形式落进 CodeResult，保证流水线始终可继续。
    cwd 指定子进程工作目录（默认 work_dir）；代码中的相对路径（如数据集）据此解析。
    theme 为风格图表主题（chart_theme 产出），经占位符注入 runner 模板。
    """
    work_dir.mkdir(parents=True, exist_ok=True)
    code_path = work_dir / "user_script.py"
    code_path.write_text(code, encoding="utf-8")
    fig_dir = work_dir / "figures"
    fig_dir.mkdir(exist_ok=True)
    result_path = work_dir / "_result.json"
    runner_path = work_dir / "_runner.py"
    runner_path.write_text(
        _RUNNER_TEMPLATE.replace("__THEME_JSON__",
                                 json.dumps(theme or {}, ensure_ascii=False)),
        encoding="utf-8")

    env = dict(os.environ)
    env.setdefault("MPLBACKEND", "Agg")

    # 子进程 cwd 会切到 run_cwd，路径必须先转绝对，否则相对路径全部失配
    # 且 runner 找不到文件时不会写 _result.json，错误将被静默吞掉
    run_cwd = (cwd or work_dir).resolve()
    stdout, stderr, exit_code, figures = "", "", 0, []
    try:
        subprocess.run(
            [sys.executable, str(runner_path.resolve()), str(code_path.resolve()),
             str(result_path.resolve())],
            cwd=str(run_cwd), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        stderr = f"运行超时（>{timeout}s），已强制终止"
        exit_code = -1

    if result_path.exists():
        try:
            parsed = json.loads(result_path.read_text(encoding="utf-8"))
            stdout = str(parsed.get("stdout", ""))
            stderr = str(parsed.get("stderr", stderr))
            exit_code = int(parsed.get("exit_code", exit_code))
            figures = [str(fig_dir / n) for n in parsed.get("figures", [])]
        except (json.JSONDecodeError, ValueError):
            pass

    return CodeResult(code=code, stdout=stdout[:8000], stderr=stderr[:4000],
                      exit_code=exit_code, figures=figures[:4])


def parse_code_file(text: str, source_path: Path, task_dir: Path,
                    timeout: int = 30, theme: dict | None = None) -> CodeResult:
    """解析 .py 源码：提取标题 → 沙箱运行 → 组装 CodeResult。

    子进程工作目录设为代码文件所在目录，使代码中的相对路径（如同目录数据集）
    按用户直觉解析，便于复用数据文件。
    """
    result = run_python_code(text, task_dir / "code_exec", timeout=timeout,
                             cwd=source_path.parent, theme=theme)
    result.title = _extract_title_from_code(text, source_path.stem)
    result.source_path = str(source_path)
    return result


def run(ctx: Context) -> None:
    if not ctx.input_path or not ctx.input_path.exists():
        raise FileNotFoundError(f"输入文件不存在: {ctx.input_path}")
    text = ctx.input_path.read_text(encoding="utf-8")
    parser = ctx.config.profile.get("parser", "markdown_article")

    if parser == "code_file":
        timeout = int(ctx.config.profile.get("runtime", {}).get("timeout", 30))
        result = parse_code_file(text, ctx.input_path, ctx.task_dir, timeout=timeout,
                                 theme=chart_theme(ctx.config.style))
        ctx.save_json_artifact("code_result.json", result)
        ctx.logger.info("代码运行完成：退出码 %d，stdout %d 字，图表 %d 张",
                        result.exit_code, len(result.stdout), len(result.figures))
        return

    if parser == "product_card":
        product = parse_product_card(text)
        product.source = str(ctx.input_path)
        ctx.save_json_artifact("product.json", product)
        ctx.logger.info("商品卡解析完成：%s（卖点 %d 条）", product.name,
                        len(product.selling_points))
        return

    article = parse_markdown(text)
    article.source_path = str(ctx.input_path)
    ctx.save_json_artifact("article.json", article)
    ctx.logger.info("解析完成：%d 个块（公式 %d，代码 %d）",
                    len(article.blocks), len(article.formulas), len(article.codes))
