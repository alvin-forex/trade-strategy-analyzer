#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Volatility Table 重製引擎與網頁生成器（卡 #113）
- 數據來源：本機 MT5（Alpari-MT5-Demo）純唯讀歷史燭（copy_rates_range）
- 演算法：engine/zigzag.py（12/5/3）＋ engine/merge.py（Merge 35%, drop_next）
         ＋ engine/buckets.py（80%／15%／5% 段數切分＋floor 顯示邊界＋Scan Summary）
- 規格鎖定（老闆 2026-12-04 10:25 批示）：
  33 隻 × 2020–2026（日曆年）× 6 個週期（M5/M15/M30/H1/H4/D1），單位 pips，
  模擬原 Excel 格式，**唔要人名欄**。
- 輸出：
  docs/volatility_table/volatility_table_mt5.json
  docs/volatility_table/index.html
"""
import argparse
import datetime
import json
import math
import os
import re
import statistics
import sys
from collections import OrderedDict

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from engine.bar import Bar  # noqa: E402
from engine.buckets import MIN_SWINGS, compute_buckets  # noqa: E402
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
YEARS = [2020, 2021, 2022, 2023, 2024, 2025, 2026]
TFS = ["M5", "M15", "M30", "H1", "H4", "D1"]

# 每年大致完整交易燭數門檻（用於標記 full vs partial，唔影響計算）
EXPECTED_FULL_BARS = {
    "M5": 55000,
    "M15": 18000,
    "M30": 9000,
    "H1": 4500,
    "H4": 1100,
    "D1": 200,
}


def digits_for(symbol: str) -> int:
    if symbol.startswith("XAU"):
        return 0 if symbol.endswith("JPY") else 2
    return 3 if "JPY" in symbol else 5


def point_for(symbol: str) -> float:
    return 10 ** (-digits_for(symbol))


def pip_size_for(symbol: str) -> float:
    """統一以 1 pip = 10 × point 換算（5位FX=0.0001、3位JPY=0.01、2位XAU=0.10、0位XAUJPY=10）。"""
    return round(point_for(symbol) * 10.0, 10)


def parse_excel_reference(excel_path: str):
    """讀取原 Volatility TableR1.xlsx（僅作對照參考，唔作計算輸入）。"""
    if not excel_path or not os.path.exists(excel_path):
        return {}, {"loaded": False, "path": excel_path}
    import openpyxl

    wb = openpyxl.load_workbook(excel_path, data_only=True)
    ws = wb.worksheets[0]

    # 解析欄位：修正第 4 欄原表頭筆誤 2022(M15)（夾在 2020(M5) 與 2020(M30) 之間）為 2020(M15)
    col_map = {}
    for c in range(3, ws.max_column + 1):
        raw = ws.cell(1, c).value
        if raw is None:
            continue
        label = str(raw).strip()
        if c == 4 and label == "2022(M15)":
            label = "2020(M15)"
        m = re.match(r"^(\d{4})\((M5|M15|M30|H1|H4|D1)\)$", label)
        if m:
            col_map[c] = f"{m.group(1)}_{m.group(2)}"

    ref = {}
    sym_rows = {}
    for r in range(2, ws.max_row + 1):
        b = ws.cell(r, 2).value
        if not b:
            continue
        m = re.match(r"^([A-Z]{6})\s*\((80%|15%|5%)\)$", str(b).strip())
        if m:
            sym, pct = m.group(1), m.group(2)
            sym_rows.setdefault(sym, {})[pct] = r

    for sym, pmap in sym_rows.items():
        if not all(k in pmap for k in ("80%", "15%", "5%")):
            continue
        ref[sym] = {}
        for c, col_key in col_map.items():
            v80 = ws.cell(pmap["80%"], c).value
            v15 = ws.cell(pmap["15%"], c).value
            v5 = ws.cell(pmap["5%"], c).value
            if v80 is None and v15 is None and v5 is None:
                continue
            ref[sym][col_key] = [
                None if v80 is None else str(v80).strip(),
                None if v15 is None else str(v15).strip(),
                None if v5 is None else str(v5).strip(),
            ]
    return ref, {"loaded": True, "symbols_in_excel": len(ref), "columns_mapped": len(col_map)}


def parse_range_pair(s):
    if not s:
        return None
    m = re.match(r"^(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)$", str(s).strip())
    if not m:
        return None
    return float(m.group(1)), float(m.group(2))


def fetch_mt5_year_bars(mt5, symbol: str, tf_name: str, tf_const: int, year: int):
    """分季讀取 MT5 指定日曆年 OHLC（避免單次呼叫超出終端參數限制）。"""
    chunks = [(1, 3), (4, 6), (7, 9), (10, 12)] if tf_name in ("M5", "M15") else [(1, 12)]
    all_rows = []
    seen = set()
    for m_start, m_end in chunks:
        t0 = datetime.datetime(year, m_start, 1, 0, 0, 0, tzinfo=datetime.timezone.utc)
        last_day = 28 if m_end == 2 else (30 if m_end in (4, 6, 9, 11) else 31)
        t1 = datetime.datetime(year, m_end, last_day, 23, 59, 59, tzinfo=datetime.timezone.utc)
        r = mt5.copy_rates_range(symbol, tf_const, t0, t1)
        if r is None or len(r) == 0:
            continue
        for row in r:
            ts = int(row["time"])
            if ts in seen:
                continue
            seen.add(ts)
            all_rows.append((
                ts,
                float(row["open"]),
                float(row["high"]),
                float(row["low"]),
                float(row["close"]),
                int(row["tick_volume"]),
            ))
    all_rows.sort(key=lambda x: x[0])
    bars = [
        Bar(
            datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M"),
            o, h, l, c, v,
        )
        for ts, o, h, l, c, v in all_rows
    ]
    return bars


def compute_cell(bars, symbol: str, tf_name: str, year: int):
    n_bars = len(bars)
    if n_bars < 20:
        return {
            "status": "N/A",
            "reason": f"MT5 歷史不足（僅 {n_bars} 燭；受 MT5 10 萬燭上限或品種未上市限制）",
            "bars": n_bars,
            "coverage": "none",
        }

    pt = point_for(symbol)
    pip = pip_size_for(symbol)
    raw_piv = zigzag(bars, depth=12, deviation_points=5, backstep=3, point=pt)
    raw_waves = build_waves(raw_piv, pip)
    merged_piv = merge_pivots(raw_piv, pct=35.0, base_mode="drop_next")
    merged_waves = build_waves(merged_piv, pip)

    if len(merged_waves) < MIN_SWINGS:
        return {
            "status": "N/A",
            "reason": f"合併後僅 {len(merged_waves)} 段波段（少於 80/15/5 最低門檻 {MIN_SWINGS} 段）",
            "bars": n_bars,
            "first_date": bars[0].time_label[:10],
            "last_date": bars[-1].time_label[:10],
            "coverage": "insufficient",
        }

    raw_amps = [w.amplitude_pips for w in raw_waves]
    m_amps = [w.amplitude_pips for w in merged_waves]
    m_bars = [w.bars for w in merged_waves]
    stats = compute_buckets(m_amps, m_bars, method="count", raw_amplitudes=raw_amps, shares=(80, 15, 5), strict=False)

    exp_full = EXPECTED_FULL_BARS[tf_name]
    if year == 2026:
        # 2026 年截至 12-04 已接近全年（約 92%），用 85% 門檻
        coverage = "full" if n_bars >= int(exp_full * 0.85) else "partial"
    else:
        coverage = "full" if n_bars >= exp_full else "partial"

    bands_out = []
    for st in stats:
        bands_out.append({
            "label": st.label,
            "range": f"{st.lower_display}-{st.upper_display}",
            "lo": st.lower_display,
            "hi": st.upper_display,
            "count": st.count,
            "total_bars": st.total_bars,
            "avg_bars": st.average_bars,
            "total_pips": st.total_pips,
            "avg_pips": st.average_pips,
            "longest_bars": st.longest_bars,
            "longest_pips": st.longest_pips,
            "shortest_bars": st.shortest_bars,
            "shortest_pips": st.shortest_pips,
        })

    return {
        "status": "OK",
        "coverage": coverage,
        "bars": n_bars,
        "first_date": bars[0].time_label[:10],
        "last_date": bars[-1].time_label[:10],
        "raw_swings": len(raw_waves),
        "merged_swings": len(merged_waves),
        "bands": bands_out,
    }


def ymd_int(time_label: str) -> int:
    return int(time_label[:10].replace("-", ""))


def build_tf_raw_pivots(bars, symbol: str):
    """對整個 2020–2026 連續燭鏈計算原始 ZigZag(12/5/3) 轉折點，供前端按任意自訂日期區間即時執行 Merge 35% 與 80/15/5 統計。"""
    if len(bars) < 20:
        return {"span": None, "bars": len(bars), "p": []}
    pt = point_for(symbol)
    dg = digits_for(symbol)
    raw_piv = zigzag(bars, depth=12, deviation_points=5, backstep=3, point=pt)
    p_compact = [
        [ymd_int(p.time_label), int(p.idx), round(float(p.price), dg)]
        for p in raw_piv
    ]
    return {
        "span": [bars[0].time_label[:10], bars[-1].time_label[:10]],
        "bars": len(bars),
        "p": p_compact,
    }


def export_waves_from_mt5(waves_dir: str):
    """僅從本機 MT5 匯出 33 隻 × 6TF 原始 ZigZag 轉折點（供前端任意日期區間對比）。"""
    import MetaTrader5 as mt5

    if not mt5.initialize():
        raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}")
    os.makedirs(waves_dir, exist_ok=True)
    try:
        tf_consts = {
            "M5": mt5.TIMEFRAME_M5,
            "M15": mt5.TIMEFRAME_M15,
            "M30": mt5.TIMEFRAME_M30,
            "H1": mt5.TIMEFRAME_H1,
            "H4": mt5.TIMEFRAME_H4,
            "D1": mt5.TIMEFRAME_D1,
        }
        for idx_s, sym in enumerate(SYMBOLS_33, 1):
            mt5.symbol_select(sym, True)
            sym_wave_payload = {
                "symbol": sym,
                "pip_size": pip_size_for(sym),
                "tfs": OrderedDict(),
            }
            for tf in TFS:
                seen_t = set()
                dedup = []
                for y in YEARS:
                    for b in fetch_mt5_year_bars(mt5, sym, tf, tf_consts[tf], y):
                        if b.time_label not in seen_t:
                            seen_t.add(b.time_label)
                            dedup.append(b)
                dedup.sort(key=lambda b: b.time_label)
                sym_wave_payload["tfs"][tf] = build_tf_raw_pivots(dedup, sym)
            wpath = os.path.join(waves_dir, f"{sym}.json")
            with open(wpath, "w", encoding="utf-8") as wf:
                json.dump(sym_wave_payload, wf, ensure_ascii=False, separators=(",", ":"))
            print(f"[waves {idx_s:2d}/33] {sym} 完成", flush=True)
    finally:
        mt5.shutdown()


def compute_from_mt5(excel_path: str, waves_dir: str = ""):
    import MetaTrader5 as mt5

    if not mt5.initialize():
        raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}")

    try:
        ti = mt5.terminal_info()
        ai = mt5.account_info()
        server_name = ai.server if ai else "Unknown"
        terminal_name = ti.name if ti else "MetaTrader 5"

        tf_consts = {
            "M5": mt5.TIMEFRAME_M5,
            "M15": mt5.TIMEFRAME_M15,
            "M30": mt5.TIMEFRAME_M30,
            "H1": mt5.TIMEFRAME_H1,
            "H4": mt5.TIMEFRAME_H4,
            "D1": mt5.TIMEFRAME_D1,
        }

        excel_ref, excel_meta = parse_excel_reference(excel_path)
        data = OrderedDict()
        counts = {"total": 0, "ok_full": 0, "ok_partial": 0, "na": 0}
        tf_counts = {tf: {"ok_full": 0, "ok_partial": 0, "na": 0} for tf in TFS}

        parity_diffs_80 = []
        parity_diffs_15 = []
        parity_diffs_5 = []
        parity_by_tf = {tf: {"n": 0, "d80": [], "d15": [], "d5": []} for tf in TFS}
        parity_dirty_skipped = 0

        if waves_dir:
            os.makedirs(waves_dir, exist_ok=True)

        for idx_s, sym in enumerate(SYMBOLS_33, 1):
            mt5.symbol_select(sym, True)
            sym_cells = OrderedDict()
            tf_all_bars = {tf: [] for tf in TFS}
            for y in YEARS:
                for tf in TFS:
                    col_key = f"{y}_{tf}"
                    bars = fetch_mt5_year_bars(mt5, sym, tf, tf_consts[tf], y)
                    if bars:
                        tf_all_bars[tf].extend(bars)
                    cell = compute_cell(bars, sym, tf, y)
                    counts["total"] += 1
                    if cell["status"] == "OK":
                        k = "ok_full" if cell["coverage"] == "full" else "ok_partial"
                        counts[k] += 1
                        tf_counts[tf][k] += 1
                    else:
                        counts["na"] += 1
                        tf_counts[tf]["na"] += 1

                    # 附加原 Excel 對照值
                    ex_vals = excel_ref.get(sym, {}).get(col_key)
                    if ex_vals:
                        cell["excel"] = ex_vals
                        if cell["status"] == "OK" and cell["coverage"] == "full":
                            p80 = parse_range_pair(ex_vals[0])
                            p15 = parse_range_pair(ex_vals[1])
                            p5 = parse_range_pair(ex_vals[2])
                            if p80 and p15 and p5 and p80[1] > 0 and p15[1] > 0 and p5[1] > 0:
                                b80, b15, b5 = cell["bands"]
                                e80 = abs(b80["hi"] - p80[1]) / p80[1] * 100.0
                                e15 = abs(b15["hi"] - p15[1]) / p15[1] * 100.0
                                e5 = abs(b5["hi"] - p5[1]) / p5[1] * 100.0
                                parity_diffs_80.append(e80)
                                parity_diffs_15.append(e15)
                                parity_diffs_5.append(e5)
                                parity_by_tf[tf]["n"] += 1
                                parity_by_tf[tf]["d80"].append(e80)
                                parity_by_tf[tf]["d15"].append(e15)
                                parity_by_tf[tf]["d5"].append(e5)
                            else:
                                parity_dirty_skipped += 1

                    sym_cells[col_key] = cell
            data[sym] = {
                "digits": digits_for(sym),
                "point": point_for(sym),
                "pip_size": pip_size_for(sym),
                "in_excel": sym in excel_ref,
                "cells": sym_cells,
            }
            if waves_dir:
                sym_wave_payload = {
                    "symbol": sym,
                    "pip_size": pip_size_for(sym),
                    "tfs": OrderedDict(),
                }
                for tf in TFS:
                    seen_t = set()
                    dedup = []
                    for b in tf_all_bars[tf]:
                        if b.time_label not in seen_t:
                            seen_t.add(b.time_label)
                            dedup.append(b)
                    dedup.sort(key=lambda b: b.time_label)
                    sym_wave_payload["tfs"][tf] = build_tf_raw_pivots(dedup, sym)
                wpath = os.path.join(waves_dir, f"{sym}.json")
                with open(wpath, "w", encoding="utf-8") as wf:
                    json.dump(sym_wave_payload, wf, ensure_ascii=False, separators=(",", ":"))
            print(f"[{idx_s:2d}/33] {sym} 完成", flush=True)

        def med(xs):
            return round(statistics.median(xs), 2) if xs else None

        parity_summary = {
            "excel_meta": excel_meta,
            "comparable_full_cells": len(parity_diffs_80),
            "dirty_excel_cells_skipped": parity_dirty_skipped,
            "median_abs_pct_diff_80_hi": med(parity_diffs_80),
            "median_abs_pct_diff_15_hi": med(parity_diffs_15),
            "median_abs_pct_diff_5_hi": med(parity_diffs_5),
            "by_tf": {
                tf: {
                    "n": parity_by_tf[tf]["n"],
                    "med_80_hi_pct": med(parity_by_tf[tf]["d80"]),
                    "med_15_hi_pct": med(parity_by_tf[tf]["d15"]),
                    "med_5_hi_pct": med(parity_by_tf[tf]["d5"]),
                }
                for tf in TFS
            },
        }

        return {
            "generated_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "source": {
                "terminal": terminal_name,
                "server": server_name,
                "method": "MetaTrader5 copy_rates_range (read-only)",
                "engine": "engine/zigzag.py (12/5/3) + engine/merge.py (35%, drop_next) + engine/buckets.py (80/15/5, count)",
                "pip_rule": "1 pip = 10 x point (FX5=0.0001, JPY3=0.01, XAU2=0.10, XAUJPY0=10)",
            },
            "symbols": SYMBOLS_33,
            "years": YEARS,
            "tfs": TFS,
            "coverage_summary": counts,
            "coverage_by_tf": tf_counts,
            "excel_parity": parity_summary,
            "data": data,
        }
    finally:
        mt5.shutdown()


def build_html(report: dict) -> str:
    symbols = report["symbols"]
    years = report["years"]
    tfs = report["tfs"]
    data = report["data"]
    cov = report["coverage_summary"]
    par = report["excel_parity"]
    src = report["source"]

    col_keys = [f"{y}_{tf}" for y in years for tf in tfs]

    # 計算每欄 80% 上限值嘅三分位熱度門檻（沿用原波幅表視覺熱度：綠=細、黃=中、紅=大）
    col_terciles = {}
    for ck in col_keys:
        vals = []
        for sym in symbols:
            cell = data[sym]["cells"].get(ck, {})
            if cell.get("status") == "OK":
                vals.append(cell["bands"][0]["hi"])
        if len(vals) >= 3:
            vals.sort()
            col_terciles[ck] = (vals[len(vals) // 3], vals[(2 * len(vals)) // 3])
        else:
            col_terciles[ck] = None

    def heat_cls(ck, hi_val):
        t = col_terciles.get(ck)
        if not t:
            return ""
        if hi_val <= t[0]:
            return " g"
        if hi_val <= t[1]:
            return " w"
        return " r"

    # 表頭兩層：年份分組＋週期
    yr_headers = "".join(
        f'<th colspan="{len(tfs)}" class="yr-hdr" data-yr="{y}">{y}</th>' for y in years
    )
    tf_headers = "".join(
        f'<th class="tf-hdr" data-yr="{y}" data-tf="{tf}">{y}({tf})</th>'
        for y in years for tf in tfs
    )

    # 99 行（33 隻 × 3 檔：80% / 15% / 5%，無任何「人名」欄）
    body_rows = []
    pct_meta = [("80%", "b80", 0), ("15%", "b15", 1), ("5%", "b5", 2)]
    for sym in symbols:
        srec = data[sym]
        badge = "" if srec.get("in_excel", True) else ' <span class="new-tag" title="原 Excel 未收錄，由 MT5 補齊">NEW</span>'
        for pct_label, row_cls, bi in pct_meta:
            extra_cls = f"{row_cls} grp-end" if bi == 2 else row_cls
            tds = [f'<td class="sym sticky-col">{sym} ({pct_label}){badge if bi == 0 else ""}</td>']
            for y in years:
                for tf in tfs:
                    ck = f"{y}_{tf}"
                    cell = srec["cells"].get(ck, {})
                    ex_list = cell.get("excel")
                    ex_str = ex_list[bi] if ex_list and len(ex_list) > bi and ex_list[bi] else None
                    if cell.get("status") == "OK":
                        b = cell["bands"][bi]
                        hc = heat_cls(ck, b["hi"]) if bi == 0 else ""
                        part_mark = '<span class="pt-mark" title="此格燭數未滿全年">*</span>' if (cell.get("coverage") == "partial" and bi == 0) else ""
                        ex_sub = f'<div class="ex-ref">Ex:{ex_str}</div>' if ex_str else ""
                        tds.append(
                            f'<td class="m cell-ok{hc}" data-sym="{sym}" data-ck="{ck}" data-yr="{y}" data-tf="{tf}">'
                            f'{b["range"]}{part_mark}{ex_sub}</td>'
                        )
                    else:
                        ex_sub = f'<div class="ex-ref">Ex:{ex_str}</div>' if ex_str else ""
                        tds.append(
                            f'<td class="m cell-na" data-sym="{sym}" data-ck="{ck}" data-yr="{y}" data-tf="{tf}">'
                            f'—{ex_sub}</td>'
                        )
            body_rows.append(f'<tr class="{extra_cls}" data-sym="{sym}">' + "".join(tds) + "</tr>")

    # 前端懶載入同目錄 volatility_table_mt5.json（避免 HTML 內聯重複 1MB JSON）
    tf_count = len(tfs)

    yr_btns = '<button class="pill active" data-fyr="ALL">全部年份</button>' + "".join(
        f'<button class="pill" data-fyr="{y}">{y}</button>' for y in years
    )
    tf_btns = '<button class="pill active" data-ftf="ALL">全部週期</button>' + "".join(
        f'<button class="pill" data-ftf="{tf}">{tf}</button>' for tf in tfs
    )
    sym_opts = "".join(
        f'<option value="{s}"{" selected" if s == "AUDCAD" else ""}>{s}</option>' for s in symbols
    )
    cmp_tf_opts = '<option value="ALL" selected>全部 6 個週期</option>' + "".join(
        f'<option value="{tf}">{tf}</option>' for tf in tfs
    )
    rk_yr_opts = '<option value="ALL_AVG">歷年平均（2020–2026）</option>' + "".join(
        f'<option value="{y}"{" selected" if y == 2026 else ""}>{y}</option>' for y in reversed(years)
    )
    rk_tf_opts = "".join(
        f'<option value="{tf}"{" selected" if tf == "H1" else ""}>{tf}</option>' for tf in tfs
    )

    tf_cov_rows = "".join(
        f"<tr><td>{tf}</td><td>{report['coverage_by_tf'][tf]['ok_full']}</td>"
        f"<td>{report['coverage_by_tf'][tf]['ok_partial']}</td>"
        f"<td>{report['coverage_by_tf'][tf]['na']}</td>"
        f"<td>{par['by_tf'][tf]['n']}</td>"
        f"<td>{par['by_tf'][tf]['med_80_hi_pct'] if par['by_tf'][tf]['med_80_hi_pct'] is not None else '—'}%</td>"
        f"<td>{par['by_tf'][tf]['med_15_hi_pct'] if par['by_tf'][tf]['med_15_hi_pct'] is not None else '—'}%</td>"
        f"<td>{par['by_tf'][tf]['med_5_hi_pct'] if par['by_tf'][tf]['med_5_hi_pct'] is not None else '—'}%</td></tr>"
        for tf in tfs
    )

    html = f"""<!DOCTYPE html>
