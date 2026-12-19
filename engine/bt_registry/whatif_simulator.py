"""Defence what-if simulator for the BT registry (#163 WP-BT2).

Everything here replays a backtest that already happened and asks "what if
this one rule had been different": a basket stop-loss, an account stop with one
of the four Pro 5.0 restart modes, the SMA Pro "charge" lot schedule
(``preOrderCount`` / ``preOrderLot``), the Flash Pro ping-pong hedge, a
Teleport entry, or an external copy-on-profit / copy-on-loss overlay.

Three rules keep the answers honest:

* the outlier guard runs first -- a variant is always shown next to
  "raw", "without the top 3 winners" and "without the best month" (BT1 columns);
* CoP / CoL rates use **every** trade of the layer as the denominator, never
  just the trades that triggered (acceptance gate 2);
* intrabar ambiguity is resolved conservatively: a stop inside a bar is
  assumed to be hit before a target in the same bar, and an entry is never
  evaluated for exit inside its own bar.

Times are wall-clock minutes, prices are the backtest's own bars
(:class:`engine.bt_registry.path_mfe_mae.Series`).
"""

from __future__ import annotations

import datetime as _dt
from bisect import bisect_left
from collections import defaultdict, deque
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from ccy_backtest.indicators import atr_wilder

from .cross_ea_indicators import RESTART_MODES, nbar_hl
from .mt4_htm_parser import TradeRow, iso_minutes

UnitValue = Callable[[TradeRow], Optional[float]]
FOREVER = 10 ** 12
_EPOCH = _dt.datetime(1970, 1, 1)


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #
def _dir(t: TradeRow) -> int:
    return 1 if t.direction == "buy" else -1


def _fmt(minute: int) -> str:
    return (_EPOCH + _dt.timedelta(minutes=minute)).strftime("%Y-%m-%dT%H:%M")


def _copy(t: TradeRow, **kw) -> TradeRow:
    d = {k: getattr(t, k) for k in ("run_id", "order_no", "direction", "lots", "open_time", "close_time",
                                    "open_price", "close_price", "sl_final", "tp_final", "n_modifies",
                                    "close_type", "forced_close", "profit_raw", "balance_residual",
                                    "net_profit", "balance_after", "basket_id", "basket_seq", "lot_layer",
                                    "add_type", "split_tag")}
    d.update(kw)
    return TradeRow(**d)


def _first_index(series, start_min: int) -> int:
    """Index of the first bar opening at or after ``start_min``."""
    return bisect_left(series.epochs, start_min * 60)


def _pnl(d: int, lots: float, entry: float, exit_: float, uv: Optional[float]) -> Optional[float]:
    return None if uv is None else d * (exit_ - entry) * lots * uv


def _pf(nets: Sequence[float]) -> Optional[float]:
    win = sum(n for n in nets if n > 0)
    loss = -sum(n for n in nets if n < 0)
    return round(win / loss, 4) if loss > 0 else None


def _by_basket(trades: Sequence[TradeRow]) -> Dict[str, List[TradeRow]]:
    out: Dict[str, List[TradeRow]] = {}
    for t in sorted(trades, key=lambda x: (x.open_time, x.order_no)):
        out.setdefault(t.basket_id or f"solo:{t.order_no}", []).append(t)
    return out


def metrics(equity: Sequence[Tuple[int, float]], nets: Sequence[float], deposit: float) -> Dict[str, object]:
    """net / PF / expectancy / max drawdown % of one variant."""
    peak = float(deposit)
    max_dd = 0.0
    for _m, eq in equity:
        peak = max(peak, eq)
        if peak > 0:
            max_dd = max(max_dd, (peak - eq) / peak * 100.0)
    n = len(nets)
    return {"net": round(sum(nets), 2), "pf": _pf(nets), "expectancy": round(sum(nets) / n, 4) if n else None,
            "max_dd_pct": round(max_dd, 4), "n_trades": n}


def equity_curve(trades: Sequence[TradeRow], series, unit_value: UnitValue, deposit: float) -> List[Tuple[int, float]]:
    """``[(minute, equity)]`` at every bar close: closed P&L plus floating P&L.

    Without bars only the closed-trade curve exists; callers record that
    through ``path_precision``.
    """
    if not trades:
        return [(0, float(deposit))]
    trades = sorted(trades, key=lambda x: (x.open_time, x.order_no))
    closes = sorted((iso_minutes(t.close_time), t.net_profit) for t in trades)
    if series is None or len(series) == 0:
        acc = 0.0
        out = []
        for m, net in closes:
            acc += net
            out.append((m, deposit + acc))
        return out
    t0 = min(iso_minutes(t.open_time) for t in trades)
    t1 = max(iso_minutes(t.close_time) for t in trades)
    out: List[Tuple[int, float]] = []
    acc = 0.0
    open_now: List[TradeRow] = []
    oi = 0
    for i in range(_first_index(series, t0 - series.period), len(series)):
        m_open = series.epochs[i] // 60
        mc = m_open + series.period
        if m_open > t1:
            break
        while oi < len(trades) and iso_minutes(trades[oi].open_time) < mc:
            open_now.append(trades[oi])
            oi += 1
        still = []
        for t in open_now:
            if iso_minutes(t.close_time) < mc:          # closed inside this bar, at its own price
                acc += t.net_profit
            else:
                still.append(t)
        open_now = still
        floating = 0.0
        for t in open_now:
            uv = unit_value(t)
            floating += 0.0 if uv is None else _dir(t) * (series.close[i] - t.open_price) * t.lots * uv
        out.append((mc, deposit + acc + floating))
    return out


