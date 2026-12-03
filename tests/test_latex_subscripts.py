"""s6 公式卡：裸下划线转义（mathtext 把 `_` 当上下标运算符，导致标识符错乱）。"""
from quant_cast.stages.s6_compose import sanitize_latex_subscripts


def test_bare_underscores_escaped():
    assert sanitize_latex_subscripts(
        r"\mathrm{rank}(\mathrm{normalize}(macro_ppi_yoy) * net_margin)"
    ) == r"\mathrm{rank}(\mathrm{normalize}(macro\_ppi\_yoy) * net\_margin)"


def test_explicit_subscript_kept():
    assert sanitize_latex_subscripts(r"x_{1} + y_{t-1}") == r"x_{1} + y_{t-1}"


def test_already_escaped_not_double_escaped():
    assert sanitize_latex_subscripts(r"macro\_ppi") == r"macro\_ppi"


def test_no_underscore_untouched():
    src = r"\frac{a}{b} \times 2"
    assert sanitize_latex_subscripts(src) == src


def test_renders_with_mathtext(tmp_path):
    """真实渲染一遍：mathtext 不抛异常，且输出图非空白。"""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from PIL import Image

    latex = sanitize_latex_subscripts(r"rank(normalize(macro_ppi_yoy) * net_margin)")
    fig = plt.figure(figsize=(8, 2), dpi=100)
    fig.text(0.5, 0.5, f"${latex}$", ha="center", va="center")
    out = tmp_path / "f.png"
    fig.savefig(out, transparent=True, bbox_inches="tight")
    plt.close(fig)
    assert out.exists() and Image.open(out).size[0] > 100
