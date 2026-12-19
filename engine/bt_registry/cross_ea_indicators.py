"""Cross-EA native indicator snapshots for the BT registry (#163 WP-BT2).

Every number is read off **closed** bars. For an order that opens at wall-clock
``T`` on a chart of ``f`` minutes the same-timeframe snapshot uses bars opening
at or before ``floor(T / f) * f - f`` (bar t-1 and earlier); a higher timeframe
``F`` only contributes a bar once its ``open + F <= floor(T / f) * f``. Changing
bar t's high, low or close therefore cannot move a snapshot -- that is
acceptance gate 2, and it is tested both on the chart timeframe and across
timeframes.

Two things the stage-one review corrected (AGY, 2026-12-18):

* ``STC`` in these manuals is MT4 ``iStochastic`` -- the %K/%D stochastic --
  not the Schaff Trend Cycle.  The slowing follows ``Stochastic.mq4``: sums of
  ``(Close - L)`` and ``(H - L)`` over the slowing window, ``100.0`` when the
  range sums to zero, and the MA method only smooths %D.
* Bollinger basis is LWMA shift 1 for Dragon Wave and plain ``iBands`` (SMA)
  everywhere else; the band distances are stored signed so both the
  "inside the band" and the "beyond the band" filters can be tested.

``CrossMA`` supports all four MT4 averages (SMA / EMA / SMMA / LWMA): S10's
own default is EMA, not SMA.  ``coreTF*`` codes follow the MKD Pro table
(``2`` is M30, there is no M15 slot) and an unknown code is reported, never
guessed.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from ccy_backtest.indicators import atr_wilder, rsi_wilder  # MT4 iATR / iRSI semantics

from .mt4_htm_parser import TF_MINUTES, iso_minutes
from .path_mfe_mae import Series, UNAVAILABLE

MA_SMA, MA_EMA, MA_SMMA, MA_LWMA = 0, 1, 2, 3
MA_NAMES = {MA_SMA: "SMA", MA_EMA: "EMA", MA_SMMA: "SMMA", MA_LWMA: "LWMA"}
PRICE_FIELDS = {0: "close", 1: "open", 2: "high", 3: "low", 4: "median", 5: "typical", 6: "weighted"}

#: MKD / MKD Pro ``coreTF*``: 2 is M30 Only -- there is no M15 slot (AGY 2026-12-18).
CORETF_MAP = {0: "M1", 1: "M5", 2: "M30", 3: "H1", 4: "H4", 5: "D1"}
#: ``RestartMode*`` values shared by the four Pro 5.0 manuals.
RESTART_MODES = {1: "instant", 2: "daily_time", 3: "cooldown_minutes", 4: "stop_trade"}

NEWS_FILE = "docs/admin/news_guard.csv"
DEFAULTS = {
    "stc": {"k": 5, "d": 3, "slowing": 3, "method": 0, "price": 0, "shift": 1},
    "bb": {"period": 20, "dev": 2.0, "shift": 0, "price": 0},
    "adx": {"period": 12, "main_above": 20.0, "di_diff": 5.0},
    "macd": {"fast": 12, "slow": 26, "signal": 9},
    "vlt": {"period": 12},
    "crossma": {"period": 50},
    "vegas": {"period": 12},
    "rsi": {"period": 14},
}


# --------------------------------------------------------------------------- #
# Moving averages and price fields (MT4 semantics)
# --------------------------------------------------------------------------- #
def applied_price(opens: Sequence[float], highs: Sequence[float], lows: Sequence[float],
                   closes: Sequence[float], field: int) -> List[float]:
    """MT4 ``ENUM_APPLIED_PRICE`` 0..6."""
    if field == 0:
        return [float(x) for x in closes]
    if field == 1:
        return [float(x) for x in opens]
    if field == 2:
        return [float(x) for x in highs]
    if field == 3:
        return [float(x) for x in lows]
    out = []
    for o, h, l, c in zip(opens, highs, lows, closes):
        h, l, c = float(h), float(l), float(c)
        if field == 4:
            out.append((h + l) / 2.0)
        elif field == 5:
            out.append((h + l + c) / 3.0)
        elif field == 6:
            out.append((h + l + 2.0 * c) / 4.0)
        else:
            raise ValueError(f"unknown applied price {field}")
    return out


def _shifted(values: Sequence[Optional[float]], shift: int) -> List[Optional[float]]:
    if shift <= 0:
        return list(values)
    return [None] * shift + list(values[:-shift]) if shift < len(values) else [None] * len(values)


#: running sums are re-seeded from an exact sum this often, so float error cannot drift
_RESEED = 4096


def sma(values: Sequence[float], period: int, shift: int = 0) -> List[Optional[float]]:
    """Simple MA, linear time; ``shift`` moves the series like MT4's ``MA_shift``."""
    n = len(values)
    out: List[Optional[float]] = [None] * n
    if n < period:
        return out
    run = sum(float(x) for x in values[:period])
    out[period - 1] = run / period
    for i in range(period, n):
        if i % _RESEED == 0:
            run = sum(float(x) for x in values[i - period + 1: i + 1])
        else:
            run += float(values[i]) - float(values[i - period])
        out[i] = run / period
    return _shifted(out, shift)


def ema(values: Sequence[float], period: int, shift: int = 0) -> List[Optional[float]]:
    """MT4 EMA: alpha = 2/(p+1), seeded by the SMA of the first ``period`` values."""
    n = len(values)
    out: List[Optional[float]] = [None] * n
    if n < period:
        return out
    alpha = 2.0 / (period + 1.0)
    cur = sum(float(x) for x in values[:period]) / period
    out[period - 1] = cur
    for i in range(period, n):
        cur += alpha * (float(values[i]) - cur)
        out[i] = cur
    return _shifted(out, shift)