def _distance(rule: Tuple, series, i: int, pip: float) -> Optional[float]:
    """Stop distance in price for ``rule`` as of bar ``i`` (reads bars before ``i``)."""
    if rule[0] == "pips":
        return rule[1] * pip
    if i < 1:
        return None
    if rule[0] == "atr":
        atr = atr_wilder(series.high[:i], series.low[:i], series.close[:i], 14)[-1]
        return None if atr is None else rule[1] * atr
    if rule[0] == "hl_pct":
        avg = nbar_hl(series.high[:i], series.low[:i], rule[1])[-1]
        return None if avg is None else avg * rule[2] / 100.0
    raise ValueError(f"unknown distance rule {rule!r}")


# --------------------------------------------------------------------------- #
# Basket stop-loss
# --------------------------------------------------------------------------- #
def basket_sl(trades: Sequence[TradeRow], series, rule: Tuple, pip: float, unit_value: UnitValue,
              deposit: float) -> Dict[str, object]:
    """Stop each basket ``rule`` away from its moving break-even line.

    ``rule`` is ``("pips", x)``, ``("atr", k)`` (k x ATR14 of the last closed
    bar) or ``("hl_pct", n, pct)`` (pct % of the n-bar mean range, re-read every
    bar). A hit closes every open leg at the stop price; legs that had not
    opened yet never do.
    """
    out: List[TradeRow] = []
    stops = 0
    # Precompute ATR / H-L series once for the whole run (never re-slice per bar: O(N) instead of O(N^2))
    pre_dist: Optional[Sequence[Optional[float]]] = None
    if series is not None and len(series):
        if rule[0] == "pips":
            pre_dist = [rule[1] * pip] * len(series)
        elif rule[0] == "atr":
            atr_s = atr_wilder(series.high, series.low, series.close, 14)
            pre_dist = [None if v is None else rule[1] * v for v in atr_s]
        elif rule[0] == "hl_pct":
            hl_s = nbar_hl(series.high, series.low, rule[1])
            pre_dist = [None if v is None else v * rule[2] / 100.0 for v in hl_s]
        else:
            raise ValueError(f"unknown distance rule {rule!r}")
    open_mins = {id(t): iso_minutes(t.open_time) for t in trades}
    close_mins = {id(t): iso_minutes(t.close_time) for t in trades}
    for bid, members in _by_basket(trades).items():
        first = members[0]
        d = _dir(first)
        o0 = open_mins[id(first)]
        end_min = max(close_mins[id(t)] for t in members)
        stop = None
        if series is not None and len(series) and pre_dist is not None:
            legs: List[TradeRow] = []
            j = 0
            for i in range(_first_index(series, o0), len(series)):
                m_open = series.epochs[i] // 60
                if m_open > end_min:
                    break
                while j < len(members) and open_mins[id(members[j])] < m_open + series.period:
                    legs.append(members[j])
                    j += 1
                legs = [t for t in legs if close_mins[id(t)] > m_open]
                if not legs:
                    continue
                dist = pre_dist[i - 1] if i >= 1 else None
                if dist is None:
                    continue
                den = sum(_dir(t) * t.lots for t in legs)
                if den == 0:
                    continue
                be = sum(_dir(t) * t.lots * t.open_price for t in legs) / den
                hit_px = series.low[i] if d > 0 else series.high[i]
                if (d > 0 and hit_px <= be - dist) or (d < 0 and hit_px >= be + dist):
                    stop = (m_open + series.period, be - dist if d > 0 else be + dist)
                    break
        if stop is None:
            out.extend(members)
            continue
        stops += 1
        for t in members:
            ot, ct = iso_minutes(t.open_time), iso_minutes(t.close_time)
            if ct <= stop[0]:
                out.append(t)                          # closed inside the stop bar or earlier
            elif ot < stop[0]:
                pnl = _pnl(d, t.lots, t.open_price, stop[1], unit_value(t))
                out.append(_copy(t, close_time=_fmt(stop[0]), close_price=stop[1], close_type="sl", forced_close=0,
                                 net_profit=None if pnl is None else round(pnl, 2)))
    nets = [t.net_profit for t in out if t.net_profit is not None]
    res = metrics(equity_curve(out, series, unit_value, deposit), nets, deposit)
    res.update({"variant": "basket_sl", "rule": list(rule), "n_stops": stops,
                "path_precision": "NONE" if series is None or not len(series) else f"TF_{series.period}m"})
    return res


