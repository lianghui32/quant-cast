"""facts_consistency 数值归一化：百分比/尾零/正负号不应被判成「编造数字」。"""

from __future__ import annotations

from quant_cast.stages.s7_qc import _NUM_TOKEN_RE, _is_measure_word, _norm_num


def _tokens(text: str) -> list[str]:
    return [m.group(1) for m in _NUM_TOKEN_RE.finditer(text)]


def test_decimal_not_split_after_letter_prefix():
    """字母紧贴小数时（IC0.044 / IR2.18）必须整体识别，不得从小数点后截断。"""
    assert _tokens("IC0.044，IR2.18") == ["0.044", "2.18"]


def test_decimal_after_chinese_char():
    assert _tokens("年化22.4%，最大回撤只-4.8%") == ["22.4%", "-4.8%"]


def test_percent_and_plain_numbers():
    assert _tokens("夏普2.25，胜率55.6%") == ["2.25", "55.6%"]
    assert _tokens("7854笔") == ["7854"]


def test_date_tail_is_single_token():
    # 日期 2026-11-17 只应抽出尾段 17（由 facts.allow 豁免），不得抽出 2026 或 11
    assert _tokens("2026-11-17") == ["17"]


def test_percent_and_decimal_are_equal():
    assert _norm_num("100%") == _norm_num("100.0%")
    assert _norm_num("100%") == _norm_num("100.00")


def test_trailing_zeros():
    assert _norm_num("22.40%") == _norm_num("22.4")
    assert _norm_num("0.00") == _norm_num("0")


def test_sign_is_ignored():
    # 展示口径里「最大回撤 -4.8%」和 facts 的 4.8 是同一个绝对量
    assert _norm_num("-4.8%") == _norm_num("4.8")


def test_plain_numbers_unchanged():
    assert _norm_num("4726970") == "4726970"
    assert _norm_num("0.0421") == "0.0421"


def test_non_numeric_passthrough():
    assert _norm_num("某指标") == "某指标"
    assert _norm_num("") == ""


# —— 量词豁免：数字紧跟时间/计数单位时属口径描述，不是投资结论 ——

def test_measure_word_after_number_is_exempt():
    """「看1年期净值曲线」的 1 是窗口口径，facts 里查不到也不该判成编造。"""
    t = "看1年期净值曲线"
    m = _NUM_TOKEN_RE.search(t)
    assert m and m.group(1) == "1"
    assert _is_measure_word(t, m.end()) is True


def test_hold_days_is_exempt():
    t = "持有5日开盘卖出"
    m = _NUM_TOKEN_RE.search(t)
    assert _is_measure_word(t, m.end()) is True


def test_percent_is_not_exempt():
    """收益率必须可溯源——量词豁免不能把「22.4%」放过去。"""
    t = "年化22.4%"
    m = _NUM_TOKEN_RE.search(t)
    assert m and m.group(1) == "22.4%"
    assert _is_measure_word(t, m.end()) is False


def test_plain_number_without_unit_is_not_exempt():
    assert _is_measure_word("一共7854", 6) is False


def test_multiplier_is_not_exempt():
    """倍数属投资数据（盈亏比 1.15 倍），不能豁免。"""
    t = "盈亏比1.15倍"
    m = _NUM_TOKEN_RE.search(t)
    assert _is_measure_word(t, m.end()) is False