def smma(values: Sequence[float], period: int, shift: int = 0) -> List[Optional[float]]:
    """MT4 SMMA (Wilder's RMA): alpha = 1/p, seeded by the SMA of the first ``period``."""
    n = len(values)
    out: List[Optional[float]] = [None] * n
    if n < period:
        return out
    cur = sum(float(x) for x in values[:period]) / period
    out[period - 1] = cur
    for i in range(period, n):
        cur = (cur * (period - 1) + float(values[i])) / period
        out[i] = cur
    return _shifted(out, shift)


def lwma(values: Sequence[float], period: int, shift: int = 0) -> List[Optional[float]]:
    """Linear weighted MA: the most recent of ``period`` bars weighs ``period``.

    ``W[i] = W[i-1] - S[i-1] + period * v[i]`` where ``S`` is the plain window
    sum of the previous window, so the whole series costs one pass.
    """
    n = len(values)
    out: List[Optional[float]] = [None] * n
    if n < period:
        return out
    wsum = period * (period + 1) / 2.0
    run = sum(float(x) for x in values[:period])
    w = sum(float(values[k]) * (k + 1) for k in range(period))
    out[period - 1] = w / wsum
    for i in range(period, n):
        if i % _RESEED == 0:
            run = sum(float(x) for x in values[i - period + 1: i + 1])
            w = sum(float(values[i - period + 1 + k]) * (k + 1) for k in range(period))
        else:
            w = w - run + period * float(values[i])
            run += float(values[i]) - float(values[i - period])
        out[i] = w / wsum
    return _shifted(out, shift)


def ma(values: Sequence[float], period: int, method: int = MA_SMA, shift: int = 0) -> List[Optional[float]]:
    if period < 1:
        raise ValueError("period must be >= 1")
    if method == MA_SMA:
        return sma(values, period, shift)
    if method == MA_EMA:
        return ema(values, period, shift)
    if method == MA_SMMA:
        return smma(values, period, shift)
    if method == MA_LWMA:
        return lwma(values, period, shift)
    raise ValueError(f"unknown MA method {method}")


# --------------------------------------------------------------------------- #
# iStochastic, iBands, iADX, iMACD
# --------------------------------------------------------------------------- #
def _roll_min(values: Sequence[float], window: int) -> List[float]:
    """Minimum of the last ``window`` values at every index (monotonic deque, linear time)."""
    from collections import deque
    out = [0.0] * len(values)
    dq: deque = deque()
    for i, v in enumerate(values):
        while dq and values[dq[-1]] >= v:
            dq.pop()
        dq.append(i)
        if dq[0] <= i - window:
            dq.popleft()
        out[i] = values[dq[0]]
    return out


def _roll_max(values: Sequence[float], window: int) -> List[float]:
    from collections import deque
    out = [0.0] * len(values)
    dq: deque = deque()
    for i, v in enumerate(values):
        while dq and values[dq[-1]] <= v:
            dq.pop()
        dq.append(i)
        if dq[0] <= i - window:
            dq.popleft()
        out[i] = values[dq[0]]
    return out


def stochastic(highs: Sequence[float], lows: Sequence[float], closes: Sequence[float], k: int, d: int,
               slowing: int = 3, method: int = MA_SMA, price_field: int = 0,
               flat: float = 100.0) -> Tuple[List[Optional[float]], List[Optional[float]]]:
    """MT4 ``iStochastic`` (``Stochastic.mq4``) -> (%K, %D).

    ``price_field`` 0 reads the extremes off High/Low, 1 off Close. The slowing
    always sums ``Close - L`` over ``H - L`` for the last ``slowing`` bars; the
    MA ``method`` smooths %D only. A zero range gives ``flat`` (MT4: 100).
    """
    if k < 1 or d < 1 or slowing < 1:
        raise ValueError("K, D and slowing must be >= 1")
    n = len(closes)
    kk: List[Optional[float]] = [None] * n
    hh = closes if price_field == 1 else highs
    ll = closes if price_field == 1 else lows
    los = _roll_min(ll, k)
    his = _roll_max(hh, k)
    for i in range(k + slowing - 2, n):
        sum_low = 0.0
        sum_high = 0.0
        for j in range(i - slowing + 1, i + 1):
            sum_low += float(closes[j]) - los[j]
            sum_high += his[j] - los[j]
        kk[i] = flat if sum_high == 0.0 else 100.0 * sum_low / sum_high
    known = [i for i, v in enumerate(kk) if v is not None]
    if not known:
        return kk, [None] * n
    base = known[0]
    kk_vals = [float(v) for v in kk[base:]]
    dd = [None] * base + ma(kk_vals, d, method)
    return kk, dd


def bands(values: Sequence[float], period: int, dev: float, method: int = MA_SMA,
          shift: int = 0) -> Tuple[List[Optional[float]], List[Optional[float]], List[Optional[float]]]:
    """MT4 ``iBands``: basis MA over ``values``, bands at ``dev`` population sigmas."""
    basis = ma(values, period, method, shift)
    n = len(values)
    upper: List[Optional[float]] = [None] * n
    lower: List[Optional[float]] = [None] * n
    run = sq = 0.0
    for i in range(period - 1 + shift, n):
        j = i - shift
        if j == period - 1 or (j - period + 1) % _RESEED == 0:
            window = [float(x) for x in values[j - period + 1: j + 1]]
            run = sum(window)
            sq = sum(x * x for x in window)
        else:
            x_new, x_old = float(values[j]), float(values[j - period])
            run += x_new - x_old
            sq += x_new * x_new - x_old * x_old
        var = sq / period - (run / period) ** 2
        std = var ** 0.5 if var > 0 else 0.0            # a constant window can round to a tiny negative
        upper[i] = basis[i] + dev * std
        lower[i] = basis[i] - dev * std
    return basis, upper, lower


