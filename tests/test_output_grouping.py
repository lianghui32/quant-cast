"""一支因子一个文件夹：分组目录名与版本子目录名的规则。

背景：同一支因子的多个版本（因子介绍版/因子实测版）以前平铺在 data/output/ 根下，
看不出哪两条是一对。现在收进 data/output/<日期>_<因子名>/<版本>/ 下。
"""
from __future__ import annotations

from quant_cast.stages.s8_publish import _slug, _version_label


def test_version_label_is_chinese_and_filesystem_safe():
    assert _version_label("quant_sci") == "因子介绍版"
    assert _version_label("factor_backtest") == "因子实测版"


def test_version_label_unknown_profile_falls_back_to_name():
    assert _version_label("whatever") == "whatever"


def test_slug_strips_path_illegal_chars_and_spaces():
    assert _slug("年化22.4% 逐笔超额-0.04%") == "年化22.4%逐笔超额-0.04%"
    assert _slug("a/b:c*d?e") == "abcde"
    assert _slug("") == "untitled"
    assert _slug("   ") == "untitled"


def test_slug_truncates_to_limit():
    assert len(_slug("一" * 100, 24)) == 24
