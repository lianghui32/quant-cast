"""实测版「逐笔流水 + K 线买卖点」动画：抽稀、批量取 K 线、镜头注入的规则。

背景：实测版原来和介绍版观感雷同（都是静态卡片）。现在实测版的核心镜头是
**逐笔交易实录**——左侧流水列表逐条上滚，右侧对应那只股的 K 线，三点标记俱全。

为什么不画单只个股的 K 线：
    一支因子的数千笔交易分散在两千余只个股上，画不成一张 K 线；而只挑一笔又
    说明不了「反复有效」。所以流水证次数、K 线证每笔都真有买卖点。

本文件锁住三条关键规则：抽稀保住时间跨度与极端值、批量取 K 线正确切窗口、
注入只发生在启用 kline_anim 的 profile。
"""
from __future__ import annotations

import json

from quant_cast.core.factory_db import Bar, Trade, thin_trades_by_month
from quant_cast.core.schemas import ArticleDoc, Scene, SceneType, SceneVisual, Storyboard
from quant_cast.renderers.trade_tape_anim import TapeRow, TapeSpec


def _trade(date: str, excess: float = 0.01, code: str = "sh600000") -> Trade:
    return Trade(signal_date=date, buy_date=date, sell_date=date,
                 code=code, ret=excess, excess=excess)


def _bars(dates: list[str]) -> list[Bar]:
    return [Bar(date=d, open=10.0, high=11.0, low=9.0, close=10.5) for d in dates]


# ---------------------------------------------------------------- 抽稀

def test_thin_keeps_every_month_present():
    """抽稀不能丢月份——时间跨度的完整性是「反复触发」这个论点的前提。"""
    trades = [_trade(f"2026-{m:02d}-15") for m in range(1, 13)]
    kept = thin_trades_by_month(trades, per_month=1)
    assert len(kept) == 12
    assert [t.signal_date[:7] for t in kept] == [f"2026-{m:02d}" for m in range(1, 13)]


def test_thin_caps_per_month_and_keeps_extremes():
    """每月超出上限时，保留 |超额| 最大的那几笔（保形态而非简单隔 k 取一）。"""
    trades = [_trade("2026-03-10", excess=0.001),
              _trade("2026-03-11", excess=0.9),      # 极端值，必须留下
              _trade("2026-03-12", excess=-0.8),     # 极端值，必须留下
              _trade("2026-03-13", excess=0.002)]
    kept = thin_trades_by_month(trades, per_month=2)
    assert len(kept) == 2
    assert {round(t.excess, 1) for t in kept} == {0.9, -0.8}


def test_thin_result_is_chronological():
    trades = [_trade("2026-05-01"), _trade("2026-01-01"), _trade("2026-03-01")]
    kept = thin_trades_by_month(trades, per_month=5)
    assert [t.signal_date for t in kept] == ["2026-01-01", "2026-03-01", "2026-05-01"]


def test_thin_zero_means_no_thinning():
    trades = [_trade("2026-01-01"), _trade("2026-01-02")]
    assert len(thin_trades_by_month(trades, per_month=0)) == 2


def test_thin_empty_input():
    assert thin_trades_by_month([], per_month=8) == []


# ---------------------------------------------------------------- TapeRow 定位

def test_tape_row_locates_three_markers():
    trade = Trade(signal_date="2026-01-05", buy_date="2026-01-06",
                  sell_date="2026-01-09", code="sh600000", ret=0.05, excess=0.03)
    bars = _bars([f"2026-01-{i:02d}" for i in range(1, 11)])
    row = TapeRow(trade=trade, bars=bars)
    assert (row.signal_idx, row.buy_idx, row.sell_idx) == (4, 5, 8)


def test_tape_row_missing_marker_returns_none():
    """买卖点不在 K 线窗口内时返回 None——调用方据此跳过该行。"""
    trade = Trade(signal_date="2026-01-05", buy_date="2026-01-06",
                  sell_date="2026-02-09", code="sh600000", ret=0.05, excess=0.03)
    row = TapeRow(trade=trade, bars=_bars([f"2026-01-{i:02d}" for i in range(1, 11)]))
    assert row.signal_idx == 4
    assert row.sell_idx is None


def test_tape_spec_defaults_are_vertical():
    spec = TapeSpec()
    assert spec.width == 1080 and spec.height == 1920
    assert spec.total_sec > 0 and spec.rows_visible > 0


# ---------------------------------------------------------------- 代码脱敏

def test_code_label_anonymizes_when_enabled():
    """平台合规：露出代码易被判荐股，默认脱敏成「示例标的」。"""
    from quant_cast.renderers.trade_tape_anim import _code_label
    lab = _code_label("sh603389", True)
    assert "sh603389" not in lab
    assert "示例标的" in lab