# --------------------------------------------------------------------------- #
# Account stop with the four restart modes
# --------------------------------------------------------------------------- #
def account_sl(trades: Sequence[TradeRow], series, pct: float, restart_mode: int, unit_value: UnitValue,
               deposit: float, restart_time: str = "", cooldown_minutes: int = 0) -> Dict[str, object]:
    """Equity stop ``pct`` % below the running peak, then one of the four Pro 5.0 restart modes.

    1 instant, 2 resume at the next server ``HH:MM`` (``restart_time``), 3 after
    ``cooldown_minutes`` (``PeriodRestart*`` is in minutes), 4 stop trading for
    the rest of the test. Orders that would open while blocked are never
    taken. After a stop the peak restarts from the post-stop equity, the way a
    real account stop resets its reference.
    """
    if restart_mode not in RESTART_MODES:
        raise ValueError(f"restart_mode must be one of {sorted(RESTART_MODES)}")
    ordered = sorted(trades, key=lambda x: (x.open_time, x.order_no))

    def finish(closed: List[TradeRow], skipped: List[TradeRow], stops: int) -> Dict[str, object]:
        nets = [t.net_profit for t in closed]
        res = metrics(equity_curve(closed, series, unit_value, deposit), nets, deposit)
        res.update({"variant": "account_sl", "pct": pct, "restart_mode": restart_mode,
                    "restart_name": RESTART_MODES[restart_mode], "n_stops": stops, "n_skipped": len(skipped)})
        return res

    if series is None or not len(series) or not ordered:
        return finish(ordered, [], 0)
    t0 = min(iso_minutes(t.open_time) for t in ordered)
    t1 = max(iso_minutes(t.close_time) for t in ordered)
    rh, rm_ = (int(x) for x in restart_time.split(":")) if ":" in restart_time else (0, 0)
    pending = deque(ordered)
    open_now: List[TradeRow] = []
    closed: List[TradeRow] = []
    skipped: List[TradeRow] = []
    realized = 0.0
    peak = float(deposit)
    blocked_until: Optional[int] = None
    stops = 0
    for i in range(_first_index(series, t0 - series.period), len(series)):
        m_open = series.epochs[i] // 60
        mc = m_open + series.period
        if m_open > t1:
            break
        while pending and iso_minutes(pending[0].open_time) < mc:
            t = pending.popleft()
            if blocked_until is not None and (blocked_until == FOREVER or iso_minutes(t.open_time) < blocked_until):
                skipped.append(t)
            else:
                open_now.append(t)
        still = []
        for t in open_now:
            if iso_minutes(t.close_time) < mc:
                realized += t.net_profit
                closed.append(t)
            else:
                still.append(t)
        open_now = still
        floating = 0.0
        for t in open_now:
            uv = unit_value(t)
            floating += 0.0 if uv is None else _dir(t) * (series.close[i] - t.open_price) * t.lots * uv
        eq = deposit + realized + floating
        blocked_now = blocked_until is not None and (blocked_until == FOREVER or blocked_until > m_open)
        if not blocked_now and open_now and peak > 0 and eq <= peak * (1.0 - pct / 100.0):
            stops += 1
            for t in open_now:
                pnl = _pnl(_dir(t), t.lots, t.open_price, series.close[i], unit_value(t))
                closed.append(_copy(t, close_time=_fmt(mc), close_price=series.close[i], close_type="sl", forced_close=0,
                                    net_profit=None if pnl is None else round(pnl, 2)))
                realized += closed[-1].net_profit
            open_now = []
            peak = deposit + realized
            if restart_mode == 1:
                blocked_until = mc
            elif restart_mode == 2:
                cand = (mc // 1440) * 1440 + rh * 60 + rm_
                blocked_until = cand if cand > mc else cand + 1440
            elif restart_mode == 3:
                blocked_until = mc + int(cooldown_minutes)
            else:
                blocked_until = FOREVER
        else:
            peak = max(peak, eq)
    for t in pending:
        if blocked_until == FOREVER:
            skipped.append(t)
        else:
            closed.append(t)
    return finish(closed, skipped, stops)


# --------------------------------------------------------------------------- #
# SMA Pro "charge" lot schedule (preOrderCount / preOrderLot)
# --------------------------------------------------------------------------- #
def charge_schedule(lots: Sequence[float], k: int, l_pre: float) -> List[float]:
    """The lot schedule alone, so the manual example can be pinned in a test.

    SMA Pro 5.0 p.65-68: ``[0.02, 0.03, 0.05, 0.07, 0.10]`` with ``preOrderCount=2,
    preOrderLot=0.01`` -> ``[0.01, 0.01, 0.08, 0.07, 0.10]``.
    """
    charged = 0.0
    out = []
    for n, lot in enumerate(lots, 1):
        if k <= 0 or n > k + 1 or lot <= 0:
            out.append(lot)
            continue
        if n <= k:
            out.append(l_pre)
            charged += max(0.0, lot - l_pre)
        else:
            out.append(round(lot + charged, 2))
    return out


def lot_charge(trades: Sequence[TradeRow], k: int, l_pre: float, unit_value: UnitValue, deposit: float) -> Dict[str, object]:
    """Re-price every basket with the charge schedule; P&L scales with the lot."""
    out: List[TradeRow] = []
    for members in _by_basket(trades).values():
        lots = charge_schedule([t.lots for t in members], k, l_pre)
        for t, lot in zip(members, lots):
            if lot == t.lots or t.lots <= 0:
                out.append(t)
                continue
            ratio = lot / t.lots
            out.append(_copy(t, lots=lot, net_profit=round(t.net_profit * ratio, 2),
                             profit_raw=None if t.profit_raw is None else round(t.profit_raw * ratio, 2)))
    nets = [t.net_profit for t in out]
    res = metrics(equity_curve(out, None, unit_value, deposit), nets, deposit)
    res.update({"variant": "lot_charge", "pre_order_count": k, "pre_order_lot": l_pre})
    return res


# --------------------------------------------------------------------------- #
# Flash Pro ping-pong hedge
# --------------------------------------------------------------------------- #
def per_level(value, lvl: int) -> Optional[float]:
    """``"200,150,100,50"`` (or one number) -> the figure for hedge level ``lvl``; past the end, the last one."""
    if value is None:
        return None
    if isinstance(value, str):
        parts = [float(x) for x in value.split(",") if x.strip() != ""]
        if not parts:
            return None
        return parts[min(lvl, len(parts) - 1)]
    return float(value)


def hedge_target(points, lvl: int, point: float, net_lots: float, uv: float) -> Optional[float]:
    """Money at which a hedge target expressed in **points per 1.0 net lot** is reached.

    Flash Pro 5.0 p.49-55: ``#6 Buy 0.1 + #7 Sell 0.2 + #8 Buy 0.4 + #9 Sell 0.8 + #10 Buy 1.6``
    is ``1.1`` net lots; ``+$55.14`` is ``55.14 / 1.1 = $50.12`` per net lot, and with
    one point worth one dollar per lot that clears a 50-point target. Same for
    the stop: ``Buy 0.1 + Sell 0.2 + Buy 0.4`` is ``0.3`` lots and ``-$45.12`` is
    ``150.4`` points against a 150-point stop.
    """
    p = per_level(points, lvl)
    if p is None or net_lots <= 0 or uv <= 0:
        return None
    return p * point * net_lots * uv


def hedge(first: TradeRow, series, gap_price: float, gap_mul: float, lot_mul: float, max_hedge: int,
          unit_value: UnitValue, deposit: float, end_min: Optional[int] = None, *,
          tp_money: Optional[float] = None, sl_money: Optional[float] = None,
          tp_points=None, sl_points=None, point: Optional[float] = None) -> Dict[str, object]:
    """Replay one basket's first order under the Flash Pro hedge rule.

    Every adverse move of ``gap_price * gap_mul ** level`` opens an opposite
    order of ``lot * lot_mul`` (alternating, up to ``max_hedge``); everything is
    closed when the floating P&L reaches the take-profit or stop level, and at
    the latest when the original basket closed. ``gap_price`` is in price units
    (``GapPoint`` is points in the ``.set``). Targets are ``tp_points`` /
    ``sl_points``: **points per 1.0 net lot**, a single figure or a comma list
    per level; ``tp_money`` / ``sl_money`` are explicit money overrides.
    """
    uv = unit_value(first) or 0.0
    positions: List[Tuple[int, float, float]] = [(_dir(first), first.lots, first.open_price)]
    last_px = first.open_price
    lvl = 0
    worst = 0.0
    end_min = end_min if end_min is not None else iso_minutes(first.close_time)
    exit_ = None
    if series is not None and len(series):
        for i in range(_first_index(series, iso_minutes(first.open_time)), len(series)):
            m_open = series.epochs[i] // 60
            if m_open > end_min:
                break
            while lvl < max_hedge:
                gap = gap_price * (gap_mul ** lvl)
                d_last = positions[-1][0]
                trig = last_px - gap if d_last > 0 else last_px + gap
                hit = series.low[i] <= trig if d_last > 0 else series.high[i] >= trig
                if not hit:
                    break
                lvl += 1
                positions.append((-d_last, round(positions[-1][1] * lot_mul, 2), trig))
                last_px = trig
            floating = sum(dd * (series.close[i] - px) * lot * uv for dd, lot, px in positions)
            worst = min(worst, floating)
            net_lots = abs(sum(dd * lot for dd, lot, _px in positions))
            tp_t = hedge_target(tp_points, lvl, point, net_lots, uv) if point else None
            sl_t = hedge_target(sl_points, lvl, point, net_lots, uv) if point else None
            if tp_money is not None:
                tp_t = tp_money
            if sl_money is not None:
                sl_t = sl_money
            if tp_t is not None and floating >= tp_t:
                exit_ = (m_open + series.period, series.close[i], "tp")
                break
            if sl_t is not None and floating <= -sl_t:
                exit_ = (m_open + series.period, series.close[i], "sl")
                break
    if exit_ is None:
        exit_ = (end_min, first.close_price, "basket_close")
    net = sum(dd * (exit_[1] - px) * lot * uv for dd, lot, px in positions)
    worst = min(worst, net)
    return {"variant": "hedge", "n_hedges": lvl, "exit": exit_[2], "net": round(net, 2),
            "worst_floating": round(worst, 2),
            "max_dd_pct": round(-worst / deposit * 100.0, 4) if deposit else None}


# --------------------------------------------------------------------------- #
# Teleport entry
# --------------------------------------------------------------------------- #
def teleport(direction: int, signal_min: int, signal_price: float, series, start_pips: float, dist_rule: Tuple,
             lifetime_bars: int, cancel_pct: float, pip: float) -> Dict[str, object]:
    """Wait for ``start_pips`` adverse, then trail a stop order ``dist_rule`` away.

    The order fills once price reaches it (never inside the bar that armed it);
    it is cancelled when the close gives back ``cancel_pct`` % of the adverse
    move, or after ``lifetime_bars`` armed bars.
    """
    d = 1 if direction > 0 else -1
    res: Dict[str, object] = {"variant": "teleport", "filled": False, "fill_min": None, "fill_price": None,
                              "reason": "no_adverse_move", "bars_armed": 0}
    if series is None or not len(series):
        res["reason"] = "no_bars"
        return res
    extreme = signal_price
    pending: Optional[float] = None
    armed = 0
    for i in range(_first_index(series, signal_min), len(series)):
        adverse_px = series.low[i] if d > 0 else series.high[i]
        depth = d * (signal_price - adverse_px)
        if depth < start_pips * pip:
            if pending is not None:
                armed += 1
            continue
        dist = _distance(dist_rule, series, i, pip)
        if dist is None:
            continue
        if pending is None or (d > 0 and adverse_px < extreme) or (d < 0 and adverse_px > extreme):
            pending = adverse_px + dist if d > 0 else adverse_px - dist
            extreme = adverse_px
        armed += 1
        hit = series.high[i] >= pending if d > 0 else series.low[i] <= pending
        if hit and armed > 1:
            res.update({"filled": True, "fill_min": series.epochs[i] // 60 + series.period,
                        "fill_price": pending, "reason": "filled", "bars_armed": armed})
            return res
        retrace = d * (series.close[i] - adverse_px)
        if cancel_pct > 0 and depth > 0 and retrace >= cancel_pct / 100.0 * depth:
            res.update({"reason": "cancelled_retrace", "bars_armed": armed})
            return res
        if armed > lifetime_bars:
            res.update({"reason": "cancelled_lifetime", "bars_armed": armed})
            return res
    res["bars_armed"] = armed
    return res


# --------------------------------------------------------------------------- #
# CoP (copy on profit) and CoL (copy on loss)
# --------------------------------------------------------------------------- #
def cop(trades: Sequence[TradeRow], series, wait_pips: float, tp_pips: float, sl_pips: float, pip: float,
       unit_value: UnitValue, max_seq: int = 1) -> Dict[str, object]:
    """Follow a winner: once L1 (or L1-L2) has run ``wait_pips``, enter with it.

    The copy carries its own ``tp_pips`` / ``sl_pips`` and also leaves when the
    original closes. ``trigger_rate`` and ``win_rate`` are over **every** trade
    of the layer -- a 3-in-10 trigger reads 0.30, never 1.00 (gate 2).
    """
    layer = [t for t in trades if 1 <= t.basket_seq <= max_seq]
    n_total = len(layer)
    triggered = wins = 0
    pnls: List[float] = []
    for t in layer:
        if series is None or not len(series):
            break
        d = _dir(t)
        uv = unit_value(t)
        c_min = iso_minutes(t.close_time)
        entry = None
        exit_px = None
        for i in range(_first_index(series, iso_minutes(t.open_time)), len(series)):
            m_open = series.epochs[i] // 60
            mc = m_open + series.period
            if m_open > c_min:
                break
            if entry is None:
                lvl = t.open_price + d * wait_pips * pip
                if (series.high[i] >= lvl) if d > 0 else (series.low[i] <= lvl):
                    entry = (i, lvl)
                continue
            if i == entry[0]:
                continue                       # never judge an exit inside the entry bar
            tp = entry[1] + d * tp_pips * pip
            sl = entry[1] - d * sl_pips * pip
            hit_sl = (series.low[i] <= sl) if d > 0 else (series.high[i] >= sl)
            hit_tp = (series.high[i] >= tp) if d > 0 else (series.low[i] <= tp)
            if hit_sl:                         # conservative: a stop inside a bar is taken first
                exit_px = sl
            elif hit_tp:
                exit_px = tp
            elif iso_minutes(t.close_time) < mc:
                exit_px = t.close_price
            else:
                continue
            break
        if entry is None:
            continue
        triggered += 1
        pnl = _pnl(d, t.lots, entry[1], t.close_price if exit_px is None else exit_px, uv)
        if pnl is None:
            continue
        pnls.append(pnl)
        wins += 1 if pnl > 0 else 0
    return {"variant": "cop", "wait_pips": wait_pips, "tp_pips": tp_pips, "sl_pips": sl_pips, "max_seq": max_seq,
            "n_total": n_total, "n_triggered": triggered, "n_wins": wins,
            "n_trades": n_total, "trigger_rate": round(triggered / n_total, 4) if n_total else None,
            "win_rate": round(wins / n_total, 4) if n_total else None,
            "pf": _pf(pnls), "net": round(sum(pnls), 2)}


def col(trades: Sequence[TradeRow], series, rule: Tuple, sl_cap_pips: float, pip: float, unit_value: UnitValue,
        deposit: float) -> Dict[str, object]:
    """Follow a loser: enter one lot **with** the basket once it is under water.

    ``rule`` is ``("pips", w)`` (L1 is ``w`` pips against) or ``("layer", K)``
    (the basket reached layer ``K``). The copy trade carries a hard stop of
    ``sl_cap_pips`` and leaves with the basket otherwise. Returns the combined
    original-plus-copy figures next to the original ones.
    """
    original = list(trades)
    overlay: List[TradeRow] = []
    n_sl = 0
    for bid, members in _by_basket(trades).items():
        first = members[0]
        d = _dir(first)
        end_min = max(iso_minutes(t.close_time) for t in members)
        entry = None
        if rule[0] == "layer":
            kth = next((t for t in members if t.basket_seq == rule[1]), None)
            if kth is not None:
                entry = (iso_minutes(kth.open_time), kth.open_price, None)
        elif rule[0] == "pips":
            if series is not None and len(series):
                lvl = first.open_price - d * rule[1] * pip
                for i in range(_first_index(series, iso_minutes(first.open_time)), len(series)):
                    m_open = series.epochs[i] // 60
                    if m_open > end_min:
                        break
                    if (series.low[i] <= lvl) if d > 0 else (series.high[i] >= lvl):
                        entry = (m_open, lvl, i)
                        break
        else:
            raise ValueError(f"unknown col rule {rule!r}")
        if entry is None:
            continue
        e_min, e_px, e_bar = entry
        sl_px = e_px - d * sl_cap_pips * pip
        exit_ = (end_min, first.close_price)
        if series is not None and len(series):
            for i in range(_first_index(series, e_min), len(series)):
                m_open = series.epochs[i] // 60
                mc = m_open + series.period
                if m_open > end_min:
                    break
                if e_bar is not None and i <= e_bar:
                    continue
                if (series.low[i] <= sl_px) if d > 0 else (series.high[i] >= sl_px):
                    exit_ = (mc, sl_px)
                    n_sl += 1
                    break
                if end_min < mc:
                    break
        pnl = _pnl(d, first.lots, e_px, exit_[1], unit_value(first))
        overlay.append(_copy(first, order_no=first.order_no + 900000, lots=first.lots, open_time=_fmt(e_min),
                             close_time=_fmt(exit_[0]), open_price=e_px, close_price=exit_[1], close_type="col",
                             net_profit=None if pnl is None else round(pnl, 2), basket_seq=0, add_type="COL"))
    base_nets = [t.net_profit for t in original]
    over_nets = [t.net_profit for t in overlay if t.net_profit is not None]
    base = metrics(equity_curve(original, series, unit_value, deposit), base_nets, deposit)
    comb = metrics(equity_curve(original + overlay, series, unit_value, deposit), base_nets + over_nets, deposit)
    return {"variant": "col", "rule": list(rule), "sl_cap_pips": sl_cap_pips, "n_copies": len(overlay), "n_stops": n_sl,
            "overlay_net": round(sum(over_nets), 2), "net": comb["net"], "pf": comb["pf"],
            "max_dd_pct": comb["max_dd_pct"], "n_trades": comb["n_trades"],
            "base_net": base["net"], "base_max_dd_pct": base["max_dd_pct"]}


# --------------------------------------------------------------------------- #
# Filter leaderboard
# --------------------------------------------------------------------------- #
#: scope -> which orders a filter judges: ``L1`` first orders, ``L2`` averaging / pyramid adds.
FILTERS: Dict[str, Dict[str, object]] = {
    "adx_strong": {"scope": "L1", "column": "adx", "op": "gt", "value": 20.0, "landing": "[升級 Pro 5.0 開關]"},
    "adx_directional": {"scope": "L1", "column": "adx_direction_ok", "op": "true", "landing": "[升級 Pro 5.0 開關]"},
    "macd_rising": {"scope": "L1", "column": "macd_diff_inc", "op": "true", "landing": "[升級 Pro 5.0 開關]"},
    "macd_falling": {"scope": "L1", "column": "macd_diff_inc", "op": "false", "landing": "[升級 Pro 5.0 開關]"},
    "vlt_rising": {"scope": "L1", "column": "vlt_rising", "op": "true", "landing": "[升級 Pro 5.0 開關]"},
    "vlt_falling": {"scope": "L1", "column": "vlt_rising", "op": "false", "landing": "[升級 Pro 5.0 開關]"},
    "vlt_range": {"scope": "L1", "column": "vlt_ok", "op": "true", "landing": "[升級 Pro 5.0 開關]"},
    "bb_inside": {"scope": "L1", "column": "bb_inside_ok", "op": "true", "landing": "[升級 Pro 5.0 開關]"},
    "tunnel_aligned": {"scope": "L1", "column": "tunnel_aligned", "op": "true", "landing": "[3.0 .set 直改]"},
    "crossma_aligned": {"scope": "L1", "column": "crossma_aligned", "op": "true", "landing": "[3.0 .set 直改]"},
    "stc_not_overbought": {"scope": "L1", "column": "stc_not_extreme", "op": "true", "landing": "[3.0 .set 直改]"},
    "stc_oversold": {"scope": "L1", "column": "stc_extreme_reversal", "op": "true", "landing": "[3.0 .set 直改]"},
    "no_high_news": {"scope": "L1", "column": "news_high", "op": "eq", "value": 0, "landing": "[3.0 .set 直改]"},
    "l2_direction_ok": {"scope": "L2", "column": "adx_direction_ok", "op": "true", "landing": "[升級 Pro 5.0 開關]"},
    "l2_bb_beyond": {"scope": "L2", "column": "bb_beyond_ok", "op": "true", "landing": "[升級 Pro 5.0 開關]"},
    "l2_stc_reset": {"scope": "L2", "column": "stc_reset_ok", "op": "true", "landing": "[升級 Pro 5.0 開關]"},
}


def _passes(snap: Dict[str, object], f: Dict[str, object]) -> Optional[bool]:
    col_, op = f["column"], f["op"]
    v = snap.get(col_)
    if v is None:
        return None
    if op == "true":
        return bool(v) is True
    if op == "false":
        return bool(v) is False
    if op == "gt":
        return v > f["value"]
    if op == "lt":
        return v < f["value"]
    if op == "eq":
        return v == f["value"]
    raise ValueError(f"unknown filter op {op!r}")


def _side_columns(snap: Dict[str, object], direction: int) -> Dict[str, object]:
    """Direction-aware helpers derived from a snapshot for a Buy (+1) or Sell (-1) order."""
    adx_ok = snap.get("adx_buy_ok") if direction > 0 else snap.get("adx_sell_ok")
    tunnel = snap.get("tunnel_bull") if direction > 0 else snap.get("tunnel_bear")
    cross = snap.get("crossma_dir") == ("up" if direction > 0 else "down") if snap.get("crossma_dir") else None
    du, dl = snap.get("bb_dist_upper_pips"), snap.get("bb_dist_lower_pips")
    if du is None or dl is None:
        inside = beyond = None
    else:
        inside = du > 0 and dl > 0
        # MKD Pro's "beyond the band" reading: a Buy adds below the lower band, a Sell above the upper
        beyond = (-dl > 0) if direction > 0 else (-du > 0)
    k = snap.get("stc_k")
    hi = snap.get("stc_high") if snap.get("stc_high") is not None else 80.0
    lo = snap.get("stc_low") if snap.get("stc_low") is not None else 20.0
    if k is None:
        not_extreme = reversal = None
    else:
        not_extreme = (k < hi) if direction > 0 else (k > lo)       # a Buy does not chase overbought, a Sell not oversold
        reversal = (k < lo) if direction > 0 else (k > hi)           # a Buy in the oversold zone, a Sell in the overbought
    ka = snap.get("stc_add_k")
    r_hi = snap.get("stc_reset_high") if snap.get("stc_reset_high") is not None else 50.0
    r_lo = snap.get("stc_reset_low") if snap.get("stc_reset_low") is not None else 50.0
    reset_ok = None if ka is None else ((ka < r_lo) if direction > 0 else (ka > r_hi))
    return {"adx_direction_ok": adx_ok, "tunnel_aligned": tunnel, "crossma_aligned": cross,
            "bb_inside_ok": inside, "bb_beyond_ok": beyond,
            "stc_not_extreme": not_extreme, "stc_extreme_reversal": reversal, "stc_reset_ok": reset_ok}


def filter_board(baskets: Sequence, trades: Sequence[TradeRow], snaps: Dict[str, Dict[str, object]],
                 filters: Dict[str, Dict[str, object]] = FILTERS, group_key: str = "", deposit: float = 5000.0,
                 poison_pct: float = 20.0, cooldown_minutes: int = 60) -> List[Dict[str, object]]:
    """One row per filter: what it intercepts, what it keeps, what it costs.

    A "poison" basket is one in the worst ``poison_pct`` % by net profit of the
    group; a "good" basket has positive net. L1 filters drop whole baskets whose
    first order fails; L2 filters drop the averaging adds that fail and re-price
    the basket with the orders that remain (an approximation -- removing an add
    changes the basket's break-even, which only a re-backtest can show).
    """
    members: Dict[str, List[TradeRow]] = _by_basket(trades)
    rows: List[Dict[str, object]] = []
    close_order = sorted(baskets, key=lambda b: b.open_time)

    def board_rows(fid: str, f: Dict[str, object], kept_nets: Dict[str, float], seen_nets: Dict[str, float],
                   dropped: int = 0) -> Dict[str, object]:
        """Totals are over the baskets the filter could decide; the rest are counted separately."""
        kept = set(kept_nets)
        n_total = len(seen_nets)
        n_nosnap = len(baskets) - n_total
        n_kept = len(kept)
        kept_list = [kept_nets[k] for k in kept]
        nets_all = sorted(seen_nets.values())
        cut = nets_all[max(0, int(len(nets_all) * poison_pct / 100.0) - 1)] if nets_all else 0.0
        poison = {k for k, v in seen_nets.items() if v <= cut}
        good = {k for k, v in seen_nets.items() if v > 0}
        # every run has its own deposit, so drawdown is measured inside each run and
        # then averaged -- summing the nets of independent runs is not an equity line
        per_run = defaultdict(list)
        for b in close_order:
            if b.basket_id in kept:
                per_run[b.run_id].append(b)
        dds = []
        for run_baskets in per_run.values():
            cum = peak = float(deposit)
            dd = 0.0
            for b in run_baskets:
                cum += kept_nets[b.basket_id]
                peak = max(peak, cum)
                if peak > 0:
                    dd = max(dd, (peak - cum) / peak * 100.0)
            dds.append(dd)
        max_dd = sum(dds) / len(dds) if dds else 0.0
        worst_dd = max(dds) if dds else 0.0
        is_nets, oos_nets = [], []
        for b in baskets:
            if b.basket_id in kept:
                (is_nets if b.open_time[:4] <= "2025" else oos_nets).append(kept_nets[b.basket_id])
        is_all = sum(1 for b in baskets if b.basket_id in seen_nets and b.open_time[:4] <= "2025")
        pf_is, pf_oos = _pf(is_nets), _pf(oos_nets)
        if len(is_nets) < 30 or len(oos_nets) < 30:
            consistency = "grey"
        else:
            consistency = "consistent" if ((pf_is or 0) >= 1.0) == ((pf_oos or 0) >= 1.0) else "divergent"
        n_p = len(poison & kept)
        return {"scope": f["scope"], "filter_id": fid, "group_key": group_key, "n_total": n_total, "n_kept": n_kept,
                "pf_base": _pf(list(seen_nets.values())), "net_base": round(sum(seen_nets.values()), 2),
                "n_orders_dropped": dropped,
                "n_no_snapshot": n_nosnap,
                "poison_total": len(poison), "poison_kept": n_p,
                "poison_intercept_pct": round(100.0 * (len(poison) - n_p) / len(poison), 2) if poison else None,
                "good_total": len(good), "good_kept": len(good & kept),
                "good_keep_pct": round(100.0 * len(good & kept) / len(good), 2) if good else None,
                "pf_after": _pf(kept_list), "net_after": round(sum(kept_list), 2),
                "max_dd_after_pct": round(max_dd, 4), "max_dd_worst_pct": round(worst_dd, 4), "n_runs": len(dds),
                "is_n": len(is_nets), "is_pf": pf_is, "oos_n": len(oos_nets), "oos_pf": pf_oos, "is_total": is_all,
                "consistency": consistency, "landing_path": f.get("landing", "")}

    for fid, f in filters.items():
        scope = f.get("scope", "L1")
        kept_nets: Dict[str, float] = {}
        seen_nets: Dict[str, float] = {}
        dropped = 0
        if scope == "COOLDOWN":
            prev_close_by_run: Dict[str, int] = {}           # one backtest's close never blocks another run
            for b in sorted(baskets, key=lambda x: (x.open_time, x.basket_id)):
                seen_nets[b.basket_id] = b.net_profit
                prev_close = prev_close_by_run.get(b.run_id)
                if prev_close is not None and iso_minutes(b.open_time) - prev_close < int(f.get("minutes", cooldown_minutes)):
                    continue
                kept_nets[b.basket_id] = b.net_profit
                prev_close_by_run[b.run_id] = iso_minutes(b.close_time)
        elif scope == "L1":
            for b in baskets:
                m = members.get(b.basket_id) or []
                l1 = next((t for t in m if t.basket_seq == 1), None)
                snap = snaps.get(f"{l1.run_id}:{l1.order_no}") if l1 else None
                if l1 is None or snap is None:
                    continue
                ok = _passes({**snap, **_side_columns(snap, _dir(l1))}, f)
                if ok is None:
                    continue                      # no history for this indicator: out of the denominator
                seen_nets[b.basket_id] = b.net_profit
                if ok:
                    kept_nets[b.basket_id] = b.net_profit
                else:
                    dropped += len(m)
        else:  # L2: keep the first order, drop the adds that fail
            for b in baskets:
                m = members.get(b.basket_id) or []
                l1 = next((t for t in m if t.basket_seq == 1), None)
                if l1 is None:
                    continue
                net = l1.net_profit
                missing = False
                for t in m:
                    if t.basket_seq == 1:
                        continue
                    snap = snaps.get(f"{t.run_id}:{t.order_no}")
                    ok = _passes({**snap, **_side_columns(snap, _dir(t))}, f) if snap else None
                    if ok is None:
                        missing = True
                        net += t.net_profit
                    elif ok:
                        net += t.net_profit
                    else:
                        dropped += 1
                if missing:
                    continue                      # one add without a snapshot: the basket cannot be judged
                seen_nets[b.basket_id] = sum(t.net_profit for t in m)
                kept_nets[b.basket_id] = net
        rows.append(board_rows(fid, f, kept_nets, seen_nets, dropped))
    return rows


# --------------------------------------------------------------------------- #
# The standard variant list for one run
# --------------------------------------------------------------------------- #
def hedge_variant(trades: Sequence[TradeRow], series, params: Dict[str, str], unit_value: UnitValue, deposit: float,
                  point: float) -> Optional[Dict[str, object]]:
    """Replay every basket's first order under the set's own hedge settings (``UseHedge`` / ``GapPoint``)."""
    gap_points = float(params.get("GapPoint", 0) or 0)
    if str(params.get("UseHedge", "0")).strip() not in ("1", "1.0", "true", "True") and gap_points <= 0:
        return None
    rows = []
    for members in _by_basket(trades).values():
        end_min = max(iso_minutes(t.close_time) for t in members)
        rows.append(hedge(members[0], series, gap_price=gap_points * point,
                          gap_mul=float(params.get("GapMul", 1.0) or 1.0), lot_mul=float(params.get("LotMul", 2.0) or 2.0),
                          max_hedge=int(float(params.get("MaxHedge", 9) or 9)), unit_value=unit_value, deposit=deposit,
                          end_min=end_min, tp_points=params.get("HedgeTakeprofit"), sl_points=params.get("HedgeStoploss"),
                          point=point or None))
    if not rows:
        return None
    return {"variant": "hedge", "rule": [gap_points, params.get("HedgeTakeprofit"), params.get("HedgeStoploss")],
            "n_trades": len(rows), "net": round(sum(r["net"] for r in rows), 2),
            "n_hedges": sum(r["n_hedges"] for r in rows),
            "max_dd_pct": round(max((r["max_dd_pct"] or 0.0) for r in rows), 4)}


def standard_variants(trades: Sequence[TradeRow], series, pip: float, unit_value: UnitValue, deposit: float,
                      params: Optional[Dict[str, str]] = None, point: float = 0.0) -> List[Dict[str, object]]:
    """Every defence what-if that the spec asks to see side by side, for one run."""
    params = params or {}
    out: List[Dict[str, object]] = []
    nets = [t.net_profit for t in trades]
    base = metrics(equity_curve(trades, series, unit_value, deposit), nets, deposit)
    base.update({"variant": "base", "rule": []})
    out.append(base)
    for rule in (("pips", 100), ("atr", 2.0), ("hl_pct", 5, 50.0)):
        out.append(basket_sl(trades, series, rule, pip, unit_value, deposit))
    for pct in (5.0, 10.0):
        for mode in sorted(RESTART_MODES):
            out.append(account_sl(trades, series, pct, mode, unit_value, deposit, restart_time="04:00",
                                  cooldown_minutes=int(float(params.get("PeriodRestartSl", 60) or 60))))
    k = int(float(params.get("preOrderCount", 0) or 0))
    if k > 0:
        out.append(lot_charge(trades, k, float(params.get("preOrderLot", 0.01) or 0.01), unit_value, deposit))
    for w in (5.0, 10.0, 15.0, 20.0):
        out.append(cop(trades, series, w, 20.0, 10.0, pip, unit_value))
    for w in (10.0, 15.0, 20.0, 25.0, 30.0, 50.0):
        out.append(col(trades, series, ("pips", w), 30.0, pip, unit_value, deposit))
    for layer in (3, 4):
        out.append(col(trades, series, ("layer", layer), 30.0, pip, unit_value, deposit))
    hedged = hedge_variant(trades, series, params, unit_value, deposit, point)
    if hedged is not None:
        out.append(hedged)
    return out
