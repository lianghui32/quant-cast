"""代码演示（code_demo）profile：沙箱运行 + 图表收集 + 本地分镜构建。"""
from pathlib import Path

from quant_cast.core.schemas import CodeResult
from quant_cast.stages.s1_parse import _extract_title_from_code, run_python_code
from quant_cast.stages.s2_script_storyboard import (_preview_code, local_code_script,
                                                    local_code_storyboard)


def test_run_python_code_captures_stdout(tmp_path: Path) -> None:
    result = run_python_code('print("hello")\nprint(1 + 2)\n', tmp_path / "exec")
    assert result.exit_code == 0
    assert "hello" in result.stdout
    assert "3" in result.stdout


def test_run_python_code_collects_figures(tmp_path: Path) -> None:
    code = (
        "import matplotlib.pyplot as plt\n"
        "plt.figure()\n"
        "plt.plot([1, 2, 3])\n"
    )
    result = run_python_code(code, tmp_path / "exec")
    assert result.exit_code == 0
    assert len(result.figures) == 1
    assert Path(result.figures[0]).exists()


def test_run_python_code_error_captured(tmp_path: Path) -> None:
    result = run_python_code("raise ValueError('boom')\n", tmp_path / "exec")
    assert result.exit_code == 1
    assert "boom" in result.stderr


def test_extract_title() -> None:
    assert _extract_title_from_code("# 动量因子回测\nprint(1)\n", "fallback") == "动量因子回测"
    assert _extract_title_from_code("print(1)\n", "fallback") == "fallback"


def test_local_code_storyboard(tmp_path: Path) -> None:
    result = CodeResult(
        code='print("hi")',
        title="Hello 演示",
        stdout="hi\n",
        figures=[str(tmp_path / "fig.png")],
    )
    script = local_code_script(result, 320)
    sb = local_code_storyboard(result, script)
    types = [s.type.value for s in sb.scenes]
    assert types[0] == "hook_text"
    assert "code" in types
    assert "code_output" in types
    assert "chart" in types
    # chart 镜头应带上图表路径
    chart = next(s for s in sb.scenes if s.type.value == "chart")
    assert chart.visual.image_path.endswith("fig.png")
    # 默认无 cta_text：末尾为代码预览卡，视频内不引流（引流放评论区）
    assert types[-1] == "code"
    assert "cta_end" not in types


def test_local_code_storyboard_with_cta(tmp_path: Path) -> None:
    result = CodeResult(code='print("hi")', title="Hello 演示",
                        stdout="hi\n", figures=[str(tmp_path / "fig.png")])
    sb = local_code_storyboard(result, "hi\n", cta_text="完整代码进群领取")
    types = [s.type.value for s in sb.scenes]
    assert types[-1] == "cta_end"
    cta = next(s for s in sb.scenes if s.type.value == "cta_end")
    assert cta.visual.text == "完整代码进群领取"


def test_code_preview_truncation() -> None:
    code = "\n".join(f"line_{i} = {i}" for i in range(50))
    preview = _preview_code(code, 10)
    lines = preview.splitlines()
    assert len(lines) == 11          # 前 10 行 + 省略注释
    assert "完整代码进群获取" in preview
