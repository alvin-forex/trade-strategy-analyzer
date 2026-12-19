"""K-line slices for the trade chart inspector (#163 WP-BT2, consumed by WP-BT4).

For every basket of a watchlist run this cuts the chart around it -- 60 bars
before the first order opens to 20 bars after the last one closes -- together
with the overlay and sub-chart series the front end needs (AGY stage-one
correction 4): Bollinger upper / basis / lower (or Dragon Wave's LWMA bands),
the moving averages the EA itself uses (CrossMA, Vegas tunnel, else EMA50 /
EMA200), and STC / RSI / MACD / ADX / ATR underneath.

Slices are compact and chunked: one ``baskets_{n}.json`` never exceeds 500 KB,
and a slice always states which timeframe and how precise the path was.
"""

from __future__ import annotations

import json
import os
from typing import Dict, List, Optional, Sequence, Tuple

from ccy_backtest.indicators import atr_wilder, rsi_wilder

from .cross_ea_indicators import MA_LWMA, IndicatorParams, adx_wilder, applied_price, bands, macd, ma, stochastic
from .mt4_htm_parser import Basket, TradeRow, iso_minutes
from .path_mfe_mae import Series

MAX_SLICE_BYTES = 500 * 1024
PRE_BARS, POST_BARS = 60, 20


def _r(v: Optional[float], nd: int = 5) -> Optional[float]:
    return None if v is None else round(float(v), nd)


def overlay_series(series: Series, i0: int, i1: int, params: IndicatorParams) -> Dict[str, List[List[Optional[float]]]]:
    """Main-chart overlays for bars ``i0..i1``: ``{name: [[minute, value], ...]}``."""
    bb = params.bb
    vals = applied_price(series.open, series.high, series.low, series.close, bb.get("price", 0))
    out: Dict[str, List[List[Optional[float]]]] = {}
    if bb.get("mode") == "dw_lwma":
        for n, per in enumerate(bb["periods"][:3]):
            basis, up, lo = bands(vals, per, bb.get("dev", 2.0), MA_LWMA, bb.get("shift", 1))
            out[f"dw{n}_basis"], out[f"dw{n}_upper"], out[f"dw{n}_lower"] = _col(series, basis, i0, i1), _col(series, up, i0, i1), _col(series, lo, i0, i1)
    else:
        basis, up, lo = bands(vals, bb["period"], bb["dev"], 0, bb["shift"])
        out["bb_basis"], out["bb_upper"], out["bb_lower"] = _col(series, basis, i0, i1), _col(series, up, i0, i1), _col(series, lo, i0, i1)
    cm = params.crossma
    closes = vals if cm["fast"]["price"] == bb.get("price", 0) else applied_price(series.open, series.high, series.low, series.close, cm["fast"]["price"])
    fast = ma(closes, cm["fast"]["period"], cm["fast"]["method"], cm["fast"]["shift"])
    slow = ma(closes, cm["slow"]["period"], cm["slow"]["method"], cm["slow"]["shift"])
    out["ma_fast"], out["ma_slow"] = _col(series, fast, i0, i1), _col(series, slow, i0, i1)
    vg = params.vegas
    if max(vg["periods"]) and vg["tf"] in (None, series.period):
        vvals = applied_price(series.open, series.high, series.low, series.close, vg["price"])
        for name, per in zip(("sma12", "sma34", "sma144", "sma169"), vg["periods"]):
            out[name] = _col(series, ma(vvals, per, vg["method"], vg["shift"]), i0, i1)
    return out


