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
                f"<tr><td>{lbl}</td><td><b>{tf}</b></td><td>{c['n']}</td>"
                f"<td class='m'>{c['sw_atr']}</td><td class='m'>{c['sw_hl']}</td>"
                f"<td class='m'>{c['sw_hi80']}</td><td class='m'>{c['sw_avg']}</td>"
                f"<td class='m'>{c['mr_hi80']}</td><td class='m'>{c['mr_avg']}</td></tr>"
            )

    html = f"""<!DOCTYPE html>
<html lang="zh-Hant" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>🧬 貨幣特性與季節性雷達（Pair DNA &amp; Seasonality）</title>
<style>
:root{{--font-main:'Noto Sans TC','PingFang TC','Microsoft JhengHei',system-ui,sans-serif;--font-mono:'SF Mono',Consolas,monospace;--radius:8px}}
[data-theme="dark"]{{--bg:#0F1520;--bg-card:#161E2E;--bg-hover:#1C2638;--text:#E6EDF5;--text2:#A8B4C4;--primary:#5CA8FF;--accent:#38BDF8;--green:#22C55E;--red:#EF4444;--yellow:#EAB308;--border:#2A3650}}
[data-theme="light"]{{--bg:#F1F5F9;--bg-card:#FFFFFF;--bg-hover:#E2E8F0;--text:#1E293B;--text2:#64748B;--primary:#2563EB;--accent:#0EA5E9;--green:#16A34A;--red:#DC2626;--yellow:#CA8A04;--border:#CBD5E1}}
*{{box-sizing:border-box}}
body{{font-family:var(--font-main);background:var(--bg);color:var(--text);margin:0;padding:18px 20px;font-size:13px;line-height:1.55}}
h1{{font-size:1.38rem;margin:0 0 6px;color:var(--primary)}}
h2{{font-size:1.05rem;margin:0 0 10px;color:var(--accent)}}
.sub{{color:var(--text2);font-size:0.84rem;margin:0 0 14px}}
.asof{{margin:0 0 12px;font-family:var(--font-mono);font-size:0.86rem;font-weight:700;color:var(--accent)}}
.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(175px,1fr));gap:10px;margin-bottom:14px}}
.card{{background:var(--bg-card);border:1px solid var(--border);border-radius:var(--radius);padding:10px 12px}}
.card .k{{font-size:0.75rem;color:var(--text2)}}
.card .v{{font-size:1.08rem;font-weight:700;margin-top:2px}}
.panel{{background:var(--bg-card);border:1px solid var(--border);border-radius:var(--radius);padding:14px 16px;margin-bottom:16px}}
.bar{{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:10px}}
.pill{{background:var(--bg);color:var(--text2);border:1px solid var(--border);border-radius:6px;padding:4px 10px;font-size:0.78rem;cursor:pointer}}
.pill.active{{background:var(--primary);color:#fff;border-color:var(--primary);font-weight:600}}
.sel{{background:var(--bg);color:var(--text);border:1px solid var(--border);border-radius:6px;padding:4px 8px;font-size:0.8rem;max-width:100%}}
.bar>*{{min-width:0;max-width:100%}}
.tw{{overflow-x:auto;-webkit-overflow-scrolling:touch}}
table.t{{border-collapse:collapse;width:100%;font-size:0.79rem}}
table.t th,table.t td{{border:1px solid var(--border);padding:5px 7px;text-align:right;white-space:nowrap}}
table.t th{{background:var(--bg);color:var(--text2);text-align:center}}
table.t td:first-child{{text-align:left;font-weight:600}}
.m{{font-family:var(--font-mono)}}
.badge{{display:inline-block;padding:2px 7px;border-radius:10px;font-size:0.74rem;font-weight:700}}
.b-green{{background:rgba(34,197,94,0.16);color:var(--green);border:1px solid var(--green)}}
.b-blue{{background:rgba(56,189,248,0.16);color:var(--primary);border:1px solid var(--primary)}}
.b-yellow{{background:rgba(234,179,8,0.16);color:var(--yellow);border:1px solid var(--yellow)}}
.b-red{{background:rgba(239,68,68,0.16);color:var(--red);border:1px solid var(--red)}}
.dna-grid{{display:grid;grid-template-columns:1.35fr 1fr;gap:14px;align-items:start}}
@media(max-width:980px){{.dna-grid{{grid-template-columns:1fr}}}}
.svg-wrap{{background:var(--bg);border:1px solid var(--border);border-radius:var(--radius);padding:10px;overflow-x:auto}}
.quad-cards{{display:grid;grid-template-columns:1fr 1fr;gap:8px}}
@media(max-width:640px){{.quad-cards{{grid-template-columns:1fr}}}}
.qcard{{background:var(--bg);border:1px solid var(--border);border-radius:var(--radius);padding:9px 11px;font-size:0.78rem}}
.qcard h3{{margin:0 0 5px;font-size:0.84rem}}
.q1 h3{{color:var(--green)}} .q2 h3{{color:var(--red)}} .q3 h3{{color:var(--yellow)}} .q4 h3{{color:var(--text2)}}
.chip{{display:inline-block;margin:2px 3px 2px 0;padding:2px 6px;border-radius:4px;background:var(--bg-card);border:1px solid var(--border);font-family:var(--font-mono);font-size:0.74rem;cursor:pointer}}
.chip:hover{{border-color:var(--accent)}}
.hm-cell{{text-align:center !important;font-family:var(--font-mono);font-size:0.75rem;cursor:pointer}}
.hm-row:hover td{{outline:1px solid var(--accent)}}
.mkd-warn{{background:rgba(239,68,68,0.12);border-left:3px solid var(--red);padding:8px 12px;font-size:0.8rem;color:var(--text);margin-top:10px;border-radius:4px}}
.note{{background:var(--bg-card);border-left:3px solid var(--primary);padding:10px 14px;font-size:0.82rem;color:var(--text2);line-height:1.7}}
.note a{{color:var(--primary)}}
</style>
</head>
<body>
<h1>🧬 貨幣特性與季節性雷達（Pair DNA &amp; Seasonality）</h1>
<p class="asof" id="data-as-of">數據截至：{payload["as_of_date"]}</p>
<p class="sub">以 2020–2026（7 年本機 <code>{payload['server']}</code> 唯讀數據）量化 33 隻商品嘅「震盪 vs 單邊特性」、12 個月季節節奏，並以「近 30 日體制紅綠燈」輔助 SMA／MKD 馬丁調檔</p>

<div class="cards">
  <div class="card"><div class="k">數據截數日</div><div class="v">{payload['as_of_date']}</div></div>
  <div class="card"><div class="k">外匯 28 隻近 30 日紅綠燈</div><div class="v"><span style="color:var(--green)">🟢 {n_grn}</span> ｜ <span style="color:var(--yellow)">🟡 {n_yel}</span> ｜ <span style="color:var(--red)">🔴 {n_red}</span></div></div>
  <div class="card"><div class="k">歷史最友善震盪月（FX）</div><div class="v" style="color:var(--green)">8–9 月（段數多、均幅短）</div></div>
  <div class="card"><div class="k">歷史高危單邊／高波月（FX）</div><div class="v" style="color:var(--red)">3–4 月（高波）· 11 月（強趨勢）</div></div>
  <div class="card"><div class="k">生成時間（UTC）</div><div class="v">{payload['generated_at']}</div></div>
</div>

<!-- 1. 即時近 30 日體制紅綠燈 -->
<div class="panel">
  <h2>🚦 ① 近 30 日體制紅綠燈（Regime Switcher — 判斷幾時調檔／換策略）</h2>
  <p class="sub">以各商品「最近 30 日（H1）」對比「自己過去 1 年分位數」三道客觀閘：① 均幅／ATR &gt; P75（波幅放大）② Merge 留存比 &lt; P25（回調變淺轉單邊）③ 方向趨勢度 ER &gt; P75。0/3＝🟢 正常馬丁｜1/3＝🟡 警戒拉闊 Pip Step｜≥2/3＝🔴 單邊防禦。</p>
  <div class="bar" id="regCtrls">
    <button class="pill active" data-rgrp="FX">💱 外匯 28 隻</button>
    <button class="pill" data-rgrp="XAU">🥇 黃金 5 隻</button>
    <select id="regLightSel" class="sel">
      <option value="ALL">全部體制／燈號</option>
      <option value="s_range">🟢 四態：橫行箱體（雙向 3 層馬丁）</option>
      <option value="s_slope">🔵 四態：鋸齒斜坡（只做順勢單邊）</option>
      <option value="s_squeeze">🟡 四態：壓縮蓄力（暫停防變盤）</option>
      <option value="s_expand">🔴 四態：單邊擴大（停馬丁轉順勢）</option>
      <option value="red">🚦 三閘紅燈（≥2/3）</option>
      <option value="yellow">🚦 三閘黃燈（1/3）</option>
      <option value="green">🚦 三閘綠燈（0/3）</option>
    </select>
  </div>
  <div class="tw" id="regWrap">載入中...</div>
  <div class="mkd-warn">⚠️ <b>SMA／MKD 換檔鐵律提醒</b>：見 🔴 紅燈建議停開逆勢馬丁新首單或轉順勢；如正運行 <b>MKD</b> 且已有 <b>SO1／SO2</b> 開倉，<b>必須等整批完全平倉後先改設定或重開 MT4</b>，避免層級重置誤接 NO1／NO2。</div>
</div>

<!-- 2. 貨幣特性四象限 -->
<div class="panel">
  <h2>🧬 ② 貨幣特性四象限（Pair DNA｜2020–2026 年均：段數 × 單段均幅）</h2>
  <div class="bar" id="dnaTfBtns">
    <button class="pill active" data-dtf="H1">H1（主要分析）</button>
    <button class="pill" data-dtf="H4">H4</button>
    <button class="pill" data-dtf="D1">D1</button>
    <span id="dnaInfo" style="font-size:0.78rem;color:var(--text2);margin-left:6px"></span>
  </div>
  <div class="dna-grid">
    <div class="svg-wrap" id="dnaSvgWrap">載入圖表中...</div>
    <div>
      <div class="quad-cards" id="dnaQuads"></div>
      <div class="qcard" style="margin-top:8px;border-color:var(--yellow)" id="dnaXauCard"></div>
    </div>
  </div>
  <div id="dnaDetail" style="margin-top:10px;font-size:0.8rem;color:var(--text2)">點擊散點圖圓點或右方貨幣標籤，即可查看該品種 7 年 DNA 詳情。</div>
</div>

<!-- 3. 12 個月季節性熱力圖 -->
<div class="panel">
  <h2>🗓️ ③ 12 個月季節性熱力圖（2020–2026 H1｜驗證年中橫行 vs 年尾趨勢）</h2>
  <div class="bar">
    <button class="pill active" data-sgrp="FX">💱 外匯 28 隻</button>
    <button class="pill" data-sgrp="XAU">🥇 黃金 5 隻</button>
    <select id="sMetric" class="sel">
      <option value="risk" selected>綜合單邊風險指數（高紅＝高危，低綠＝橫行友善）</option>
      <option value="ap">單段均幅指數（100＝該幣全年中位）</option>
      <option value="atr">ATR 波幅指數（100＝該幣全年中位）</option>
      <option value="sw">段數指數（高＝多來回震盪）</option>
      <option value="mr">Merge 留存指數（低＝回調淺、易單邊）</option>
      <option value="er">方向趨勢度 ER（高＝單一方向）</option>
    </select>
  </div>
  <div class="tw" id="seasonSummaryWrap" style="margin-bottom:10px"></div>
  <div class="tw" style="max-height:460px" id="seasonMatrixWrap">載入中...</div>
</div>

<!-- 4. 相關性實證 -->
<div class="panel">
  <h2>📊 ④ 段數／Merge 留存比 vs 真實波幅 相關性實證（Spearman ρ）</h2>
  <p class="sub">外匯與黃金嚴格分組：外匯段數與獨立 ATR 幾乎零相關，但與單段波幅（80%上限／均幅）呈穩定負相關（代表段數量嘅係「震盪 vs 單邊」形態）；黃金於 H1／H4 則因劇烈雙向洗盤呈正相關。</p>
  <div class="tw">
    <table class="t">
      <thead>
        <tr><th>分組</th><th>週期</th><th>完整年樣本</th><th>段數 vs ATR</th><th>段數 vs 高低差</th><th>段數 vs 80%上限</th><th>段數 vs 單段均幅</th><th>Merge比 vs 80%上限</th><th>Merge比 vs 單段均幅</th></tr>
      </thead>
      <tbody>{''.join(corr_rows)}</tbody>
    </table>
  </div>
</div>

<div class="note">
  <b>料源與演算法聲明（如實記錄）</b><br>
  · 本頁數據由 <code>scripts/build_pair_dna_seasonality.py</code> 純本地 Python 讀取本機 MT5（<code>{payload['server']}</code>）2020–2026 歷史燭生成（計算本身 0 AI Token），採用統一 <code>ZigZag(12/5/3) + Merge 35% + 80/15/5</code> 口徑。<br>
  · 數據 JSON：<a href="pair_dna_data.json"><code>pair_dna_data.json</code></a>｜返回：<a href="../volatility_table/index.html">📊 波幅表重製版</a>
</div>

<script>
let DATA = null;
let regGrp = 'FX', dnaTf = 'H1', seasonGrp = 'FX';

function loadData() {{
  if (DATA) return Promise.resolve(DATA);
  return fetch('pair_dna_data.json').then(r => r.json()).then(j => {{ DATA = j; return j; }});
}}

function renderRegime() {{
  const lightF = document.getElementById('regLightSel').value;
  const items = Object.entries(DATA.regime_30d)
    .filter(([s, v]) => {{
      if (v.group !== regGrp) return false;
      if (lightF === 'ALL') return true;
      if (lightF.startsWith('s_')) return v.state4 === lightF.slice(2);
      return v.light === lightF;
    }})
    .sort((a, b) => b[1].hits - a[1].hits || b[1].cur.avg_pips - a[1].cur.avg_pips);
  const badgeMap = {{
    red: '<span class="badge b-red">🔴 紅燈</span>',
    yellow: '<span class="badge b-yellow">🟡 黃燈</span>',
    green: '<span class="badge b-green">🟢 綠燈</span>',
  }};
  const stateMap = {{
    range:   '<span class="badge b-green">🟢 橫行箱體</span>',
    slope:   '<span class="badge b-blue">🔵 鋸齒斜坡</span>',
    squeeze: '<span class="badge b-yellow">🟡 壓縮蓄力</span>',
    expand:  '<span class="badge b-red">🔴 單邊擴大</span>',
  }};
  const advice4Map = {{
    range:   '區間震盪友善 — 可雙向 3 層內馬丁',
    slope:   '有方向震盪推進 — 只開順勢單邊馬丁，嚴禁逆勢',
    squeeze: '波幅壓縮蓄力 — 暫停開新循環，防突破變盤',
    expand:  '單邊擴大／高危 — 停逆勢馬丁轉順勢（MKD 須等平倉）',
  }};
  let rows = '';
  items.forEach(([sym, v]) => {{
    const sh = v.shape || {{ chop: 50, r2: 0, slope_dir: 'FLAT', net_hl: 0, atr_ratio: 1, bbw_pct: 50 }};
    const st = v.state4 || (v.light === 'red' ? 'expand' : 'range');
    const dirTag = st === 'slope' ? (sh.slope_dir === 'UP' ? ' ↑買' : ' ↓賣') : '';
    const g1 = v.gates.vol_hi ? '🔴波幅' : '⚪';
    const g2 = v.gates.mr_lo ? '🔴淺回調' : '⚪';
    const g3 = v.gates.er_hi ? '🔴ER高' : '⚪';
    rows += '<tr><td class="m">' + sym + '</td>'
      + '<td style="text-align:center">' + (stateMap[st] || '') + dirTag + '</td>'
      + '<td style="text-align:center">' + badgeMap[v.light] + ' (' + v.hits + '/3)</td>'
      + '<td class="m">' + sh.chop + ' / ' + sh.r2 + '</td>'
      + '<td class="m">' + sh.atr_ratio + '× / P' + sh.bbw_pct + '</td>'
      + '<td class="m">' + v.cur.avg_pips + 'p <span style="color:var(--text2)">(' + v.bench.p75_ap + ')</span></td>'
      + '<td class="m">' + v.cur.mr + ' <span style="color:var(--text2)">(' + v.bench.p25_mr + ')</span></td>'
      + '<td style="text-align:left;font-size:0.74rem">' + g1 + '·' + g2 + '·' + g3 + '</td>'
      + '<td style="text-align:left;font-size:0.75rem;color:var(--text2)">' + advice4Map[st] + '</td></tr>';
  }});
  if (!rows) rows = '<tr><td colspan="9" style="text-align:center;color:var(--text2)">目前無符合該篩選條件嘅商品</td></tr>';
  document.getElementById('regWrap').innerHTML = '<table class="t"><thead><tr><th>商品</th><th>四態判別</th><th>三閘燈號</th><th>CHOP / R²</th><th>ATR比 / BBW分位</th><th>近30日均幅(P75)</th><th>Merge留存(P25)</th><th>三閘明細</th><th>策略操作建議</th></tr></thead><tbody>' + rows + '</tbody></table>';
}}

function showDnaDetail(x) {{
  const qName = {{ Q1: '🟢 Q1 多段短幅（馬丁友善）', Q2: '🔴 Q2 少段長幅（單邊殺手）', Q3: '🟡 Q3 多段長幅（雙向高波動）', Q4: '⚪ Q4 少段短幅（低波／注意黏性）' }}[x.quad] || '🥇 黃金獨立組';
  document.getElementById('dnaDetail').innerHTML = '<b>' + x.sym + '</b>（' + dnaTf + '，' + x.years + ' 年平均）｜象限：<b>' + qName + '</b>｜年均段數：<b>' + x.swings + '</b>｜單段均幅：<b>' + x.avg_pips + 'p</b>｜80%上限：<b>' + x.hi80 + 'p</b>｜5%極端：<b>' + x.hi5 + 'p</b>｜ATR：<b>' + x.atr + 'p</b>｜Merge 留存比：<b>' + x.mr + '</b>';
}}

function renderDna() {{
  const block = DATA.pair_dna[dnaTf];
  const fx = block.fx, xau = block.xau;
  const mSw = block.fx_med_swings, mAp = block.fx_med_avg_pips;
  document.getElementById('dnaInfo').textContent = '外匯 28 隻中位切線：年均 ' + mSw + ' 段 × 均幅 ' + mAp + ' pips';

  // SVG Scatter Plot (FX 28)
  const W = 560, H = 360, P = 46;
  const xs = fx.map(d => d.swings), ys = fx.map(d => d.avg_pips);
  const minX = Math.min(...xs) * 0.92, maxX = Math.max(...xs) * 1.05;
  const minY = Math.min(...ys) * 0.85, maxY = Math.max(...ys) * 1.08;
  const sx = v => P + ((v - minX) / (maxX - minX || 1)) * (W - 2 * P);
  const sy = v => H - P - ((v - minY) / (maxY - minY || 1)) * (H - 2 * P);
  const mx = sx(mSw), my = sy(mAp);
  const colMap = {{ Q1: '#22C55E', Q2: '#EF4444', Q3: '#EAB308', Q4: '#94A3B8' }};

  let svg = '<svg viewBox="0 0 ' + W + ' ' + H + '" width="100%" style="max-width:600px;display:block;margin:0 auto">';
  svg += '<rect x="' + P + '" y="' + P + '" width="' + (W - 2 * P) + '" height="' + (H - 2 * P) + '" fill="none" stroke="#2A3650"/>';
  svg += '<line x1="' + mx + '" y1="' + P + '" x2="' + mx + '" y2="' + (H - P) + '" stroke="#5CA8FF" stroke-dasharray="4,4" opacity="0.7"/>';
  svg += '<line x1="' + P + '" y1="' + my + '" x2="' + (W - P) + '" y2="' + my + '" stroke="#5CA8FF" stroke-dasharray="4,4" opacity="0.7"/>';
  svg += '<text x="' + (W - P - 4) + '" y="' + (H - P - 6) + '" text-anchor="end" fill="#22C55E" font-size="11">Q1 多段短幅（馬丁友善）</text>';
  svg += '<text x="' + (P + 6) + '" y="' + (P + 14) + '" fill="#EF4444" font-size="11">Q2 少段長幅（單邊殺手）</text>';
  svg += '<text x="' + (W - P - 4) + '" y="' + (P + 14) + '" text-anchor="end" fill="#EAB308" font-size="11">Q3 多段長幅（雙向高波）</text>';
  svg += '<text x="' + (P + 6) + '" y="' + (H - P - 6) + '" fill="#94A3B8" font-size="11">Q4 少段短幅</text>';
  svg += '<text x="' + (W / 2) + '" y="' + (H - 10) + '" text-anchor="middle" fill="#A8B4C4" font-size="11">年均合併段數（越右越頻密來回）→</text>';
  svg += '<text x="14" y="' + (H / 2) + '" text-anchor="middle" fill="#A8B4C4" font-size="11" transform="rotate(-90 14 ' + (H / 2) + ')">單段均幅 pips（越高波幅越大）→</text>';
  fx.forEach((d, idx) => {{
    const cx = sx(d.swings), cy = sy(d.avg_pips);
    svg += '<g class="dna-pt" data-idx="' + idx + '" style="cursor:pointer">'
      + '<circle cx="' + cx.toFixed(1) + '" cy="' + cy.toFixed(1) + '" r="5.5" fill="' + colMap[d.quad] + '" opacity="0.88"/>'
      + '<text x="' + (cx + 7).toFixed(1) + '" y="' + (cy + 3).toFixed(1) + '" fill="#E6EDF5" font-size="9.5" font-family="Consolas,monospace">' + d.sym + '</text></g>';
  }});
  svg += '</svg>';
  document.getElementById('dnaSvgWrap').innerHTML = svg;
  document.querySelectorAll('.dna-pt').forEach(el => {{
    el.addEventListener('click', () => showDnaDetail(fx[parseInt(el.dataset.idx, 10)]));
  }});

  // Quadrant cards
  const qMeta = [
    ['Q1', 'q1', '🟢 Q1 多段短幅（馬丁友善）'],
    ['Q2', 'q2', '🔴 Q2 少段長幅（單邊殺手）'],
    ['Q3', 'q3', '🟡 Q3 多段長幅（雙向高波）'],
    ['Q4', 'q4', '⚪ Q4 少段短幅（低波／注意黏性）'],
  ];
  document.getElementById('dnaQuads').innerHTML = qMeta.map(([q, cls, title]) => {{
    const list = fx.filter(d => d.quad === q).sort((a, b) => a.avg_pips - b.avg_pips);
    const chips = list.map(d => '<span class="chip" data-sym="' + d.sym + '">' + d.sym + ' ' + d.avg_pips + 'p</span>').join('');
    return '<div class="qcard ' + cls + '"><h3>' + title + ' (' + list.length + ')</h3><div>' + chips + '</div></div>';
  }}).join('');
  document.getElementById('dnaXauCard').innerHTML = '<h3 style="color:var(--yellow)">🥇 黃金 5 隻獨立 DNA（' + dnaTf + ' 年均）</h3><div>'
    + xau.sort((a, b) => b.avg_pips - a.avg_pips).map(d => '<span class="chip" data-xau="' + d.sym + '">' + d.sym + '：' + d.swings + '段 / 均' + d.avg_pips + 'p / 80%=' + d.hi80 + 'p</span>').join('') + '</div>';

  document.querySelectorAll('#dnaQuads .chip').forEach(el => {{
    el.addEventListener('click', () => {{
      const found = fx.find(d => d.sym === el.dataset.sym);
      if (found) showDnaDetail(found);
    }});
  }});
  document.querySelectorAll('#dnaXauCard .chip').forEach(el => {{
    el.addEventListener('click', () => {{
      const found = xau.find(d => d.sym === el.dataset.xau);
      if (found) showDnaDetail(found);
    }});
  }});
}}

function heatBg(metric, val) {{
  if (val === undefined || val === null) return '';
  let score = 0; // >0 red (risky/high), <0 green (calm/friendly)
  if (metric === 'risk' || metric === 'ap' || metric === 'atr') score = (val - 100) / 14;
  else if (metric === 'sw' || metric === 'mr') score = (100 - val) / 10; // higher swings/mr = calmer = green
  else if (metric === 'er') score = (val - 0.04) / 0.012;
  const cl = Math.max(-1, Math.min(1, score));
  if (cl > 0.15) return 'background:rgba(239,68,68,' + (0.12 + cl * 0.35).toFixed(2) + ')';
  if (cl < -0.15) return 'background:rgba(34,197,94,' + (0.12 + (-cl) * 0.35).toFixed(2) + ')';
  return '';
}}

function renderSeasonality() {{
  const metric = document.getElementById('sMetric').value;
  const sumObj = seasonGrp === 'FX' ? DATA.seasonality.fx_summary : DATA.seasonality.xau_summary;
  const months = [1,2,3,4,5,6,7,8,9,10,11,12];

  // Market aggregate row
  let sumTds = months.map(m => {{
    const cell = sumObj[String(m)];
    const v = cell ? cell[metric] : null;
    return '<td class="hm-cell" style="' + heatBg(metric, v) + '"><b>' + (v !== null ? v : '—') + '</b></td>';
  }}).join('');
  document.getElementById('seasonSummaryWrap').innerHTML = '<table class="t"><thead><tr><th>全組中位數（2020–2026）</th>' + months.map(m => '<th>' + m + '月</th>').join('') + '</tr></thead><tbody><tr><td>' + (seasonGrp === 'FX' ? '💱 外匯 28 隻中位' : '🥇 黃金 5 隻中位') + '</td>' + sumTds + '</tr></tbody></table>';

  // Per-symbol matrix
  const syms = seasonGrp === 'FX' ? DATA.symbols_fx : DATA.symbols_xau;
  let rows = '';
  syms.forEach(s => {{
    const entry = DATA.seasonality.by_symbol[s];
    if (!entry) return;
    const tds = months.map(m => {{
      const cell = entry.months[String(m)];
      const v = cell ? cell[metric] : null;
      return '<td class="hm-cell" style="' + heatBg(metric, v) + '">' + (v !== null ? v : '—') + '</td>';
    }}).join('');
    rows += '<tr class="hm-row"><td class="m">' + s + '</td>' + tds + '</tr>';
  }});
  document.getElementById('seasonMatrixWrap').innerHTML = '<table class="t"><thead><tr><th>商品</th>' + months.map(m => '<th>' + m + '月</th>').join('') + '</tr></thead><tbody>' + rows + '</tbody></table>';
}}

document.getElementById('regCtrls').addEventListener('click', e => {{
  const b = e.target.closest('button[data-rgrp]');
  if (!b) return;
  regGrp = b.dataset.rgrp;
  document.querySelectorAll('#regCtrls button[data-rgrp]').forEach(x => x.classList.toggle('active', x === b));
  renderRegime();
}});
document.getElementById('regLightSel').addEventListener('change', renderRegime);

document.getElementById('dnaTfBtns').addEventListener('click', e => {{
  const b = e.target.closest('button[data-dtf]');
  if (!b) return;
  dnaTf = b.dataset.dtf;
  document.querySelectorAll('#dnaTfBtns .pill').forEach(x => x.classList.toggle('active', x === b));
  renderDna();
}});

document.querySelectorAll('button[data-sgrp]').forEach(b => {{
  b.addEventListener('click', () => {{
    seasonGrp = b.dataset.sgrp;
    document.querySelectorAll('button[data-sgrp]').forEach(x => x.classList.toggle('active', x === b));
    renderSeasonality();
  }});
}});
document.getElementById('sMetric').addEventListener('change', renderSeasonality);

loadData().then(() => {{
  renderRegime();
  renderDna();
  renderSeasonality();
}});
</script>
<script src="../sidebar.js"></script>
</body>
</html>
"""
    return ensure_responsive(html)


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
