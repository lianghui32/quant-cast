"""s6 公式卡：长公式要分行渲染到可读字号，而不是硬缩成看不清的一行。"""
from quant_cast.stages.s6_compose import _split_latex_for_lines


def test_split_on_semicolon_else():
    latex = (r"\text{若 }\mathbb{1}\left[\text{制造业PMI}>50\right]\text{，则 }"
             r"\text{净资产收益率}\text{；否则 }-\text{净资产收益率}")
    parts = _split_latex_for_lines(latex)
    assert len(parts) == 2
    assert parts[0].startswith(r"\text{若 }")
    assert parts[1].startswith(r"\text{；否则 }")


def test_split_keeps_short_formula_single():
    latex = r"\operatorname{rank}\left(\text{净利率}\right)"
    assert _split_latex_for_lines(latex) == [latex]


def test_split_strips_cases_env():
    latex = (r"\begin{cases}{1}, & {0} \\ {2}, & \text{否则}\end{cases}")
    parts = _split_latex_for_lines(latex)
    assert len(parts) >= 2
    assert all("\\begin" not in p and "\\end" not in p for p in parts)


def test_split_handles_ampersand():
    latex = r"{1}, & {0}"
    parts = _split_latex_for_lines(latex)
    assert len(parts) == 2