def _wilder_smooth(values: Sequence[Optional[float]], period: int, first_index: int) -> List[Optional[float]]:
    """First value = mean of the first ``period`` known values, then RMA."""
    out: List[Optional[float]] = [None] * len(values)
    known = [i for i in range(first_index, first_index + period) if i < len(values) and values[i] is not None]
    if len(known) < period:
        return out
    cur = sum(float(values[i]) for i in known) / period
    out[known[-1]] = cur
    for i in range(known[-1] + 1, len(values)):
        if values[i] is None:
            continue
        cur = (cur * (period - 1) + float(values[i])) / period
        out[i] = cur
    return out


def adx_wilder(highs: Sequence[float], lows: Sequence[float], closes: Sequence[float],
               period: int) -> Tuple[List[Optional[float]], List[Optional[float]], List[Optional[float]]]:
    """Wilder ADX / +DI / -DI (RMA smoothing) -> (adx, plus_di, minus_di)."""
    n = len(closes)
    tr: List[Optional[float]] = [None] * n
    pdm: List[Optional[float]] = [None] * n
    mdm: List[Optional[float]] = [None] * n
    for i in range(1, n):
        h, l, pc = float(highs[i]), float(lows[i]), float(closes[i - 1])
        up = h - float(highs[i - 1])
        dn = float(lows[i - 1]) - l
        pdm[i] = up if (up > dn and up > 0.0) else 0.0
        mdm[i] = dn if (dn > up and dn > 0.0) else 0.0
        tr[i] = max(h, pc) - min(l, pc)
    if n <= 2 * period:
        return [None] * n, [None] * n, [None] * n
    st = _wilder_smooth(tr, period, 1)
    sp = _wilder_smooth(pdm, period, 1)
    sm = _wilder_smooth(mdm, period, 1)
    plus: List[Optional[float]] = [None] * n
    minus: List[Optional[float]] = [None] * n
    dx: List[Optional[float]] = [None] * n
    for i in range(period, n):
        if st[i]:
            plus[i] = 100.0 * float(sp[i]) / float(st[i])
            minus[i] = 100.0 * float(sm[i]) / float(st[i])
            s = plus[i] + minus[i]
            dx[i] = 100.0 * abs(plus[i] - minus[i]) / s if s else 0.0
    adx = _wilder_smooth(dx, period, period)
    return adx, plus, minus


def macd(closes: Sequence[float], fast: int, slow: int, signal: int
         ) -> Tuple[List[Optional[float]], List[Optional[float]], List[Optional[float]]]:
    """MT4 ``iMACD`` -> (macd, signal, histogram)."""
    f = ema(closes, fast)
    s = ema(closes, slow)
    line: List[Optional[float]] = [None if a is None or b is None else a - b for a, b in zip(f, s)]
    known = [i for i, v in enumerate(line) if v is not None]
    if not known:
        return line, [None] * len(closes), [None] * len(closes)
    base = known[0]
    vals = [float(v) for v in line[base:]]
    sig = [None] * base + ma(vals, signal, MA_EMA)
    hist = [None if a is None or b is None else a - b for a, b in zip(line, sig)]
    return line, sig, hist


def hl_avg(highs: Sequence[float], lows: Sequence[float], period: int) -> List[Optional[float]]:
    """SMA of (High - Low) over ``period`` bars, in price units."""
    return sma([float(h) - float(l) for h, l in zip(highs, lows)], period)


def nbar_hl(highs: Sequence[float], lows: Sequence[float], n: int) -> List[Optional[float]]:
    """Mean (High - Low) of the last ``n`` bars."""
    return hl_avg(highs, lows, n)


def core_tf(code: int) -> str:
    """``coreTF*`` code -> timeframe name; unknown codes are reported, never guessed."""
    name = CORETF_MAP.get(int(code))
    return name if name else f"UNKNOWN_CORETF_{int(code)}"


# --------------------------------------------------------------------------- #
# The clock: which bars a snapshot may see
# --------------------------------------------------------------------------- #
def chart_bar_open(t_min: int, tf_min: int) -> int:
    return t_min // tf_min * tf_min


def closed_bar_open(t_open_min: int, tf_min: int) -> int:
    """Open time of the newest ``tf_min`` bar that has fully closed by ``t_open_min``."""
    return (t_open_min - tf_min) // tf_min * tf_min


def closed_index(series: Series, t_open_min: int, tf_min: int) -> Optional[int]:
    """Index of the closed bar used for a snapshot, or ``None`` when history is missing."""
    if series is None or len(series) == 0 or series.period != tf_min:
        return None
    c = closed_bar_open(t_open_min, tf_min)
    i = series.index_at(c * 60)
    if i is None:
        return None
    # a gap (missing bars) still leaves an older, closed bar; a bar that opened
    # later than the cutoff would be peeking and is refused
    return i if series.epochs[i] + tf_min * 60 <= t_open_min * 60 else None


def warm(idx: Optional[int], need: int) -> Optional[int]:
    return idx if idx is not None and idx + 1 >= need else None


# --------------------------------------------------------------------------- #
# Parameters read off the .set
# --------------------------------------------------------------------------- #
def _num(params: Dict[str, str], *keys: str, default=None):
    for key in keys:
        raw = params.get(key)
        if raw is None or raw == "":
            continue
        try:
            return float(raw)
        except ValueError:
            continue
    return default


def _tf(params: Dict[str, str], *keys: str, default=None) -> Optional[int]:
    """``*_TF`` values are minutes in these manuals; a code 0..5 is a coreTF code."""
    for key in keys:
        raw = params.get(key)
        if raw is None or raw == "":
            continue
        try:
            v = float(raw)
        except ValueError:
            continue
        if v in (1, 5, 15, 30, 60, 240, 1440, 10080):
            return int(v)
    return default