def test_code_label_keeps_code_when_disabled():
    from quant_cast.renderers.trade_tape_anim import _code_label
    assert _code_label("sh603389", False) == "sh603389"


def test_code_label_stable_for_same_code():
    """同一只股票在整片里必须是同一个代号，否则观众会以为换了标的。"""
    from quant_cast.renderers.trade_tape_anim import _code_label
    assert _code_label("sh603389", True) == _code_label("sh603389", True)


def test_tape_spec_anonymizes_by_default():
    assert TapeSpec().anonymize_code is True


# ---------------------------------------------------------------- 镜头注入

def _storyboard_with_case_chart() -> Storyboard:
    return Storyboard(title="测试", scenes=[
        Scene(id=1, type=SceneType.HOOK_TEXT, narration="钩子"),
        Scene(id=2, type=SceneType.CHART,
              visual=SceneVisual(caption="信号案例", image_path="/x/case_kline.png")),
        Scene(id=3, type=SceneType.DISCLAIMER, narration="不构成投资建议"),
    ])


class _Cfg:
    """最小配置替身：只带注入逻辑读到的字段。"""

    def __init__(self, kline_anim: bool, douyin_safe: bool = True):
        self.profile = {"kline_anim": kline_anim}
        self._qc = {"douyin_safe": douyin_safe}

    def get(self, key, default=None):
        return self._qc if key == "qc" else default


def _article(tmp_path, factor_id: str = "ai_f_test") -> ArticleDoc:
    (tmp_path / "meta.json").write_text(
        json.dumps({"targets": {"factor_id": factor_id}}), encoding="utf-8")
    return ArticleDoc(title="测试文章", blocks=[], source_path=str(tmp_path / "article.md"))


def test_inject_replaces_case_chart_when_enabled(tmp_path):
    from quant_cast.stages.s2_script_storyboard import _inject_kline_scene

    sb = _storyboard_with_case_chart()
    out = _inject_kline_scene(sb, _Cfg(True), _article(tmp_path))
    chart = next(s for s in out.scenes if s.type == SceneType.CHART)
    assert chart.visual.kline_case is True
    assert chart.visual.kline_factor_id == "ai_f_test"
    assert "K线" in chart.narration or "K 线" in chart.narration
    assert len(out.scenes) == 3  # 就地替换，不新增镜头


def test_inject_skipped_when_disabled(tmp_path):
    from quant_cast.stages.s2_script_storyboard import _inject_kline_scene

    sb = _storyboard_with_case_chart()
    out = _inject_kline_scene(sb, _Cfg(False), _article(tmp_path))
    assert not any(s.visual.kline_case for s in out.scenes)


def test_inject_inserts_before_disclaimer_when_no_case_chart(tmp_path):
    from quant_cast.stages.s2_script_storyboard import _inject_kline_scene

    sb = Storyboard(title="测试", scenes=[
        Scene(id=1, type=SceneType.HOOK_TEXT, narration="钩子"),
        Scene(id=2, type=SceneType.DISCLAIMER, narration="免责"),
    ])
    out = _inject_kline_scene(sb, _Cfg(True), _article(tmp_path))
    assert [s.type for s in out.scenes] == [
        SceneType.HOOK_TEXT, SceneType.CHART, SceneType.DISCLAIMER]
    assert out.scenes[1].visual.kline_case is True
    assert [s.id for s in out.scenes] == [1, 2, 3]  # id 重排


def test_inject_lands_before_summary_when_no_case_chart(tmp_path):
    """无案例图卡时，实盘案例镜头要插在「总结/免责」之前（故事线中后段）。

    回归背景：免责只有 3-4 秒，若把实录插在它前面，K 线实际成了末镜——
    观众看 50 多秒铺垫才等到核心内容，且演完没有任何收尾缓冲。现在统一插在
    总结/免责之前，让「回测成绩 → 实盘案例 → 边界风险」收尾。
    """
    from quant_cast.stages.s2_script_storyboard import _inject_kline_scene

    sb = Storyboard(title="测试", scenes=[
        Scene(id=1, type=SceneType.HOOK_TEXT, narration="钩子"),
        Scene(id=2, type=SceneType.CHART, narration="净值"),
        Scene(id=3, type=SceneType.TEXT_CARD, narration="指标"),
        Scene(id=4, type=SceneType.CHART, narration="逐笔概览"),
        Scene(id=5, type=SceneType.TEXT_CARD, narration="口径"),
        Scene(id=6, type=SceneType.SUMMARY, narration="收尾"),
        Scene(id=7, type=SceneType.DISCLAIMER, narration="免责"),
    ])
    out = _inject_kline_scene(sb, _Cfg(True), _article(tmp_path))
    pos = next(i for i, s in enumerate(out.scenes) if s.visual.kline_case)
    assert out.scenes[pos + 1].type == SceneType.SUMMARY, "K线镜头后应接总结"
    # 后面必须留收尾镜头，而不是直接接免责
    assert out.scenes[-1].type == SceneType.DISCLAIMER
    assert len(out.scenes) - pos > 2


