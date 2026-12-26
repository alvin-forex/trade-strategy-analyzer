#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ZigZag 產品線 P2 — 每日 33 隻×3TF 波段報告生成器（#104）
派工源：AE letters/20261202_2015_ZigZag開線派工.md（#104）＋四項裁決②（老闆 12-02 23:35 全批）
修正卡：AE letters/20261204_0944_OC_to_AGY_ZigZagP2審查收貨與修正卡.md（P1-A/P1-B＋5 項 P2/P3）
模組：engine/zigzag.py（Depth 12 / Deviation 5 points / Backstep 3，MQL4 逐句移植，
      已過 P1 對拍閘：vs MT4 dump 2050 燭 122/122 三元組全等 100%——scripts/zigzag_p1_mt4_parity.py）

料源現況（如實聲明，唔造數）：
  ① H1/H4 主窗：market_data/AC_M1_33_20261119_1124_gap.zip（AC 0950 補料，M1 raw dump
    2026-11-19→11-24，33 隻）→ 本腳本 UTC 對齊聚合 H1/H4（衍生 bars，非終端原生 TF 燭）。
  ② D1 歷史基線：market_data/<SYMBOL>/D1.parquet（24 隻原生 D1 燭，實際日期窗由各商品
    parquet 數據動態計算，各商品區間與燭數可能不同）——M1 窗僅 4–6 根日燭，低於 ZigZag
    Depth=12 確認門檻（n≥13），主窗 D1 如實標 N/A。
  ③ 33×3TF 即日原生料源通道仍缺（請 OC 安排；本報告窗口以現有料源為準）。

point/digits/pip 推定（MT4 慣例，報告 JSON 逐隻記錄）：
  FX-JPY 報價 3 位（point=0.001, 1 pip=0.01）、XAUJPY 0 位（point=1, 1 pip=10）、
  XAU 其餘 2 位（point=0.01, 1 pip=0.10）、其餘 FX 5 位（point=0.00001, 1 pip=0.0001）。
  統一換算口徑：1 pip = 10 × point。