@dataclass
class IndicatorParams:
    """Everything the snapshot needs, with the ``.set`` key it came from."""
    ea_family: str
    stc: Dict[str, object] = field(default_factory=dict)           # martingale-layer STC (effStc*)
    stc_entry: Dict[str, object] = field(default_factory=dict)     # first-order STC (entryStc*), if any
    bb: Dict[str, object] = field(default_factory=dict)
    adx: Dict[str, object] = field(default_factory=dict)
    macd: Dict[str, object] = field(default_factory=dict)
    vlt: Dict[str, object] = field(default_factory=dict)
    crossma: Dict[str, object] = field(default_factory=dict)
    vegas: Dict[str, object] = field(default_factory=dict)
    rsi: Dict[str, object] = field(default_factory=dict)
    ccy: Dict[str, object] = field(default_factory=dict)
    tele: Dict[str, object] = field(default_factory=dict)
    brk: Dict[str, object] = field(default_factory=dict)
    news: Dict[str, object] = field(default_factory=dict)
    core_tf: List[str] = field(default_factory=list)
    #: S10 Pro "STC Reset Cooldown": after a Buy closes no Buy until %K <= low, after a Sell no Sell until %K >= high
    stc_reset: Dict[str, float] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)


def _stc_block(p: Dict[str, str], prefix_eff: Tuple[str, ...], prefix_entry: Tuple[str, ...]) -> Tuple[Dict, Dict]:
    def block(keys: Tuple[str, ...], dflt: Dict) -> Dict:
        k_prefix, d_prefix, s_prefix, method_key, price_key = keys
        return {
            "k": int(_num(p, k_prefix + "K", k_prefix + "_K", default=dflt["k"])),
            "d": int(_num(p, d_prefix + "D", d_prefix + "_D", default=dflt["d"])),
            "slowing": int(_num(p, s_prefix + "S", s_prefix + "_Slow", default=dflt["slowing"])),
            "method": int(_num(p, method_key, default=dflt["method"])),
            "price": int(_num(p, price_key, default=dflt["price"])),
            "shift": int(_num(p, k_prefix + "Shift", k_prefix + "_Shift", default=dflt["shift"])),
            "high": _num(p, k_prefix + "H", k_prefix + "high", k_prefix + "High"),
            "low": _num(p, k_prefix + "L", k_prefix + "low", k_prefix + "Low"),
            "ret_dist": _num(p, k_prefix + "RetDist", k_prefix + "_RetDist", k_prefix + "RetDist"),
            "tf": _tf(p, k_prefix + "_TF", "effStc_TF", "entryStc_TF", "effStcTf"),
        }
    eff = block(("effStc", "effStc", "effStc", "effStc_method", "effStc_price"),
                dict(DEFAULTS["stc"], shift=1))
    entry = block(("entryStc", "entryStc", "entryStc", "entryStc_method", "entryStc_price"),
                  dict(DEFAULTS["stc"], shift=0))
    has_entry = any(k.startswith("entryStc") for k in p)
    return eff, (entry if has_entry else {})


