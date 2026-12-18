"""MFE / MAE path reconstruction for the BT registry (#163 WP-BT1).

MT4 reports carry no per-trade excursion, so the path is rebuilt from ``.hst``
bars. Two things decide whether the result may be shown at all:

* **Precision ladder** -- ``M1`` > ``TF_BAR`` > ``H1_COARSE`` > ``D1_COARSE`` >
  ``UNAVAILABLE``. Every trade and basket records which rung it used, so a
  coarse value can never be mistaken for an exact one.
* **Alignment gate** -- ``.hst`` bars are Bid; a Buy opens and a Sell closes at
  Ask (``Bid + spread``), so Ask fills get a wide upper tolerance. If fewer
  than 95 % of fills sit inside their bar the whole run is marked
  ``PATH_ALIGNMENT_FAIL`` and treated as unavailable rather than reported with
  numbers from the wrong broker or time zone.

Money conversion uses a run-level median (``unit_value_per_lot``), never a
per-trade division: a break-even close would divide by zero and a swap-flipped
cent would invert the sign.
"""

from __future__ import annotations

from bisect import bisect_right
from datetime import datetime
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from ..martingale.hst_reader import read_hst, read_hst_header
from ..martingale.ingest import Trade as IngestTrade
from .mt4_htm_parser import (
    TF_MINUTES,
    Basket,
    TradeRow,
    bt_pip_size,
    iso_minutes,
)

PERIOD_NAME = {1: "M1", 5: "M5", 15: "M15", 30: "M30", 60: "H1", 240: "H4", 1440: "D1",
               10080: "W1", 43200: "MN1"}
#: Rungs tried in order: M1, the tested timeframe, then H1 and D1 as coarse fallbacks.
LADDER = (1, "TF", 60, 1440)
ALIGN_MIN_RATIO = 0.95
BID_TOL_POINTS = 2
#: Ask fills may sit above the bar high by the spread (AGY correction 3).
#: In price the limits are FX 0.0008 and gold 2.00; gold's pip is 0.01 since the
#: 2026-12-18 ruling, so its figure is 200 pips, not 20.
ASK_UPPER_TOL_PIPS = {"XAU": 200.0, "FX": 8.0}
CONTRACT_SIZE = {"FX": 100_000.0, "XAU": 100.0}   # base units / oz per 1 lot
UNAVAILABLE = "UNAVAILABLE"
ALIGN_FAIL = "PATH_ALIGNMENT_FAIL"


# --------------------------------------------------------------------------- #
# History access
# --------------------------------------------------------------------------- #
class Series:
    """One ``.hst`` file as parallel arrays (chronological)."""

    __slots__ = ("period", "digits", "epochs", "open", "high", "low", "close")

    def __init__(self, epochs: Sequence[int], opens: Sequence[float], highs: Sequence[float],
                 lows: Sequence[float], closes: Sequence[float], period: int, digits: int):
        self.epochs = list(epochs)
        self.open = list(opens)
        self.high = list(highs)
        self.low = list(lows)
        self.close = list(closes)
        self.period = period
        self.digits = digits

    def __len__(self) -> int:
        return len(self.epochs)

    def index_at(self, epoch_sec: int) -> Optional[int]:
        """Bar containing ``epoch_sec`` (last bar whose open time is <= it)."""
        if not self.epochs or epoch_sec < self.epochs[0]:
            return None
        i = bisect_right(self.epochs, epoch_sec) - 1
        return i

    def covers(self, start_min: int, end_min: int) -> bool:
        """True when bars span ``[start_min, end_min]`` (wall-clock minutes)."""
        if not self.epochs:
            return False
        return self.epochs[0] <= start_min * 60 and self.epochs[-1] >= end_min * 60 - self.period * 60


class HistorySource:
    """``.hst`` files under one MT4 ``history/<server>`` directory.

    Symbol, period and digits come from each file header, never its name.
    """

    def __init__(self, history_dir: str):
        import glob
        import os

        self.history_dir = history_dir
        self._paths: Dict[Tuple[str, int], str] = {}
        for path in sorted(glob.glob(os.path.join(history_dir, "*.hst"))):
            try:
                hdr = read_hst_header(path)
            except OSError:
                continue
            if hdr is None:
                continue
            self._paths.setdefault((hdr.symbol, hdr.period), path)
        self._cache: Dict[Tuple[str, int], Optional[Series]] = {}

    def periods(self, symbol: str) -> List[int]:
        return sorted(p for (s, p) in self._paths if s == symbol)

    def series(self, symbol: str, period: int) -> Optional[Series]:
        key = (symbol, period)
        if key in self._cache:
            return self._cache[key]
        path = self._paths.get(key)
        series = None
        if path:
            recs = read_hst(path)
            series = Series([r.epoch for r in recs], [r.open for r in recs], [r.high for r in recs],
                            [r.low for r in recs], [r.close for r in recs], period,
                            read_hst_header(path).digits)
        self._cache[key] = series
        return series