def test_inject_never_inserts_at_position_zero(tmp_path):
    """极端短分镜（只有免责）时也不能插到第 0 位——片头钩子必须保住。"""
    from quant_cast.stages.s2_script_storyboard import _inject_kline_scene

    sb = Storyboard(title="测试", scenes=[
        Scene(id=1, type=SceneType.DISCLAIMER, narration="免责"),
    ])
    out = _inject_kline_scene(sb, _Cfg(True), _article(tmp_path))
    assert out.scenes[0].type == SceneType.DISCLAIMER
    assert out.scenes[1].visual.kline_case is True


def test_inject_noop_without_factor_id(tmp_path):
    """内容包没有 factor_id 时不该插动画（无从演绎）。"""
    from quant_cast.stages.s2_script_storyboard import _inject_kline_scene

    (tmp_path / "meta.json").write_text("{}", encoding="utf-8")
    article = ArticleDoc(title="测试文章", blocks=[],
                         source_path=str(tmp_path / "article.md"))
    out = _inject_kline_scene(_storyboard_with_case_chart(), _Cfg(True), article)
    assert not any(s.visual.kline_case for s in out.scenes)


# ---------------------------------------------------------------- s6 辅助

def test_shift_date_moves_backwards():
    from quant_cast.stages.s6_compose import _shift_date
    assert _shift_date("2026-11-25", -365) == "2025-11-25"
    assert _shift_date("2026-01-01", -1) == "2025-12-31"


def test_shift_date_bad_input_returns_original():
    """日期解析失败时原样返回，让时间窗口退化为全量而不是崩掉出片。"""
    from quant_cast.stages.s6_compose import _shift_date
    assert _shift_date("not-a-date", -30) == "not-a-date"


def test_latest_signal_picks_max():
    from quant_cast.stages.s6_compose import _latest_signal
    trades = [_trade("2026-01-01"), _trade("2026-09-09"), _trade("2025-05-05")]
    assert _latest_signal(trades) == "2026-09-09"
    assert _latest_signal([]) == "2099-01-01"


# ---------------------------------------------------------------- 字幕时间轴

def test_srt_retime_maps_scene_start_to_video_axis():
    """镜头视频长于旁白时，后续字幕必须跟着后移，否则「K线出来后字幕对不上」。

    s5 按旁白时长累加（30+17=47s），s6 按视频时长拼接（30+77=107s）。
    镜6 的字幕在旁白轴 47s，成片轴应在 107s 附近。
    """
    import re
    from quant_cast.stages.s6_compose import _retime_srt_for_durations

    srt = ("1\n00:00:30,000 --> 00:00:31,000\n镜5旁白\n"
           "2\n00:00:47,000 --> 00:00:48,000\n镜6旁白\n")
    out = _retime_srt_for_durations(
        srt, narr_durations=[30.0, 17.0, 6.0],
        video_durations=[30.0, 77.0, 6.0], cross=0.0)
    ts = re.findall(r"(\d{2}:\d{2}:\d{2},\d{3}) --> ", out)
    assert ts[0] == "00:00:30,000"          # 长镜头自身内部不平移
    assert ts[1] == "00:01:47,000"          # 后续镜头后移 60s


def test_srt_retime_keeps_normal_scenes_unchanged():
    """视频时长≈旁白时长时，映射不应改变普通镜头的字幕位置。"""
    import re
    from quant_cast.stages.s6_compose import _retime_srt_for_durations

    srt = "1\n00:00:02,000 --> 00:00:03,000\n字幕\n"
    out = _retime_srt_for_durations(
        srt, narr_durations=[5.0, 5.0], video_durations=[5.0, 5.0], cross=0.0)
    assert re.findall(r"(\d{2}:\d{2}:\d{2},\d{3}) --> ", out)[0] == "00:00:02,000"


def test_srt_retime_accounts_for_xfade_shrink():
    """xfade 每接点收缩 cross，字幕也要相应提前。"""
    import re
    from quant_cast.stages.s6_compose import _retime_srt_for_durations

    srt = "1\n00:00:06,000 --> 00:00:07,000\n字幕\n"
    out = _retime_srt_for_durations(
        srt, narr_durations=[5.0, 5.0], video_durations=[5.0, 5.0], cross=0.4)
    # 第2镜视频起点 = 5 - 0.4 = 4.6；镜内偏移 1s → 5.6s
    assert re.findall(r"(\d{2}:\d{2}:\d{2},\d{3}) --> ", out)[0] == "00:00:05,600"