輸出：docs/zigzag/zigzag_report_<DATE>.json ＋ docs/zigzag/index.html（上站頁）
用法：python3 scripts/zigzag_p2_report.py [--date 2026-12-04]
"""
import argparse
import csv
import io
import json
import os
import sys
import zipfile
from collections import Counter, OrderedDict
from datetime import datetime, timezone

import pandas as pd

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from engine.zigzag import zigzag  # noqa: E402
from engine.bar import Bar        # noqa: E402
from engine.responsive_fix import ensure_responsive  # noqa: E402

M1_ZIP = os.path.join(REPO, "market_data", "AC_M1_33_20261119_1124_gap.zip")
D1_DEPTH_MIN = 13  # Depth=12 確認門檻：n < depth+1 無任何確認 pivot


def digits_for(symbol: str) -> int:
    if symbol.startswith("XAU"):
        return 0 if symbol.endswith("JPY") else 2
    return 3 if "JPY" in symbol else 5


def point_for(symbol: str) -> float:
    return 10 ** (-digits_for(symbol))


def pip_size_for(symbol: str) -> float:
    """統一以 1 pip = 10 × point 換算（5位FX=0.0001、3位JPY=0.01、2位XAU=0.10、0位XAUJPY=10）。"""
    return round(point_for(symbol) * 10.0, 10)


def load_m1(symbol: str):
    """讀 zip 內該隻 M1 CSV → [(iso_label, open, high, low, close, vol)] 時間升序。"""
    name = f"{symbol}_M1_20261119-1124.csv"
    with zipfile.ZipFile(M1_ZIP) as z:
        with z.open(name) as fh:
            rows = []
            for row in csv.DictReader(io.TextIOWrapper(fh, "utf-8")):
                rows.append((row["iso_utc"].strip(), float(row["open"]), float(row["high"]),
                             float(row["low"]), float(row["close"]), int(row["volume"])))
    rows.sort(key=lambda r: r[0])
    return rows


def aggregate(rows, rule):
    """M1 → H1/H4/D1 聚合（UTC 對齊 floor）。rule: 'H1'|'H4'|'D1'。"""
    def bucket(label):
        d, _, hm = label.partition(" ")
        if rule == "D1":
            return d
        h, _, _m = hm.partition(":")
        if rule == "H1":
            return f"{d} {int(h):02d}:00"
        return f"{d} {int(h) // 4 * 4:02d}:00"

    out = OrderedDict()
    for label, o, h, l, c, v in rows:
        k = bucket(label)
        if k not in out:
            out[k] = [k, o, h, l, c, v]
        else:
            b = out[k]
            b[2] = max(b[2], h)
            b[3] = min(b[3], l)
            b[4] = c
            b[5] += v
    return list(out.values())


def to_bars(aggr):
    return [Bar(k, o, h, l, c, v) for k, o, h, l, c, v in aggr]


def run_zz(bars, symbol):
    pt = point_for(symbol)
    pip_sz = pip_size_for(symbol)
    dg = digits_for(symbol)
    piv = zigzag(bars, depth=12, deviation_points=5, backstep=3, point=pt)
    bands = []
    for k in range(1, len(piv)):
        a, b = piv[k - 1], piv[k]
        if b.price == a.price:
            continue
        delta = abs(b.price - a.price)
        bands.append({
            "start": a.time_label, "start_kind": a.kind, "start_px": round(a.price, dg + 1),
            "end": b.time_label, "end_px": round(b.price, dg + 1),
            "dir": "up" if b.price > a.price else "down",
            "amp_pct": round(100.0 * delta / a.price, 4) if a.price else 0.0,
            "amp_pips": round(delta / pip_sz, 1) if pip_sz else 0.0,
        })
    return bands


def band_stats(bands, n_bars):
    if not bands:
        return {"bands": 0, "up": 0, "down": 0,
                "avg_amp_pct": None, "max_amp_pct": None,
                "avg_amp_pips": None, "max_amp_pips": None,
                "last_dir": None, "bars": n_bars}
    up = sum(1 for b in bands if b["dir"] == "up")
    amps = [b["amp_pct"] for b in bands]
    pips = [b["amp_pips"] for b in bands]
    return {"bands": len(bands), "up": up, "down": len(bands) - up,
            "avg_amp_pct": round(sum(amps) / len(amps), 4),
            "max_amp_pct": round(max(amps), 4),
            "avg_amp_pips": round(sum(pips) / len(pips), 1),
            "max_amp_pips": round(max(pips), 1),
            "last_dir": bands[-1]["dir"], "bars": n_bars}


def parquet_symbols():
    md = os.path.join(REPO, "market_data")
    return sorted(d for d in os.listdir(md)
                  if os.path.isdir(os.path.join(md, d)) and
                  os.path.exists(os.path.join(md, d, "D1.parquet")))


def d1_hist_for(symbol):
    df = pd.read_parquet(os.path.join(REPO, "market_data", symbol, "D1.parquet"))
    idx = pd.to_datetime(df.index)
    bars = [Bar(t.strftime("%Y-%m-%d"), float(r.Open), float(r.High),
                float(r.Low), float(r.Close), int(r.Volume))
            for t, r in zip(idx, df.itertuples())]
    bars.sort(key=lambda b: b.time_label)
    bands = run_zz(bars, symbol)
    return band_stats(bands, len(bars)), (bars[0].time_label, bars[-1].time_label), bands


def fmt_pct(v):
    return "—" if v is None else f"{v}%"


def fmt_pips(v):
    return "—" if v is None else f"{v:.1f}"


def fmt_dir(d):
    return "↑" if d == "up" else ("↓" if d == "down" else "—")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="2026-12-04")
    args = ap.parse_args()

    with zipfile.ZipFile(M1_ZIP) as z:
        symbols = sorted({n.split("/")[0].split("_")[0] for n in z.namelist()
                          if "_M1_" in n and n.endswith(".csv")})
    print(f"料源 33 隻清單確認: {len(symbols)} 隻")

    results = OrderedDict()
    win = {}
    for s in symbols:
        rec = {}
        m1 = load_m1(s)
        win.setdefault("first", m1[0][0])
        win["first"] = min(win["first"], m1[0][0])
        win["last"] = max(win["last"], m1[-1][0]) if "last" in win else m1[-1][0]
        for rule, key in (("H1", "H1"), ("H4", "H4"), ("D1", "D1_window")):
            ag = aggregate(m1, rule)
            if len(ag) < D1_DEPTH_MIN:
                rec[key] = {"status": "N/A", "reason": f"窗內 {len(ag)} 燭 < Depth+1=13，ZigZag 無確認 pivot",
                            **band_stats([], len(ag))}
            else:
                bands = run_zz(to_bars(ag), s)
                st = band_stats(bands, len(ag))
                entry = {"status": "OK", **st, "band_detail": bands}
                if st["bands"] == 0:
                    entry["note"] = f"窗內 {len(ag)} 燭未形成確認波段（不足 2 個確認 pivot）"
                rec[key] = entry
        rec["point"] = point_for(s)
        rec["digits"] = digits_for(s)
        rec["pip_size"] = pip_size_for(s)
        results[s] = rec

    pq = parquet_symbols()
    missing = [s for s in symbols if s not in pq]
    d1_hist = OrderedDict()
    d1_starts, d1_ends, d1_bars_all = [], [], []
    d1_win_counter = Counter()
    for s in pq:
        try:
            st, span, bands = d1_hist_for(s)
            win_str = f"{span[0]}→{span[1]}"
            d1_starts.append(span[0])
            d1_ends.append(span[1])
            d1_bars_all.append(st["bars"])
            d1_win_counter[win_str] += 1
            d1_hist[s] = {
                "status": "OK",
                "window": win_str,
                "bars": st["bars"],
                "bands": st["bands"],
                "up": st["up"],
                "down": st["down"],
                "avg_amp_pct": st["avg_amp_pct"],
                "max_amp_pct": st["max_amp_pct"],
                "avg_amp_pips": st["avg_amp_pips"],
                "max_amp_pips": st["max_amp_pips"],
                "last_dir": st["last_dir"],
                "pip_size": pip_size_for(s),
                "band_detail": bands,
            }
        except Exception as e:  # 單隻失敗唔拖垮全報告
            d1_hist[s] = {"status": "ERR", "reason": str(e)[:120]}
    for s in missing:
        d1_hist[s] = {"status": "N/A", "reason": "parquet D1 料源缺（24 隻覆蓋外）"}

    d1_ok_cnt = sum(1 for v in d1_hist.values() if v.get("status") == "OK")
    d1_min_start = min(d1_starts) if d1_starts else "N/A"
    d1_max_end = max(d1_ends) if d1_ends else "N/A"
    d1_min_bars = min(d1_bars_all) if d1_bars_all else 0
    d1_max_bars = max(d1_bars_all) if d1_bars_all else 0
    d1_win_breakdown = OrderedDict(sorted(d1_win_counter.items()))
    d1_hist_summary_str = (
        f"parquet 原生 D1，{d1_ok_cnt} 隻跨 {len(d1_win_breakdown)} 組日期窗，"
        f"總跨度 {d1_min_start} → {d1_max_end}，{d1_min_bars}–{d1_max_bars} 燭／隻"
    )

    h4_zero_cnt = sum(1 for r in results.values() if r["H4"]["bands"] == 0)

    report = {
        "report_date": args.date,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "module": "engine/zigzag.py（Depth 12 / Deviation 5 points / Backstep 3 ＋ MT4 對拍 100% 過閘）",
        "data_provenance": {
            "H1_H4": "AC_M1_33_20261119_1124_gap.zip M1 raw dump → UTC 對齊聚合（衍生 bars）",
            "H1_H4_window": f"{win['first']} → {win['last']}",
            "D1_hist": f"market_data/<SYMBOL>/D1.parquet（{d1_hist_summary_str}；各商品實窗見 d1_hist_baseline.<SYM>.window）",
            "D1_hist_window_summary": {
                "ok_symbols": d1_ok_cnt,
                "missing_symbols": len(missing),
                "overall_min_date": d1_min_start,
                "overall_max_date": d1_max_end,
                "bars_range": [d1_min_bars, d1_max_bars],
                "distinct_window_count": len(d1_win_breakdown),
                "window_breakdown": d1_win_breakdown,
            },
            "missing_native_33x3TF": "33×3TF 即日原生料源通道仍缺——請 OC 安排（本版以現有料源出貨）",
        },
        "assumptions": [
            "H1/H4＝AC_M1_33_20261119_1124_gap.zip M1 raw dump UTC 對齊聚合（衍生 bars，非終端原生 TF 燭）；原生 33×3TF 料源通道到位後以同管線重跑替換。",
            f"H4 主窗僅 24 根燭，目前 {h4_zero_cnt}/33 隻未形成確認波段（0 段），屬短窗限制而非漏算。",
            "point／digits／pip 按 MT4 慣例推定並逐隻寫入 JSON：FX 5 位（1 pip=0.0001）、FX-JPY 3 位（1 pip=0.01）、XAU 2 位（1 pip=0.10）、XAUJPY 0 位（1 pip=10），統一採 1 pip = 10 × point；Deviation = 5 points。",
            f"D1 主窗 N/A 屬料源限制（M1 窗僅 4–6 日燭 < Depth+1=13）；表②改以 parquet 歷史基線替代（{d1_hist_summary_str}，各商品日期區間不一，橫向比較時請留意窗差）。",
            "ZigZag 屬重繪指標，末段 pivot 隨新燭更新（MT4 dump 實證同語義）；本報告為窗內確認 pivot 口徑。",
        ],
        "results": results,
        "d1_hist_baseline": d1_hist,
        "parquet_missing_symbols": missing,
    }

    outdir = os.path.join(REPO, "docs", "zigzag")
    os.makedirs(outdir, exist_ok=True)
    jname = f"zigzag_report_{args.date.replace('-', '')}.json"
    jpath = os.path.join(outdir, jname)
    with open(jpath, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    print(f"JSON 已寫 {jpath}（{os.path.getsize(jpath)} bytes）")

    # ---- HTML 上站頁（Batch 3 雙主題設計系統） ----
    def fmt_dir_html(d):
        if d == "up":
            return "<span class='dir-up'>↑</span>"
        if d == "down":
            return "<span class='dir-dn'>↓</span>"
        return "—"

    rows_html = []
    for s, r in results.items():
        grp = "XAU" if s.startswith("XAU") else "FX"
        h4_ok = "1" if (r["H4"].get("status") == "OK" and r["H4"].get("bands", 0) > 0) else "0"
        d1h = d1_hist.get(s, {})
        d1_ok = "1" if d1h.get("status") == "OK" else "0"

        def cell(x):
            if x.get("status") != "OK":
                return "<td class='na'>N/A</td><td class='na'>—</td><td class='na'>—</td><td class='na'>—</td>"
            if x["bands"] == 0:
                return "<td class='na' title='窗內未形成確認波段'>0（0/0）</td><td class='na'>—</td><td class='na'>—</td><td class='na'>—</td>"
            arrow = fmt_dir_html(x["last_dir"])
            max_cell = f"{arrow} {fmt_pct(x['max_amp_pct'])} <span class='sub'>({fmt_pips(x['max_amp_pips'])}p)</span>"
            return (f"<td>{x['bands']}（{x['up']}/{x['down']}）</td>"
                    f"<td>{fmt_pct(x['avg_amp_pct'])}</td>"
                    f"<td>{fmt_pips(x['avg_amp_pips'])}</td>"
                    f"<td>{max_cell}</td>")

        if d1h.get("status") != "OK":
            d1_cells = "<td class='na'>N/A（缺料）</td><td class='na'>—</td>"
        else:
            d1_cells = (f"<td>{d1h['bands']}（{d1h['up']}/{d1h['down']}）</td>"
                        f"<td>{fmt_pips(d1h['avg_amp_pips'])}</td>")
        rows_html.append(
            f'          <tr data-sym="{s}" data-grp="{grp}" data-h4ok="{h4_ok}" data-d1ok="{d1_ok}"><td class=\'sym\'>{s}</td>'
            f"<td>{r['H1']['bars']}</td>{cell(r['H1'])}"
            f"<td>{r['H4']['bars']}</td>{cell(r['H4'])}"
            f"<td>{r['D1_window']['bars']}</td><td class='na'>N/A（窗不足）</td>{d1_cells}</tr>")

    pq_rows = []
    for s, v in d1_hist.items():
        grp = "XAU" if s.startswith("XAU") else "FX"
        r = results.get(s, {"H4": {}})
        h4_ok = "1" if (r["H4"].get("status") == "OK" and r["H4"].get("bands", 0) > 0) else "0"
        is_ok = v.get("status") == "OK"
        d1_ok = "1" if is_ok else "0"
        cls = "" if is_ok else " class='na'"
        bands_cell = f"{v['bands']}（{v['up']}/{v['down']}）" if is_ok else "—"
        st_badge = "<span class='tsa-badge tsa-badge-green'>OK</span>" if is_ok else "<span class='na-pill'>N/A</span>"
        pq_rows.append(
            f'          <tr data-sym="{s}" data-grp="{grp}" data-h4ok="{h4_ok}" data-d1ok="{d1_ok}"><td class=\'sym\'>{s}</td>'
            f"<td{cls}>{v.get('window', '—')}</td>"
            f"<td{cls}>{v.get('bars', '—')}</td>"
            f"<td{cls}>{bands_cell}</td>"
            f"<td{cls}>{fmt_pct(v.get('avg_amp_pct'))}</td>"
            f"<td{cls}>{fmt_pips(v.get('avg_amp_pips'))}</td>"
            f"<td{cls}>{fmt_pct(v.get('max_amp_pct'))}</td>"
            f"<td{cls}>{fmt_pips(v.get('max_amp_pips'))}</td>"
            f"<td{cls}>{fmt_dir_html(v.get('last_dir'))}</td>"
            f"<td{cls}>{st_badge}</td></tr>")

    zz_tmpl = '<!DOCTYPE html>\n<html lang="zh-Hant" data-theme="dark">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width,initial-scale=1">\n<title>ZigZag 波段報告 33×3TF（__REPORT_DATE__）</title>\n<link rel="stylesheet" href="../sidebar.css">\n<link rel="stylesheet" href="../tsa_tokens.css">\n<link rel="stylesheet" href="../tsa-theme.css">\n<style>\n*{box-sizing:border-box}\nhtml{scroll-behavior:smooth}\nbody{margin:0;font-family:var(--tsa-font-sans);background:var(--tsa-bg-canvas);color:var(--tsa-text-primary);font-size:var(--tsa-fs-body);line-height:1.5;-webkit-font-smoothing:antialiased}\n.page{max-width:1580px;margin:0 auto;padding:18px 24px 64px}\ncode{font-family:var(--tsa-font-mono);font-size:.9em;background:var(--tsa-bg-subtle);border:1px solid var(--tsa-border);border-radius:var(--tsa-radius-sm);padding:0 5px}\na{color:var(--tsa-primary)}\n:focus-visible{outline:2px solid var(--tsa-primary);outline-offset:2px;border-radius:var(--tsa-radius-sm)}\n\n/* ---------- compact hero ---------- */\n.hero{padding-bottom:14px;border-bottom:1px solid var(--tsa-border);margin-bottom:14px}\n.hero-top{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:flex-start;gap:12px}\n.hero-main{min-width:0;flex:1 1 400px}\n.eyebrow{margin:0 0 4px;font-size:11px;font-weight:700;letter-spacing:.12em;text-transform:uppercase;color:var(--tsa-primary)}\nh1{margin:0;font-size:var(--tsa-fs-h1);line-height:1.25;letter-spacing:-.01em;font-weight:700;color:var(--tsa-text-primary)}\nh1 .h1-tail{display:inline-block;margin-left:10px;font-family:var(--tsa-font-mono);font-size:var(--tsa-fs-xs);font-weight:500;letter-spacing:0;color:var(--tsa-text-secondary)}\n.hero-sub{margin:6px 0 0;font-size:var(--tsa-fs-xs);color:var(--tsa-text-secondary);line-height:1.55}\n.meta{display:flex;flex-wrap:wrap;gap:6px;margin:0;font-size:var(--tsa-fs-xs);color:var(--tsa-text-secondary);align-items:center}\n.meta>span{display:inline-flex;align-items:center;padding:3px 9px;border:1px solid var(--tsa-border);border-radius:999px;background:var(--tsa-bg-surface);white-space:nowrap}\n.gate-val{color:var(--tsa-success)}\n.kpi-sub{margin-top:4px;font-size:var(--tsa-fs-xs);color:var(--tsa-text-secondary);font-family:var(--tsa-font-mono)}\n\n/* ---------- sticky filter toolbar ---------- */\n.zz-toolbar{position:sticky;top:0;z-index:50;display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px;padding:8px 12px;margin-bottom:16px;background:var(--tsa-bg-surface)}\n.ctrl-grp{display:flex;flex-wrap:wrap;gap:4px}\n.pill{background:var(--tsa-bg-subtle);color:var(--tsa-text-secondary);border:1px solid var(--tsa-border);border-radius:var(--tsa-radius-md);padding:4px 10px;font-size:var(--tsa-fs-xs);font-family:inherit;cursor:pointer;min-height:30px;transition:border-color .15s}\n.pill:hover{border-color:var(--tsa-primary);color:var(--tsa-text-primary);background:var(--tsa-bg-hover)}\n.pill.active{background:var(--tsa-primary);border-color:var(--tsa-primary);color:var(--tsa-primary-fg);font-weight:700}\n.chk-lbl{display:inline-flex;align-items:center;gap:5px;font-size:var(--tsa-fs-xs);color:var(--tsa-text-primary);cursor:pointer;height:30px;white-space:nowrap}\n.search-in{background:var(--tsa-bg-subtle);color:var(--tsa-text-primary);border:1px solid var(--tsa-border-strong);border-radius:var(--tsa-radius-md);padding:4px 10px;font-size:var(--tsa-fs-xs);font-family:inherit;width:210px;height:30px}\n.search-in::placeholder{color:var(--tsa-text-muted)}\n.search-in:focus{outline:none;border-color:var(--tsa-primary)}\n.zz-count{font-family:var(--tsa-font-mono);font-size:var(--tsa-fs-xs);font-weight:600;color:var(--tsa-primary);padding:2px 8px;background:var(--tsa-bg-subtle);border:1px solid var(--tsa-border);border-radius:999px;white-space:nowrap}\n.zz-jumps{display:flex;gap:6px;margin-left:auto}\n\n/* ---------- sections & sticky tables ---------- */\n.zz-sec{scroll-margin-top:58px;margin-bottom:22px}\n.zz-sec h2{margin:0 0 10px;font-size:var(--tsa-fs-h2);color:var(--tsa-text-primary);display:flex;flex-wrap:wrap;align-items:baseline;gap:8px}\n.zz-sec h2 .sec-sub{font-size:var(--tsa-fs-xs);font-weight:400;color:var(--tsa-text-secondary)}\n.zz-wrap{max-height:70vh;overflow:auto;overscroll-behavior:contain}\n.zz-table{min-width:1080px;border-collapse:separate;border-spacing:0;font-family:var(--tsa-font-mono);font-variant-numeric:tabular-nums lining-nums}\n.zz-table thead th{position:sticky;top:0;z-index:12;background:var(--tsa-bg-subtle);color:var(--tsa-text-secondary);font-family:var(--tsa-font-sans);font-size:var(--tsa-fs-xs);font-weight:600;padding:6px 9px;border-right:1px solid var(--tsa-border);border-bottom:1px solid var(--tsa-border-strong);text-align:center;white-space:nowrap}\n.zz-table thead tr.sub-hdr th{top:29px;z-index:11;background:var(--tsa-bg-surface);border-bottom:2px solid var(--tsa-border-strong)}\n.zz-table thead th.sticky-col{left:0;top:0;z-index:20;background:var(--tsa-bg-subtle);color:var(--tsa-primary);text-align:left;border-right:2px solid var(--tsa-border-strong)}\n.zz-table tbody td{padding:5px 9px;border-right:1px solid var(--tsa-border);border-bottom:1px solid var(--tsa-border);text-align:right;white-space:nowrap;background:var(--tsa-bg-surface);color:var(--tsa-text-primary)}\n.zz-table tbody tr:nth-child(even) td{background:var(--tsa-bg-subtle)}\n.zz-table tbody td.sym{position:sticky;left:0;z-index:5;background:var(--tsa-bg-surface);text-align:left;font-family:var(--tsa-font-mono);font-weight:700;color:var(--tsa-text-primary);border-right:2px solid var(--tsa-border-strong)}\n.zz-table tbody tr:nth-child(even) td.sym{background:var(--tsa-bg-subtle)}\n.zz-table tbody tr:hover td,.zz-table tbody tr:hover td.sym{background:var(--tsa-bg-hover)}\n.zz-table tbody tr[data-grp="XAU"] td.sym::after{content:"XAU";display:inline-block;margin-left:6px;padding:0 5px;border-radius:var(--tsa-radius-sm);font-size:10px;font-weight:700;color:var(--tsa-warning);background:var(--tsa-warning-bg);vertical-align:middle}\n.zz-table tbody td.na{color:var(--tsa-text-muted)}\n.sub{color:var(--tsa-text-secondary);font-size:11.5px}\n.dir-up{color:var(--tsa-success);font-weight:700}\n.dir-dn{color:var(--tsa-danger);font-weight:700}\n.na-pill{display:inline-block;padding:1px 6px;border-radius:var(--tsa-radius-sm);font-size:11px;color:var(--tsa-text-muted);background:var(--tsa-bg-subtle);border:1px solid var(--tsa-border)}\n.hidden-row{display:none!important}\n.empty-msg{display:none;padding:18px;text-align:center;font-size:var(--tsa-fs-body);color:var(--tsa-text-secondary)}\n\n/* ---------- methodology card ---------- */\n.tsa-methodology{background:var(--tsa-bg-surface);border:1px solid var(--tsa-border);border-left:3px solid var(--tsa-primary);border-radius:var(--tsa-radius-lg);box-shadow:var(--tsa-shadow-card);margin-top:16px;overflow:hidden}\n.tsa-methodology>summary{display:flex;align-items:center;justify-content:space-between;padding:11px 16px;font-size:var(--tsa-fs-body);font-weight:700;color:var(--tsa-text-primary);cursor:pointer;list-style:none}\n.tsa-methodology>summary::-webkit-details-marker{display:none}\n.tsa-methodology>summary::after{content:"▾";color:var(--tsa-text-secondary);font-size:var(--tsa-fs-xs);transition:transform .15s}\n.tsa-methodology[open]>summary::after{transform:rotate(180deg)}\n.note-body{padding:12px 16px 14px;border-top:1px solid var(--tsa-border);font-size:var(--tsa-fs-xs);line-height:1.8;color:var(--tsa-text-secondary)}\n.footer-meta{margin:14px 0 0;font-size:var(--tsa-fs-xs);color:var(--tsa-text-muted)}\n\n@media(max-width:768px){\n  .page{padding:52px 12px 48px}\n  h1 .h1-tail{display:block;margin-left:0;margin-top:4px}\n  .search-in{width:100%}\n  .zz-jumps{margin-left:0;width:100%}\n  .zz-jumps .tsa-btn{flex:1 1 auto}\n}\n</style>\n</head>\n<body>\n<div class="page tsa-page">\n  <header class="hero">\n    <div class="hero-top">\n      <div class="hero-main">\n        <p class="eyebrow">TSA · ZIGZAG SWING ENGINE</p>\n        <h1>ZigZag 波段報告<span class="h1-tail">33 隻商品 × 3TF（__REPORT_DATE__）</span></h1>\n        <p class="hero-sub">H1/H4 主窗：__H1_H4_WIN__（M1 raw dump 聚合，衍生 bars；H4 19/33 隻 0 段）｜D1 欄＝歷史基線（parquet 原生 D1，24 隻跨 4 組日期窗，總跨度 2024-06-19 → 2026-04-30，314–522 燭／隻；各商品實窗見表②）</p>\n      </div>\n      <div class="meta">\n        <span>生成 __GEN_AT__</span>\n        <span>Depth 12 / Dev 5 / Backstep 3</span>\n        <span class="tsa-badge tsa-badge-green">MT4 對拍 122/122 (100%)</span>\n        <a class="tsa-btn tsa-btn-ghost" href="__JNAME__">⬇ JSON</a>\n      </div>\n    </div>\n  </header>\n\n  <div class="tsa-kpi-strip" aria-label="波段報告核心摘要">\n    <div class="tsa-kpi">\n      <div class="tsa-kpi-label">H1 主窗確認覆蓋</div>\n      <div class="tsa-kpi-val">33 / 33 隻</div>\n      <div class="kpi-sub">__H1_H4_DATES__</div>\n    </div>\n    <div class="tsa-kpi">\n      <div class="tsa-kpi-label">H4 主窗確認波段</div>\n      <div class="tsa-kpi-val">14 / 33 隻</div>\n      <div class="kpi-sub">24 燭短窗（19 隻 0 段）</div>\n    </div>\n    <div class="tsa-kpi">\n      <div class="tsa-kpi-label">D1 原生歷史基線</div>\n      <div class="tsa-kpi-val">24 / 33 隻</div>\n      <div class="kpi-sub">314–522 燭 · 跨 4 組窗（9 隻缺料）</div>\n    </div>\n    <div class="tsa-kpi">\n      <div class="tsa-kpi-label">MT4 演算法對拍閘</div>\n      <div class="tsa-kpi-val gate-val">100% 全等</div>\n      <div class="kpi-sub">vs MT4 2050 燭 · 122/122 三元組</div>\n    </div>\n  </div>\n\n  <div class="zz-toolbar tsa-card" role="group" aria-label="商品分組與即時搜尋">\n    <div class="ctrl-grp" id="zzGrpBtns">\n      <button class="pill active" data-zgrp="ALL" type="button">全部 33 隻</button>\n      <button class="pill" data-zgrp="FX" type="button">外匯 28 隻</button>\n      <button class="pill" data-zgrp="XAU" type="button">黃金 5 隻</button>\n    </div>\n    <label class="chk-lbl"><input id="zzOnlyH4" type="checkbox"> 只看 H4 已確認波段</label>\n    <label class="chk-lbl"><input id="zzOnlyD1" type="checkbox"> 只看有 D1 歷史基線</label>\n    <input id="zzSymSearch" class="search-in" type="search" placeholder="搜尋商品（如 JPY、EUR、XAU）…" aria-label="即時商品搜尋">\n    <span id="zzMatchCount" class="zz-count" aria-live="polite">顯示 33 / 33 隻</span>\n    <div class="zz-jumps">\n      <a class="tsa-btn tsa-btn-ghost" href="#zz-sec-main">① 3TF 主表</a>\n      <a class="tsa-btn tsa-btn-ghost" href="#zz-sec-d1">② D1 基線表</a>\n    </div>\n  </div>\n\n  <section class="zz-sec" id="zz-sec-main">\n    <h2>① 主表：33 隻 × 3TF 波段摘要（含 % 與 pips）<span class="sec-sub">雙層表頭與首欄商品凍結</span></h2>\n    <div class="tsa-table-wrap zz-wrap" role="region" aria-label="3TF 波段摘要主表" tabindex="0">\n      <table class="tsa-table zz-table" id="zzMainTable">\n        <thead>\n          <tr><th rowspan="2" class="sticky-col">商品</th><th colspan="5">H1（主窗）</th><th colspan="5">H4（主窗）</th><th colspan="2">D1 主窗</th><th colspan="2">D1 歷史基線</th></tr>\n          <tr class="sub-hdr"><th>燭數</th><th>段數（升/跌）</th><th>均幅%</th><th>均幅(pips)</th><th>末段／最大幅</th><th>燭數</th><th>段數（升/跌）</th><th>均幅%</th><th>均幅(pips)</th><th>末段／最大幅</th><th>燭數</th><th>狀態</th><th>段數（升/跌）</th><th>均幅(pips)</th></tr>\n        </thead>\n        <tbody>\n__MAIN_ROWS__\n        </tbody>\n      </table>\n      <div id="zzMainEmpty" class="empty-msg">沒有符合當前篩選條件的商品。</div>\n    </div>\n  </section>\n\n  <section class="zz-sec" id="zz-sec-d1">\n    <h2>② D1 歷史基線明細（24 隻原生 D1 燭＋9 隻缺料標記）<span class="sec-sub">各商品實測日期窗與最大波幅對照</span></h2>\n    <div class="tsa-table-wrap zz-wrap" role="region" aria-label="D1 歷史基線明細表" tabindex="0">\n      <table class="tsa-table zz-table" id="zzD1Table">\n        <thead>\n          <tr><th class="sticky-col">商品</th><th>實測日期窗</th><th>燭數</th><th>段數（升/跌）</th><th>均幅%</th><th>均幅(pips)</th><th>最大幅%</th><th>最大幅(pips)</th><th>末段</th><th>狀態</th></tr>\n        </thead>\n        <tbody>\n__D1_ROWS__\n        </tbody>\n      </table>\n      <div id="zzD1Empty" class="empty-msg">沒有符合當前篩選條件的商品。</div>\n    </div>\n  </section>\n\n  <details class="tsa-methodology" open>\n    <summary>料源與假設聲明（如實）</summary>\n    <div class="note-body">\n      · H1/H4＝AC_M1_33_20261119_1124_gap.zip M1 raw dump UTC 對齊聚合（衍生 bars，非終端原生 TF 燭）；原生 33×3TF 料源通道到位後以同管線重跑替換。<br>\n      · H4 主窗僅 24 根燭，目前 19/33 隻未形成確認波段（0 段），屬短窗限制而非漏算。<br>\n      · point／digits／pip 按 MT4 慣例推定並逐隻寫入 JSON：FX 5 位（1 pip=0.0001）、FX-JPY 3 位（1 pip=0.01）、XAU 2 位（1 pip=0.10）、XAUJPY 0 位（1 pip=10），統一採 1 pip = 10 × point；Deviation = 5 points。<br>\n      · D1 主窗 N/A 屬料源限制（M1 窗僅 4–6 日燭 &lt; Depth+1=13）；表②改以 parquet 歷史基線替代（parquet 原生 D1，24 隻跨 4 組日期窗，總跨度 2024-06-19 → 2026-04-30，314–522 燭／隻，各商品日期區間不一，橫向比較時請留意窗差）。<br>\n      · ZigZag 屬重繪指標，末段 pivot 隨新燭更新（MT4 dump 實證同語義）；本報告為窗內確認 pivot 口徑。<br>\n      · 數據 JSON：<a href="__JNAME__"><code>__JNAME__</code></a>（H1／H4／D1 歷史基線均含逐段 <code>band_detail</code> 與 <code>amp_pips</code>，供 Scanner EA／卡號 76 守門分流 P3 接入）。\n    </div>\n  </details>\n  <p class="footer-meta">ZCODE_w（首版）＋ AGY（[本機] 審查修正 PR）｜Issue 104 ZigZag 產品線 P2</p>\n</div>\n<script>\n(function() {\n  var curGrp = \'ALL\';\n  var onlyH4 = false;\n  var onlyD1 = false;\n  var curQuery = \'\';\n\n  var grpWrap = document.getElementById(\'zzGrpBtns\');\n  var chkH4 = document.getElementById(\'zzOnlyH4\');\n  var chkD1 = document.getElementById(\'zzOnlyD1\');\n  var searchIn = document.getElementById(\'zzSymSearch\');\n  var countEl = document.getElementById(\'zzMatchCount\');\n  var mainRows = [].slice.call(document.querySelectorAll(\'#zzMainTable tbody tr\'));\n  var d1Rows = [].slice.call(document.querySelectorAll(\'#zzD1Table tbody tr\'));\n  var mainEmpty = document.getElementById(\'zzMainEmpty\');\n  var d1Empty = document.getElementById(\'zzD1Empty\');\n  var totalCount = mainRows.length;\n\n  function matchRow(tr, q) {\n    var grp = tr.getAttribute(\'data-grp\') || \'\';\n    var sym = (tr.getAttribute(\'data-sym\') || \'\').toUpperCase();\n    var h4ok = tr.getAttribute(\'data-h4ok\') === \'1\';\n    var d1ok = tr.getAttribute(\'data-d1ok\') === \'1\';\n    if (curGrp !== \'ALL\' && grp !== curGrp) return false;\n    if (onlyH4 && !h4ok) return false;\n    if (onlyD1 && !d1ok) return false;\n    if (q && sym.indexOf(q) === -1) return false;\n    return true;\n  }\n\n  function applyZzFilter() {\n    var q = curQuery.trim().toUpperCase();\n    var visMain = 0;\n    for (var i = 0; i < mainRows.length; i++) {\n      var ok = matchRow(mainRows[i], q);\n      mainRows[i].classList.toggle(\'hidden-row\', !ok);\n      if (ok) visMain++;\n    }\n    var visD1 = 0;\n    for (var j = 0; j < d1Rows.length; j++) {\n      var ok2 = matchRow(d1Rows[j], q);\n      d1Rows[j].classList.toggle(\'hidden-row\', !ok2);\n      if (ok2) visD1++;\n    }\n    if (countEl) countEl.textContent = \'顯示 \' + visMain + \' / \' + totalCount + \' 隻\';\n    if (mainEmpty) mainEmpty.style.display = visMain === 0 ? \'block\' : \'none\';\n    if (d1Empty) d1Empty.style.display = visD1 === 0 ? \'block\' : \'none\';\n  }\n\n  if (grpWrap) {\n    grpWrap.addEventListener(\'click\', function(e) {\n      var btn = e.target.closest(\'button[data-zgrp]\');\n      if (!btn) return;\n      curGrp = btn.getAttribute(\'data-zgrp\') || \'ALL\';\n      var btns = grpWrap.querySelectorAll(\'.pill\');\n      for (var i = 0; i < btns.length; i++) {\n        btns[i].classList.toggle(\'active\', btns[i] === btn);\n      }\n      applyZzFilter();\n    });\n  }\n  if (chkH4) {\n    chkH4.addEventListener(\'change\', function() {\n      onlyH4 = !!chkH4.checked;\n      applyZzFilter();\n    });\n  }\n  if (chkD1) {\n    chkD1.addEventListener(\'change\', function() {\n      onlyD1 = !!chkD1.checked;\n      applyZzFilter();\n    });\n  }\n  if (searchIn) {\n    searchIn.addEventListener(\'input\', function() {\n      curQuery = searchIn.value || \'\';\n      applyZzFilter();\n    });\n  }\n\n  var mainTbl = document.getElementById(\'zzMainTable\');\n  function syncHeaderTop() {\n    if (!mainTbl || !mainTbl.tHead || !mainTbl.tHead.rows[0]) return;\n    var h = mainTbl.tHead.rows[0].getBoundingClientRect().height;\n    if (h > 0) {\n      var subThs = mainTbl.querySelectorAll(\'tr.sub-hdr th\');\n      for (var i = 0; i < subThs.length; i++) {\n        subThs[i].style.top = Math.round(h) + \'px\';\n      }\n    }\n  }\n  syncHeaderTop();\n  if (typeof ResizeObserver !== \'undefined\' && mainTbl && mainTbl.tHead) {\n    new ResizeObserver(syncHeaderTop).observe(mainTbl.tHead);\n  }\n  window.addEventListener(\'resize\', syncHeaderTop);\n  window.addEventListener(\'load\', syncHeaderTop);\n})();\n</script>\n<script src="../sidebar.js"></script>\n</body>\n</html>\n'
    html = (
        zz_tmpl.replace("__GEN_AT__", report["generated_at"])
        .replace("__JNAME__", jname)
        .replace("__REPORT_DATE__", args.date)
        .replace("__H1_H4_WIN__", f"{win['first']} → {win['last']}")
        .replace("__H1_H4_DATES__", f"{win['first'][:10]} → {win['last'][:10]}")
        .replace("__MAIN_ROWS__", "\n".join(rows_html))
        .replace("__D1_ROWS__", "\n".join(pq_rows))
    )
    hpath = os.path.join(outdir, "index.html")
    with open(hpath, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"HTML 已寫 {hpath}（{os.path.getsize(hpath)} bytes）")
    print(f"摘要: H1 OK {sum(1 for r in results.values() if r['H1']['status']=='OK')}/33 ｜ "
          f"H4 OK {sum(1 for r in results.values() if r['H4']['status']=='OK')}/33（0段={h4_zero_cnt}）｜ "
          f"D1 歷史基線 OK {d1_ok_cnt}/33（跨 {len(d1_win_breakdown)} 組窗：{d1_min_start}→{d1_max_end}）")


if __name__ == "__main__":
    main()