def indicator_params(params: Dict[str, str], ea_family: str = "") -> IndicatorParams:
    """Map one EA's ``.set`` onto the indicator parameter blocks."""
    p = params
    out = IndicatorParams(ea_family=ea_family)
    out.stc, out.stc_entry = _stc_block(p, ("effStc",), ("entryStc",))
    out.stc_reset = {
        "high": _num(p, "ExiStcResetHigh", "exiStcResetHigh", default=_num(p, "effStcH", "effStc_high", default=80.0)),
        "low": _num(p, "ExiStcResetLow", "exiStcResetLow", default=_num(p, "effStcL", "effStc_low", default=20.0)),
    }

    dw_periods = [int(v) for v in (_num(p, f"MaPeriod{ch}") for ch in "ABCDEFGHIJKLMNO") if v]
    if dw_periods:
        out.bb = {"mode": "dw_lwma", "periods": dw_periods, "dev": 2.0, "shift": 1, "price": 0,
                  "tf": _tf(p, "AtrTf", default=None)}
    else:
        pre = "entryBB_" if "entryBB_period" in p else "effBB_"
        out.bb = {"mode": "ibands", "period": int(_num(p, pre + "period", default=DEFAULTS["bb"]["period"])),
                  "dev": _num(p, pre + "deviation", default=DEFAULTS["bb"]["dev"]),
                  "shift": int(_num(p, pre + "shift", default=0)),
                  "price": int(_num(p, pre + "price", default=0)),
                  "tf": _tf(p, pre + "TF"),
                  "pips_shift": _num(p, pre + "pipsShift")}
    out.adx = {"period": int(_num(p, "effAdx_Period", default=DEFAULTS["adx"]["period"])),
               "main_above": _num(p, "effAdx_MainAbove", default=DEFAULTS["adx"]["main_above"]),
               "di_diff": _num(p, "effAdx_DiDiff", default=DEFAULTS["adx"]["di_diff"]),
               "tf": _tf(p, "effAdx_TF"), "enabled": _num(p, "UseADX", default=0) == 1}
    out.macd = {"fast": int(_num(p, "effMacd_Fast", "effMACD_fast", "effMACD_Fast", default=12)),
                "slow": int(_num(p, "effMacd_Slow", "effMACD_slow", "effMACD_Slow", default=26)),
                "signal": int(_num(p, "effMacd_Signal", "effMACD_signal", "effMACD_Signal", default=9)),
                "tf": _tf(p, "effMacd_TF", "effMACD_TF")}
    out.vlt = {"period": int(_num(p, "VltPeriod", default=DEFAULTS["vlt"]["period"])),
               "tf": _tf(p, "VltTf", default=1440),
               "above": _num(p, "VltAbove", "VltUntil"), "below": _num(p, "VltBelow", "VltFrom"),
               "use_abs": _num(p, "UseAbsVlt", default=0) == 1, "follow": _num(p, "FollowVltTrend", default=0) == 1}
    out.crossma = {
        "fast": {"method": int(_num(p, "fastMA_method", default=0)), "period": int(_num(p, "fastMA_period", default=50)),
                 "shift": int(_num(p, "fastMA_shift", default=0)), "price": int(_num(p, "fastMA_price", default=0)),
                 "tf": _tf(p, "fastMA_TF")},
        "slow": {"method": int(_num(p, "slowMA_method", default=0)), "period": int(_num(p, "slowMA_period", default=200)),
                 "shift": int(_num(p, "slowMA_shift", default=0)), "price": int(_num(p, "slowMA_price", default=0)),
                 "tf": _tf(p, "slowMA_TF")},
        "enabled": _num(p, "UseCrossMA", default=0) == 1}
    out.vegas = {"periods": [int(_num(p, f"BasicMaLine{n}_Period", default=d)) for n, d in
                             (("1", 12), ("2", 34), ("345", 144), ("6", 169))],
                 "shift": int(_num(p, "BasicMaShift", default=0)),
                 "method": int(_num(p, "BasicMaMethod", default=0)),
                 "price": int(_num(p, "BasicMaPrice", default=0)),
                 "tf": _tf(p, "BasicMaTimeframes"),
                 "enter": {"period": int(_num(p, "EnterMaLine_Period", default=0) or 0),
                           "shift": int(_num(p, "EnterMaShift", default=0)),
                           "method": int(_num(p, "EnterMaMethod", default=0)),
                           "price": int(_num(p, "EnterMaPrice", default=0)),
                           "tf": _tf(p, "EnterMaTimeframes")}}
    out.rsi = {"period": int(_num(p, "effRsi_period", default=DEFAULTS["rsi"]["period"])),
               "high": _num(p, "effRsi_high"), "low": _num(p, "effRsi_low"),
               "price": int(_num(p, "effRsi_price", default=0)),
               "shift": int(_num(p, "effRsi_shift", default=0)), "tf": _tf(p, "effRsi_TF")}
    out.ccy = {"period": int(_num(p, "effPow_period", "CorrPeriod", default=14)),
               "tf": _tf(p, "effPow_TF", "CorrTf"), "corr_shift": int(_num(p, "CorrShift", default=0)),
               "max_corr": _num(p, "MaxCorr"), "min_corr": _num(p, "MinCorr"),
               "max_symbol": _num(p, "MaxSymbol"),
               "max_ccy": {c: _num(p, f"MaxCcy{c}") for c in ("AUD", "CAD", "CHF", "EUR", "GBP", "JPY", "NZD", "USD")},
               "use_ccy": _num(p, "UseCCY", default=0) == 1, "use_corr": _num(p, "UseCorrelation", default=0) == 1}
    out.tele = {"start": _num(p, "teleStart"), "dist": _num(p, "teleDist"),
                "dist_bars": int(_num(p, "teleDistBars", default=0) or 0),
                "dist_perc": _num(p, "teleDistPerc"), "lifetime": _num(p, "teleLifetime")}
    out.brk = {"period": int(_num(p, "StrPeriod", default=0) or 0), "tf": _tf(p, "StrTF"),
               "check_tf": _num(p, "CheckTF"), "levels": int(_num(p, "CheckLevels", default=0) or 0),
               "dist": _num(p, "CheckDist"), "bias": _num(p, "BiasPips"),
               "higher_h": _num(p, "StrHigherH"), "lower_l": _num(p, "StrLowerL")}
    out.news = {k: _num(p, k) for k in ("HighIndentBefore", "HighIndentAfter", "NFPIndentBefore", "NFPIndentAfter",
                                         "SpeaksIndentBefore", "SpeaksIndentAfter", "MiddleIndentBefore",
                                         "MiddleIndentAfter", "LowIndentBefore", "LowIndentAfter")}
    codes = sorted((int(_num(p, k, default=-1)), k) for k in p if k.startswith("coreTF"))
    for code, key in codes:
        name = core_tf(code)
        if name.startswith("UNKNOWN"):
            out.warnings.append(f"{key}={code} is not in the coreTF table")
        out.core_tf.append(name)
    return out


# --------------------------------------------------------------------------- #
# Snapshot
# --------------------------------------------------------------------------- #
def _tf_series(bars_by_tf: Dict[int, Series], tf: Optional[int], chart_tf: int) -> Tuple[Optional[Series], int]:
    use = tf if tf else chart_tf
    return bars_by_tf.get(use), use


def _last(values: Sequence[Optional[float]], i: int) -> Optional[float]:
    return values[i] if 0 <= i < len(values) else None


def _cached(cache: Dict, key: Tuple, fn: Callable[[], object]) -> object:
    """Indicator series are computed once per (series, parameters) and indexed afterwards."""
    if key not in cache:
        cache[key] = fn()
    return cache[key]


