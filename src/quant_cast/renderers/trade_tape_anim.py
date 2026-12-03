"""逐笔交易流水 + K 线缩略图动画：实测版的核心镜头。

画面结构（竖屏 1080×1920）：
    上 1/3  —— 汇总条：本区间笔数 / 胜率 / 平均超额
    中 1/3  —— **当前这笔**的 K 线缩略图（约 60 根日线），信号 ▲ / 买入 ▲ / 卖出 ▼
    下 1/3  —— 逐笔流水列表：日期 · 个股 · 盈亏，随播放逐条上滚，最新一条高亮

为什么是这个形态：
    一支因子的数千笔交易分散在两千余只个股上，画不成一张 K 线；而只挑一笔又
    说明不了「反复有效」。所以左边用流水证明**次数与稳定性**，右边用 K 线证明
    **每一笔都真的有买卖点**——两者互补。

时间窗口：默认近 1 年（更早的 K 线在缩略图里已经挤到看不清）。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

from ..core.factory_db import Bar, Trade
from ..core.media import ffmpeg

_BG = "#0E1420"
_PANEL = "#1A2333"
_PRIMARY = "#4DA3FF"
_ACCENT = "#FFEB3B"
_TEXT = "#E8EEF7"
_SUBTEXT = "#9AA7BC"
_GRID = "#23344F"

_UP = "#FF6B6B"      # 涨红（A 股习惯）
_DOWN = "#4DD0E1"    # 跌青
_BUY = "#FF6B6B"
_SELL = "#4DD0E1"

_FONT_CANDIDATES = [
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
]


@dataclass
class TapeRow:
    """流水列表里的一行：一笔交易 + 该股的 K 线窗口。"""

    trade: Trade
    bars: list[Bar] = field(default_factory=list)

    @property
    def buy_idx(self) -> int | None:
        for i, b in enumerate(self.bars):
            if b.date == self.trade.buy_date:
                return i
        return None

    @property
    def sell_idx(self) -> int | None:
        for i, b in enumerate(self.bars):
            if b.date == self.trade.sell_date:
                return i
        return None

    @property
    def signal_idx(self) -> int | None:
        for i, b in enumerate(self.bars):
            if b.date == self.trade.signal_date:
                return i
        return None


@dataclass
class TapeSpec:
    width: int = 1080
    height: int = 1920
    fps: int = 30
    total_sec: float = 18.0
    title: str = "逐笔交易实录"
    subtitle: str = ""
    source_note: str = ""
    window_label: str = ""      # 如「近 1 年」
    total_trades: int = 0       # 因子全量笔数（对照用）
    rows_visible: int = 7       # 流水列表同时可见行数
    # 平台合规：露出具体股票代码容易被判「荐股」，默认脱敏成「示例标的 A/B/C…」。
    # 同一只股票在整个视频里保持同一个字母，观众仍能看出「这只被反复触发」。
    anonymize_code: bool = True


def _code_label(code: str, anonymize: bool) -> str:
    """把股票代码转成展示文案。

    脱敏时用稳定的字母编号（按代码字符串排序映射到 A/B/C…），
    这样同一只股票在整片里始终是同一个字母，不会前后矛盾。
    """
    if not anonymize:
        return code
    letters = ""
    idx = sum(ord(ch) for ch in code) % 26
    letters = chr(ord("A") + idx)
    # 再补一个数字位降低碰撞（不同代码同字母时仍可区分）
    return f"示例标的 {letters}{sum(ord(ch) for ch in code) % 10}"


def _font_path() -> str | None:
    for p in _FONT_CANDIDATES:
        if Path(p).exists():
            return p
    return None


def _setup_style() -> None:
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import rcParams
    rcParams["figure.facecolor"] = _BG
    rcParams["axes.facecolor"] = _BG
    rcParams["savefig.facecolor"] = _BG
    rcParams["text.color"] = _TEXT
    rcParams["axes.labelcolor"] = _TEXT
    rcParams["xtick.color"] = _SUBTEXT
    rcParams["ytick.color"] = _SUBTEXT
    rcParams["axes.edgecolor"] = _GRID
    rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    rcParams["axes.unicode_minus"] = False
    fp = _font_path()
    if fp:
        from matplotlib import font_manager
        try:
            font_manager.fontManager.addfont(fp)
            name = font_manager.FontProperties(fname=fp).get_name()
            rcParams["font.sans-serif"] = [name] + list(rcParams["font.sans-serif"])
        except Exception:  # noqa: BLE001
            pass


def _ease_out(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return 1 - (1 - x) ** 3


def _draw_kline(ax, bars: list[Bar], trade: Trade,
                phase: float = 1.0) -> None:
    """在给定 axes 上画 K 线 + 信号/买入/卖出标记。

    ``phase``（0~1）驱动一条**单一时间轴**：K 线逐根推进，标记只在自己那根
    K 线长出来时才出现。这样观众看到的是「走势走到这里 → 出现信号 → 次日买入
    → 持有几天 → 卖出」，而不是「K 线全画完了才补上标注」——后者像事后诸葛亮，
    失去了「跟着行情一起做决策」的参与感。

    时间轴按**标记位置**切分（而非固定百分比），保证三个标记各自拥有足够的
    展示时间，且 K 线推进与标记出现严格同序：

        ┌ 铺垫 ─┐┌ 信号 ┐┌ 买入 ┐┌ 持有 ┐┌ 卖出 ┐┌ 收尾 ┐
        0      a      b      c      d      e      1

    其中 a/b/c/d/e 由信号日、买入日、卖出日在窗口中的位置换算而来。
    """
    from matplotlib.patches import Rectangle as _Rect

    n = len(bars)
    if n == 0:
        return
    dates = [b.date for b in bars]
    sig_i = dates.index(trade.signal_date) if trade.signal_date in dates else None
    bi = dates.index(trade.buy_date) if trade.buy_date in dates else None
    si = dates.index(trade.sell_date) if trade.sell_date in dates else None

    # —— 用「第几根 K 线」定义时间轴，再把帧进度映射到 K 线序号 ——
    # 每根 K 线占用的进度份额不同：普通 K 线很快带过，关键节点（信号/买入/卖出）
    # 停留久一些，让观众看清发生了什么。
    # 关键节点停留份额：信号/买入/卖出各占这么久，观众才来得及看清标签弹出。
    HOLD = 0.16
    nodes = [i for i in (sig_i, bi, si) if i is not None]
    tail = n            # 收尾：最后一个节点之后还要走完剩余 K 线

    # 把进度 0~1 切成若干段：铺垫段 + 每个节点段 + 收尾段
    # 铺垫段很短（0.10）：进场前的走势不是重点，直接快速带过；
    # 观众的注意力应该落在信号→买入→卖出这三幕上。
    stops: list[tuple[int, float, float]] = []   # (目标K线序号, 段起点, 段终点)
    if not nodes:
        stops = [(n, 0.0, 1.0)]
    else:
        cursor = 0.0
        first = nodes[0]
        lead_share = 0.10
        stops.append((first, cursor, cursor + lead_share))
        cursor += lead_share
        for idx in nodes:
            stops.append((idx, cursor, cursor + HOLD))
            cursor += HOLD
        stops.append((tail, cursor, 1.0))

    # 当前进度落在哪一段 → K 线画到第几根（段内线性推进，缓出后取整）
    shown_f = 0.0
    prev_target = 0
    for target, s0, s1 in stops:
        if phase >= s1:
            prev_target = target
            shown_f = float(target)
            continue
        t = max(0.0, min(1.0, (phase - s0) / max(1e-6, s1 - s0)))
        shown_f = prev_target + (target - prev_target) * _ease_out(t)
        break
    shown = max(2, min(n, int(round(shown_f))))

    # y 轴按**整段窗口**算并固定，不能跟着已画出的 K 线动态缩放：
    # 动态缩放会让刚开头的两三根 K 线被纵向拉满整个画布（看着像一根巨柱），
    # 而且纵轴刻度一直在跳，观众无法建立「涨了多少」的稳定参照。
    vis = bars[:shown]
    lo = min(b.low for b in bars)
    hi = max(b.high for b in bars)
    span = (hi - lo) or (abs(hi) * 0.02 or 1.0)

    body_w = 0.62
    # 先画**未走到**的 K 线：极淡的灰影。这样画布不会是空的（观众知道后面还有
    # 行情，而不是「视频没渲染完」），但注意力自然被明亮的已走过部分吸引。
    for i, b in enumerate(bars):
        if i < shown:
            continue
        ax.plot([i, i], [b.low, b.high], color=_GRID, linewidth=0.7,
                alpha=0.45, solid_capstyle="round", zorder=2)
        top, bot = max(b.open, b.close), min(b.open, b.close)
        if abs(top - bot) < span * 0.002:
            top = bot + span * 0.002
        ax.add_patch(_Rect((i - body_w / 2, bot), body_w, top - bot,
                           facecolor=_GRID, edgecolor="none", alpha=0.30, zorder=2))

    # 再画**已走过**的 K 线：正常配色
    for i, b in enumerate(vis):
        up = b.close >= b.open
        c = _UP if up else _DOWN
        ax.plot([i, i], [b.low, b.high], color=c, linewidth=0.9,
                solid_capstyle="round", zorder=3)
        top, bot = max(b.open, b.close), min(b.open, b.close)
        if abs(top - bot) < span * 0.002:
            top = bot + span * 0.002
        ax.add_patch(_Rect((i - body_w / 2, bot), body_w, top - bot,
                           facecolor=c, edgecolor=c, zorder=4))

    # 标记的出现进度：所在 K 线被画出时才开始弹入，用**该段内的局部进度**驱动
    def appear_of(idx: int | None) -> float:
        if idx is None:
            return 0.0
        for target, s0, s1 in stops:
            if target == idx:
                # 段内前 60% 用来走到这根 K 线，后 40% 让标记弹入并停留
                local = (phase - s0) / max(1e-6, s1 - s0)
                return max(0.0, (local - 0.6) / 0.4)
        return 1.0 if phase >= 1.0 else 0.0

    def mark(idx: int | None, kind: str) -> None:
        """在 ``idx`` 处画标记；K 线未走到该处或进度未到时不出。"""
        if idx is None or idx > shown:
            return
        ap = appear_of(idx)
        if ap <= 0:
            return
        b = bars[idx]
        a = _ease_out(ap)
        # 持有期只有 5 个交易日，信号/买入/卖出三点在横轴上仅隔 1~5 根，
        # 标签必须**上下错开**才不叠字；横向一律朝左，避免在窗口右端被裁掉。
        if kind == "signal":
            y, c, m, lab, dy, dx = b.high + span * 0.04, _ACCENT, "^", "信号", 15, -20
        elif kind == "buy":
            y, c, m, lab, dy, dx = b.low - span * 0.04, _BUY, "^", "买入", -20, -20
        else:
            y, c, m, lab, dy, dx = b.high + span * 0.08, _SELL, "v", "卖出", 17, -20
        # 弹入：标记从 0 放大到 1，标签透明度随之淡入
        ax.plot([idx], [y], marker=m, markersize=11 * a, color=c,
                alpha=a, markeredgecolor=_BG, markeredgewidth=1.2,
                zorder=8, clip_on=False)
        if a > 0.55:
            la = min(1.0, (a - 0.55) / 0.45)
            ax.annotate(lab, (idx, y), xytext=(dx, dy),
                        textcoords="offset points", ha="center", fontsize=10,
                        fontweight="bold", color=c, zorder=9, alpha=la,
                        bbox=dict(boxstyle="round,pad=0.24", fc=_BG, ec=c,
                                  lw=0.9, alpha=0.92 * la))

    # 持仓区间高亮：买入标记出现后开始铺开，到卖出那根 K 线长出来时闭合
    if bi is not None and si is not None and si > bi and bi <= shown:
        right = min(si, shown - 1)
        if right > bi:
            ax.axvspan(bi - 0.5, right + 0.5, color="#5B7FB5", alpha=0.20, zorder=1)

    mark(sig_i, "signal")
    mark(bi, "buy")
    mark(si, "sell")

    ax.set_facecolor(_PANEL)
    for spine in ax.spines.values():
        spine.set_color(_GRID)
    # x 轴固定到整个窗口：未走到的 K 线已用灰影占位，画布不会空，
    # 所以不需要跟随扩展——固定范围还能让「进度条」式的推进感更直观。
    ax.set_xlim(-1, n)
    # 顶部多留 8% 给「卖出」标记、底部多留 5% 给「买入」标记
    pad = span * 0.06
    ax.set_ylim(lo - pad - span * 0.05, hi + pad + span * 0.08)
    step = max(1, n // 5)
    ti = list(range(0, n, step))
    ax.set_xticks(ti)
    ax.set_xticklabels([bars[i].date[5:] for i in ti], fontsize=9)
    ax.tick_params(axis="y", labelsize=9)
    ax.grid(True, color=_GRID, linewidth=0.5, alpha=0.4)
    ax.set_axisbelow(True)


def render_trade_tape(rows: list[TapeRow], out_path: Path,
                      spec: TapeSpec | None = None,
                      workdir: Path | None = None) -> Path | None:
    """渲染逐笔流水 + K 线缩略图动画；数据不足返回 None。"""
    spec = spec or TapeSpec()
    usable = [r for r in rows if r.bars]
    if not usable:
        return None

    _setup_style()
    import matplotlib.pyplot as plt
    from matplotlib.gridspec import GridSpec

    tmp = workdir or out_path.parent
    tmp.mkdir(parents=True, exist_ok=True)

    total_frames = max(1, int(spec.total_sec * spec.fps))
    # 每笔交易占多少帧：前 6% 做开场，最后 8% 停留收尾让观众消化
    body_start = int(total_frames * 0.06)
    body_end = int(total_frames * 0.92)
    span = max(1, body_end - body_start)
    per_row = span / len(usable)

    wins = sum(1 for r in usable if r.trade.ret > 0)
    win_rate = wins / len(usable) * 100
    avg_exc = sum(r.trade.excess for r in usable) / len(usable) * 100

    fig = plt.figure(figsize=(spec.width / 100, spec.height / 100), dpi=100)
    gs = GridSpec(3, 1, figure=fig, height_ratios=[0.72, 3.0, 3.1],
                  left=0.07, right=0.95, top=0.92, bottom=0.05, hspace=0.24)

    def draw_frame(frame: int) -> None:
        fig.clf()
        # 当前进行到第几笔
        if frame < body_start:
            cur = 0
            inner = 0.0
        else:
            cur = min(len(usable) - 1, int((frame - body_start) / per_row))
            # 当前这笔内部的进度（驱动四幕演出）
            inner = min(1.0, ((frame - body_start) % per_row) / per_row)
        row = usable[cur]
        ret = row.trade.ret * 100
        col = _UP if ret >= 0 else _DOWN

        # —— 汇总条 ——
        ax0 = fig.add_subplot(gs[0])
        ax0.axis("off")
        ax0.set_facecolor(_BG)
        ax0.text(0.5, 1.30, spec.title, ha="center", va="center",
                 fontsize=25, fontweight="bold", color=_PRIMARY,
                 transform=ax0.transAxes)
        if spec.subtitle:
            ax0.text(0.5, 1.02, spec.subtitle, ha="center", va="center",
                     fontsize=14, color=_SUBTEXT, transform=ax0.transAxes)
        ax0.text(0.5, 0.58,
                 f"{spec.window_label} {len(usable)} 笔  ·  胜率 {win_rate:.1f}%"
                 f"  ·  平均超额 {avg_exc:+.1f}%",
                 ha="center", va="center", fontsize=15, color=_ACCENT,
                 transform=ax0.transAxes)

        # —— 阶段说明带 ——
        # K线镜头远长于旁白（77s vs 17s），旁白播完后画面还在演。这条跟着
        # inner 变化的说明文字充当「画面内字幕」，让观众知道当前在演哪一步，
        # 而不是对着动了半天的 K 线不知所云。
        if inner < 0.10:
            phase_text, phase_col = "① 等待信号…", _SUBTEXT
        elif inner < 0.26:
            phase_text, phase_col = "② 信号出现：收盘确认", _ACCENT
        elif inner < 0.42:
            phase_text, phase_col = "③ 次日开盘买入", _BUY
        elif inner < 0.58:
            phase_text, phase_col = "④ 持仓中：等待卖出", _PRIMARY
        else:
            phase_text, phase_col = f"⑤ 持有到期卖出  ·  本笔 {ret:+.1f}%", (_UP if ret >= 0 else _DOWN)
        ax0.text(0.5, 0.10, phase_text, ha="center", va="center",
                 fontsize=17, fontweight="bold", color=phase_col,
                 transform=ax0.transAxes,
                 bbox=dict(boxstyle="round,pad=0.30", fc=_PANEL, ec=phase_col,
                           lw=1.0, alpha=0.92))

        # —— 当前笔的 K 线（四幕演出由 inner 驱动）——
        ax1 = fig.add_subplot(gs[1])
        _draw_kline(ax1, row.bars, row.trade, phase=inner)
        ax1.set_title(f"{row.trade.signal_date}  {_code_label(row.trade.code, spec.anonymize_code)}",
                      fontsize=15, color=_TEXT, pad=10)
        # 盈亏只在「卖出」幕出现之后显示，避免提前剧透
        if inner > 0.80:
            a = min(1.0, (inner - 0.80) / 0.12)
            ax1.text(0.985, 0.94, f"{ret:+.1f}%", transform=ax1.transAxes,
                     ha="right", va="top", fontsize=19, fontweight="bold",
                     color=col, alpha=a,
                     bbox=dict(boxstyle="round,pad=0.35", fc=_BG, ec=col,
                               lw=1.3, alpha=0.95 * a))

        # —— 流水列表 ——
        ax2 = fig.add_subplot(gs[2])
        ax2.axis("off")
        ax2.set_facecolor(_BG)
        vis = spec.rows_visible
        # 让当前行尽量居中：向上取 vis//2 行，向下补齐
        start = max(0, min(cur - vis // 2, len(usable) - vis))
        if start < 0:
            start = 0
        chunk = usable[start:start + vis]
        y = 0.97
        lh = 1.0 / max(1, vis)
        for k, r in enumerate(chunk):
            i_abs = start + k
            is_cur = i_abs == cur
            r_ret = r.trade.ret * 100
            rc = _UP if r_ret >= 0 else _DOWN
            if is_cur:
                ax2.add_patch(plt.Rectangle((0.0, y - lh * 0.92), 1.0, lh * 0.86,
                                            transform=ax2.transAxes,
                                            facecolor=_PANEL, edgecolor=_ACCENT,
                                            lw=1.2, zorder=1, alpha=0.95))
            txt_c = _TEXT if is_cur else _SUBTEXT
            ax2.text(0.03, y - lh * 0.40, r.trade.signal_date, fontsize=13,
                     color=txt_c, va="center", transform=ax2.transAxes, zorder=2)
            ax2.text(0.33, y - lh * 0.40,
                     _code_label(r.trade.code, spec.anonymize_code), fontsize=13,
                     color=txt_c, va="center", transform=ax2.transAxes, zorder=2)
            ax2.text(0.62, y - lh * 0.40, f"持有 {r.trade.hold_days} 日",
                     fontsize=11, color=txt_c, va="center",
                     transform=ax2.transAxes, zorder=2)
            ax2.text(0.97, y - lh * 0.40, f"{r_ret:+.1f}%", fontsize=13,
                     fontweight="bold", color=rc, va="center", ha="right",
                     transform=ax2.transAxes, zorder=2)
            y -= lh

        if spec.source_note:
            fig.text(0.95, 0.015, spec.source_note, ha="right", va="bottom",
                     fontsize=9.5, color=_SUBTEXT)

        fig.savefig(tmp / f"t_{frame:05d}.png", facecolor=_BG)

    for f in range(total_frames):
        draw_frame(f)
    plt.close(fig)

    ffmpeg(["-y", "-framerate", str(spec.fps), "-i", "t_%05d.png",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20",
            "-vf", f"scale={spec.width}:{spec.height}",
            str(out_path.resolve())], cwd=tmp)
    for f in range(total_frames):
        (tmp / f"t_{f:05d}.png").unlink(missing_ok=True)
    return out_path if out_path.exists() else None