def _col(series: Series, values: Sequence[Optional[float]], i0: int, i1: int) -> List[List[Optional[float]]]:
    return [[series.epochs[i] // 60, _r(values[i])] for i in range(max(0, i0), min(len(values), i1 + 1))]


def sub_series(series: Series, i0: int, i1: int, params: IndicatorParams) -> Dict[str, List[List[Optional[float]]]]:
    """Sub-chart indicators for bars ``i0..i1``."""
    stc = params.stc
    kk, dd = stochastic(series.high, series.low, series.close, stc["k"], stc["d"], stc["slowing"], stc["method"], stc["price"])
    m = params.macd
    line, sig, _h = macd(series.close, m["fast"], m["slow"], m["signal"])
    adx, pdi, mdi = adx_wilder(series.high, series.low, series.close, params.adx["period"])
    atr = atr_wilder(series.high, series.low, series.close, 14)
    rsi = rsi_wilder(series.close, params.rsi["period"])
    return {"stc_k": _col(series, kk, i0, i1), "stc_d": _col(series, dd, i0, i1),
            "macd": _col(series, line, i0, i1), "macd_signal": _col(series, sig, i0, i1),
            "adx": _col(series, adx, i0, i1), "plus_di": _col(series, pdi, i0, i1), "minus_di": _col(series, mdi, i0, i1),
            "atr": _col(series, atr, i0, i1), "rsi": _col(series, rsi, i0, i1)}


def slice_basket(basket: Basket, members: Sequence[TradeRow], series: Series, params: IndicatorParams, *,
                 pre: int = PRE_BARS, post: int = POST_BARS) -> Dict[str, object]:
    """One basket's chart: bars, markers, break-even line, overlays and sub-charts."""
    first = members[0]
    o_min = iso_minutes(min(t.open_time for t in members))
    c_min = iso_minutes(max(t.close_time for t in members))
    io = series.index_at(o_min * 60)
    ic = series.index_at(c_min * 60)
    if io is None or ic is None:
        return {"basket_id": basket.basket_id, "error": "no_bars"}
    i0, i1 = max(0, io - pre), min(len(series) - 1, ic + post)
    bars = [[series.epochs[i] // 60, _r(series.open[i]), _r(series.high[i]), _r(series.low[i]), _r(series.close[i])]
            for i in range(i0, i1 + 1)]
    index_of = {series.epochs[i] // 60: n for n, i in enumerate(range(i0, i1 + 1))}

    def at(minute: int) -> Optional[int]:
        return index_of.get(minute // series.period * series.period)

    markers = [{"seq": t.basket_seq, "add_type": t.add_type, "dir": _dir(t),
                "open": [at(iso_minutes(t.open_time)), _r(t.open_price)], "close": [at(iso_minutes(t.close_time)), _r(t.close_price)],
                "lots": t.lots, "net": t.net_profit} for t in members]
    be_line: List[List[Optional[float]]] = []
    for i in range(i0, i1 + 1):
        m_open = series.epochs[i] // 60
        legs = [t for t in members if iso_minutes(t.open_time) < m_open + series.period and iso_minutes(t.close_time) >= m_open]
        den = sum(_dir(t) * t.lots for t in legs)
        be = sum(_dir(t) * t.lots * t.open_price for t in legs) / den if den else None
        be_line.append([m_open, _r(be)])
    return {"basket_id": basket.basket_id, "open_time": basket.open_time, "close_time": basket.close_time,
            "direction": basket.direction, "n_orders": basket.n_orders, "net_profit": basket.net_profit,
            "basket_mae_money": getattr(basket, "basket_mae_money", None), "source_tf": series.period, "n_bars": len(bars),
            "bars": bars, "markers": markers, "be_line": be_line,
            "overlays": overlay_series(series, i0, i1, params), "subs": sub_series(series, i0, i1, params)}


def _dir(t: TradeRow) -> int:
    return 1 if t.direction == "buy" else -1


def _pick_representative(baskets: Sequence[Basket], by_id: Dict[str, List[TradeRow]], series: Series,
                         limit: int) -> List[Basket]:
    """Select up to ``limit`` baskets inside ``series``' bar span (worst MAE, best net, deepest layer)."""
    avail = [b for b in baskets if b.basket_id in by_id
             and series.index_at(iso_minutes(min(t.open_time for t in by_id[b.basket_id])) * 60) is not None]
    if limit <= 0 or len(avail) <= limit:
        return avail
    picked: List[Basket] = []
    seen = set()
    per = max(1, (limit + 2) // 3)
    groups = (
        sorted(avail, key=lambda b: (-(b.basket_mae_money or 0.0), b.basket_id))[:per],
        sorted(avail, key=lambda b: (-b.net_profit, b.basket_id))[:per],
        sorted(avail, key=lambda b: (-b.n_orders, b.basket_id))[:per],
        sorted(avail, key=lambda b: b.open_time),
    )
    for grp in groups:
        for b in grp:
            if b.basket_id not in seen:
                seen.add(b.basket_id)
                picked.append(b)
                if len(picked) >= limit:
                    return picked
    return picked


def slice_run(run: Dict[str, object], trades: Sequence[TradeRow], baskets: Sequence[Basket], series: Series,
              params: IndicatorParams, out_dir: str, *, pre: int = PRE_BARS, post: int = POST_BARS,
              max_bytes: int = MAX_SLICE_BYTES, max_baskets: int = 0) -> Tuple[List[Dict[str, object]], int]:
    """Write ``baskets_{n}.json`` chunks plus ``manifest.json``; return ``(manifest rows, bytes written)``.

    A slice that is too big on its own has its ``post`` and ``pre`` windows
    trimmed down to ten bars; if it still does not fit it is skipped and
    reported in the manifest. ``manifest.json`` maps every sliced ``basket_id``
    to its chunk number so the browser never probes missing chunks (zero 404s).
    """
    os.makedirs(out_dir, exist_ok=True)
    by_id: Dict[str, List[TradeRow]] = {}
    for t in sorted(trades, key=lambda x: (x.open_time, x.order_no)):
        by_id.setdefault(t.basket_id or f"solo:{t.order_no}", []).append(t)
    chosen = _pick_representative(baskets, by_id, series, max_baskets) if max_baskets else baskets
    # the chunk budget starts from the real UTF-8 size of the empty envelope, so a
    # chunk that is nearly full still lands under the gate once the wrapper is added
    run_head = {k: run.get(k) for k in ("run_id", "symbol", "tf", "ea_name", "set_sha256", "verdict")}
    envelope = {"run": run_head, "source_tf": series.period, "path_precision": f"TF_{series.period}m", "baskets": []}
    # the envelope already contains "[]", i.e. both brackets; every item then adds its own bytes plus a comma
    env_bytes = len(json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    chunks: List[List[Dict[str, object]]] = [[]]
    sizes = [env_bytes]
    manifest: List[Dict[str, object]] = []
    for b in sorted(chosen, key=lambda x: (x.open_time, len(x.basket_id), x.basket_id)):
        sl = slice_basket(b, by_id.get(b.basket_id, []), series, params, pre=pre, post=post)
        if "error" in sl:
            manifest.append({"run_id": run["run_id"], "basket_id": b.basket_id, "chunk": None, "status": sl["error"]})
            continue
        raw = json.dumps(sl, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(raw) + sizes[-1] > max_bytes and chunks[-1]:
            chunks.append([])
            sizes.append(env_bytes)
        if len(raw) + sizes[-1] > max_bytes and not chunks[-1]:
            # a slice that cannot fit on its own is trimmed, never written over the gate:
            # first the bars after the close, then the lead-in by halves (down to ten bars)
            p_pre, p_post = pre, post
            while len(raw) + sizes[-1] > max_bytes and p_pre > 10:
                p_post = 0
                p_pre = max(10, p_pre // 2)
                sl = slice_basket(b, by_id.get(b.basket_id, []), series, params, pre=p_pre, post=p_post)
                raw = json.dumps(sl, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if len(raw) + sizes[-1] > max_bytes:
                manifest.append({"run_id": run["run_id"], "basket_id": b.basket_id, "chunk": None, "status": "skipped_too_large"})
                continue
        chunks[-1].append(sl)
        sizes[-1] += len(raw) + 1
        manifest.append({"run_id": run["run_id"], "basket_id": b.basket_id, "chunk": len(chunks), "offset": len(chunks[-1]) - 1,
                         "n_bars": sl.get("n_bars"), "bytes": len(raw), "source_tf": series.period, "status": "ok"})
    total = 0
    written_chunks = 0
    basket_chunk: Dict[str, int] = {}
    for n, items in enumerate(chunks, 1):
        if not items:
            continue
        written_chunks = n
        data = json.dumps({**envelope, "baskets": items}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        assert len(data) <= max_bytes, f"chunk {n} is {len(data)} bytes, gate is {max_bytes}"   # never ship over the gate
        with open(os.path.join(out_dir, f"baskets_{n}.json"), "wb") as fh:
            fh.write(data)
        total += len(data)
        for sl in items:
            if sl.get("basket_id"):
                basket_chunk[str(sl["basket_id"])] = n
    manifest_doc = {
        "run_id": run["run_id"], "source_tf": series.period, "chunks": written_chunks,
        "n_baskets": len(basket_chunk), "baskets": basket_chunk,
    }
    mdata = json.dumps(manifest_doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    with open(os.path.join(out_dir, "manifest.json"), "wb") as fh:
        fh.write(mdata)
    total += len(mdata)
    return manifest, total