def snapshot(symbol: str, t_min: int, params: IndicatorParams, bars_by_tf: Dict[int, Series], *,
             chart_tf: int, pip: float, point: float, cross: Optional[Dict[str, object]] = None,
             news_events: Sequence[Tuple[int, str, str, str]] = (), cache: Optional[Dict] = None) -> Dict[str, object]:
    """Indicator snapshot for an order opening at ``t_min`` (wall-clock minutes).

    ``bars_by_tf`` maps timeframe minutes to a :class:`Series`; ``cross`` carries
    the cross-symbol figures computed by the caller on the same clock; ``cache``
    (per run) memoises the indicator series so ten thousand orders on one chart
    cost one pass. Nothing in here reads bar ``t``.
    """
    cache = {} if cache is None else cache
    t_open = chart_bar_open(t_min, chart_tf)
    out: Dict[str, object] = {"snap_min": closed_bar_open(t_open, chart_tf), "chart_tf": chart_tf}
    avail: Dict[str, str] = {}

    def cut(block: Dict) -> Tuple[Optional[Series], int, Optional[int]]:
        """(series, tf, index of the closed bar) for a parameter block."""
        s, tf = _tf_series(bars_by_tf, block.get("tf"), chart_tf)
        return s, tf, (closed_index(s, t_open, tf) if s is not None else None)

    # --- STC: the first order uses entryStc* when the EA has one, the adds use effStc*
    for tag, block in (("stc", params.stc_entry or params.stc), ("stc_add", params.stc)):
        s, tf, i = cut(block)
        i = warm(i, block["k"] + block["slowing"] - 2 + block["d"] + block["shift"] + 2)
        if s is None or i is None:
            avail[tag] = UNAVAILABLE
            continue
        kk, dd = _cached(cache, ("stc", tf, block["k"], block["d"], block["slowing"], block["method"], block["price"]),
                         lambda: stochastic(s.high, s.low, s.close, block["k"], block["d"], block["slowing"],
                                            block["method"], block["price"]))
        j = i - block["shift"]
        k_val, d_val = _last(kk, j), _last(dd, j)
        if k_val is None or d_val is None:
            avail[tag] = UNAVAILABLE
            continue
        # intrabar extremes of bar t-1 (S10 Pro shift=0): %K of the last bar only depends
        # on the last k + slowing - 1 bars, so a short tail is exact
        w = block["k"] + block["slowing"] - 1
        tail_h, tail_l, tail_c = s.high[j - w + 1: j + 1], s.low[j - w + 1: j + 1], s.close[j - w + 1: j + 1]
        k_hi = stochastic(tail_h, tail_l, tail_c[:-1] + [s.high[j]], block["k"], block["d"], block["slowing"],
                          block["method"], block["price"])[0][-1]
        k_lo = stochastic(tail_h, tail_l, tail_c[:-1] + [s.low[j]], block["k"], block["d"], block["slowing"],
                          block["method"], block["price"])[0][-1]
        out.update({f"{tag}_k": round(k_val, 4), f"{tag}_d": round(d_val, 4), f"{tag}_hist": round(k_val - d_val, 4),
                    f"{tag}_k_hi": round(k_hi, 4), f"{tag}_k_lo": round(k_lo, 4),
                    f"{tag}_ret_dist": round(abs(k_val - d_val), 4), f"{tag}_tf": tf})
        if tag == "stc":
            out.update({"stc_high": block.get("high") if block.get("high") is not None else 80.0,
                        "stc_low": block.get("low") if block.get("low") is not None else 20.0})
        else:
            out.update({"stc_reset_high": params.stc_reset.get("high", 50.0),
                        "stc_reset_low": params.stc_reset.get("low", 50.0)})
        avail[tag] = "OK"

    # --- Bollinger / Dragon Wave bands
    bb = params.bb
    s, tf, i = cut(bb)
    need = (max(bb["periods"]) if bb.get("mode") == "dw_lwma" else bb["period"]) + bb["shift"] + 2
    i = warm(i, need)
    if s is None or i is None:
        avail["bb"] = UNAVAILABLE
    else:
        vals = _cached(cache, ("price", tf, bb["price"]), lambda: applied_price(s.open, s.high, s.low, s.close, bb["price"]))
        j = i - bb["shift"]
        close = s.close[i]
        if bb.get("mode") == "dw_lwma":
            all_bands = [_cached(cache, ("bands", tf, per, bb["dev"], MA_LWMA, 0),
                                 lambda per=per: bands(vals, per, bb["dev"], MA_LWMA, 0)) for per in bb["periods"]]
            bases = [b[j] for b, _u, _l in all_bands]
            out.update({"bb_basis": round(bases[0], 6), "dw_above": sum(b > close for b in bases),
                        "dw_below": sum(b < close for b in bases)})
            upper, lower = all_bands[0][1][j], all_bands[0][2][j]
        else:
            basis_s, up_s, lo_s = _cached(cache, ("bands", tf, bb["period"], bb["dev"], MA_SMA, 0),
                                          lambda: bands(vals, bb["period"], bb["dev"], MA_SMA, 0))
            upper, lower = up_s[j], lo_s[j]
            out["bb_basis"] = round(basis_s[j], 6)
        out.update({"bb_upper": round(upper, 6), "bb_lower": round(lower, 6),
                    "bb_dist_upper_pips": round((upper - close) / pip, 2),
                    "bb_dist_lower_pips": round((close - lower) / pip, 2),
                    "bb_pos": round((close - lower) / (upper - lower), 4) if upper != lower else None,
                    "bb_tf": tf})
        shift_pips = bb.get("pips_shift") or 0.0
        # SMA Pro p.50 reading: stay inside the band -- a Buy sits at least ``shift``
        # pips below the upper band, a Sell at least ``shift`` above the lower band
        out["bb_buy_ok"] = out["bb_dist_upper_pips"] > shift_pips
        out["bb_sell_ok"] = out["bb_dist_lower_pips"] > shift_pips
        avail["bb"] = "OK"

    # --- ADX / DI (Wilder)
    ad = params.adx
    s, tf, i = cut(ad)
    i = warm(i, 2 * ad["period"] + 3)
    if s is None or i is None:
        avail["adx"] = UNAVAILABLE
    else:
        adx_s, pdi, mdi = _cached(cache, ("adx", tf, ad["period"]),
                                  lambda: adx_wilder(s.high, s.low, s.close, ad["period"]))
        a, p_, m_ = _last(adx_s, i), _last(pdi, i), _last(mdi, i)
        if a is None:
            avail["adx"] = UNAVAILABLE
        else:
            diff = p_ - m_
            out.update({"adx": round(a, 4), "plus_di": round(p_, 4), "minus_di": round(m_, 4), "di_diff": round(diff, 4),
                        "adx_buy_ok": a > ad["main_above"] and diff > ad["di_diff"],
                        "adx_sell_ok": a > ad["main_above"] and -diff > ad["di_diff"],
                        "regime": ("strong_up" if a > ad["main_above"] and diff > 0 else
                                   "strong_down" if a > ad["main_above"] else "range"),
                        "adx_tf": tf})
            avail["adx"] = "OK"

    # --- MACD
    mc = params.macd
    s, tf, i = cut(mc)
    i = warm(i, mc["slow"] + mc["signal"] + 3)
    if s is None or i is None:
        avail["macd"] = UNAVAILABLE
    else:
        line, sig, hist = _cached(cache, ("macd", tf, mc["fast"], mc["slow"], mc["signal"]),
                                  lambda: macd(s.close, mc["fast"], mc["slow"], mc["signal"]))
        h0, h1 = _last(hist, i), _last(hist, i - 1)
        if h0 is None or h1 is None:
            avail["macd"] = UNAVAILABLE
        else:
            out.update({"macd": round(line[i], 6), "macd_signal": round(sig[i], 6), "macd_hist": round(h0, 6),
                        "macd_hist_prev": round(h1, 6), "macd_diff_inc": h0 > h1,
                        "macd_cross_up": h0 > 0 and h1 <= 0, "macd_cross_down": h0 < 0 and h1 >= 0,
                        "macd_tf": tf})
            avail["macd"] = "OK"

    # --- Absolute volatility: both readings are stored, the manual does not say which
    vl = params.vlt
    s, tf, i = cut(vl)
    i = warm(i, vl["period"] + 2)
    if s is None or i is None:
        avail["vlt"] = UNAVAILABLE
    else:
        atr = _cached(cache, ("atr", tf, vl["period"]), lambda: atr_wilder(s.high, s.low, s.close, vl["period"]))
        hl = _cached(cache, ("hl", tf, vl["period"]), lambda: hl_avg(s.high, s.low, vl["period"]))
        if atr[i] is None or atr[i - 1] is None:
            avail["vlt"] = UNAVAILABLE
        else:
            a0, a1 = atr[i] / point, atr[i - 1] / point
            h0, h1 = hl[i] / point, hl[i - 1] / point
            above, below = vl["above"], vl["below"]
            ok = None
            if above is not None and below is not None:
                ok = (below > a0 > above) if below > above else (a0 < below or a0 > above)
            out.update({"atr_points": round(a0, 2), "atr_points_prev": round(a1, 2),
                        "hl_avg_points": round(h0, 2), "hl_avg_points_prev": round(h1, 2),
                        "vlt_rising": a0 > a1, "vlt_hl_rising": h0 > h1, "vlt_ok": ok, "vlt_tf": tf})
            avail["vlt"] = "OK"

    # --- CrossMA (S10) with all four MT4 averages, and the Vegas tunnel (SMA)
    cm = params.crossma
    s, tf, i = cut(cm["fast"])
    i = warm(i, cm["fast"]["period"] + cm["fast"]["shift"] + 2)
    s2, tf2, i2 = cut(cm["slow"])
    i2 = warm(i2, cm["slow"]["period"] + cm["slow"]["shift"] + 2)
    if s is None or i is None or s2 is None or i2 is None:
        avail["crossma"] = UNAVAILABLE
    else:
        fv = _cached(cache, ("price", tf, cm["fast"]["price"]), lambda: applied_price(s.open, s.high, s.low, s.close, cm["fast"]["price"]))
        sv = _cached(cache, ("price", tf2, cm["slow"]["price"]), lambda: applied_price(s2.open, s2.high, s2.low, s2.close, cm["slow"]["price"]))
        fast = _cached(cache, ("ma", tf, cm["fast"]["period"], cm["fast"]["method"], cm["fast"]["shift"]),
                       lambda: ma(fv, cm["fast"]["period"], cm["fast"]["method"], cm["fast"]["shift"]))[i]
        slow = _cached(cache, ("ma", tf2, cm["slow"]["period"], cm["slow"]["method"], cm["slow"]["shift"]),
                       lambda: ma(sv, cm["slow"]["period"], cm["slow"]["method"], cm["slow"]["shift"]))[i2]
        out.update({"crossma_fast": round(fast, 6), "crossma_slow": round(slow, 6), "crossma_dir": "up" if fast > slow else "down"})
        avail["crossma"] = "OK"
    vg = params.vegas
    s, tf, i = cut(vg)
    i = warm(i, max(vg["periods"]) + vg["shift"] + 2)
    if s is None or i is None:
        avail["vegas"] = UNAVAILABLE
    else:
        vals = _cached(cache, ("price", tf, vg["price"]), lambda: applied_price(s.open, s.high, s.low, s.close, vg["price"]))
        lines = [_cached(cache, ("ma", tf, per, vg["method"], vg["shift"]), lambda per=per: ma(vals, per, vg["method"], vg["shift"]))[i]
                 for per in vg["periods"]]
        out.update({"sma12": round(lines[0], 6), "sma34": round(lines[1], 6), "sma144": round(lines[2], 6),
                    "sma169": round(lines[3], 6),
                    "tunnel_bull": lines[0] > lines[1] > lines[2] > lines[3],
                    "tunnel_bear": lines[0] < lines[1] < lines[2] < lines[3]})
        en = vg["enter"]
        if en["period"]:
            se, tfe, ie = cut(en)
            ie = warm(ie, en["period"] + en["shift"] + 2)
            if se is not None and ie is not None:
                ev = _cached(cache, ("price", tfe, en["price"]), lambda: applied_price(se.open, se.high, se.low, se.close, en["price"]))
                out["enter_ma"] = round(_cached(cache, ("ma", tfe, en["period"], en["method"], en["shift"]),
                                                lambda: ma(ev, en["period"], en["method"], en["shift"]))[ie], 6)
        avail["vegas"] = "OK"

    # --- RSI (Wilder)
    r = params.rsi
    s, tf, i = cut(r)
    i = warm(i, r["period"] + r["shift"] + 3)
    if s is None or i is None:
        avail["rsi"] = UNAVAILABLE
    else:
        rv = _cached(cache, ("price", tf, r["price"]), lambda: applied_price(s.open, s.high, s.low, s.close, r["price"]))
        val = _cached(cache, ("rsi", tf, r["period"], r["shift"]),
                      lambda: rsi_wilder(rv, r["period"]))[i - r["shift"]]
        if val is None:
            avail["rsi"] = UNAVAILABLE
        else:
            out.update({"rsi": round(val, 4), "rsi_above_high": (val > r["high"]) if r["high"] is not None else None,
                        "rsi_below_low": (val < r["low"]) if r["low"] is not None else None, "rsi_tf": tf})
            avail["rsi"] = "OK"

    # --- N-bar H-L (Teleport distance), breakout distance, news windows
    s, tf, i = cut(params.tele)
    if s is None or i is None or i + 1 < 5:
        avail["tele"] = UNAVAILABLE
    else:
        nb = n = max(2, min(5, params.tele["dist_bars"] or 2))
        hl_n = _cached(cache, ("hl", tf, n), lambda: hl_avg(s.high, s.low, n))[i]
        out.update({"nbar_hl_pips": round(hl_n / pip, 2),
                    "tele_dist_pips": round(params.tele["dist"], 2) if params.tele.get("dist") else None,
                    "tele_start_pips": params.tele.get("start")})
        avail["tele"] = "OK"
    bk = params.brk
    s, tf, i = cut(bk)
    if not bk["period"] or s is None or i is None or i + 1 < bk["period"]:
        avail["brk"] = UNAVAILABLE
    else:
        hh = max(s.high[i - bk["period"] + 1: i + 1])
        ll = min(s.low[i - bk["period"] + 1: i + 1])
        c = s.close[i]
        out.update({"breakout_up_dist_pips": round((hh - c) / pip, 2), "breakout_dn_dist_pips": round((c - ll) / pip, 2),
                    "brk_tf": tf})
        avail["brk"] = "OK"
    if news_events:
        # Only call a day "no news" when the news file actually covers that day;
        # outside the file's date span (e.g. 2024-2025 vs a one-week CSV) leave None.
        ev_days = [ev_min // 1440 for ev_min, _c, _n, _l in news_events]
        cov_lo, cov_hi = min(ev_days), max(ev_days)
        in_cov = cov_lo <= (t_min // 1440) <= cov_hi
        flags = {}
        for level, pre in (("high", "High"), ("nfp", "NFP"), ("speaks", "Speaks"), ("mid", "Middle"), ("low", "Low")):
            if not in_cov:
                flags[f"news_{level}"] = None
                continue
            before = params.news.get(pre + "IndentBefore") or 0
            after = params.news.get(pre + "IndentAfter") or 0
            want = {"high": "HIGH", "mid": "MID", "low": "LOW"}.get(level)
            flag = 0
            for ev_min, ccy, name, lvl in news_events:
                if want is not None and lvl != want:
                    continue
                if level == "nfp" and "Non-Farm" not in name and "NFP" not in name:
                    continue
                if level == "speaks" and "Speak" not in name:
                    continue
                if ccy not in (symbol[:3], symbol[3:6]):
                    continue
                if ev_min - before <= t_min < ev_min:
                    flag = 1
                elif ev_min <= t_min < ev_min + after:
                    flag = -1
            flags[f"news_{level}"] = flag
        out.update(flags)
        avail["news"] = "OK" if in_cov else UNAVAILABLE
    else:
        avail["news"] = UNAVAILABLE

    # --- cross-symbol figures arrive already on this clock
    if cross:
        out.update(cross)
        avail["ccy"] = "OK"
    else:
        avail["ccy"] = UNAVAILABLE
    out["avail_json"] = avail
    return out


def compute_run(trades, bars_by_tf: Dict[int, Series], params: IndicatorParams, *, symbol: str, chart_tf: int,
                pip: float, point: float, cross_fn: Optional[Callable[[int], Dict[str, object]]] = None,
                news_events: Sequence[Tuple[int, str, str, str]] = ()) -> List[Dict[str, object]]:
    """Snapshots for every order of one run, in ``basket_seq`` order (L1 first)."""
    out = []
    cache: Dict = {}                       # one pass per indicator series, however many orders
    for t in sorted(trades, key=lambda x: (x.open_time, x.order_no)):
        t_min = iso_minutes(t.open_time)
        snap = snapshot(symbol, t_min, params, bars_by_tf, chart_tf=chart_tf, pip=pip, point=point,
                        cross=cross_fn(t_min) if cross_fn else None, news_events=news_events, cache=cache)
        snap["trade_id"] = f"{t.run_id}:{t.order_no}"
        snap["run_id"] = t.run_id
        snap["basket_id"] = t.basket_id
        snap["basket_seq"] = t.basket_seq
        snap["add_type"] = t.add_type
        out.append(snap)
    return out


def load_news_events(path: str = NEWS_FILE) -> List[Tuple[int, str, str, str]]:
    """``docs/admin/news_guard.csv`` -> ``(event_minute, currency, name, level)``."""
    rows: List[Tuple[int, str, str, str]] = []
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            for r in csv.reader(fh):
                if len(r) < 4 or "." not in r[0]:
                    continue
                d, hm = r[0].split(" ")
                y, mo, dd = d.split(".")
                hh, mi = hm.split(":")
                rows.append((iso_minutes(f"{y}-{mo}-{dd}T{hh}:{mi}"), r[1].strip(), r[2].strip(), r[3].strip().upper()))
    except FileNotFoundError:
        return []
    return rows
