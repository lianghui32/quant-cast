"""因子工厂库的**只读**访问：取逐笔交易明细与个股 K 线。

为什么 quant-cast 要直连上游库：
    Factor-Factory 导出的内容包里只有**聚合指标 + 预渲染好的静态 PNG**
    （figures/nav.png、trades_hist.png、case_kline.png），没有逐笔明细。
    而「实测版」要展示真实的个股买卖点交易过程，必须拿到：
      - 逐笔交易明细（signal_date / buy_date / sell_date / code / ret / excess）
      - 对应个股的日线 OHLC（用于画 K 线）
    这两样都已在因子工厂库里，只读取用即可，**无需改动上游导出逻辑**。

安全约束：
    - 一律以 ``mode=ro&immutable=1`` 只读打开，绝不写库（受限会话下写会 EPERM）。
    - 库文件不存在、表缺失、无缓存行时一律返回空，由调用方 fail-soft 降级。
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

# 因子工厂默认库位置（可用环境变量 FACTORY_DB 覆盖）
DEFAULT_DB = Path(r"D:\Axm\股票助手\Factor-Factory\data\gpzs.db")


@dataclass
class Trade:
    """一笔完整交易：信号日确认 → 次日开盘买入 → 持有 N 日后开盘卖出。"""

    signal_date: str
    buy_date: str
    sell_date: str
    code: str
    ret: float          # 本笔净收益（已扣成本）
    excess: float       # 相对基准的超额

    @property
    def hold_days(self) -> int:
        """持有交易日数（粗算，仅用于展示；精确值由上游 exit_row - buy_row 给）。"""
        return 5  # 由导出时的 holding 参数决定，这里不猜，展示层用 facts 里的口径


@dataclass
class Bar:
    """一根日线。"""

    date: str
    open: float
    high: float
    low: float
    close: float


@dataclass
class CaseTrade:
    """一个可演绎的案例：某笔交易 + 该股信号前后的 K 线。"""

    trade: Trade
    bars: list[Bar] = field(default_factory=list)

    @property
    def signal_index(self) -> int | None:
        """信号日在 bars 里的下标。"""
        for i, b in enumerate(self.bars):
            if b.date == self.trade.signal_date:
                return i
        return None

    @property
    def buy_index(self) -> int | None:
        for i, b in enumerate(self.bars):
            if b.date == self.trade.buy_date:
                return i
        return None

    @property
    def sell_index(self) -> int | None:
        for i, b in enumerate(self.bars):
            if b.date == self.trade.sell_date:
                return i
        return None

    @property
    def is_complete(self) -> bool:
        """三个标记点都落在 K 线区间内，才适合演绎。"""
        return None not in (self.signal_index, self.buy_index, self.sell_index)


def _connect(db: Path) -> sqlite3.Connection | None:
    """只读连接；文件不存在或打不开返回 None。"""
    if not db.exists():
        return None
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro&immutable=1", uri=True)
        con.row_factory = sqlite3.Row
        return con
    except sqlite3.Error:
        return None


def load_trades(db: Path, factor_id: str, *, top_pct: float = 0.05,
                holding: int = 5, limit: int = 200) -> list[Trade]:
    """取该因子的逐笔交易明细（按超额降序的代表样本）。

    对应 factor_signal_backtest.trades_json["sample"]。无缓存行返回空列表。
    """
    con = _connect(db)
    if con is None:
        return []
    try:
        cur = con.execute(
            "SELECT trades_json FROM factor_signal_backtest "
            "WHERE factor_id=? AND top_pct=? AND holding=? "
            "ORDER BY computed_at DESC LIMIT 1",
            (factor_id, top_pct, holding),
        )
        row = cur.fetchone()
        if not row or not row["trades_json"]:
            return []
        blob = json.loads(row["trades_json"])
    except (sqlite3.Error, ValueError):
        return []
    finally:
        con.close()

    out: list[Trade] = []
    for s in (blob.get("sample") or [])[:limit]:
        try:
            out.append(Trade(
                signal_date=str(s["signal_date"]),
                buy_date=str(s["buy_date"]),
                sell_date=str(s["sell_date"]),
                code=str(s["code"]),
                ret=float(s.get("ret") or 0.0),
                excess=float(s.get("excess") or 0.0),
            ))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def load_all_trades(db: Path, factor_id: str, *, top_pct: float = 0.05,
                    holding: int = 5) -> list[Trade]:
    """取该因子的**全量**逐笔交易（chronological）。

    对应 trades_json["all"]（上游上限 5 万笔，超出会截断）。这是「全市场视角」
    展示买卖点的基础——sample 只有 200 笔且按超额排序，看不出时间分布。
    """
    con = _connect(db)
    if con is None:
        return []
    try:
        cur = con.execute(
            "SELECT trades_json FROM factor_signal_backtest "
            "WHERE factor_id=? AND top_pct=? AND holding=? "
            "ORDER BY computed_at DESC LIMIT 1",
            (factor_id, top_pct, holding),
        )
        row = cur.fetchone()
        if not row or not row["trades_json"]:
            return []
        raw = (json.loads(row["trades_json"]).get("all") or [])
    except (sqlite3.Error, ValueError):
        return []
    finally:
        con.close()

    out: list[Trade] = []
    for s in raw:
        try:
            out.append(Trade(
                signal_date=str(s["signal_date"]),
                buy_date=str(s["buy_date"]),
                sell_date=str(s["sell_date"]),
                code=str(s["code"]),
                ret=float(s.get("ret") or 0.0),
                excess=float(s.get("excess") or 0.0),
            ))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def load_nav(db: Path, factor_id: str, *, period: str = "all") -> list[tuple[str, float]]:
    """取因子净值序列 [(日期, 净值), ...]，按日期升序。无数据返回空列表。

    period: 1m/3m/6m/1y/all（与 factor_performance 表口径一致）。
    """
    con = _connect(db)
    if con is None:
        return []
    try:
        cur = con.execute(
            "SELECT nav_series FROM factor_performance WHERE factor_id=? AND period=?",
            (factor_id, period),
        )
        row = cur.fetchone()
        if not row or not row["nav_series"]:
            return []
        raw = json.loads(row["nav_series"])
    except (sqlite3.Error, ValueError):
        return []
    finally:
        con.close()

    out: list[tuple[str, float]] = []
    for p in raw:
        try:
            out.append((str(p["date"]), float(p["nav"])))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def thin_trades_by_month(trades: list[Trade], per_month: int = 8) -> list[Trade]:
    """按自然月抽稀：每月至多留 ``per_month`` 笔，保留完整时间跨度。

    抽稀规则（保形态而非保顺序）：每月内按 |超额| 降序取前 N 笔，再按信号日
    还原时间序。这样既压住笔数让画面可读，又留住每月最有代表性的交易，
    不会因为简单「隔 k 取一」而丢掉极端值。
    """
    if per_month <= 0 or not trades:
        return list(trades)
    buckets: dict[str, list[Trade]] = {}
    for t in trades:
        buckets.setdefault(t.signal_date[:7], []).append(t)
    kept: list[Trade] = []
    for month in sorted(buckets):
        month_trades = sorted(buckets[month], key=lambda x: abs(x.excess), reverse=True)
        kept.extend(month_trades[:per_month])
    kept.sort(key=lambda x: (x.signal_date, x.code))
    return kept

    out: list[Trade] = []
    for s in (blob.get("sample") or [])[:limit]:
        try:
            out.append(Trade(
                signal_date=str(s["signal_date"]),
                buy_date=str(s["buy_date"]),
                sell_date=str(s["sell_date"]),
                code=str(s["code"]),
                ret=float(s.get("ret") or 0.0),
                excess=float(s.get("excess") or 0.0),
            ))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def load_bars(db: Path, code: str, *, before: int = 24, after: int = 13,
              signal_date: str) -> list[Bar]:
    """取个股信号日前后各若干根日线（默认前 24 后 13，与上游 case_kline 口径一致）。"""
    con = _connect(db)
    if con is None:
        return []
    try:
        # 先定位信号日的行号，再取窗口——避免用日期字符串做偏移（停牌会错位）
        cur = con.execute(
            "SELECT trade_date FROM stock_daily WHERE code=? ORDER BY trade_date", (code,))
        dates = [r["trade_date"] for r in cur.fetchall()]
        if not dates:
            return []
        try:
            idx = dates.index(signal_date)
        except ValueError:
            return []
        lo, hi = max(0, idx - before), min(len(dates), idx + after)
        window = dates[lo:hi]
        if not window:
            return []
        cur = con.execute(
            "SELECT trade_date,open,high,low,close FROM stock_daily "
            "WHERE code=? AND trade_date BETWEEN ? AND ? ORDER BY trade_date",
            (code, window[0], window[-1]),
        )
        rows = cur.fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()

    bars: list[Bar] = []
    for r in rows:
        try:
            bars.append(Bar(date=str(r["trade_date"]), open=float(r["open"]),
                            high=float(r["high"]), low=float(r["low"]),
                            close=float(r["close"])))
        except (TypeError, ValueError):
            continue
    return bars


def load_bars_batch(db: Path, requests: list[tuple[str, str]], *,
                    before: int = 24, after: int = 13) -> dict[tuple[str, str], list[Bar]]:
    """批量取多只个股的 K 线窗口，一次全表扫描完成。

    requests: [(code, signal_date), ...]
    返回 {(code, signal_date): [Bar, ...]}。

    为什么需要批量版：逐笔流水镜头要为**每一笔**交易取一次 K 线。逐笔调用
    load_bars 会把整张 stock_daily 反复扫（5229 只 × 数千笔），而这里一次性
    把涉及的股票全部读进内存再切窗口，几十秒能压到一秒级。
    """
    if not requests:
        return {}
    codes = sorted({c for c, _ in requests})
    con = _connect(db)
    if con is None:
        return {}
    try:
        placeholders = ",".join("?" * len(codes))
        cur = con.execute(
            f"SELECT code,trade_date,open,high,low,close FROM stock_daily "
            f"WHERE code IN ({placeholders}) ORDER BY code,trade_date",
            codes,
        )
        by_code: dict[str, list[Bar]] = {}
        for r in cur.fetchall():
            try:
                by_code.setdefault(str(r["code"]), []).append(
                    Bar(date=str(r["trade_date"]), open=float(r["open"]),
                        high=float(r["high"]), low=float(r["low"]),
                        close=float(r["close"])))
            except (TypeError, ValueError):
                continue
    except sqlite3.Error:
        return {}
    finally:
        con.close()

    out: dict[tuple[str, str], list[Bar]] = {}
    for code, sig in requests:
        bars = by_code.get(code) or []
        if not bars:
            continue
        dates = [b.date for b in bars]
        try:
            idx = dates.index(sig)
        except ValueError:
            continue
        lo, hi = max(0, idx - before), min(len(bars), idx + after)
        out[(code, sig)] = bars[lo:hi]
    return out


def pick_case(db: Path, factor_id: str, *, top_pct: float = 0.05, holding: int = 5,
              prefer_positive: bool = True) -> CaseTrade | None:
    """挑一笔适合演绎的案例：优先超额为正、且买卖点都落在 K 线区间内的交易。

    从超额降序的样本里依次尝试，返回第一个「三点齐全」的案例；全不满足返回 None。
    """
    trades = load_trades(db, factor_id, top_pct=top_pct, holding=holding)
    if not trades:
        return None
    ordered = [t for t in trades if t.excess > 0] if prefer_positive else trades
    for t in ordered or trades:
        bars = load_bars(db, t.code, signal_date=t.signal_date)
        case = CaseTrade(trade=t, bars=bars)
        if case.is_complete:
            return case
    return None