def precision_label(period: int, tf: str) -> str:
    tf_min = TF_MINUTES.get(tf)
    name = PERIOD_NAME.get(period, f"P{period}")
    if period == 1:
        return "M1"
    if tf_min is None:
        return name
    if period == tf_min:
        return "TF_BAR"
    return f"{name}_COARSE" if period > tf_min else name


def ladder_for(source: HistorySource, symbol: str, tf: str) -> List[Tuple[int, str]]:
    """Available ``(period, label)`` rungs for a symbol, finest first."""
    tf_min = TF_MINUTES.get(tf)
    out: List[Tuple[int, str]] = []
    for rung in LADDER:
        period = tf_min if rung == "TF" else rung
        if period is None or any(p == period for p, _ in out):
            continue
        if source.series(symbol, period) is not None:
            out.append((period, precision_label(period, tf)))
    return out


# --------------------------------------------------------------------------- #
# Money conversion
# --------------------------------------------------------------------------- #
class UsdRates:
    """Quote currency -> USD from D1 bars, for the contract-spec fallback."""

    def __init__(self, source: HistorySource):
        self.source = source

    def usd_per_quote(self, symbol: str, when_iso: str) -> Optional[float]:
        if len(symbol) < 6:
            return None
        base, quote = symbol[:3], symbol[3:6]
        if quote == "USD":
            return 1.0
        pair = symbol if base == "USD" else quote + "USD"
        series = self.source.series(pair, 1440)
        if series is None:
            return None
        i = series.index_at(iso_minutes(when_iso) * 60)
        if i is None:
            return None
        px = series.close[i]
        if not px:
            return None
        return (1.0 / px) if base == "USD" else px


def unit_value_fallback(symbol: str, when_iso: str, rates: Optional[UsdRates]) -> Optional[float]:
    """Standard contract size in USD per 1.0 price unit per lot, or None."""
    kind = "XAU" if symbol.startswith("XAU") else "FX"
    if rates is None:
        return None
    q = rates.usd_per_quote(symbol, when_iso)
    return None if q is None else CONTRACT_SIZE[kind] * q


UnitValueFn = Callable[[TradeRow], Optional[float]]


# --------------------------------------------------------------------------- #
# Excursion
# --------------------------------------------------------------------------- #
def _is_xau(symbol: str) -> bool:
    return symbol.startswith("XAU")


def _fill_ok(series: Series, i: Optional[int], price: float, side: str, point: float, pip: float,
             xau: bool) -> bool:
    if i is None:
        return False
    tol = BID_TOL_POINTS * point
    upper = max(tol, ASK_UPPER_TOL_PIPS["XAU" if xau else "FX"] * pip) if side == "ask" else tol
    return (series.low[i] - tol) <= price <= (series.high[i] + upper)


def excursion(series: Series, i0: int, i1: int, direction: str, open_price: float) -> Optional[Tuple[float, float]]:
    """``(mfe_price, mae_price)`` in price units, both >= 0.

    Interior bars contribute their full range; the open bar is clamped at the
    entry price (an Ask entry can print above the Bid bar). Values are bar
    resolution, i.e. an upper bound -- which is why the rung label travels
    with every number.
    """
    if i0 is None or i1 is None or i1 < i0:
        return None
    highs = series.high[i0:i1 + 1]
    lows = series.low[i0:i1 + 1]
    if direction == "buy":
        return max(max(highs), open_price) - open_price, open_price - min(min(lows), open_price)
    return open_price - min(min(lows), open_price), max(max(highs), open_price) - open_price


@dataclass
class PathResult:
    path_precision: str
    sources: Dict[str, int]
    alignment_ratio: Optional[float]
    trades_done: int


