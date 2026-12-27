#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
貨幣特性（Pair DNA）與 12 個月季節性雷達引擎＋網頁生成器
- 數據來源：本機 MT5（Alpari-MT5-Demo）純唯讀歷史燭（2020–2026，H1／H4／D1，逐年拉取防超限）
- 演算法：engine/zigzag.py（12/5/3）＋ engine/merge.py（Merge 35%, drop_next）
         ＋ engine/buckets.py（80/15/5）＋ 獨立真實波幅（ATR／高低差／方向趨勢度 ER）
- 輸出：
  docs/pair_dna/pair_dna_data.json
  docs/pair_dna/index.html
"""
import argparse
import datetime
import json
import math
import os
import statistics
import sys
from collections import OrderedDict, defaultdict

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from engine.bar import Bar  # noqa: E402
from engine.buckets import compute_buckets  # noqa: E402
from engine.merge import build_waves, merge_pivots  # noqa: E402
from engine.zigzag import zigzag  # noqa: E402
from engine.responsive_fix import ensure_responsive  # noqa: E402

SYMBOLS_33 = [
    "AUDCAD", "AUDCHF", "AUDJPY", "AUDNZD", "AUDUSD",
    "CADCHF", "CADJPY", "CHFJPY",
    "EURAUD", "EURCAD", "EURCHF", "EURGBP", "EURJPY", "EURNZD", "EURUSD",
    "GBPAUD", "GBPCAD", "GBPCHF", "GBPJPY", "GBPNZD", "GBPUSD",
    "NZDCAD", "NZDCHF", "NZDJPY", "NZDUSD",
    "USDCAD", "USDCHF", "USDJPY",
    "XAUAUD", "XAUEUR", "XAUGBP", "XAUJPY", "XAUUSD",
]
FX_28 = [s for s in SYMBOLS_33 if not s.startswith("XAU")]
XAU_5 = [s for s in SYMBOLS_33 if s.startswith("XAU")]
YEARS = [2020, 2021, 2022, 2023, 2024, 2025, 2026]
TFS = ["H1", "H4", "D1"]


def digits_for(sym: str) -> int:
    if sym.startswith("XAU"):
        return 0 if sym.endswith("JPY") else 2
    return 3 if "JPY" in sym else 5


def point_for(sym: str) -> float:
    return 10 ** (-digits_for(sym))


def pip_for(sym: str) -> float:
    return round(point_for(sym) * 10.0, 10)


def pearson(xs, ys):
    n = len(xs)
    if n < 5:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den = math.sqrt(sum((x - mx) ** 2 for x in xs) * sum((y - my) ** 2 for y in ys))
    return round(num / den, 3) if den > 0 else None


def spearman(xs, ys):
    if len(xs) < 5:
        return None
    def rank(a):
        order = sorted(range(len(a)), key=lambda i: a[i])
        r = [0.0] * len(a)
        for pos, idx in enumerate(order):
            r[idx] = pos + 1
        return r
    return pearson(rank(xs), rank(ys))


def percentile_val(vals, pct):
    if not vals:
        return None
    s = sorted(vals)
    pos = (pct / 100.0) * (len(s) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def calc_metrics(bars, sym: str):
    if len(bars) < 25:
        return None
    pt = point_for(sym)
    pip = pip_for(sym)
    trs, rets = [], []
    hi_all = max(b.high for b in bars)
    lo_all = min(b.low for b in bars)
    hl_range_pips = (hi_all - lo_all) / pip
    for i in range(1, len(bars)):
        prev_c = bars[i - 1].close
        tr = max(bars[i].high - bars[i].low, abs(bars[i].high - prev_c), abs(bars[i].low - prev_c))
        trs.append(tr / pip)
        rets.append((bars[i].close - prev_c) / pip)
    atr_pips = sum(trs) / len(trs)
    net_move = abs(bars[-1].close - bars[0].close) / pip
    path_len = sum(abs(r) for r in rets)
    er = (net_move / path_len) if path_len > 0 else 0.0

    raw_piv = zigzag(bars, depth=12, deviation_points=5, backstep=3, point=pt)
    raw_waves = build_waves(raw_piv, pip)
    m_piv = merge_pivots(raw_piv, pct=35.0, base_mode="drop_next")
    m_waves = build_waves(m_piv, pip)
    if len(m_waves) < 1 or len(raw_waves) == 0:
        return None
    raw_amps = [w.amplitude_pips for w in raw_waves]
    m_amps = [w.amplitude_pips for w in m_waves]
    m_bars = [w.bars for w in m_waves]
    if len(m_waves) >= 3:
        stats = compute_buckets(m_amps, m_bars, method="count", raw_amplitudes=raw_amps, shares=(80, 15, 5), strict=False)
        hi80, hi15, hi5 = stats[0].upper_display, stats[1].upper_display, stats[2].upper_display
    else:
        mx = int(math.floor(max(m_amps)))
        hi80, hi15, hi5 = mx, mx, mx
    return {
        "bars": len(bars),
        "atr": round(atr_pips, 2),
        "hl": round(hl_range_pips, 1),
        "er": round(er, 4),
        "raw_swings": len(raw_waves),
        "swings": len(m_waves),
        "mr": round(len(m_waves) / len(raw_waves), 3),
        "avg_pips": round(sum(m_amps) / len(m_amps), 1),
        "hi80": hi80,
        "hi15": hi15,
        "hi5": hi5,
    }


def calc_regime_shape(bars):
    """計算近 30 日 H1 價格形態指標：CHOP(28)、線性回歸 R²＋斜率方向、淨位移比、ATR(14/100) 比、BBW(20) 分位"""
    n = len(bars)
    if n < 120:
        return {"chop": 50.0, "r2": 0.0, "slope_dir": "FLAT", "net_hl": 0.0, "atr_ratio": 1.0, "bbw_pct": 50}
    closes = [b.close for b in bars]
    trs = []
    for i in range(1, n):
        pc = bars[i - 1].close
        trs.append(max(bars[i].high - bars[i].low, abs(bars[i].high - pc), abs(bars[i].low - pc)))

    # 1. CHOP(28) — 最近 28 根 H1 與近 3 日平均
    w_ch = 28
    chops = []
    for end_i in range(max(w_ch + 1, n - 48), n + 1):
        sub_b = bars[end_i - w_ch:end_i]
        sub_tr = trs[end_i - w_ch - 1:end_i - 1]
        hi = max(b.high for b in sub_b)
        lo = min(b.low for b in sub_b)
        if hi > lo and sum(sub_tr) > 0:
            val = 100.0 * math.log10(sum(sub_tr) / (hi - lo)) / math.log10(w_ch)
            chops.append(max(0.0, min(100.0, val)))
    chop_val = round(sum(chops) / len(chops), 1) if chops else 50.0

    # 2. 線性回歸 R² 與斜率方向（30 日全段）
    xs = list(range(n))
    mx = (n - 1) / 2.0
    my = sum(closes) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in closes)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, closes))
    slope = (sxy / sxx) if sxx > 0 else 0.0
    r2 = round((sxy * sxy) / (sxx * syy), 3) if (sxx > 0 and syy > 0) else 0.0
    slope_dir = "UP" if slope > 0 else ("DN" if slope < 0 else "FLAT")

    # 3. 淨位移比 Net Move / Total H-L Range
    hi_all = max(b.high for b in bars)
    lo_all = min(b.low for b in bars)
    net_hl = round(abs(closes[-1] - closes[0]) / (hi_all - lo_all), 3) if hi_all > lo_all else 0.0

    # 4. ATR Ratio: ATR(14) / ATR(100)
    atr14 = sum(trs[-14:]) / 14.0
    atr100 = sum(trs[-100:]) / 100.0
    atr_ratio = round(atr14 / atr100, 2) if atr100 > 0 else 1.0

    # 5. BBW(20) 當前分位（0–100，≤20 代表極度壓縮）
    bbws = []
    for i in range(20, n + 1):
        seg = closes[i - 20:i]
        m = sum(seg) / 20.0
        var = sum((v - m) ** 2 for v in seg) / 20.0
        std = math.sqrt(var)
        bbws.append((4.0 * std / m) if m > 0 else 0.0)
    cur_bbw = bbws[-1] if bbws else 0.0
    bbw_pct = int(round(100.0 * sum(1 for v in bbws if v <= cur_bbw) / len(bbws))) if bbws else 50

    return {
        "chop": chop_val,
        "r2": r2,
        "slope_dir": slope_dir,
        "net_hl": net_hl,
        "atr_ratio": atr_ratio,
        "bbw_pct": bbw_pct,
    }


def fetch_year_bars(mt5, sym, tf_const, year):
    t0 = datetime.datetime(year, 1, 1, tzinfo=datetime.timezone.utc)
    t1 = datetime.datetime(year, 12, 31, 23, 59, 59, tzinfo=datetime.timezone.utc)
    r = mt5.copy_rates_range(sym, tf_const, t0, t1)
    if r is None or len(r) == 0:
        return []
    out = []
    for row in r:
        ts = int(row["time"])
        dt = datetime.datetime.fromtimestamp(ts, datetime.timezone.utc)
        out.append((ts, dt, Bar(dt.strftime("%Y-%m-%d %H:%M"), float(row["open"]), float(row["high"]), float(row["low"]), float(row["close"]), int(row["tick_volume"]))))
    return out


def compute_all_from_mt5():
    import MetaTrader5 as mt5

    if not mt5.initialize():
        raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}")

    try:
        ti = mt5.terminal_info()
        ai = mt5.account_info()
        server_name = ai.server if ai else "Unknown"
        tf_consts = {"H1": mt5.TIMEFRAME_H1, "H4": mt5.TIMEFRAME_H4, "D1": mt5.TIMEFRAME_D1}

        yearly = {tf: defaultdict(dict) for tf in TFS}
        monthly_h1 = defaultdict(list)
        regime_30d = OrderedDict()
        as_of_date = ""

        for idx_s, sym in enumerate(SYMBOLS_33, 1):
            mt5.symbol_select(sym, True)
            for tf in TFS:
                all_items = []
                seen = set()
                for y in YEARS:
                    yr_items = fetch_year_bars(mt5, sym, tf_consts[tf], y)
                    yr_bars = []
                    for ts, dt, b in yr_items:
                        if ts not in seen:
                            seen.add(ts)
                            all_items.append((ts, dt, b))
                        yr_bars.append(b)
                    min_req = 200 if tf == "D1" else (1100 if tf == "H4" else 4500)
                    if y == 2026:
                        min_req = int(min_req * 0.85)
                    if len(yr_bars) >= min_req:
                        m = calc_metrics(yr_bars, sym)
                        if m:
                            yearly[tf][sym][str(y)] = m

                if tf == "H1" and all_items:
                    all_items.sort(key=lambda x: x[0])
                    last_dt = all_items[-1][1]
                    last_str = last_dt.strftime("%Y-%m-%d")
                    if last_str > as_of_date:
                        as_of_date = last_str

                    # Monthly H1 buckets
                    by_ym = defaultdict(list)
                    for _ts, dt, b in all_items:
                        by_ym[(dt.year, dt.month)].append(b)
                    for (y, mo), blist in sorted(by_ym.items()):
                        if y in YEARS and len(blist) >= 300:
                            m = calc_metrics(blist, sym)
                            if m:
                                monthly_h1[sym].append({"y": y, "m": mo, **m})

                    # Rolling 30-day live regime vs trailing 1-year 30-day windows (step 7 days)
                    day_sec = 86400
                    end_ts = all_items[-1][0]
                    cur_cut = end_ts - 30 * day_sec
                    cur_bars = [b for ts, _dt, b in all_items if ts >= cur_cut]
                    cur_m = calc_metrics(cur_bars, sym)

                    hist_ap, hist_atr, hist_mr, hist_er = [], [], [], []
                    for step in range(1, 52):  # 51 weekly-stepped 30d windows over trailing year
                        w_end = end_ts - step * 7 * day_sec
                        w_start = w_end - 30 * day_sec
                        wb = [b for ts, _dt, b in all_items if w_start <= ts <= w_end]
                        if len(wb) >= 250:
                            wm = calc_metrics(wb, sym)
                            if wm:
                                hist_ap.append(wm["avg_pips"])
                                hist_atr.append(wm["atr"])
                                hist_mr.append(wm["mr"])
                                hist_er.append(wm["er"])

                    if cur_m and len(hist_ap) >= 12:
                        p75_ap = round(percentile_val(hist_ap, 75), 1)
                        p75_atr = round(percentile_val(hist_atr, 75), 2)
                        p25_mr = round(percentile_val(hist_mr, 25), 3)
                        p75_er = round(percentile_val(hist_er, 75), 4)
                        g_vol = (cur_m["avg_pips"] > p75_ap) or (cur_m["atr"] > p75_atr)
                        g_mr = cur_m["mr"] < p25_mr
                        g_er = cur_m["er"] > p75_er
                        hits = int(g_vol) + int(g_mr) + int(g_er)
                        light = "red" if hits >= 2 else ("yellow" if hits == 1 else "green")
                        shape = calc_regime_shape(cur_bars)
                        if light == "red" or (shape["chop"] < 38.2 and shape["atr_ratio"] > 1.15):
                            state4 = "expand"
                        elif shape["bbw_pct"] <= 20 or shape["atr_ratio"] < 0.72:
                            state4 = "squeeze"
                        elif shape["r2"] >= 0.45 or shape["net_hl"] >= 0.48 or shape["chop"] < 50.0:
                            state4 = "slope"
                        else:
                            state4 = "range"
                        regime_30d[sym] = {
                            "group": "XAU" if sym.startswith("XAU") else "FX",
                            "light": light,
                            "state4": state4,
                            "shape": shape,
                            "hits": hits,
                            "gates": {"vol_hi": g_vol, "mr_lo": g_mr, "er_hi": g_er},
                            "cur": cur_m,
                            "bench": {"p75_ap": p75_ap, "p75_atr": p75_atr, "p25_mr": p25_mr, "p75_er": p75_er, "n_win": len(hist_ap)},
                            "span": [cur_bars[0].time_label[:10], cur_bars[-1].time_label[:10]],
                        }
            print(f"[{idx_s:2d}/33] {sym} 完成", flush=True)

        # 1. Correlations (FX 28 vs XAU 5)
        correlations = {}
        for grp, syms in (("FX", FX_28), ("XAU", XAU_5)):
            correlations[grp] = {}
            for tf in TFS:
                recs = [m for s in syms for m in yearly[tf].get(s, {}).values()]
                if len(recs) < 10:
                    continue
                sw = [x["swings"] for x in recs]
                mr = [x["mr"] for x in recs]
                correlations[grp][tf] = {
                    "n": len(recs),
                    "sw_atr": spearman(sw, [x["atr"] for x in recs]),
                    "sw_hl": spearman(sw, [x["hl"] for x in recs]),
                    "sw_hi80": spearman(sw, [x["hi80"] for x in recs]),
                    "sw_hi5": spearman(sw, [x["hi5"] for x in recs]),
                    "sw_avg": spearman(sw, [x["avg_pips"] for x in recs]),
                    "mr_atr": spearman(mr, [x["atr"] for x in recs]),
                    "mr_hl": spearman(mr, [x["hl"] for x in recs]),
                    "mr_hi80": spearman(mr, [x["hi80"] for x in recs]),
                    "mr_avg": spearman(mr, [x["avg_pips"] for x in recs]),
                }

        # 2. Pair DNA (H1 / H4 / D1 averages, FX 28 & XAU 5 separated)
        pair_dna = {}
        for tf in TFS:
            fx_list, xau_list = [], []
            for s in SYMBOLS_33:
                yrs = list(yearly[tf].get(s, {}).values())
                if not yrs:
                    continue
                item = {
                    "sym": s,
                    "years": len(yrs),
                    "swings": round(sum(x["swings"] for x in yrs) / len(yrs), 1),
                    "mr": round(sum(x["mr"] for x in yrs) / len(yrs), 3),
                    "avg_pips": round(sum(x["avg_pips"] for x in yrs) / len(yrs), 1),
                    "hi80": round(sum(x["hi80"] for x in yrs) / len(yrs), 1),
                    "hi5": round(sum(x["hi5"] for x in yrs) / len(yrs), 1),
                    "atr": round(sum(x["atr"] for x in yrs) / len(yrs), 2),
                    "hl": round(sum(x["hl"] for x in yrs) / len(yrs), 0),
                }
                if s.startswith("XAU"):
                    xau_list.append(item)
                else:
                    fx_list.append(item)
            med_sw = round(statistics.median(x["swings"] for x in fx_list), 1) if fx_list else 0
            med_ap = round(statistics.median(x["avg_pips"] for x in fx_list), 1) if fx_list else 0
            for x in fx_list:
                if x["swings"] >= med_sw and x["avg_pips"] < med_ap:
                    x["quad"] = "Q1"
                elif x["swings"] < med_sw and x["avg_pips"] >= med_ap:
                    x["quad"] = "Q2"
                elif x["swings"] >= med_sw and x["avg_pips"] >= med_ap:
                    x["quad"] = "Q3"
                else:
                    x["quad"] = "Q4"
            pair_dna[tf] = {"fx_med_swings": med_sw, "fx_med_avg_pips": med_ap, "fx": fx_list, "xau": xau_list}

        # 3. Monthly Seasonality (H1, normalized per symbol)
        season_by_sym = OrderedDict()
        agg_fx = {mo: defaultdict(list) for mo in range(1, 13)}
        agg_xau = {mo: defaultdict(list) for mo in range(1, 13)}

        for s in SYMBOLS_33:
            ms = monthly_h1.get(s, [])
            if len(ms) < 12:
                continue
            b_sw = statistics.median(x["swings"] for x in ms) or 1
            b_ap = statistics.median(x["avg_pips"] for x in ms) or 1
            b_atr = statistics.median(x["atr"] for x in ms) or 1
            b_hl = statistics.median(x["hl"] for x in ms) or 1
            b_mr = statistics.median(x["mr"] for x in ms) or 1
            b_er = statistics.median(x["er"] for x in ms) or 0.01

            per_m = defaultdict(lambda: defaultdict(list))
            for x in ms:
                mo = x["m"]
                sw_i = x["swings"] / b_sw * 100.0
                ap_i = x["avg_pips"] / b_ap * 100.0
                atr_i = x["atr"] / b_atr * 100.0
                hl_i = x["hl"] / b_hl * 100.0
                mr_i = x["mr"] / b_mr * 100.0
                er_i = x["er"] / b_er * 100.0
                # 綜合單邊風險指數：高均幅 + 高高低差 + 低 Merge 留存 + 高 ER（100 = 該幣常態，>105 偏單邊高危，<95 偏橫行友善）
                risk = 0.35 * ap_i + 0.25 * hl_i + 0.20 * (200.0 - mr_i) + 0.20 * min(180.0, er_i)
                for k, v in (("sw", sw_i), ("ap", ap_i), ("atr", atr_i), ("hl", hl_i), ("mr", mr_i), ("er", x["er"]), ("risk", risk)):
                    per_m[mo][k].append(v)
                    (agg_xau if s.startswith("XAU") else agg_fx)[mo][k].append(v)

            months_out = {}
            for mo in range(1, 13):
                if mo in per_m and per_m[mo]["ap"]:
                    months_out[str(mo)] = {
                        "n": len(per_m[mo]["ap"]),
                        "sw": round(statistics.median(per_m[mo]["sw"]), 1),
                        "ap": round(statistics.median(per_m[mo]["ap"]), 1),
                        "atr": round(statistics.median(per_m[mo]["atr"]), 1),
                        "hl": round(statistics.median(per_m[mo]["hl"]), 1),
                        "mr": round(statistics.median(per_m[mo]["mr"]), 1),
                        "er": round(statistics.median(per_m[mo]["er"]), 4),
                        "risk": round(statistics.median(per_m[mo]["risk"]), 1),
                    }
            season_by_sym[s] = {"group": "XAU" if s.startswith("XAU") else "FX", "months": months_out}

        def summarize_agg(agg):
            out = {}
            for mo in range(1, 13):
                d = agg[mo]
                if not d["ap"]:
                    continue
                out[str(mo)] = {
                    "n": len(d["ap"]),
                    "sw": round(statistics.median(d["sw"]), 1),
                    "ap": round(statistics.median(d["ap"]), 1),
                    "atr": round(statistics.median(d["atr"]), 1),
                    "hl": round(statistics.median(d["hl"]), 1),
                    "mr": round(statistics.median(d["mr"]), 1),
                    "er": round(statistics.median(d["er"]), 4),
                    "risk": round(statistics.median(d["risk"]), 1),
                }
            return out

        return {
            "generated_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "as_of_date": as_of_date,
            "server": server_name,
            "symbols_fx": FX_28,
            "symbols_xau": XAU_5,
            "correlations": correlations,
            "pair_dna": pair_dna,
            "seasonality": {
                "fx_summary": summarize_agg(agg_fx),
                "xau_summary": summarize_agg(agg_xau),
                "by_symbol": season_by_sym,
            },
            "regime_30d": regime_30d,
        }
    finally:
        mt5.shutdown()


def build_html(payload: dict) -> str:
    if not payload.get("as_of_date"):
        raise ValueError("Payload 無 as_of_date——拒出頁")
    fx_reg = [v for v in payload["regime_30d"].values() if v["group"] == "FX"]
    n_red = sum(1 for v in fx_reg if v["light"] == "red")
    n_yel = sum(1 for v in fx_reg if v["light"] == "yellow")
    n_grn = sum(1 for v in fx_reg if v["light"] == "green")

    corr_rows = []
    for grp, lbl in (("FX", "💱 外匯 28 隻"), ("XAU", "🥇 黃金 5 隻")):
        for tf in TFS:
            c = payload["correlations"].get(grp, {}).get(tf)
            if not c:
                continue
            corr_rows.append(
                f'          <tr><td class="tsa-sticky-col">{lbl}</td><td class="ctr-cell m"><b>{tf}</b></td>'
                f'<td class="tsa-num">{c["n"]}</td><td class="tsa-num">{c["sw_atr"]:.3f}</td>'
                f'<td class="tsa-num">{c["sw_hl"]:.3f}</td><td class="tsa-num">{c["sw_hi80"]:.3f}</td>'
                f'<td class="tsa-num">{c["sw_avg"]:.3f}</td><td class="tsa-num">{c["mr_hi80"]:.3f}</td>'
                f'<td class="tsa-num">{c["mr_avg"]:.3f}</td></tr>'
            )

    tmpl = '<!DOCTYPE html>\n<html lang="zh-Hant" data-theme="dark">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width,initial-scale=1">\n<title>🧬 貨幣特性與季節性雷達（Pair DNA &amp; Seasonality） — TSA</title>\n<link rel="stylesheet" href="../sidebar.css">\n<link rel="stylesheet" href="../tsa-theme.css">\n<style>\n*, *::before, *::after {\n  box-sizing: border-box;\n}\nbody {\n  margin: 0;\n  background: var(--tsa-bg-canvas);\n  color: var(--tsa-text-primary);\n  font-family: var(--tsa-font-sans);\n  font-size: var(--tsa-fs-body);\n  line-height: 1.55;\n  -webkit-font-smoothing: antialiased;\n}\n.tsa-page {\n  max-width: 1440px;\n  margin: 0 auto;\n  padding: 20px 24px 56px;\n}\n@media (max-width: 768px) {\n  .tsa-page {\n    padding: 58px 12px 44px;\n  }\n}\n\n/* ── 頁首列（Header Bar） ── */\n.tsa-header-bar {\n  display: flex;\n  flex-wrap: wrap;\n  align-items: baseline;\n  justify-content: space-between;\n  gap: 8px 16px;\n  margin-bottom: 4px;\n}\nh1 {\n  margin: 0;\n  font-size: var(--tsa-fs-h1);\n  font-weight: 700;\n  letter-spacing: -0.01em;\n  color: var(--tsa-text-primary);\n  display: flex;\n  align-items: baseline;\n  gap: 8px;\n  flex-wrap: wrap;\n}\n.tsa-h1-sub {\n  font-size: var(--tsa-fs-body);\n  font-weight: 500;\n  color: var(--tsa-text-secondary);\n}\n.tsa-header-meta {\n  display: flex;\n  flex-wrap: wrap;\n  align-items: center;\n  gap: 8px;\n}\n.asof,\n.gen-stamp {\n  margin: 0;\n  display: inline-flex;\n  align-items: center;\n  gap: 6px;\n  padding: 3px 10px;\n  border-radius: var(--tsa-radius-sm);\n  background: var(--tsa-bg-subtle);\n  border: 1px solid var(--tsa-border);\n  font-family: var(--tsa-font-mono);\n  font-variant-numeric: tabular-nums lining-nums;\n  font-size: var(--tsa-fs-xs);\n  font-weight: 600;\n  color: var(--tsa-primary);\n}\n.gen-stamp {\n  color: var(--tsa-text-secondary);\n  font-weight: 500;\n}\n.sub {\n  color: var(--tsa-text-secondary);\n  font-size: var(--tsa-fs-body);\n  margin: 0 0 12px;\n  max-width: 120ch;\n}\n.sub code,\n.note code {\n  font-family: var(--tsa-font-mono);\n  font-size: var(--tsa-fs-xs);\n  padding: 1px 5px;\n  border-radius: var(--tsa-radius-sm);\n  background: var(--tsa-bg-subtle);\n  border: 1px solid var(--tsa-border);\n  color: var(--tsa-accent);\n}\n\n/* ── 首屏 3 秒決策 KPI 帶 ── */\n.dna-kpi-strip.tsa-kpi-strip {\n  grid-template-columns: repeat(5, minmax(0, 1fr));\n  gap: 10px;\n  margin-bottom: 14px;\n}\n@media (max-width: 1120px) {\n  .dna-kpi-strip.tsa-kpi-strip {\n    grid-template-columns: repeat(3, minmax(0, 1fr));\n  }\n}\n@media (max-width: 680px) {\n  .dna-kpi-strip.tsa-kpi-strip {\n    grid-template-columns: repeat(2, minmax(0, 1fr));\n  }\n}\n@media (max-width: 440px) {\n  .dna-kpi-strip.tsa-kpi-strip {\n    grid-template-columns: minmax(0, 1fr);\n  }\n}\n.tsa-kpi {\n  min-width: 0;\n  transition: border-color 0.15s;\n}\n.tsa-kpi.kpi-clickable {\n  cursor: pointer;\n}\n.tsa-kpi.kpi-clickable:hover {\n  border-color: var(--tsa-border-strong);\n  background: var(--tsa-bg-hover);\n}\n.kpi-lights {\n  display: inline-flex;\n  flex-wrap: wrap;\n  align-items: center;\n  gap: 6px;\n}\n.kpi-light-btn {\n  display: inline-flex;\n  align-items: center;\n  gap: 3px;\n  padding: 2px 6px;\n  border-radius: var(--tsa-radius-sm);\n  border: 1px solid transparent;\n  background: transparent;\n  font-family: var(--tsa-font-mono);\n  font-variant-numeric: tabular-nums lining-nums;\n  font-size: 1.05rem;\n  font-weight: 700;\n  cursor: pointer;\n  color: inherit;\n  transition: border-color 0.15s;\n}\n.kpi-light-btn:hover {\n  background: var(--tsa-bg-surface);\n  border-color: var(--tsa-border-strong);\n}\n.kpi-sub {\n  font-size: var(--tsa-fs-xs);\n  color: var(--tsa-text-muted);\n  margin-top: 3px;\n  line-height: 1.35;\n}\n.txt-green { color: var(--tsa-success); }\n.txt-yellow { color: var(--tsa-warning); }\n.txt-red { color: var(--tsa-danger); }\n.txt-blue { color: var(--tsa-accent); }\n.txt-muted { color: var(--tsa-text-secondary); }\n\n/* ── 模組卡片與標題 ── */\n.panel.tsa-card {\n  margin-bottom: 14px;\n}\nh2 {\n  font-size: var(--tsa-fs-h2);\n  font-weight: 600;\n  margin: 0 0 6px;\n  color: var(--tsa-text-primary);\n  display: flex;\n  align-items: center;\n  gap: 8px;\n  flex-wrap: wrap;\n}\n.panel-desc {\n  color: var(--tsa-text-secondary);\n  font-size: var(--tsa-fs-xs);\n  margin: 0 0 10px;\n  line-height: 1.5;\n}\n\n/* ── 篩選工具列與按鈕膠囊 ── */\n.bar.tsa-filter-bar {\n  margin-bottom: 10px;\n  gap: 8px;\n}\n.bar.tsa-filter-bar > * {\n  min-width: 0;\n  max-width: 100%;\n}\n.pill {\n  display: inline-flex;\n  align-items: center;\n  justify-content: center;\n  gap: 5px;\n  height: 32px;\n  padding: 0 11px;\n  border-radius: var(--tsa-radius-md);\n  border: 1px solid var(--tsa-border);\n  background: var(--tsa-bg-subtle);\n  color: var(--tsa-text-secondary);\n  font-family: var(--tsa-font-sans);\n  font-size: var(--tsa-fs-xs);\n  font-weight: 600;\n  cursor: pointer;\n  white-space: nowrap;\n  transition: border-color 0.15s, color 0.15s;\n}\n.pill:hover {\n  background: var(--tsa-bg-hover);\n  color: var(--tsa-text-primary);\n  border-color: var(--tsa-border-strong);\n}\n.pill.active {\n  background: var(--tsa-primary);\n  color: var(--tsa-primary-fg);\n  border-color: var(--tsa-primary);\n  font-weight: 700;\n}\n.sel,\n.tsa-input {\n  height: 32px;\n  padding: 0 10px;\n  border-radius: var(--tsa-radius-md);\n  border: 1px solid var(--tsa-border);\n  background: var(--tsa-bg-subtle);\n  color: var(--tsa-text-primary);\n  font-family: var(--tsa-font-sans);\n  font-size: var(--tsa-fs-xs);\n  outline: none;\n  transition: border-color 0.15s;\n}\n.sel:focus,\n.tsa-input:focus {\n  border-color: var(--tsa-primary);\n}\n.tsa-input {\n  min-width: 210px;\n}\n.tsa-input::placeholder {\n  color: var(--tsa-text-muted);\n}\n.filter-count {\n  margin-left: auto;\n  font-family: var(--tsa-font-mono);\n  font-variant-numeric: tabular-nums lining-nums;\n  font-size: var(--tsa-fs-xs);\n  color: var(--tsa-text-secondary);\n  white-space: nowrap;\n}\n@media (max-width: 768px) {\n  .pill,\n  .sel,\n  .tsa-input {\n    min-height: 36px;\n  }\n  .tsa-input {\n    flex: 1 1 180px;\n  }\n}\n\n/* ── 狀態徽章擴充（四態藍色斜坡） ── */\n.tsa-badge-blue {\n  color: var(--tsa-accent);\n  background: color-mix(in srgb, var(--tsa-accent) 14%, transparent);\n}\n.tsa-badge-muted {\n  color: var(--tsa-text-secondary);\n  background: var(--tsa-bg-subtle);\n  border: 1px solid var(--tsa-border);\n}\n\n/* ── 高密度表格微調（Sticky Header + Sticky 首欄） ── */\n.reg-table-wrap {\n  max-height: 480px;\n  overflow: auto;\n}\n.season-matrix-wrap {\n  max-height: 460px;\n  overflow: auto;\n}\n.tsa-table thead th.num-hdr {\n  text-align: right;\n}\n.tsa-table thead th.ctr-hdr,\n.tsa-table tbody td.ctr-cell {\n  text-align: center;\n}\n.tsa-table td.tsa-sticky-col {\n  font-family: var(--tsa-font-mono);\n  font-variant-numeric: tabular-nums lining-nums;\n  font-weight: 600;\n  box-shadow: 1px 0 0 var(--tsa-border);\n}\n.tsa-table thead th.tsa-sticky-col {\n  box-shadow: 1px 0 0 var(--tsa-border-strong);\n}\n.m {\n  font-family: var(--tsa-font-mono);\n  font-variant-numeric: tabular-nums lining-nums;\n}\n.gate-cell {\n  font-size: var(--tsa-fs-xs);\n  color: var(--tsa-text-secondary);\n}\n.advice-cell {\n  font-size: var(--tsa-fs-xs);\n  color: var(--tsa-text-secondary);\n}\n\n/* ── MKD 換檔鐵律警示框 ── */\n.mkd-warn {\n  background: var(--tsa-danger-bg);\n  border: 1px solid color-mix(in srgb, var(--tsa-danger) 40%, var(--tsa-border));\n  border-left: 3px solid var(--tsa-danger);\n  padding: 9px 12px;\n  font-size: var(--tsa-fs-xs);\n  color: var(--tsa-text-primary);\n  margin-top: 10px;\n  border-radius: var(--tsa-radius-sm);\n  line-height: 1.55;\n}\n\n/* ── 貨幣特性四象限（SVG 散點圖 + 象限卡） ── */\n.dna-grid {\n  display: grid;\n  grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr);\n  gap: 14px;\n  align-items: start;\n}\n@media (max-width: 980px) {\n  .dna-grid {\n    grid-template-columns: minmax(0, 1fr);\n  }\n}\n.svg-wrap {\n  background: var(--tsa-bg-subtle);\n  border: 1px solid var(--tsa-border);\n  border-radius: var(--tsa-radius-md);\n  padding: 10px;\n  overflow-x: auto;\n  -webkit-overflow-scrolling: touch;\n  min-width: 0;\n}\n.quad-cards {\n  display: grid;\n  grid-template-columns: repeat(2, minmax(0, 1fr));\n  gap: 8px;\n}\n@media (max-width: 640px) {\n  .quad-cards {\n    grid-template-columns: minmax(0, 1fr);\n  }\n}\n.qcard {\n  min-width: 0;\n  background: var(--tsa-bg-subtle);\n  border: 1px solid var(--tsa-border);\n  border-radius: var(--tsa-radius-md);\n  padding: 9px 11px;\n  font-size: var(--tsa-fs-xs);\n}\n.qcard.xau-card {\n  margin-top: 8px;\n  border-color: color-mix(in srgb, var(--tsa-warning) 55%, var(--tsa-border));\n}\n.qcard h3 {\n  margin: 0 0 6px;\n  font-size: var(--tsa-fs-table);\n  font-weight: 700;\n}\n.q1 h3 { color: var(--tsa-success); }\n.q2 h3 { color: var(--tsa-danger); }\n.q3 h3 { color: var(--tsa-warning); }\n.q4 h3 { color: var(--tsa-text-secondary); }\n.xau-card h3 { color: var(--tsa-warning); }\n\n.chip {\n  display: inline-block;\n  margin: 2px 4px 2px 0;\n  padding: 2px 7px;\n  border-radius: var(--tsa-radius-sm);\n  background: var(--tsa-bg-surface);\n  border: 1px solid var(--tsa-border);\n  color: var(--tsa-text-primary);\n  font-family: var(--tsa-font-mono);\n  font-variant-numeric: tabular-nums lining-nums;\n  font-size: var(--tsa-fs-xs);\n  cursor: pointer;\n  transition: border-color 0.15s;\n}\n.chip:hover {\n  border-color: var(--tsa-primary);\n  background: var(--tsa-bg-hover);\n}\n.chip.sel-chip {\n  border-color: var(--tsa-primary);\n  background: color-mix(in srgb, var(--tsa-primary) 16%, var(--tsa-bg-surface));\n  color: var(--tsa-primary);\n  font-weight: 700;\n}\n\n/* 結構化 DNA 單列資訊條 */\n.dna-detail-bar {\n  margin-top: 10px;\n  padding: 9px 12px;\n  background: var(--tsa-bg-subtle);\n  border: 1px solid var(--tsa-border);\n  border-radius: var(--tsa-radius-md);\n  font-size: var(--tsa-fs-xs);\n  color: var(--tsa-text-secondary);\n}\n.dna-detail-grid {\n  display: flex;\n  flex-wrap: wrap;\n  align-items: center;\n  gap: 8px 14px;\n}\n.dna-stat {\n  display: inline-flex;\n  align-items: baseline;\n  gap: 4px;\n}\n.dna-stat span {\n  color: var(--tsa-text-secondary);\n}\n.dna-stat b {\n  font-family: var(--tsa-font-mono);\n  font-variant-numeric: tabular-nums lining-nums;\n  color: var(--tsa-text-primary);\n  font-size: var(--tsa-fs-table);\n}\n\n/* ── 季節性熱力圖 ── */\n.hm-cell {\n  text-align: center !important;\n  font-family: var(--tsa-font-mono);\n  font-variant-numeric: tabular-nums lining-nums;\n  font-size: var(--tsa-fs-xs);\n}\n.hm-row:hover td {\n  box-shadow: inset 0 1px 0 var(--tsa-primary), inset 0 -1px 0 var(--tsa-primary);\n}\n\n/* ── 底部料源聲明 ── */\n.note {\n  background: var(--tsa-bg-surface);\n  border: 1px solid var(--tsa-border);\n  border-left: 3px solid var(--tsa-primary);\n  border-radius: var(--tsa-radius-md);\n  padding: 10px 14px;\n  font-size: var(--tsa-fs-xs);\n  color: var(--tsa-text-secondary);\n  line-height: 1.7;\n}\n.note b {\n  color: var(--tsa-text-primary);\n}\n.note a {\n  color: var(--tsa-primary);\n  text-decoration: none;\n}\n.note a:hover {\n  text-decoration: underline;\n}\n</style>\n</head>\n<body>\n<div class="tsa-page">\n\n  <header class="tsa-header-bar">\n    <h1>🧬 貨幣特性與季節性雷達 <span class="tsa-h1-sub">Pair DNA &amp; Seasonality</span></h1>\n    <div class="tsa-header-meta">\n      <p class="asof" id="data-as-of">數據截至：__AS_OF_DATE__</p>\n      <span class="gen-stamp" id="gen-at-stamp">生成：__GENERATED_AT__</span>\n    </div>\n  </header>\n  <p class="sub">以 2020–2026（7 年本機 <code>__SERVER__</code> 唯讀數據，統一 <code>ZigZag(12/5/3) + Merge 35% + 80/15/5</code> 口徑）量化 33 隻商品嘅「震盪 vs 單邊特性」、12 個月季節節奏，並以「近 30 日體制紅綠燈」輔助 SMA／MKD 馬丁調檔。</p>\n\n  <!-- 首屏 3 秒決策 KPI 帶（5 張動態／語義決策卡） -->\n  <div class="tsa-kpi-strip dna-kpi-strip">\n    <div class="tsa-kpi kpi-clickable" id="kpi-fx-card" title="點選燈號即時過濾外匯 28 隻近 30 日體制表">\n      <div class="tsa-kpi-label">💱 外匯 28 隻近 30 日紅綠燈（點燈號過濾）</div>\n      <div class="tsa-kpi-val kpi-lights" id="kpi-fx-lights">\n        <button type="button" class="kpi-light-btn txt-green" data-kgrp="FX" data-klight="green">🟢 __N_GRN__</button>\n        <span class="txt-muted">｜</span>\n        <button type="button" class="kpi-light-btn txt-yellow" data-kgrp="FX" data-klight="yellow">🟡 __N_YEL__</button>\n        <span class="txt-muted">｜</span>\n        <button type="button" class="kpi-light-btn txt-red" data-kgrp="FX" data-klight="red">🔴 __N_RED__</button>\n      </div>\n      <div class="kpi-sub">綠＝正常馬丁｜黃＝拉闊步距｜紅＝單邊防禦</div>\n    </div>\n\n    <div class="tsa-kpi kpi-clickable" id="kpi-xau-card" title="點選切換至黃金 5 隻近 30 日體制表">\n      <div class="tsa-kpi-label">🥇 黃金 5 隻近 30 日紅綠燈（點燈號過濾）</div>\n      <div class="tsa-kpi-val kpi-lights" id="kpi-xau-lights">\n        <button type="button" class="kpi-light-btn txt-green" data-kgrp="XAU" data-klight="green">🟢 –</button>\n        <span class="txt-muted">｜</span>\n        <button type="button" class="kpi-light-btn txt-yellow" data-kgrp="XAU" data-klight="yellow">🟡 –</button>\n        <span class="txt-muted">｜</span>\n        <button type="button" class="kpi-light-btn txt-red" data-kgrp="XAU" data-klight="red">🔴 –</button>\n      </div>\n      <div class="kpi-sub">獨立黃金組分位數評估（XAUUSD / XAU 交叉盤）</div>\n    </div>\n\n    <div class="tsa-kpi kpi-clickable" id="kpi-range-card" title="點選篩選當前四態「橫行箱體」可雙向馬丁標的">\n      <div class="tsa-kpi-label">🟢 當前四態可雙向馬丁（橫行箱體）</div>\n      <div class="tsa-kpi-val txt-green" id="kpi-range-val">載入中…</div>\n      <div class="kpi-sub" id="kpi-range-sub">統計選定組別中 state4 = 橫行箱體佔比</div>\n    </div>\n\n    <div class="tsa-kpi">\n      <div class="tsa-kpi-label">🗓️ 歷史最友善震盪月（FX）</div>\n      <div class="tsa-kpi-val txt-green">8–9 月</div>\n      <div class="kpi-sub">段數多、單段均幅短（橫行箱體比例最高）</div>\n    </div>\n\n    <div class="tsa-kpi">\n      <div class="tsa-kpi-label">🔥 歷史高危單邊／高波月（FX）</div>\n      <div class="tsa-kpi-val txt-red">3–4 月 · 11 月</div>\n      <div class="kpi-sub">3–4 月高波放大 · 11 月年末強單邊趨勢</div>\n    </div>\n  </div>\n\n  <!-- 1. 即時近 30 日體制紅綠燈 -->\n  <section class="panel tsa-card" id="sec-regime">\n    <h2>🚦 ① 近 30 日體制紅綠燈（Regime Switcher — 判斷幾時調檔／換策略）</h2>\n    <p class="panel-desc">以各商品「最近 30 日（H1）」對比「自己過去 1 年分位數」三道客觀閘：① 均幅／ATR &gt; P75（波幅放大）② Merge 留存比 &lt; P25（回調變淺轉單邊）③ 方向趨勢度 ER &gt; P75。0/3＝🟢 正常馬丁｜1/3＝🟡 警戒拉闊 Pip Step｜≥2/3＝🔴 單邊防禦。</p>\n    <div class="bar tsa-filter-bar" id="regCtrls">\n      <button type="button" class="pill active" data-rgrp="FX">💱 外匯 28 隻</button>\n      <button type="button" class="pill" data-rgrp="XAU">🥇 黃金 5 隻</button>\n      <button type="button" class="pill" data-rgrp="ALL">🌐 全部 33 隻</button>\n      <select id="regLightSel" class="sel" aria-label="篩選體制或燈號">\n        <option value="ALL">全部體制／燈號</option>\n        <option value="s_range">🟢 四態：橫行箱體（雙向 3 層馬丁）</option>\n        <option value="s_slope">🔵 四態：鋸齒斜坡（只做順勢單邊）</option>\n        <option value="s_squeeze">🟡 四態：壓縮蓄力（暫停防變盤）</option>\n        <option value="s_expand">🔴 四態：單邊擴大（停馬丁轉順勢）</option>\n        <option value="red">🚦 三閘紅燈（≥2/3）</option>\n        <option value="yellow">🚦 三閘黃燈（1/3）</option>\n        <option value="green">🚦 三閘綠燈（0/3）</option>\n      </select>\n      <input type="search" id="regSymSearch" class="tsa-input" placeholder="搜尋商品（如 AUDCAD / XAU）…" aria-label="搜尋商品">\n      <span class="filter-count" id="regCount">載入中…</span>\n    </div>\n    <div class="tsa-table-wrap reg-table-wrap" id="regWrap">載入中…</div>\n    <div class="mkd-warn">⚠️ <b>SMA／MKD 換檔鐵律提醒</b>：見 🔴 紅燈建議停開逆勢馬丁新首單或轉順勢；如正運行 <b>MKD</b> 且已有 <b>SO1／SO2</b> 開倉，<b>必須等整批完全平倉後先改設定或重開 MT4</b>，避免層級重置誤接 NO1／NO2。</div>\n  </section>\n\n  <!-- 2. 貨幣特性四象限 -->\n  <section class="panel tsa-card" id="sec-dna">\n    <h2>🧬 ② 貨幣特性四象限（Pair DNA｜2020–2026 年均：段數 × 單段均幅）</h2>\n    <div class="bar tsa-filter-bar" id="dnaTfBtns">\n      <button type="button" class="pill active" data-dtf="H1">H1（主要分析）</button>\n      <button type="button" class="pill" data-dtf="H4">H4</button>\n      <button type="button" class="pill" data-dtf="D1">D1</button>\n      <span id="dnaInfo" style="font-size:var(--tsa-fs-xs);color:var(--tsa-text-secondary);margin-left:4px"></span>\n    </div>\n    <div class="dna-grid">\n      <div class="svg-wrap" id="dnaSvgWrap">載入圖表中…</div>\n      <div style="min-width:0">\n        <div class="quad-cards" id="dnaQuads"></div>\n        <div class="qcard xau-card" id="dnaXauCard"></div>\n      </div>\n    </div>\n    <div class="dna-detail-bar" id="dnaDetail">點選散點圖圓點或右方貨幣標籤，即可查看該品種 7 年 DNA 詳情。</div>\n  </section>\n\n  <!-- 3. 12 個月季節性熱力圖 -->\n  <section class="panel tsa-card" id="sec-season">\n    <h2>🗓️ ③ 12 個月季節性熱力圖（2020–2026 H1｜驗證年中橫行 vs 年尾趨勢）</h2>\n    <div class="bar tsa-filter-bar">\n      <button type="button" class="pill active" data-sgrp="FX">💱 外匯 28 隻</button>\n      <button type="button" class="pill" data-sgrp="XAU">🥇 黃金 5 隻</button>\n      <select id="sMetric" class="sel" aria-label="季節性指標">\n        <option value="risk" selected>綜合單邊風險指數（高紅＝高危，低綠＝橫行友善）</option>\n        <option value="ap">單段均幅指數（100＝該幣全年中位）</option>\n        <option value="atr">ATR 波幅指數（100＝該幣全年中位）</option>\n        <option value="sw">段數指數（高＝多來回震盪）</option>\n        <option value="mr">Merge 留存指數（低＝回調淺、易單邊）</option>\n        <option value="er">方向趨勢度 ER（高＝單一方向）</option>\n      </select>\n    </div>\n    <div class="tsa-table-wrap" id="seasonSummaryWrap" style="margin-bottom:10px"></div>\n    <div class="tsa-table-wrap season-matrix-wrap" id="seasonMatrixWrap">載入中…</div>\n  </section>\n\n  <!-- 4. 相關性實證 -->\n  <section class="panel tsa-card" id="sec-corr">\n    <h2>📊 ④ 段數／Merge 留存比 vs 真實波幅 相關性實證（Spearman ρ）</h2>\n    <p class="panel-desc">外匯與黃金嚴格分組：外匯段數與獨立 ATR 幾乎零相關，但與單段波幅（80%上限／均幅）呈穩定負相關（代表段數量嘅係「震盪 vs 單邊」形態）；黃金於 H1／H4 則因劇烈雙向洗盤呈正相關。</p>\n    <div class="tsa-table-wrap">\n      <table class="tsa-table">\n        <thead>\n          <tr>\n            <th class="tsa-sticky-col">分組</th>\n            <th class="ctr-hdr">週期</th>\n            <th class="num-hdr">完整年樣本</th>\n            <th class="num-hdr">段數 vs ATR</th>\n            <th class="num-hdr">段數 vs 高低差</th>\n            <th class="num-hdr">段數 vs 80%上限</th>\n            <th class="num-hdr">段數 vs 單段均幅</th>\n            <th class="num-hdr">Merge比 vs 80%上限</th>\n            <th class="num-hdr">Merge比 vs 單段均幅</th>\n          </tr>\n        </thead>\n        <tbody>\n__CORR_ROWS__\n        </tbody>\n      </table>\n    </div>\n  </section>\n\n  <footer class="note">\n    <b>料源與演算法聲明（如實記錄）</b><br>\n    · 本頁數據由 <code>scripts/build_pair_dna_seasonality.py</code> 純本機 Python 讀取本機 MT5（<code>__SERVER__</code>）2020–2026 歷史燭生成（計算本身 0 AI Token），採用統一 <code>ZigZag(12/5/3) + Merge 35% + 80/15/5</code> 口徑。<br>\n    · 數據 JSON：<a href="pair_dna_data.json"><code>pair_dna_data.json</code></a>｜返回：<a href="../volatility_table/index.html">📊 波幅表重製版</a>\n  </footer>\n\n</div>\n\n<script>\nlet DATA = null;\nlet regGrp = \'FX\', dnaTf = \'H1\', seasonGrp = \'FX\', selectedDnaSym = null;\n\nfunction getTsaThemeTokens() {\n  const cs = getComputedStyle(document.documentElement);\n  const pick = (name, fallback) => cs.getPropertyValue(name).trim() || fallback;\n  const isLight = document.documentElement.getAttribute(\'data-theme\') === \'light\';\n  return {\n    isLight,\n    bgCanvas: pick(\'--tsa-bg-canvas\', isLight ? \'#F4F6F9\' : \'#0B0F17\'),\n    bgSurface: pick(\'--tsa-bg-surface\', isLight ? \'#FFFFFF\' : \'#131B2B\'),\n    bgSubtle: pick(\'--tsa-bg-subtle\', isLight ? \'#F8FAFC\' : \'#182235\'),\n    border: pick(\'--tsa-border\', isLight ? \'#E2E8F0\' : \'#23304A\'),\n    borderStrong: pick(\'--tsa-border-strong\', isLight ? \'#CBD5E1\' : \'#35486B\'),\n    textPrimary: pick(\'--tsa-text-primary\', isLight ? \'#0F172A\' : \'#E6EDF5\'),\n    textSecondary: pick(\'--tsa-text-secondary\', isLight ? \'#475569\' : \'#94A3B8\'),\n    textMuted: pick(\'--tsa-text-muted\', isLight ? \'#94A3B8\' : \'#5E718D\'),\n    primary: pick(\'--tsa-primary\', isLight ? \'#0284C7\' : \'#38BDF8\'),\n    accent: pick(\'--tsa-accent\', isLight ? \'#2563EB\' : \'#60A5FA\'),\n    success: pick(\'--tsa-success\', isLight ? \'#16A34A\' : \'#22C55E\'),\n    successBg: pick(\'--tsa-success-bg\', isLight ? \'rgba(22, 163, 74, 0.10)\' : \'rgba(34, 197, 94, 0.14)\'),\n    warning: pick(\'--tsa-warning\', isLight ? \'#D97706\' : \'#F59E0B\'),\n    warningBg: pick(\'--tsa-warning-bg\', isLight ? \'rgba(217, 119, 6, 0.10)\' : \'rgba(245, 158, 11, 0.14)\'),\n    danger: pick(\'--tsa-danger\', isLight ? \'#DC2626\' : \'#EF4444\'),\n    dangerBg: pick(\'--tsa-danger-bg\', isLight ? \'rgba(220, 38, 38, 0.10)\' : \'rgba(239, 68, 68, 0.14)\')\n  };\n}\n\nfunction bindThemeChange(onRedraw) {\n  window.addEventListener(\'tsa-theme-change\', onRedraw);\n  const obs = new MutationObserver((mutations) => {\n    for (const m of mutations) {\n      if (m.attributeName === \'data-theme\') {\n        onRedraw();\n        break;\n      }\n    }\n  });\n  obs.observe(document.documentElement, { attributes: true, attributeFilter: [\'data-theme\'] });\n}\n\nfunction loadData() {\n  if (DATA) return Promise.resolve(DATA);\n  return fetch(\'pair_dna_data.json\').then(r => r.json()).then(j => { DATA = j; return j; });\n}\n\nfunction updateTopKpis() {\n  if (!DATA || !DATA.regime_30d) return;\n  const entries = Object.values(DATA.regime_30d);\n  const countGroup = (grp) => {\n    const sub = grp === \'ALL\' ? entries : entries.filter(v => v.group === grp);\n    let g = 0, y = 0, r = 0, rangeCnt = 0;\n    sub.forEach(v => {\n      if (v.light === \'green\') g++;\n      else if (v.light === \'yellow\') y++;\n      else if (v.light === \'red\') r++;\n      const st = v.state4 || (v.light === \'red\' ? \'expand\' : \'range\');\n      if (st === \'range\') rangeCnt++;\n    });\n    return { total: sub.length, g, y, r, rangeCnt };\n  };\n\n  const fx = countGroup(\'FX\');\n  const xau = countGroup(\'XAU\');\n  const cur = countGroup(regGrp);\n\n  document.getElementById(\'kpi-fx-lights\').innerHTML =\n    \'<button type="button" class="kpi-light-btn txt-green" data-kgrp="FX" data-klight="green">🟢 \' + fx.g + \'</button>\'\n    + \'<span class="txt-muted">｜</span>\'\n    + \'<button type="button" class="kpi-light-btn txt-yellow" data-kgrp="FX" data-klight="yellow">🟡 \' + fx.y + \'</button>\'\n    + \'<span class="txt-muted">｜</span>\'\n    + \'<button type="button" class="kpi-light-btn txt-red" data-kgrp="FX" data-klight="red">🔴 \' + fx.r + \'</button>\';\n\n  document.getElementById(\'kpi-xau-lights\').innerHTML =\n    \'<button type="button" class="kpi-light-btn txt-green" data-kgrp="XAU" data-klight="green">🟢 \' + xau.g + \'</button>\'\n    + \'<span class="txt-muted">｜</span>\'\n    + \'<button type="button" class="kpi-light-btn txt-yellow" data-kgrp="XAU" data-klight="yellow">🟡 \' + xau.y + \'</button>\'\n    + \'<span class="txt-muted">｜</span>\'\n    + \'<button type="button" class="kpi-light-btn txt-red" data-kgrp="XAU" data-klight="red">🔴 \' + xau.r + \'</button>\';\n\n  const pct = cur.total ? Math.round((cur.rangeCnt / cur.total) * 100) : 0;\n  const grpLabel = regGrp === \'FX\' ? \'外匯 28 隻\' : (regGrp === \'XAU\' ? \'黃金 5 隻\' : \'全部 33 隻\');\n  document.getElementById(\'kpi-range-val\').textContent = cur.rangeCnt + \' / \' + cur.total + \' 隻 (\' + pct + \'%)\';\n  document.getElementById(\'kpi-range-sub\').textContent = \'當前「\' + grpLabel + \'」處於橫行箱體比例（點選篩選）\';\n}\n\nfunction setRegGroupUI(grp) {\n  regGrp = grp;\n  document.querySelectorAll(\'#regCtrls button[data-rgrp]\').forEach(x => {\n    x.classList.toggle(\'active\', x.dataset.rgrp === grp);\n  });\n}\n\nfunction renderRegime() {\n  if (!DATA || !DATA.regime_30d) return;\n  updateTopKpis();\n  const lightF = document.getElementById(\'regLightSel\').value;\n  const qRaw = (document.getElementById(\'regSymSearch\').value || \'\').trim().toUpperCase();\n\n  const groupEntries = Object.entries(DATA.regime_30d).filter(([, v]) => regGrp === \'ALL\' || v.group === regGrp);\n  const items = groupEntries\n    .filter(([sym, v]) => {\n      if (qRaw && sym.toUpperCase().indexOf(qRaw) === -1) return false;\n      if (lightF === \'ALL\') return true;\n      const st = v.state4 || (v.light === \'red\' ? \'expand\' : \'range\');\n      if (lightF.startsWith(\'s_\')) return st === lightF.slice(2);\n      return v.light === lightF;\n    })\n    .sort((a, b) => b[1].hits - a[1].hits || b[1].cur.avg_pips - a[1].cur.avg_pips);\n\n  document.getElementById(\'regCount\').textContent = \'顯示 \' + items.length + \' / \' + groupEntries.length + \' 隻\';\n\n  const badgeMap = {\n    red: \'<span class="tsa-badge tsa-badge-red">🔴 紅燈</span>\',\n    yellow: \'<span class="tsa-badge tsa-badge-yellow">🟡 黃燈</span>\',\n    green: \'<span class="tsa-badge tsa-badge-green">🟢 綠燈</span>\',\n  };\n  const stateMap = {\n    range:   \'<span class="tsa-badge tsa-badge-green">🟢 橫行箱體</span>\',\n    slope:   \'<span class="tsa-badge tsa-badge-blue">🔵 鋸齒斜坡</span>\',\n    squeeze: \'<span class="tsa-badge tsa-badge-yellow">🟡 壓縮蓄力</span>\',\n    expand:  \'<span class="tsa-badge tsa-badge-red">🔴 單邊擴大</span>\',\n  };\n  const advice4Map = {\n    range:   \'區間震盪友善 — 可雙向 3 層內馬丁\',\n    slope:   \'有方向震盪推進 — 只開順勢單邊馬丁，嚴禁逆勢\',\n    squeeze: \'波幅壓縮蓄力 — 暫停開新循環，防突破變盤\',\n    expand:  \'單邊擴大／高危 — 停逆勢馬丁轉順勢（MKD 須等平倉）\',\n  };\n\n  let rows = \'\';\n  items.forEach(([sym, v]) => {\n    const sh = v.shape || { chop: 50, r2: 0, slope_dir: \'FLAT\', net_hl: 0, atr_ratio: 1, bbw_pct: 50 };\n    const st = v.state4 || (v.light === \'red\' ? \'expand\' : \'range\');\n    const dirTag = st === \'slope\' ? (sh.slope_dir === \'UP\' ? \' <b class="txt-blue">↑買</b>\' : \' <b class="txt-blue">↓賣</b>\') : \'\';\n    const g1 = v.gates.vol_hi ? \'🔴波幅\' : \'⚪\';\n    const g2 = v.gates.mr_lo ? \'🔴淺回調\' : \'⚪\';\n    const g3 = v.gates.er_hi ? \'🔴ER高\' : \'⚪\';\n    rows += \'<tr>\'\n      + \'<td class="tsa-sticky-col">\' + sym + \'</td>\'\n      + \'<td class="ctr-cell">\' + (stateMap[st] || \'\') + dirTag + \'</td>\'\n      + \'<td class="ctr-cell m">\' + (badgeMap[v.light] || \'\') + \' (\' + v.hits + \'/3)</td>\'\n      + \'<td class="tsa-num">\' + sh.chop + \' / \' + sh.r2 + \'</td>\'\n      + \'<td class="tsa-num">\' + sh.atr_ratio + \'× / P\' + sh.bbw_pct + \'</td>\'\n      + \'<td class="tsa-num">\' + v.cur.avg_pips + \'p <span class="txt-muted">(\' + v.bench.p75_ap + \')</span></td>\'\n      + \'<td class="tsa-num">\' + v.cur.mr + \' <span class="txt-muted">(\' + v.bench.p25_mr + \')</span></td>\'\n      + \'<td class="gate-cell">\' + g1 + \' · \' + g2 + \' · \' + g3 + \'</td>\'\n      + \'<td class="advice-cell">\' + (advice4Map[st] || \'\') + \'</td>\'\n      + \'</tr>\';\n  });\n  if (!rows) {\n    rows = \'<tr><td colspan="9" class="ctr-cell txt-muted" style="padding:18px">目前無符合該篩選或搜尋條件嘅商品</td></tr>\';\n  }\n  document.getElementById(\'regWrap\').innerHTML =\n    \'<table class="tsa-table">\'\n    + \'<thead><tr>\'\n    + \'<th class="tsa-sticky-col">商品</th>\'\n    + \'<th class="ctr-hdr">四態判別</th>\'\n    + \'<th class="ctr-hdr">三閘燈號</th>\'\n    + \'<th class="num-hdr">CHOP / R²</th>\'\n    + \'<th class="num-hdr">ATR比 / BBW分位</th>\'\n    + \'<th class="num-hdr">近30日均幅(P75)</th>\'\n    + \'<th class="num-hdr">Merge留存(P25)</th>\'\n    + \'<th>三閘明細</th>\'\n    + \'<th>策略操作建議</th>\'\n    + \'</tr></thead>\'\n    + \'<tbody>\' + rows + \'</tbody></table>\';\n}\n\nfunction showDnaDetail(x) {\n  if (!x) return;\n  selectedDnaSym = x.sym;\n  const qBadgeMap = {\n    Q1: \'<span class="tsa-badge tsa-badge-green">🟢 Q1 多段短幅（馬丁友善）</span>\',\n    Q2: \'<span class="tsa-badge tsa-badge-red">🔴 Q2 少段長幅（單邊殺手）</span>\',\n    Q3: \'<span class="tsa-badge tsa-badge-yellow">🟡 Q3 多段長幅（雙向高波）</span>\',\n    Q4: \'<span class="tsa-badge tsa-badge-muted">⚪ Q4 少段短幅（低波／注意黏性）</span>\'\n  };\n  const qBadge = qBadgeMap[x.quad] || \'<span class="tsa-badge tsa-badge-yellow">🥇 黃金獨立組</span>\';\n\n  document.getElementById(\'dnaDetail\').innerHTML =\n    \'<div class="dna-detail-grid">\'\n    + \'<span class="dna-stat"><b>\' + x.sym + \'</b> <span>（\' + dnaTf + \' · \' + x.years + \' 年平均）</span></span>\'\n    + qBadge\n    + \'<span class="dna-stat"><span>年均段數</span><b>\' + x.swings + \'</b></span>\'\n    + \'<span class="dna-stat"><span>單段均幅</span><b>\' + x.avg_pips + \'p</b></span>\'\n    + \'<span class="dna-stat"><span>80%上限</span><b>\' + x.hi80 + \'p</b></span>\'\n    + \'<span class="dna-stat"><span>5%極端</span><b>\' + x.hi5 + \'p</b></span>\'\n    + \'<span class="dna-stat"><span>ATR</span><b>\' + x.atr + \'p</b></span>\'\n    + \'<span class="dna-stat"><span>Merge 留存比</span><b>\' + x.mr + \'</b></span>\'\n    + \'</div>\';\n\n  document.querySelectorAll(\'#dnaQuads .chip, #dnaXauCard .chip\').forEach(ch => {\n    const sym = ch.dataset.sym || ch.dataset.xau;\n    ch.classList.toggle(\'sel-chip\', sym === selectedDnaSym);\n  });\n  document.querySelectorAll(\'#dnaSvgWrap .dna-pt circle.pt-ring\').forEach(ring => {\n    ring.setAttribute(\'opacity\', ring.dataset.sym === selectedDnaSym ? \'1\' : \'0\');\n  });\n}\n\nfunction renderDna() {\n  if (!DATA || !DATA.pair_dna || !DATA.pair_dna[dnaTf]) return;\n  const tk = getTsaThemeTokens();\n  const block = DATA.pair_dna[dnaTf];\n  const fx = block.fx, xau = block.xau;\n  const mSw = block.fx_med_swings, mAp = block.fx_med_avg_pips;\n  document.getElementById(\'dnaInfo\').textContent = \'外匯 28 隻中位切線：年均 \' + mSw + \' 段 × 均幅 \' + mAp + \' pips\';\n\n  const W = 580, H = 370, P = 48;\n  const plotW = W - 2 * P, plotH = H - 2 * P;\n  const xs = fx.map(d => d.swings), ys = fx.map(d => d.avg_pips);\n  const minX = Math.min(...xs) * 0.92, maxX = Math.max(...xs) * 1.05;\n  const minY = Math.min(...ys) * 0.85, maxY = Math.max(...ys) * 1.08;\n  const sx = v => P + ((v - minX) / (maxX - minX || 1)) * plotW;\n  const sy = v => H - P - ((v - minY) / (maxY - minY || 1)) * plotH;\n  const mx = sx(mSw), my = sy(mAp);\n  const colMap = {\n    Q1: tk.success,\n    Q2: tk.danger,\n    Q3: tk.warning,\n    Q4: tk.textSecondary\n  };\n\n  let svg = \'<svg viewBox="0 0 \' + W + \' \' + H + \'" width="100%" style="max-width:620px;display:block;margin:0 auto">\';\n  svg += \'<rect x="\' + P + \'" y="\' + P + \'" width="\' + plotW + \'" height="\' + plotH + \'" rx="4" fill="\' + tk.bgSubtle + \'" stroke="\' + tk.borderStrong + \'" stroke-width="1"/>\';\n\n  [0.25, 0.75].forEach(ratio => {\n    const gx = (P + plotW * ratio).toFixed(1);\n    const gy = (P + plotH * ratio).toFixed(1);\n    svg += \'<line x1="\' + gx + \'" y1="\' + P + \'" x2="\' + gx + \'" y2="\' + (H - P) + \'" stroke="\' + tk.border + \'" stroke-dasharray="2,4"/>\';\n    svg += \'<line x1="\' + P + \'" y1="\' + gy + \'" x2="\' + (W - P) + \'" y2="\' + gy + \'" stroke="\' + tk.border + \'" stroke-dasharray="2,4"/>\';\n  });\n\n  svg += \'<line x1="\' + mx.toFixed(1) + \'" y1="\' + P + \'" x2="\' + mx.toFixed(1) + \'" y2="\' + (H - P) + \'" stroke="\' + tk.primary + \'" stroke-width="1.3" stroke-dasharray="4,4" opacity="0.85"/>\';\n  svg += \'<line x1="\' + P + \'" y1="\' + my.toFixed(1) + \'" x2="\' + (W - P) + \'" y2="\' + my.toFixed(1) + \'" stroke="\' + tk.primary + \'" stroke-width="1.3" stroke-dasharray="4,4" opacity="0.85"/>\';\n\n  svg += \'<text x="\' + (W - P - 6) + \'" y="\' + (H - P - 7) + \'" text-anchor="end" fill="\' + tk.success + \'" font-size="11" font-weight="600">Q1 多段短幅（馬丁友善）</text>\';\n  svg += \'<text x="\' + (P + 6) + \'" y="\' + (P + 15) + \'" fill="\' + tk.danger + \'" font-size="11" font-weight="600">Q2 少段長幅（單邊殺手）</text>\';\n  svg += \'<text x="\' + (W - P - 6) + \'" y="\' + (P + 15) + \'" text-anchor="end" fill="\' + tk.warning + \'" font-size="11" font-weight="600">Q3 多段長幅（雙向高波）</text>\';\n  svg += \'<text x="\' + (P + 6) + \'" y="\' + (H - P - 7) + \'" fill="\' + tk.textSecondary + \'" font-size="11" font-weight="600">Q4 少段短幅</text>\';\n\n  svg += \'<text x="\' + P + \'" y="\' + (H - P + 14) + \'" text-anchor="start" fill="\' + tk.textSecondary + \'" font-size="10" font-family="var(--tsa-font-mono)">\' + Math.round(minX) + \'</text>\';\n  svg += \'<text x="\' + mx.toFixed(1) + \'" y="\' + (H - P + 14) + \'" text-anchor="middle" fill="\' + tk.primary + \'" font-size="10" font-weight="600" font-family="var(--tsa-font-mono)">中位 \' + mSw + \'</text>\';\n  svg += \'<text x="\' + (W - P) + \'" y="\' + (H - P + 14) + \'" text-anchor="end" fill="\' + tk.textSecondary + \'" font-size="10" font-family="var(--tsa-font-mono)">\' + Math.round(maxX) + \'</text>\';\n  svg += \'<text x="\' + (P - 5) + \'" y="\' + (H - P) + \'" text-anchor="end" fill="\' + tk.textSecondary + \'" font-size="10" font-family="var(--tsa-font-mono)">\' + Math.round(minY) + \'</text>\';\n  svg += \'<text x="\' + (P - 5) + \'" y="\' + (my + 3).toFixed(1) + \'" text-anchor="end" fill="\' + tk.primary + \'" font-size="10" font-weight="600" font-family="var(--tsa-font-mono)">\' + mAp + \'</text>\';\n  svg += \'<text x="\' + (P - 5) + \'" y="\' + (P + 8) + \'" text-anchor="end" fill="\' + tk.textSecondary + \'" font-size="10" font-family="var(--tsa-font-mono)">\' + Math.round(maxY) + \'</text>\';\n\n  svg += \'<text x="\' + (W / 2) + \'" y="\' + (H - 8) + \'" text-anchor="middle" fill="\' + tk.textSecondary + \'" font-size="11">年均合併段數（越右越頻密來回）→</text>\';\n  svg += \'<text x="13" y="\' + (H / 2) + \'" text-anchor="middle" fill="\' + tk.textSecondary + \'" font-size="11" transform="rotate(-90 13 \' + (H / 2) + \')">單段均幅 pips（越高波幅越大）→</text>\';\n\n  fx.forEach((d, idx) => {\n    const cx = sx(d.swings), cy = sy(d.avg_pips);\n    const isSel = selectedDnaSym === d.sym;\n    svg += \'<g class="dna-pt" data-idx="\' + idx + \'" style="cursor:pointer">\'\n      + \'<circle class="pt-ring" data-sym="\' + d.sym + \'" cx="\' + cx.toFixed(1) + \'" cy="\' + cy.toFixed(1) + \'" r="8.5" fill="none" stroke="\' + tk.primary + \'" stroke-width="2" opacity="\' + (isSel ? \'1\' : \'0\') + \'"/>\'\n      + \'<circle cx="\' + cx.toFixed(1) + \'" cy="\' + cy.toFixed(1) + \'" r="5" fill="\' + (colMap[d.quad] || tk.textSecondary) + \'" stroke="\' + tk.bgSurface + \'" stroke-width="1.2"/>\'\n      + \'<text x="\' + (cx + 7).toFixed(1) + \'" y="\' + (cy + 3).toFixed(1) + \'" fill="\' + tk.textPrimary + \'" font-size="9.5" font-family="var(--tsa-font-mono)">\' + d.sym + \'</text></g>\';\n  });\n  svg += \'</svg>\';\n  document.getElementById(\'dnaSvgWrap\').innerHTML = svg;\n\n  document.querySelectorAll(\'.dna-pt\').forEach(el => {\n    el.addEventListener(\'click\', () => showDnaDetail(fx[parseInt(el.dataset.idx, 10)]));\n  });\n\n  const qMeta = [\n    [\'Q1\', \'q1\', \'🟢 Q1 多段短幅（馬丁友善）\'],\n    [\'Q2\', \'q2\', \'🔴 Q2 少段長幅（單邊殺手）\'],\n    [\'Q3\', \'q3\', \'🟡 Q3 多段長幅（雙向高波）\'],\n    [\'Q4\', \'q4\', \'⚪ Q4 少段短幅（低波／注意黏性）\'],\n  ];\n  document.getElementById(\'dnaQuads\').innerHTML = qMeta.map(([q, cls, title]) => {\n    const list = fx.filter(d => d.quad === q).sort((a, b) => a.avg_pips - b.avg_pips);\n    const chips = list.map(d => \'<span class="chip\' + (selectedDnaSym === d.sym ? \' sel-chip\' : \'\') + \'" data-sym="\' + d.sym + \'">\' + d.sym + \' \' + d.avg_pips + \'p</span>\').join(\'\');\n    return \'<div class="qcard \' + cls + \'"><h3>\' + title + \' (\' + list.length + \')</h3><div>\' + chips + \'</div></div>\';\n  }).join(\'\');\n\n  document.getElementById(\'dnaXauCard\').innerHTML =\n    \'<h3>🥇 黃金 5 隻獨立 DNA（\' + dnaTf + \' 年均）</h3><div>\'\n    + xau.slice().sort((a, b) => b.avg_pips - a.avg_pips).map(d =>\n        \'<span class="chip\' + (selectedDnaSym === d.sym ? \' sel-chip\' : \'\') + \'" data-xau="\' + d.sym + \'">\' + d.sym + \'：\' + d.swings + \'段 / 均\' + d.avg_pips + \'p / 80%=\' + d.hi80 + \'p</span>\'\n      ).join(\'\')\n    + \'</div>\';\n\n  document.querySelectorAll(\'#dnaQuads .chip\').forEach(el => {\n    el.addEventListener(\'click\', () => {\n      const found = fx.find(d => d.sym === el.dataset.sym);\n      if (found) showDnaDetail(found);\n    });\n  });\n  document.querySelectorAll(\'#dnaXauCard .chip\').forEach(el => {\n    el.addEventListener(\'click\', () => {\n      const found = xau.find(d => d.sym === el.dataset.xau);\n      if (found) showDnaDetail(found);\n    });\n  });\n\n  if (selectedDnaSym) {\n    const curItem = fx.find(d => d.sym === selectedDnaSym) || xau.find(d => d.sym === selectedDnaSym);\n    if (curItem) showDnaDetail(curItem);\n  }\n}\n\nfunction heatBg(metric, val, isLight) {\n  if (val === undefined || val === null) return \'\';\n  let score = 0;\n  if (metric === \'risk\' || metric === \'ap\' || metric === \'atr\') score = (val - 100) / 14;\n  else if (metric === \'sw\' || metric === \'mr\') score = (100 - val) / 10;\n  else if (metric === \'er\') score = (val - 0.04) / 0.012;\n  const cl = Math.max(-1, Math.min(1, score));\n  if (cl > 0.15) {\n    const alpha = isLight ? (0.08 + cl * 0.26) : (0.12 + cl * 0.34);\n    const rgb = isLight ? \'220,38,38\' : \'239,68,68\';\n    return \'background:rgba(\' + rgb + \',\' + alpha.toFixed(2) + \')\';\n  }\n  if (cl < -0.15) {\n    const alpha = isLight ? (0.08 + (-cl) * 0.26) : (0.12 + (-cl) * 0.34);\n    const rgb = isLight ? \'22,163,74\' : \'34,197,94\';\n    return \'background:rgba(\' + rgb + \',\' + alpha.toFixed(2) + \')\';\n  }\n  return \'\';\n}\n\nfunction renderSeasonality() {\n  if (!DATA || !DATA.seasonality) return;\n  const tk = getTsaThemeTokens();\n  const metric = document.getElementById(\'sMetric\').value;\n  const sumObj = seasonGrp === \'FX\' ? DATA.seasonality.fx_summary : DATA.seasonality.xau_summary;\n  const months = [1,2,3,4,5,6,7,8,9,10,11,12];\n\n  const sumTds = months.map(m => {\n    const cell = sumObj ? sumObj[String(m)] : null;\n    const v = cell ? cell[metric] : null;\n    return \'<td class="hm-cell" style="\' + heatBg(metric, v, tk.isLight) + \'"><b>\' + (v !== null && v !== undefined ? v : \'—\') + \'</b></td>\';\n  }).join(\'\');\n  document.getElementById(\'seasonSummaryWrap\').innerHTML =\n    \'<table class="tsa-table"><thead><tr><th class="tsa-sticky-col">全組中位數（2020–2026）</th>\'\n    + months.map(m => \'<th class="ctr-hdr">\' + m + \'月</th>\').join(\'\')\n    + \'</tr></thead><tbody><tr><td class="tsa-sticky-col">\'\n    + (seasonGrp === \'FX\' ? \'💱 外匯 28 隻中位\' : \'🥇 黃金 5 隻中位\')\n    + \'</td>\' + sumTds + \'</tr></tbody></table>\';\n\n  const syms = seasonGrp === \'FX\' ? DATA.symbols_fx : DATA.symbols_xau;\n  let rows = \'\';\n  (syms || []).forEach(s => {\n    const entry = DATA.seasonality.by_symbol[s];\n    if (!entry) return;\n    const tds = months.map(m => {\n      const cell = entry.months[String(m)];\n      const v = cell ? cell[metric] : null;\n      return \'<td class="hm-cell" style="\' + heatBg(metric, v, tk.isLight) + \'">\' + (v !== null && v !== undefined ? v : \'—\') + \'</td>\';\n    }).join(\'\');\n    rows += \'<tr class="hm-row"><td class="tsa-sticky-col">\' + s + \'</td>\' + tds + \'</tr>\';\n  });\n  document.getElementById(\'seasonMatrixWrap\').innerHTML =\n    \'<table class="tsa-table"><thead><tr><th class="tsa-sticky-col">商品</th>\'\n    + months.map(m => \'<th class="ctr-hdr">\' + m + \'月</th>\').join(\'\')\n    + \'</tr></thead><tbody>\' + rows + \'</tbody></table>\';\n}\n\ndocument.getElementById(\'regCtrls\').addEventListener(\'click\', e => {\n  const b = e.target.closest(\'button[data-rgrp]\');\n  if (!b) return;\n  setRegGroupUI(b.dataset.rgrp);\n  renderRegime();\n});\ndocument.getElementById(\'regLightSel\').addEventListener(\'change\', renderRegime);\ndocument.getElementById(\'regSymSearch\').addEventListener(\'input\', renderRegime);\n\ndocument.querySelector(\'.dna-kpi-strip\').addEventListener(\'click\', e => {\n  const lightBtn = e.target.closest(\'button[data-klight]\');\n  if (lightBtn) {\n    setRegGroupUI(lightBtn.dataset.kgrp);\n    document.getElementById(\'regLightSel\').value = lightBtn.dataset.klight;\n    renderRegime();\n    document.getElementById(\'sec-regime\').scrollIntoView({ behavior: \'smooth\', block: \'start\' });\n    return;\n  }\n  if (e.target.closest(\'#kpi-xau-card\')) {\n    setRegGroupUI(\'XAU\');\n    document.getElementById(\'regLightSel\').value = \'ALL\';\n    renderRegime();\n    document.getElementById(\'sec-regime\').scrollIntoView({ behavior: \'smooth\', block: \'start\' });\n    return;\n  }\n  if (e.target.closest(\'#kpi-fx-card\')) {\n    setRegGroupUI(\'FX\');\n    document.getElementById(\'regLightSel\').value = \'ALL\';\n    renderRegime();\n    document.getElementById(\'sec-regime\').scrollIntoView({ behavior: \'smooth\', block: \'start\' });\n    return;\n  }\n  if (e.target.closest(\'#kpi-range-card\')) {\n    document.getElementById(\'regLightSel\').value = \'s_range\';\n    renderRegime();\n    document.getElementById(\'sec-regime\').scrollIntoView({ behavior: \'smooth\', block: \'start\' });\n  }\n});\n\ndocument.getElementById(\'dnaTfBtns\').addEventListener(\'click\', e => {\n  const b = e.target.closest(\'button[data-dtf]\');\n  if (!b) return;\n  dnaTf = b.dataset.dtf;\n  document.querySelectorAll(\'#dnaTfBtns .pill\').forEach(x => x.classList.toggle(\'active\', x === b));\n  renderDna();\n});\n\ndocument.querySelectorAll(\'button[data-sgrp]\').forEach(b => {\n  b.addEventListener(\'click\', () => {\n    seasonGrp = b.dataset.sgrp;\n    document.querySelectorAll(\'button[data-sgrp]\').forEach(x => x.classList.toggle(\'active\', x === b));\n    renderSeasonality();\n  });\n});\ndocument.getElementById(\'sMetric\').addEventListener(\'change\', renderSeasonality);\n\nloadData().then(() => {\n  if (DATA.as_of_date) {\n    document.getElementById(\'data-as-of\').textContent = \'數據截至：\' + DATA.as_of_date;\n  }\n  if (DATA.generated_at) {\n    document.getElementById(\'gen-at-stamp\').textContent = \'生成：\' + DATA.generated_at;\n  }\n  renderRegime();\n  renderDna();\n  renderSeasonality();\n  bindThemeChange(() => {\n    if (!DATA) return;\n    renderDna();\n    renderSeasonality();\n    renderRegime();\n  });\n});\n</script>\n<script src="../sidebar.js"></script>\n</body>\n</html>\n'
    html = (
        tmpl.replace("__AS_OF_DATE__", str(payload["as_of_date"]))
        .replace("__GENERATED_AT__", str(payload["generated_at"]))
        .replace("__SERVER__", str(payload["server"]))
        .replace("__N_GRN__", str(n_grn))
        .replace("__N_YEL__", str(n_yel))
        .replace("__N_RED__", str(n_red))
        .replace("__CORR_ROWS__", "\n".join(corr_rows))
    )
    return html

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from-json", default="", help="從既有 JSON 重建 HTML（免連 MT5）")
    args = ap.parse_args()

    outdir = os.path.join(REPO, "docs", "pair_dna")
    os.makedirs(outdir, exist_ok=True)
    jpath = os.path.join(outdir, "pair_dna_data.json")
    hpath = os.path.join(outdir, "index.html")

    if args.from_json:
        with open(args.from_json, encoding="utf-8") as f:
            payload = json.load(f)
    else:
        payload = compute_all_from_mt5()
        with open(jpath, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
        print(f"JSON 已寫 {jpath} ({os.path.getsize(jpath)} bytes)", flush=True)

    html = build_html(payload)
    with open(hpath, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"HTML 已寫 {hpath} ({os.path.getsize(hpath)} bytes)", flush=True)
    print(f"FX H1 DNA count: {len(payload['pair_dna']['H1']['fx'])}/28 | XAU: {len(payload['pair_dna']['H1']['xau'])}/5 | Regime 30d: {len(payload['regime_30d'])}/33")


if __name__ == "__main__":
    main()