<html lang="zh-Hant" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>波幅表重製版（MT5 引擎｜33 隻 × 2020–2026 × 6TF）</title>
<style>
:root{{--font-main:'Noto Sans TC','PingFang TC','Microsoft JhengHei',system-ui,sans-serif;--font-mono:'SF Mono',Consolas,monospace;--radius:8px}}
[data-theme="dark"]{{--bg:#0F1520;--bg-card:#161E2E;--bg-hover:#1C2638;--text:#E6EDF5;--text2:#A8B4C4;--primary:#5CA8FF;--accent:#38BDF8;--green:#22C55E;--red:#EF4444;--yellow:#EAB308;--border:#2A3650}}
[data-theme="light"]{{--bg:#F1F5F9;--bg-card:#FFFFFF;--bg-hover:#E2E8F0;--text:#1E293B;--text2:#64748B;--primary:#2563EB;--accent:#0EA5E9;--green:#16A34A;--red:#DC2626;--yellow:#CA8A04;--border:#CBD5E1}}
*{{box-sizing:border-box}}
body{{font-family:var(--font-main);background:var(--bg);color:var(--text);margin:0;padding:18px 20px;font-size:13px;line-height:1.5}}
h1{{font-size:1.35rem;margin:0 0 6px;color:var(--primary)}}
.sub{{color:var(--text2);font-size:0.84rem;margin:0 0 12px}}
.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin-bottom:14px}}
.card{{background:var(--bg-card);border:1px solid var(--border);border-radius:var(--radius);padding:10px 12px}}
.card .k{{font-size:0.75rem;color:var(--text2)}}
.card .v{{font-size:1.1rem;font-weight:700;color:var(--text);margin-top:2px}}
.controls{{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:10px;background:var(--bg-card);border:1px solid var(--border);border-radius:var(--radius);padding:10px 12px}}
.ctrl-grp{{display:flex;flex-wrap:wrap;gap:4px;align-items:center}}
.pill{{background:var(--bg);color:var(--text2);border:1px solid var(--border);border-radius:6px;padding:4px 9px;font-size:0.78rem;cursor:pointer}}
.pill.active{{background:var(--primary);color:#fff;border-color:var(--primary);font-weight:600}}
.search-in{{background:var(--bg);color:var(--text);border:1px solid var(--border);border-radius:6px;padding:4px 8px;font-size:0.8rem;width:130px}}
.chk-lbl{{display:inline-flex;align-items:center;gap:5px;font-size:0.8rem;color:var(--text);cursor:pointer;margin-left:6px}}
.legend{{display:flex;flex-wrap:wrap;gap:14px;font-size:0.78rem;color:var(--text2);margin-bottom:8px;align-items:center}}
.dot{{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:4px}}
.tw{{overflow-x:auto;-webkit-overflow-scrolling:touch;border:1px solid var(--border);border-radius:var(--radius);max-height:72vh}}
table.vt{{border-collapse:separate;border-spacing:0;width:max-content;min-width:100%;font-size:0.78rem}}
table.vt th{{background:var(--bg-card);color:var(--primary);padding:5px 7px;border-right:1px solid var(--border);border-bottom:1px solid var(--border);text-align:center;white-space:nowrap;position:sticky;top:0;z-index:2}}
table.vt tr.sub-hdr th{{top:27px;color:var(--text2);border-bottom:2px solid var(--primary);z-index:2}}
table.vt th.sticky-col{{left:0;z-index:4;border-right:2px solid var(--primary)}}
table.vt td{{padding:3px 6px;text-align:center;border-right:1px solid var(--border);border-bottom:1px solid var(--border);white-space:nowrap}}
table.vt td.sticky-col{{position:sticky;left:0;background:var(--bg-card);text-align:left;font-weight:600;z-index:1;border-right:2px solid var(--primary);font-family:var(--font-mono)}}
table.vt tr.b15 td.sticky-col,table.vt tr.b5 td.sticky-col{{color:var(--text2);font-weight:400}}
table.vt tr.grp-end td{{border-bottom:2px solid var(--primary)}}
table.vt td.cell-ok{{cursor:pointer}}
table.vt td.cell-ok:hover{{background:var(--bg-hover);outline:1px solid var(--accent)}}
table.vt td.cell-na{{color:var(--text2);opacity:0.45;cursor:pointer}}
.m{{font-family:var(--font-mono)}}
.g{{color:var(--green)}}.w{{color:var(--yellow)}}.r{{color:var(--red)}}
.pt-mark{{color:var(--yellow);font-weight:700;margin-left:2px}}
.new-tag{{background:var(--accent);color:#0f1520;font-size:0.65rem;padding:0 4px;border-radius:3px;font-weight:700;vertical-align:middle}}
.ex-ref{{display:none;font-size:0.68rem;color:var(--text2);opacity:0.85}}
body.show-excel .ex-ref{{display:block}}
.hidden-col{{display:none !important}}
.hidden-row{{display:none !important}}
.detail-box{{margin-top:14px;background:var(--bg-card);border:1px solid var(--primary);border-radius:var(--radius);padding:12px 16px}}
.detail-box h3{{margin:0 0 8px;color:var(--primary);font-size:0.98rem}}
table.mini{{border-collapse:collapse;width:100%;font-size:0.8rem;margin-top:8px}}
table.mini th,table.mini td{{border:1px solid var(--border);padding:5px 8px;text-align:right;white-space:nowrap}}
table.mini th{{background:var(--bg);color:var(--text2);text-align:center}}
table.mini td:first-child{{text-align:left;font-weight:600}}
.note{{margin-top:14px;background:var(--bg-card);border-left:3px solid var(--primary);padding:10px 14px;font-size:0.82rem;color:var(--text2);line-height:1.7}}
.note a{{color:var(--primary)}}
.cmp-box{{margin-bottom:14px;background:var(--bg-card);border:1px solid var(--accent);border-radius:var(--radius);padding:12px 16px}}
.cmp-box h2{{margin:0 0 8px;color:var(--accent);font-size:1.02rem}}
.cmp-bar{{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:10px}}
.cmp-bar label{{font-size:0.78rem;color:var(--text2);display:inline-flex;align-items:center;gap:4px}}
.cmp-in{{background:var(--bg);color:var(--text);border:1px solid var(--border);border-radius:6px;padding:4px 7px;font-size:0.8rem}}
.cmp-btn{{background:var(--primary);color:#fff;border:none;border-radius:6px;padding:5px 11px;font-size:0.8rem;font-weight:600;cursor:pointer}}
.cmp-btn.sec{{background:var(--bg);color:var(--text);border:1px solid var(--border);font-weight:400}}
.cmp-btn:hover{{opacity:0.9}}
.delta-up{{color:var(--red);font-weight:600}}
.delta-dn{{color:var(--green);font-weight:600}}
.delta-eq{{color:var(--text2)}}
.cmp-meta{{font-size:0.76rem;color:var(--text2);margin-top:8px;line-height:1.6}}
.rk-box{{margin-bottom:14px;background:var(--bg-card);border:1px solid var(--yellow);border-radius:var(--radius);padding:12px 16px}}
.rk-box h2{{margin:0 0 8px;color:var(--yellow);font-size:1.02rem}}
.rk-grid{{display:grid;grid-template-columns:1.55fr 1fr;gap:14px;align-items:start}}
@media(max-width:980px){{.rk-grid{{grid-template-columns:1fr}}}}
.rk-panel{{background:var(--bg);border:1px solid var(--border);border-radius:var(--radius);padding:10px 12px}}
.rk-panel h3{{margin:0 0 8px;font-size:0.9rem;color:var(--primary);display:flex;justify-content:space-between;align-items:center}}
.rk-panel.gold-panel{{border-color:var(--yellow)}}
.rk-panel.gold-panel h3{{color:var(--yellow)}}
.rk-scroll{{max-height:360px;overflow-y:auto;overflow-x:auto}}
.rk-bar-wrap{{display:inline-flex;align-items:center;gap:6px;min-width:110px;justify-content:flex-end}}
.rk-bar{{display:inline-block;height:7px;border-radius:4px;background:var(--primary);min-width:3px}}
.rk-bar.gold{{background:var(--yellow)}}
.rk-badge{{display:inline-block;min-width:22px;text-align:center;font-weight:700;font-size:0.74rem;padding:1px 4px;border-radius:4px}}
.rk-1{{background:#f59e0b;color:#0f1520}}
.rk-2{{background:#94a3b8;color:#0f1520}}
.rk-3{{background:#b45309;color:#fff}}
</style>
</head>
<body>
<h1>📊 波幅表重製版（MT5 引擎｜33 隻 × 2020–2026 × 6TF）</h1>
<p class="sub">卡 #113｜模擬原 Excel 波幅表格式（<strong>已依老闆指示移除人名欄</strong>）｜單位：pips｜點擊任何格可查看完整 Martingale Scanner Scan Summary（Total／Average／Longest／Shortest）及原 Excel 對照</p>

<div class="cards">
  <div class="card"><div class="k">數據來源（純唯讀）</div><div class="v">{src['server']}</div></div>
  <div class="card"><div class="k">演算法參數</div><div class="v">ZZ 12/5/3 · Merge 35%</div></div>
  <div class="card"><div class="k">總格數覆蓋（33×7×6）</div><div class="v">{cov['ok_full']} 完整 / {cov['ok_partial']} 部分 / {cov['na']} 缺料</div></div>
  <div class="card"><div class="k">與原 Excel 80% 上界中位差</div><div class="v">{par['median_abs_pct_diff_80_hi'] if par['median_abs_pct_diff_80_hi'] is not None else '—'}%（{par['comparable_full_cells']} 格）</div></div>
  <div class="card"><div class="k">生成時間（UTC）</div><div class="v">{report['generated_at']}</div></div>
</div>

<div class="cmp-box" id="cmpBox">
  <h2>⚖️ 指定時段波幅對比（時段 A vs 時段 B）</h2>
  <div class="cmp-bar">
    <label>商品 <select id="cmpSym" class="cmp-in">{sym_opts}</select></label>
    <label>週期 <select id="cmpTf" class="cmp-in">{cmp_tf_opts}</select></label>
    <label>時段 A <input id="cmpA1" class="cmp-in" type="date" value="2025-06-01"> 至 <input id="cmpA2" class="cmp-in" type="date" value="2025-08-30"></label>
    <label>時段 B <input id="cmpB1" class="cmp-in" type="date" value="2026-06-01"> 至 <input id="cmpB2" class="cmp-in" type="date" value="2026-08-30"></label>
    <button class="cmp-btn sec" id="btnNextYr" type="button">B＝A 同期下一年</button>
    <button class="cmp-btn sec" id="btnPrevYr" type="button">B＝A 同期上一年</button>
    <button class="cmp-btn" id="btnRunCmp" type="button">立即對比</button>
  </div>
  <div id="cmpResult" style="color:var(--text2);font-size:0.82rem">正在載入預設對比（AUDCAD：2025-06-01～2025-08-30 vs 2026-06-01～2026-08-30）...</div>
</div>

<div class="rk-box" id="rkBox">
  <h2>🏆 Volatility Ranking（波幅排名｜外匯 28 隻 vs 黃金 5 隻獨立分組）</h2>
  <div class="cmp-bar">
    <label>年份 <select id="rkYr" class="cmp-in">{rk_yr_opts}</select></label>
    <label>週期 <select id="rkTf" class="cmp-in">{rk_tf_opts}</select></label>
    <label>排序依據 <select id="rkMetric" class="cmp-in">
      <option value="hi80" selected>80% 上限（pips）</option>
      <option value="hi15">15% 上限（pips）</option>
      <option value="hi5">5% 上限（pips）</option>
      <option value="avg80">80% 平均幅（pips）</option>
    </select></label>
    <label>順序 <select id="rkDir" class="cmp-in">
      <option value="desc" selected>大 → 小（最波動排頭）</option>
      <option value="asc">小 → 大（最平穩排頭）</option>
    </select></label>
  </div>
  <div class="rk-grid">
    <div class="rk-panel">
      <h3><span>💱 外匯貨幣對排名（28 隻 FX）</span><span id="rkFxMeta" style="font-size:0.74rem;color:var(--text2);font-weight:400"></span></h3>
      <div class="rk-scroll" id="rkFxWrap">載入中...</div>
    </div>
    <div class="rk-panel gold-panel">
      <h3><span>🥇 黃金商品獨立排名（5 隻 XAU）</span><span id="rkXauMeta" style="font-size:0.74rem;color:var(--text2);font-weight:400"></span></h3>
      <div class="rk-scroll" id="rkXauWrap">載入中...</div>
    </div>
  </div>
</div>

<div class="controls">
  <div class="ctrl-grp" id="yrBtns">{yr_btns}</div>
  <div class="ctrl-grp" id="tfBtns">{tf_btns}</div>
  <input id="symSearch" class="search-in" type="text" placeholder="篩選貨幣（如 EUR）">
  <label class="chk-lbl"><input id="chkExcel" type="checkbox"> 顯示原 Excel 對照（Ex:）</label>
</div>

<div class="legend">
  <span><span class="dot" style="background:var(--green)"></span>該欄細波幅（80% 檔）</span>
  <span><span class="dot" style="background:var(--yellow)"></span>中等</span>
  <span><span class="dot" style="background:var(--red)"></span>大波幅</span>
  <span class="m">三行一組：80% (Normal) → 15% (Medium) → 5% (Crazy)</span>
  <span><span class="pt-mark">*</span>＝該年燭數未滿全年（部分覆蓋）｜<code>—</code>＝MT5 10 萬燭上限或品種未上市，如實標空</span>
</div>

<div class="tw">
<table class="vt" id="vtTable">
  <thead>
    <tr><th rowspan="2" class="sticky-col">CCY</th>{yr_headers}</tr>
    <tr class="sub-hdr">{tf_headers}</tr>
  </thead>
  <tbody>
    {''.join(body_rows)}
  </tbody>
</table>
</div>

<div class="detail-box" id="detailBox">
  <h3>🔍 格位 Scan Summary 詳情（請點擊上方表格任何一格查看）</h3>
  <div id="detailContent" style="color:var(--text2)">點擊任意「貨幣 × 年份(週期)」格位，即可顯示 Normal（80%）／Medium（15%）／Crazy（5%）嘅段數、Total、Average、Longest、Shortest（同時列出 Bars 與 pips），以及原 Excel 數值對照。</div>
</div>

<div class="detail-box">
  <h3>📈 各週期覆蓋率與原 Excel（Volatility TableR1.xlsx）逐格誤差摘要</h3>
  <div class="tw" style="max-height:none">
    <table class="mini">
      <thead><tr><th>週期</th><th>完整年份格</th><th>部分年份格</th><th>缺料格（N/A）</th><th>可對照完整格數</th><th>80%上界中位差</th><th>15%上界中位差</th><th>5%上界中位差</th></tr></thead>
      <tbody>{tf_cov_rows}</tbody>
    </table>
  </div>
</div>

<div class="note">
  <b>料源與演算法聲明（如實記錄，絕不造數）</b><br>
  · 數據來源：本機 <code>{src['terminal']}</code>（伺服器 <code>{src['server']}</code>）純唯讀 <code>copy_rates_range</code>，涵蓋 33 隻商品 × 2020–2026 日曆年 × 6 個週期（M5／M15／M30／H1／H4／D1）。<br>
  · 演算法：<code>engine/zigzag.py</code>（Depth 12／Deviation 5 points／Backstep 3）→ <code>engine/merge.py</code>（Merge Percentage 35%, <code>drop_next</code>）→ <code>engine/buckets.py</code>（按段數排序切分 80%／15%／5%，顯示邊界取 <code>floor</code>）。<br>
  · 點值換算：{src['pip_rule']}。<br>
  · 缺料說明：MT5 終端預設「圖表最大柱數」為 100,000 燭，故 M5 覆蓋約 2025 中至 2026 全年、M15 覆蓋約 2022 尾至 2026 全年，而 M30／H1／H4／D1 全覆蓋 2020–2026（部分黃金交叉如 XAUGBP 視 Broker 上市年份）。所有不足門檻格位一律如實標 <code>—</code>。若將 MT5 圖表最大柱數調至 Unlimited 後重跑 <code>scripts/build_volatility_table_mt5.py</code>，即可自動補齊更早 M5／M15 年份。<br>
  · 數據 JSON：<a href="volatility_table_mt5.json"><code>volatility_table_mt5.json</code></a>（已省略人名欄，含全部 33 隻商品之 Scan Summary 與原 Excel 對照值）。
</div>

<script>
const TF_COUNT = {tf_count};
let VT = null;
let vtLoading = null;
function loadVT() {{
  if (VT) return Promise.resolve(VT);
  if (!vtLoading) {{
    vtLoading = fetch('volatility_table_mt5.json')
      .then(r => {{ if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); }})
      .then(j => {{ VT = j; return j; }});
  }}
  return vtLoading;
}}
let curYr = 'ALL', curTf = 'ALL', curQ = '';

function applyFilters() {{
  document.querySelectorAll('.yr-hdr').forEach(th => {{
    const y = th.dataset.yr;
    const vis = (curYr === 'ALL' || curYr === y);
    th.classList.toggle('hidden-col', !vis);
    th.colSpan = (curTf === 'ALL') ? TF_COUNT : 1;
  }});
  document.querySelectorAll('.tf-hdr, table.vt td[data-ck]').forEach(el => {{
    const okY = (curYr === 'ALL' || el.dataset.yr === curYr);
    const okT = (curTf === 'ALL' || el.dataset.tf === curTf);
    el.classList.toggle('hidden-col', !(okY && okT));
  }});
  const q = curQ.trim().toUpperCase();
  document.querySelectorAll('table.vt tbody tr').forEach(tr => {{
    const okS = !q || tr.dataset.sym.includes(q);
    tr.classList.toggle('hidden-row', !okS);
  }});
}}

document.getElementById('yrBtns').addEventListener('click', e => {{
  const b = e.target.closest('button[data-fyr]');
  if (!b) return;
  curYr = b.dataset.fyr;
  document.querySelectorAll('#yrBtns .pill').forEach(x => x.classList.toggle('active', x === b));
  applyFilters();
}});
document.getElementById('tfBtns').addEventListener('click', e => {{
  const b = e.target.closest('button[data-ftf]');
  if (!b) return;
  curTf = b.dataset.ftf;
  document.querySelectorAll('#tfBtns .pill').forEach(x => x.classList.toggle('active', x === b));
  applyFilters();
}});
document.getElementById('symSearch').addEventListener('input', e => {{
  curQ = e.target.value;
  applyFilters();
}});
document.getElementById('chkExcel').addEventListener('change', e => {{
  document.body.classList.toggle('show-excel', e.target.checked);
}});

document.getElementById('vtTable').addEventListener('click', e => {{
  const td = e.target.closest('td[data-ck]');
  if (!td) return;
  const sym = td.dataset.sym, ck = td.dataset.ck;
  const [yr, tf] = ck.split('_');
  const box = document.getElementById('detailContent');
  box.textContent = '載入 ' + sym + ' ' + yr + '(' + tf + ') Scan Summary 中...';
  loadVT().then(vt => {{
    const srec = vt.data[sym], cell = srec.cells[ck];
    if (!cell || cell.status !== 'OK') {{
      const ex = (cell && cell.excel) ? ('｜原 Excel：80%=' + (cell.excel[0]||'—') + ' / 15%=' + (cell.excel[1]||'—') + ' / 5%=' + (cell.excel[2]||'—')) : '';
      box.innerHTML = '<b>' + sym + ' ' + yr + '(' + tf + ')</b>：無有效計算結果（' + (cell ? cell.reason : '缺料') + '）' + ex;
      return;
    }}
    let rows = '';
    cell.bands.forEach((b, i) => {{
      const exv = (cell.excel && cell.excel[i]) ? cell.excel[i] : '—';
      rows += '<tr><td>' + b.label + ' (' + ['80%','15%','5%'][i] + ')</td>'
        + '<td class="m">' + b.range + '</td>'
        + '<td class="m">' + exv + '</td>'
        + '<td>' + b.count + '</td>'
        + '<td>' + b.total_bars + ' / ' + b.total_pips + '</td>'
        + '<td>' + b.avg_bars + ' / ' + b.avg_pips + '</td>'
        + '<td>' + b.longest_bars + ' / ' + b.longest_pips + '</td>'
        + '<td>' + b.shortest_bars + ' / ' + b.shortest_pips + '</td></tr>';
    }});
    box.innerHTML = '<div><b>' + sym + ' ' + yr + '(' + tf + ')</b>｜燭數：<b>' + cell.bars + '</b>（' + cell.first_date + ' → ' + cell.last_date + '，' + (cell.coverage === 'full' ? '完整年份' : '部分覆蓋') + '）｜波段數：原 ' + cell.raw_swings + ' → Merge 35% 後 <b>' + cell.merged_swings + '</b>｜1 pip = ' + srec.pip_size + '</div>'
      + '<div class="tw" style="max-height:none;margin-top:8px"><table class="mini"><thead><tr><th>級別</th><th>MT5 計算區間 (pips)</th><th>原 Excel</th><th>段數</th><th>Total (Bars / pips)</th><th>Average (Bars / pips)</th><th>Longest (Bars / pips)</th><th>Shortest (Bars / pips)</th></tr></thead><tbody>' + rows + '</tbody></table></div>';
  }}).catch(err => {{
    box.textContent = '無法載入 volatility_table_mt5.json（' + err.message + '）；請經由 HTTP／GitHub Pages 開啟頁面。';
  }});
}});

// === 指定時段波幅對比引擎（與 engine/buckets.py 100% 同口徑）===
const WAVE_CACHE = {{}};
const ALL_TFS = {json.dumps(tfs)};

function loadWaves(sym) {{
  if (WAVE_CACHE[sym]) return Promise.resolve(WAVE_CACHE[sym]);
  return fetch('waves/' + sym + '.json')
    .then(r => {{ if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); }})
    .then(j => {{ WAVE_CACHE[sym] = j; return j; }});
}}

function dateToYmd(str) {{
  return str ? parseInt(str.replace(/-/g, ''), 10) : 0;
}}

function shiftYear(str, delta) {{
  if (!str || str.length < 10) return str;
  const y = parseInt(str.slice(0, 4), 10) + delta;
  const md = str.slice(4);
  if (md === '-02-29' && !((y % 4 === 0 && y % 100 !== 0) || (y % 400 === 0))) {{
    return y + '-02-28';
  }}
  return y + md;
}}

function mergePivotsDropNext(pivs, pct) {{
  if (pivs.length < 3) return pivs.slice();
  const ratio = pct / 100.0;
  let chain = pivs.slice();
  for (let it = 0; it < 50; it++) {{
    const out = [chain[0]];
    let k = 1, dropped = false;
    while (k < chain.length - 1) {{
      const leg = Math.abs(chain[k][2] - out[out.length - 1][2]);
      const retrace = Math.abs(chain[k + 1][2] - chain[k][2]);
      if (leg > 0 && retrace < ratio * leg) {{
        k += 2;
        dropped = true;
        continue;
      }}
      out.push(chain[k]);
      k += 1;
    }}
    while (k < chain.length) {{ out.push(chain[k]); k += 1; }}
    chain = out;
    if (!dropped) break;
  }}
  return chain;
}}

function computePeriodBuckets(tfData, pipSize, d1, d2) {{
  if (!tfData || !tfData.p || tfData.p.length < 2) {{
    return {{ ok: false, n: 0, reason: '無歷史料' }};
  }}
  const subPiv = tfData.p.filter(x => x[0] >= d1 && x[0] <= d2);
  if (subPiv.length < 4) {{
    const sp = tfData.span ? ('可用範圍 ' + tfData.span[0] + '→' + tfData.span[1]) : '無歷史料';
    return {{ ok: false, n: Math.max(0, subPiv.length - 1), reason: '轉折點不足（僅 ' + subPiv.length + ' 點；' + sp + '）' }};
  }}
  let rawMin = Infinity;
  for (let i = 0; i < subPiv.length - 1; i++) {{
    const a = Math.round((Math.abs(subPiv[i + 1][2] - subPiv[i][2]) / pipSize) * 100) / 100;
    if (a < rawMin) rawMin = a;
  }}
  const mPiv = mergePivotsDropNext(subPiv, 35.0);
  const n = mPiv.length - 1;
  if (n < 3) {{
    const sp = tfData.span ? ('可用範圍 ' + tfData.span[0] + '→' + tfData.span[1]) : '無歷史料';
    return {{ ok: false, n: n, reason: 'Merge 35% 後僅 ' + n + ' 段 < 3（' + sp + '）' }};
  }}
  const amps = [], brs = [];
  for (let i = 0; i < n; i++) {{
    amps.push(Math.round((Math.abs(mPiv[i + 1][2] - mPiv[i][2]) / pipSize) * 100) / 100);
    brs.push(mPiv[i + 1][1] - mPiv[i][1]);
  }}
  const s = amps.slice().sort((a, b) => a - b);
  const c0 = Math.floor((n * 80 + 50) / 100);
  const c1 = Math.floor((n * 15 + 50) / 100);
  const bound0 = c0 > 0 ? s[Math.min(c0, n) - 1] : -Infinity;
  const bound1 = (c0 + c1) > 0 ? s[Math.min(c0 + c1, n) - 1] : Infinity;

  const rb = [
    Math.floor(rawMin < Infinity ? rawMin : s[0]),
    Math.floor(s[Math.min(c0, n - 1)]),
    Math.floor(s[Math.min(c0 + c1 - 1, n - 1)]),
    Math.floor(s[n - 1]),
  ];

  const members = [[], [], []];
  for (let i = 0; i < n; i++) {{
    const a = amps[i];
    if (a <= bound0) members[0].push(i);
    else if (a <= bound1) members[1].push(i);
    else members[2].push(i);
  }}
  const labels = ['Normal (80%)', 'Medium (15%)', 'Crazy (5%)'];
  const bands = members.map((idxs, bi) => {{
    if (!idxs.length) {{
      return {{ label: labels[bi], lo: rb[bi], hi: rb[bi + 1], range: rb[bi] + '-' + rb[bi + 1], count: 0, avgPips: 0, avgBars: 0, longBars: 0, longPips: 0 }};
    }}
    let sumP = 0, sumB = 0, iLong = idxs[0];
    for (let k = 0; k < idxs.length; k++) {{
      const idx = idxs[k];
      sumP += amps[idx];
      sumB += brs[idx];
      if (brs[idx] > brs[iLong]) iLong = idx;
    }}
    return {{
      label: labels[bi],
      lo: rb[bi],
      hi: rb[bi + 1],
      range: rb[bi] + '-' + rb[bi + 1],
      count: idxs.length,
      avgPips: Math.round((sumP / idxs.length) * 10) / 10,
      avgBars: Math.round((sumB / idxs.length) * 10) / 10,
      longBars: brs[iLong],
      longPips: Math.round(amps[iLong] * 10) / 10,
    }};
  }});
  return {{ ok: true, n: n, rawN: subPiv.length - 1, span: tfData.span, bands: bands }};
}}

function fmtDelta(a, b) {{
  const diff = b - a;
  const pct = a > 0 ? Math.round((diff / a) * 1000) / 10 : null;
  const sign = diff > 0 ? '+' : '';
  const cls = diff > 0 ? 'delta-up' : (diff < 0 ? 'delta-dn' : 'delta-eq');
  const pctStr = pct === null ? '' : ' (' + (pct > 0 ? '+' : '') + pct.toFixed(1) + '%)';
  return '<span class="' + cls + '">' + sign + diff + 'p' + pctStr + '</span>';
}}

function runPeriodCompare() {{
  const sym = document.getElementById('cmpSym').value;
  const tfSel = document.getElementById('cmpTf').value;
  const a1s = document.getElementById('cmpA1').value, a2s = document.getElementById('cmpA2').value;
  const b1s = document.getElementById('cmpB1').value, b2s = document.getElementById('cmpB2').value;
  const out = document.getElementById('cmpResult');
  const a1 = dateToYmd(a1s), a2 = dateToYmd(a2s), b1 = dateToYmd(b1s), b2 = dateToYmd(b2s);
  if (!a1 || !a2 || !b1 || !b2 || a1 > a2 || b1 > b2) {{
    out.innerHTML = '<span class="delta-up">日期格式無效或起始日期大於結束日期，請檢查輸入。</span>';
    return;
  }}
  out.textContent = '載入 ' + sym + ' 連續波段數據中...';
  loadWaves(sym).then(wobj => {{
    const targetTfs = tfSel === 'ALL' ? ALL_TFS : [tfSel];
    let rows = '';
    const notes = [];
    targetTfs.forEach(tf => {{
      const tfData = wobj.tfs[tf];
      const resA = computePeriodBuckets(tfData, wobj.pip_size, a1, a2);
      const resB = computePeriodBuckets(tfData, wobj.pip_size, b1, b2);
      const spTxt = (tfData && tfData.span) ? (tfData.span[0] + '→' + tfData.span[1]) : '無';
      notes.push(tf + ' 可用範圍：' + spTxt + '（A ' + (resA.n || 0) + ' 段 / B ' + (resB.n || 0) + ' 段）');
      if (!resA.ok && !resB.ok) {{
        rows += '<tr><td><b>' + tf + '</b></td><td colspan="8" style="text-align:left;color:var(--text2)">時段 A：' + resA.reason + '｜時段 B：' + resB.reason + '</td></tr>';
        return;
      }}
      for (let bi = 0; bi < 3; bi++) {{
        const ba = resA.ok ? resA.bands[bi] : null;
        const bb = resB.ok ? resB.bands[bi] : null;
        const tfCell = bi === 0 ? '<td rowspan="3" style="text-align:center;font-weight:700;color:var(--primary)">' + tf + '</td>' : '';
        const lbl = ['Normal (80%)', 'Medium (15%)', 'Crazy (5%)'][bi];
        const rA = ba ? ba.range : '<span style="color:var(--text2)">N/A</span>';
        const rB = bb ? bb.range : '<span style="color:var(--text2)">N/A</span>';
        const dHi = (ba && bb) ? fmtDelta(ba.hi, bb.hi) : '—';
        const cnt = (ba ? ba.count : '—') + ' vs ' + (bb ? bb.count : '—');
        const avgP = (ba ? ba.avgPips : '—') + ' vs ' + (bb ? bb.avgPips : '—');
        const avgB = (ba ? ba.avgBars : '—') + ' vs ' + (bb ? bb.avgBars : '—');
        const lng = (ba ? (ba.longBars + 'b/' + ba.longPips + 'p') : '—') + ' vs ' + (bb ? (bb.longBars + 'b/' + bb.longPips + 'p') : '—');
        const rowStyle = bi === 2 ? ' style="border-bottom:2px solid var(--primary)"' : '';
        rows += '<tr' + rowStyle + '>' + tfCell + '<td style="text-align:left">' + lbl + '</td>'
          + '<td class="m">' + rA + '</td><td class="m">' + rB + '</td>'
          + '<td class="m">' + dHi + '</td>'
          + '<td>' + cnt + '</td><td>' + avgP + '</td><td>' + avgB + '</td><td class="m">' + lng + '</td></tr>';
      }}
    }});
    out.innerHTML = '<div style="margin-bottom:6px"><b>' + sym + '</b>｜時段 A：<code>' + a1s + ' → ' + a2s + '</code> vs 時段 B：<code>' + b1s + ' → ' + b2s + '</code>（上限變化：紅色＝B 較 A 放大、綠色＝B 較 A 收窄）</div>'
      + '<div class="tw" style="max-height:none"><table class="mini"><thead><tr><th>週期</th><th>級別</th><th>時段 A (pips)</th><th>時段 B (pips)</th><th>上限變化 (B−A)</th><th>段數 (A vs B)</th><th>平均幅 pips (A vs B)</th><th>平均燭數 (A vs B)</th><th>最長段 (A vs B)</th></tr></thead><tbody>' + rows + '</tbody></table></div>'
      + '<div class="cmp-meta">' + notes.join(' ｜ ') + '</div>';
  }}).catch(err => {{
    out.textContent = '無法載入 waves/' + sym + '.json（' + err.message + '）；請經由 HTTP／GitHub Pages 開啟頁面。';
  }});
}}

document.getElementById('btnRunCmp').addEventListener('click', runPeriodCompare);
['cmpSym','cmpTf','cmpA1','cmpA2','cmpB1','cmpB2'].forEach(id => {{
  document.getElementById(id).addEventListener('change', runPeriodCompare);
}});
document.getElementById('btnNextYr').addEventListener('click', () => {{
  document.getElementById('cmpB1').value = shiftYear(document.getElementById('cmpA1').value, 1);
  document.getElementById('cmpB2').value = shiftYear(document.getElementById('cmpA2').value, 1);
  runPeriodCompare();
}});
document.getElementById('btnPrevYr').addEventListener('click', () => {{
  document.getElementById('cmpB1').value = shiftYear(document.getElementById('cmpA1').value, -1);
  document.getElementById('cmpB2').value = shiftYear(document.getElementById('cmpA2').value, -1);
  runPeriodCompare();
}});
runPeriodCompare();

// === Volatility Ranking 引擎（外匯 28 隻 vs 黃金 5 隻獨立分組）===
function buildGroupRanking(vt, syms, yr, tf, metric, dir) {{
  const rows = [];
  syms.forEach(sym => {{
    const cells = vt.data[sym].cells;
    if (yr === 'ALL_AVG') {{
      const okCells = vt.years.map(y => cells[y + '_' + tf]).filter(c => c && c.status === 'OK');
      if (!okCells.length) {{
        rows.push({{ sym: sym, ok: false, val: null }});
        return;
      }}
      const avg = fn => Math.round(okCells.reduce((s, c) => s + fn(c), 0) / okCells.length);
      const avg1 = fn => Math.round((okCells.reduce((s, c) => s + fn(c), 0) / okCells.length) * 10) / 10;
      const hi80 = avg(c => c.bands[0].hi), hi15 = avg(c => c.bands[1].hi), hi5 = avg(c => c.bands[2].hi);
      const lo80 = avg(c => c.bands[0].lo), avg80 = avg1(c => c.bands[0].avg_pips);
      const valMap = {{ hi80: hi80, hi15: hi15, hi5: hi5, avg80: avg80 }};
      rows.push({{
        sym: sym, ok: true, val: valMap[metric],
        r80: lo80 + '-' + hi80, r15: hi80 + '-' + hi15, r5: hi15 + '-' + hi5,
        avg80: avg80, info: okCells.length + ' 年均'
      }});
    }} else {{
      const c = cells[yr + '_' + tf];
      if (!c || c.status !== 'OK') {{
        rows.push({{ sym: sym, ok: false, val: null }});
        return;
      }}
      const b0 = c.bands[0], b1 = c.bands[1], b2 = c.bands[2];
      const valMap = {{ hi80: b0.hi, hi15: b1.hi, hi5: b2.hi, avg80: b0.avg_pips }};
      rows.push({{
        sym: sym, ok: true, val: valMap[metric],
        r80: b0.range, r15: b1.range, r5: b2.range,
        avg80: b0.avg_pips, info: c.merged_swings + ' 段' + (c.coverage === 'partial' ? '*' : '')
      }});
    }}
  }});
  const okRows = rows.filter(r => r.ok).sort((a, b) => dir === 'desc' ? (b.val - a.val) : (a.val - b.val));
  const naRows = rows.filter(r => !r.ok);
  const maxVal = okRows.length ? Math.max.apply(null, okRows.map(r => r.val)) : 1;
  return {{ okRows: okRows, naRows: naRows, maxVal: maxVal || 1 }};
}}

function renderRankingTable(res, isGold) {{
  const barCls = isGold ? 'rk-bar gold' : 'rk-bar';
  let body = '';
  res.okRows.forEach((r, i) => {{
    const rank = i + 1;
    const bCls = rank <= 3 ? ('rk-badge rk-' + rank) : 'rk-badge';
    const wPct = Math.max(4, Math.round((r.val / res.maxVal) * 76));
    body += '<tr><td style="text-align:center"><span class="' + bCls + '">' + rank + '</span></td>'
      + '<td class="m" style="text-align:left;font-weight:600">' + r.sym + '</td>'
      + '<td class="m"><span class="rk-bar-wrap"><b>' + r.val + 'p</b><span class="' + barCls + '" style="width:' + wPct + 'px"></span></span></td>'
      + '<td class="m">' + r.r80 + '</td><td class="m">' + r.r15 + '</td><td class="m">' + r.r5 + '</td>'
      + '<td class="m">' + r.avg80 + 'p</td><td style="color:var(--text2)">' + r.info + '</td></tr>';
  }});
  res.naRows.forEach(r => {{
    body += '<tr style="opacity:0.45"><td style="text-align:center">—</td><td class="m" style="text-align:left">' + r.sym + '</td><td colspan="6" style="text-align:center">無足夠歷史料</td></tr>';
  }});
  return '<table class="mini"><thead><tr><th>#</th><th>商品</th><th>排序值</th><th>80% (pips)</th><th>15% (pips)</th><th>5% (pips)</th><th>80%均幅</th><th>樣本</th></tr></thead><tbody>' + body + '</tbody></table>';
}}

function runVolatilityRanking() {{
  const yr = document.getElementById('rkYr').value;
  const tf = document.getElementById('rkTf').value;
  const metric = document.getElementById('rkMetric').value;
  const dir = document.getElementById('rkDir').value;
  loadVT().then(vt => {{
    const fxSyms = vt.symbols.filter(s => !s.startsWith('XAU'));
    const xauSyms = vt.symbols.filter(s => s.startsWith('XAU'));
    const fxRes = buildGroupRanking(vt, fxSyms, yr, tf, metric, dir);
    const xauRes = buildGroupRanking(vt, xauSyms, yr, tf, metric, dir);
    document.getElementById('rkFxMeta').textContent = (yr === 'ALL_AVG' ? '2020–2026 平均' : yr) + ' ' + tf + '｜' + fxRes.okRows.length + '/' + fxSyms.length + ' 隻有效';
    document.getElementById('rkXauMeta').textContent = (yr === 'ALL_AVG' ? '2020–2026 平均' : yr) + ' ' + tf + '｜' + xauRes.okRows.length + '/' + xauSyms.length + ' 隻有效';
    document.getElementById('rkFxWrap').innerHTML = renderRankingTable(fxRes, false);
    document.getElementById('rkXauWrap').innerHTML = renderRankingTable(xauRes, true);
  }}).catch(err => {{
    document.getElementById('rkFxWrap').textContent = '無法載入數據（' + err.message + '）';
    document.getElementById('rkXauWrap').textContent = '無法載入數據（' + err.message + '）';
  }});
}}

['rkYr','rkTf','rkMetric','rkDir'].forEach(id => {{
  document.getElementById(id).addEventListener('change', runVolatilityRanking);
}});
runVolatilityRanking();
</script>
<script src="../sidebar.js"></script>
</body>
</html>
"""
    return ensure_responsive(html)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--excel", default="", help="原 Volatility TableR1.xlsx 路徑（可選，用於對照）")
    ap.add_argument("--from-json", default="", help="從既有 JSON 重建 HTML（免連 MT5）")
    ap.add_argument("--waves-only", action="store_true", help="僅從 MT5 重匯 33 隻 waves/<SYM>.json 並重建 HTML")
    args = ap.parse_args()

    outdir = os.path.join(REPO, "docs", "volatility_table")
    waves_dir = os.path.join(outdir, "waves")
    os.makedirs(outdir, exist_ok=True)
    jpath = os.path.join(outdir, "volatility_table_mt5.json")
    hpath = os.path.join(outdir, "index.html")

    if args.waves_only:
        export_waves_from_mt5(waves_dir)
        with open(jpath, encoding="utf-8") as f:
            report = json.load(f)
    elif args.from_json:
        with open(args.from_json, encoding="utf-8") as f:
            report = json.load(f)
    else:
        report = compute_from_mt5(args.excel, waves_dir=waves_dir)
        with open(jpath, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, separators=(",", ":"))
        print(f"JSON 已寫 {jpath} ({os.path.getsize(jpath)} bytes)", flush=True)

    html = build_html(report)
    with open(hpath, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"HTML 已寫 {hpath} ({os.path.getsize(hpath)} bytes)", flush=True)
    print("Coverage:", json.dumps(report["coverage_summary"], ensure_ascii=False))
    print("Excel parity:", json.dumps(report["excel_parity"], ensure_ascii=False))


if __name__ == "__main__":
    main()