def compute_run_path(trades: Sequence[TradeRow], source: HistorySource, *, symbol: str, tf: str,
                     digits: int, unit_value: UnitValueFn, server_offset_min: int = 0,
                     align_min_ratio: float = ALIGN_MIN_RATIO) -> PathResult:
    """Fill ``net_pips`` / ``mfe_*`` / ``mae_*`` / ``mfe_mae_source`` on every trade.

    ``server_offset_min`` shifts report wall-clock onto the ``.hst`` clock when
    the two come from different brokers (0 = same source).
    """
    pip = bt_pip_size(symbol, digits)
    point = 10.0 ** -digits
    xau = _is_xau(symbol)
    ladder = ladder_for(source, symbol, tf)
    for t in trades:
        t.net_pips = round(((1 if t.direction == "buy" else -1) * (t.close_price - t.open_price)) / pip, 2)
        t.mfe_pips = t.mae_pips = t.mfe_money = t.mae_money = None
        t.mfe_mae_source = UNAVAILABLE
        t.path_period = None
    sources: Dict[str, int] = {}
    checks = ok = 0
    for t in trades:
        open_min = iso_minutes(t.open_time) - server_offset_min
        close_min = iso_minutes(t.close_time) - server_offset_min
        for period, label in ladder:
            s = source.series(symbol, period)
            if s is None or not s.covers(open_min, close_min):
                continue
            i0 = s.index_at(open_min * 60)
            i1 = s.index_at(close_min * 60)
            open_side = "ask" if t.direction == "buy" else "bid"
            close_side = "bid" if t.direction == "buy" else "ask"
            for idx, price, side in ((i0, t.open_price, open_side), (i1, t.close_price, close_side)):
                checks += 1
                ok += 1 if _fill_ok(s, idx, price, side, point, pip, xau) else 0
            ex = excursion(s, i0, i1, t.direction, t.open_price)
            if ex is None:
                continue
            uv = unit_value(t)
            t.mfe_pips = round(ex[0] / pip, 2)
            t.mae_pips = round(ex[1] / pip, 2)
            if uv is not None:
                t.mfe_money = round(ex[0] * t.lots * uv, 2)
                t.mae_money = round(ex[1] * t.lots * uv, 2)
            t.mfe_mae_source = label
            t.path_period = period
            sources[label] = sources.get(label, 0) + 1
            break
    ratio = (ok / checks) if checks else None
    if ratio is not None and ratio < align_min_ratio:
        for t in trades:
            t.mfe_pips = t.mae_pips = t.mfe_money = t.mae_money = None
            t.mfe_mae_source = ALIGN_FAIL
            t.path_period = None
        sources = {ALIGN_FAIL: len(trades)}
    # a run is only as precise as its coarsest trade: one M1-filled trade must
    # not label a run "M1" when the other 99 % sat on daily bars
    worst = UNAVAILABLE
    for _, label in ladder:
        if sources.get(label):
            worst = label
    return PathResult(path_precision=worst, sources=sources, alignment_ratio=ratio,
                      trades_done=sum(1 for t in trades if t.mfe_pips is not None))


def compute_basket_mae(baskets: Sequence[Basket], trades: Sequence[TradeRow], source: HistorySource,
                       *, symbol: str, tf: str, unit_value: UnitValueFn, server_offset_min: int = 0) -> None:
    """``basket_mae_money`` (worst floating P&L at bar closes, positive magnitude).

    Uses the coarsest series among the members' rungs so every leg of the
    basket is priced on the same clock; ``basket_mae_pips`` is the deepest
    single leg. Baskets whose legs have no path stay ``UNAVAILABLE``.
    """
    by_basket: Dict[str, List[Tuple[TradeRow, int, int, Optional[float]]]] = {}
    for t in trades:
        if t.basket_id and t.mfe_mae_source not in (UNAVAILABLE, ALIGN_FAIL) and t.path_period:
            leg = (t, iso_minutes(t.open_time) - server_offset_min, iso_minutes(t.close_time) - server_offset_min,
                   unit_value(t))
            by_basket.setdefault(t.basket_id, []).append(leg)
    for b in baskets:
        members = by_basket.get(b.basket_id)
        b.basket_mae_money = None
        b.basket_mae_pips = None
        b.mfe_mae_source = UNAVAILABLE
        if not members:
            continue
        b.basket_mae_pips = max((m[0].mae_pips or 0.0) for m in members)
        period = max(m[0].path_period for m in members)
        s = source.series(symbol, period)
        if s is None:
            continue
        start = min(m[1] for m in members)
        end = max(m[2] for m in members)
        i = s.index_at(start * 60)
        worst = 0.0
        while i is not None and i < len(s) and s.epochs[i] <= end * 60:
            bar_open = s.epochs[i] / 60
            bar_close = bar_open + s.period
            floating = 0.0
            priced = True
            for m, o_min, c_min, uv in members:
                if o_min < bar_close and c_min >= bar_open:
                    if uv is None:
                        priced = False
                        break
                    floating += (1 if m.direction == "buy" else -1) * (s.close[i] - m.open_price) * m.lots * uv
            if priced:
                worst = max(worst, -floating)
            i += 1
        b.basket_mae_money = round(worst, 2)
        b.mfe_mae_source = precision_label(period, tf)


def to_ingest_trades(trades: Sequence[TradeRow], symbol: str) -> List[IngestTrade]:
    """Adapter to the existing THA / martin_v4 :class:`Trade` (33-column shape)."""
    out = []
    for t in trades:
        # wall-clock datetimes (server time, no tz) so THA can slice by date range
        o = datetime.strptime(t.open_time, "%Y-%m-%dT%H:%M")
        c = datetime.strptime(t.close_time, "%Y-%m-%dT%H:%M")
        out.append(IngestTrade(
            symbol=symbol, direction=t.direction, lots=t.lots, open_time=o, close_time=c,
            open_price=t.open_price, net_pips=t.net_pips or 0.0, net_profit=t.net_profit,
            max_profit=t.mfe_money or 0.0, max_pips=t.mfe_pips or 0.0,
            max_loss=t.mae_money or 0.0, max_loss_pips=t.mae_pips or 0.0,
            magic="", comment=t.add_type,
        ))
    return out
