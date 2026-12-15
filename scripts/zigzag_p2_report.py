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

    # ---- HTML 上站頁 ----
    rows_html = []
    for s, r in results.items():
        def cell(x):
            if x.get("status") != "OK":
                return "<td class='na'>N/A</td><td class='na'>—</td><td class='na'>—</td><td class='na'>—</td>"
            if x["bands"] == 0:
                return "<td class='na' title='窗內未形成確認波段'>0（0/0）</td><td class='na'>—</td><td class='na'>—</td><td class='na'>—</td>"
            arrow = fmt_dir(x["last_dir"])
            max_cell = f"{arrow} {fmt_pct(x['max_amp_pct'])} <span class='sub'>({fmt_pips(x['max_amp_pips'])}p)</span>"
            return (f"<td>{x['bands']}（{x['up']}/{x['down']}）</td>"
                    f"<td>{fmt_pct(x['avg_amp_pct'])}</td>"
                    f"<td>{fmt_pips(x['avg_amp_pips'])}</td>"
                    f"<td>{max_cell}</td>")

        d1h = d1_hist.get(s, {})
        if d1h.get("status") != "OK":
            d1_cells = "<td class='na'>N/A（缺料）</td><td class='na'>—</td>"
        else:
            d1_cells = (f"<td>{d1h['bands']}（{d1h['up']}/{d1h['down']}）</td>"
                        f"<td>{fmt_pips(d1h['avg_amp_pips'])}</td>")
        rows_html.append(
            f"<tr><td class='sym'>{s}</td>"
            f"<td>{r['H1']['bars']}</td>{cell(r['H1'])}"
            f"<td>{r['H4']['bars']}</td>{cell(r['H4'])}"
            f"<td>{r['D1_window']['bars']}</td><td class='na'>N/A（窗不足）</td>{d1_cells}</tr>")

    pq_rows = []
    for s, v in d1_hist.items():
        is_ok = v.get("status") == "OK"
        cls = "" if is_ok else " class='na'"
        bands_cell = f"{v['bands']}（{v['up']}/{v['down']}）" if is_ok else "—"
        pq_rows.append(
            f"<tr><td class='sym'>{s}</td>"
            f"<td{cls}>{v.get('window', '—')}</td>"
            f"<td{cls}>{v.get('bars', '—')}</td>"
            f"<td{cls}>{bands_cell}</td>"
            f"<td{cls}>{fmt_pct(v.get('avg_amp_pct'))}</td>"
            f"<td{cls}>{fmt_pips(v.get('avg_amp_pips'))}</td>"
            f"<td{cls}>{fmt_pct(v.get('max_amp_pct'))}</td>"
            f"<td{cls}>{fmt_pips(v.get('max_amp_pips'))}</td>"
            f"<td{cls}>{fmt_dir(v.get('last_dir'))}</td>"
            f"<td{cls}>{v.get('status', '—')}</td></tr>")

    notes_html = "<br>".join("· " + a for a in report["assumptions"])
    html = f"""<!DOCTYPE html>
<html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ZigZag 波段報告 33×3TF（{args.date}）</title>
<style>
body{{font-family:'Noto Sans TC','PingFang TC','Microsoft JhengHei',system-ui,sans-serif;margin:0;padding:20px 24px;background:#0f1420;color:#dde4f0}}
h1{{font-size:1.5rem;color:#7fb2ff;margin:0 0 10px}} h2{{font-size:1.15rem;margin-top:28px;color:#a8c7fa}}
.tw{{overflow-x:auto;-webkit-overflow-scrolling:touch;max-width:100%}}
table{{border-collapse:collapse;width:100%;min-width:1080px;font-size:.82rem;margin-top:12px}}
th,td{{border:1px solid #2a3550;padding:4px 7px;text-align:right;white-space:nowrap}}
th{{background:#1a2438;color:#9fb6dd;position:sticky;top:0}}
td.sym{{text-align:left;font-weight:600;color:#cfe0ff}} td.na{{color:#6b7690}}
td{{color:#c9d6ea}} .sub{{color:#93a3bd;font-size:.76rem}}
.meta{{font-size:.85rem;color:#93a3bd;line-height:1.7}}
.note{{background:#1a2438;border-left:3px solid #7fb2ff;padding:10px 14px;font-size:.85rem;line-height:1.8;margin-top:16px}}
.note a{{color:#7fb2ff}}
.gate{{color:#6fe3a5;font-weight:600}}
</style></head><body>
<h1>ZigZag 波段報告 — 33 隻 × 3TF（{args.date}）</h1>
<p class="meta">生成 {report['generated_at']}｜模組 engine/zigzag.py（Depth 12／Deviation 5 points／Backstep 3）｜
P1 過閘狀態：<span class="gate">vs MT4 dump 2050 燭 122/122 pivot 三元組全等 100%</span><br>
H1/H4 主窗：{win['first']} → {win['last']}（M1 raw dump 聚合，衍生 bars；H4 {h4_zero_cnt}/33 隻 0 段）｜
D1 欄＝歷史基線（{d1_hist_summary_str}；各商品實窗見表②）</p>
<h2>① 主表：33 隻 × 3TF 波段摘要（含 % 與 pips）</h2>
<div class='tw'><table><thead><tr><th rowspan="2">商品</th><th colspan="5">H1（主窗）</th><th colspan="5">H4（主窗）</th><th colspan="2">D1 主窗</th><th colspan="2">D1 歷史基線</th></tr>
<tr><th>燭數</th><th>段數（升/跌）</th><th>均幅%</th><th>均幅(pips)</th><th>末段／最大幅</th><th>燭數</th><th>段數（升/跌）</th><th>均幅%</th><th>均幅(pips)</th><th>末段／最大幅</th><th>燭數</th><th>狀態</th><th>段數（升/跌）</th><th>均幅(pips)</th></tr></thead>
<tbody>{''.join(rows_html)}</tbody></table></div>
<h2>② D1 歷史基線明細（{d1_ok_cnt} 隻原生 D1 燭＋{len(missing)} 隻缺料標記）</h2>
<div class='tw'><table><thead><tr><th>商品</th><th>實測日期窗</th><th>燭數</th><th>段數（升/跌）</th><th>均幅%</th><th>均幅(pips)</th><th>最大幅%</th><th>最大幅(pips)</th><th>末段</th><th>狀態</th></tr></thead>
<tbody>{''.join(pq_rows)}</tbody></table></div>
<div class="note"><b>料源與假設聲明（如實）</b><br>
{notes_html}<br>
· 數據 JSON：<a href="{jname}"><code>{jname}</code></a>（H1／H4／D1 歷史基線均含逐段 <code>band_detail</code> 與 <code>amp_pips</code>，供 Scanner EA／#76 守門分流 P3 接入）。</div>
<p class="meta">ZCODE_w（首版）＋ AGY（[本機] 審查修正 PR）｜#104 ZigZag 產品線 P2</p>
<script src="../sidebar.js"></script>
</body></html>
"""
    hpath = os.path.join(outdir, "index.html")
    with open(hpath, "w", encoding="utf-8") as f:
        f.write(ensure_responsive(html))
    print(f"HTML 已寫 {hpath}（{os.path.getsize(hpath)} bytes）")
    print(f"摘要: H1 OK {sum(1 for r in results.values() if r['H1']['status']=='OK')}/33 ｜ "
          f"H4 OK {sum(1 for r in results.values() if r['H4']['status']=='OK')}/33（0段={h4_zero_cnt}）｜ "
          f"D1 歷史基線 OK {d1_ok_cnt}/33（跨 {len(d1_win_breakdown)} 組窗：{d1_min_start}→{d1_max_end}）")


if __name__ == "__main__":
    main()
