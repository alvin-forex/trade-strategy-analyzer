#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ZigZag 產品線 P2 — 每日 33 隻×3TF 波段報告生成器（ZCODE_w，2026-12-04 首版）
派工源：AE letters/20261202_2015_ZigZag開線派工.md（#104）＋四項裁決②（老闆 12-02 23:35 全批）
模組：engine/zigzag.py（Depth 12 / Deviation 5 points / Backstep 3，MQL4 逐句移植，
      已過 P1 對拍閘：vs MT4 dump 2050 燭 122/122 三元組全等 100%——scripts/zigzag_p1_mt4_parity.py）

料源現況（如實聲明，唔造數）：
  ① H1/H4 主窗：market_data/AC_M1_33_20261119_1124_gap.zip（AC 0950 補料，M1 raw dump
    2026-11-19→11-24，33 隻）→ 本腳本 UTC 對齊聚合 H1/H4（衍生 bars，非終端原生 TF 燭）。
  ② D1 歷史基線：market_data/<SYMBOL>/D1.parquet（24 隻原生 D1 燭，窗 2025-01-26→2026-05-01
    UTC）——M1 窗僅 4–6 根日燭，低於 ZigZag Depth=12 確認門檻（n≥13），主窗 D1 如實標 N/A。
  ③ 33×3TF 即日原生料源通道仍缺（請 OC 安排；本報告窗口以現有料源為準）。

point/digits 推定（MT4 慣例，報告 JSON 逐隻記錄）：FX-JPY 報價 3 位（point=0.001）、
XAUJPY 0 位（point=1）、XAU 其餘 2 位（point=0.01）、其餘 FX 5 位（point=0.00001）。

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
from collections import OrderedDict
from datetime import datetime, timezone

import pandas as pd

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from engine.zigzag import zigzag  # noqa: E402
from engine.bar import Bar        # noqa: E402

M1_ZIP = os.path.join(REPO, "market_data", "AC_M1_33_20261119_1124_gap.zip")
D1_DEPTH_MIN = 13  # Depth=12 確認門檻：n < depth+1 無任何確認 pivot


def digits_for(symbol: str) -> int:
    if symbol.startswith("XAU"):
        return 0 if symbol.endswith("JPY") else 2
    return 3 if "JPY" in symbol else 5


def point_for(symbol: str) -> float:
    return 10 ** (-digits_for(symbol))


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
        h, _, m = hm.partition(":")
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
    piv = zigzag(bars, depth=12, deviation_points=5, backstep=3, point=point_for(symbol))
    bands = []
    for k in range(1, len(piv)):
        a, b = piv[k - 1], piv[k]
        if b.price == a.price:
            continue
        bands.append({
            "start": a.time_label, "start_kind": a.kind, "start_px": round(a.price, digits_for(symbol) + 1),
            "end": b.time_label, "end_px": round(b.price, digits_for(symbol) + 1),
            "dir": "up" if b.price > a.price else "down",
            "amp_pct": round(100.0 * abs(b.price - a.price) / a.price, 4) if a.price else 0.0,
        })
    return bands


def band_stats(bands, n_bars):
    if not bands:
        return {"bands": 0, "up": 0, "down": 0, "avg_amp_pct": None,
                "max_amp_pct": None, "last_dir": None, "bars": n_bars}
    up = sum(1 for b in bands if b["dir"] == "up")
    amps = [b["amp_pct"] for b in bands]
    return {"bands": len(bands), "up": up, "down": len(bands) - up,
            "avg_amp_pct": round(sum(amps) / len(amps), 4),
            "max_amp_pct": round(max(amps), 4),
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
    return band_stats(bands, len(bars)), (bars[0].time_label, bars[-1].time_label)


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
                rec[key] = {"status": "OK", **band_stats(bands, len(ag)), "band_detail": bands}
        rec["point"] = point_for(s)
        rec["digits"] = digits_for(s)
        results[s] = rec

    pq = parquet_symbols()
    missing = [s for s in symbols if s not in pq]
    d1_hist = {}
    for s in pq:
        try:
            st, span = d1_hist_for(s)
            d1_hist[s] = {"status": "OK", "window": f"{span[0]}→{span[1]}",
                          "bars": st["bars"], "bands": st["bands"], "up": st["up"],
                          "down": st["down"], "avg_amp_pct": st["avg_amp_pct"],
                          "max_amp_pct": st["max_amp_pct"], "last_dir": st["last_dir"]}
        except Exception as e:  # 單隻失敗唔拖垮全報告
            d1_hist[s] = {"status": "ERR", "reason": str(e)[:120]}
    for s in missing:
        d1_hist[s] = {"status": "N/A", "reason": "parquet D1 料源缺（24 隻覆蓋外）"}

    report = {
        "report_date": args.date,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "module": "engine/zigzag.py（Depth 12 / Deviation 5 points / Backstep 3 ＋ MT4 對拍 100% 過閘）",
        "data_provenance": {
            "H1_H4": "AC_M1_33_20261119_1124_gap.zip M1 raw dump → UTC 對齊聚合（衍生 bars）",
            "H1_H4_window": f"{win['first']} → {win['last']}",
            "D1_hist": "market_data/<SYMBOL>/D1.parquet 原生日燭（窗 2025-01-26 → 2026-05-01 UTC，24 隻）",
            "missing_native_33x3TF": "33×3TF 即日原生料源通道仍缺——請 OC 安排（本版以現有料源出貨）",
        },
        "assumptions": [
            "M1→H1/H4 聚合為衍生 bars（非終端原生 TF 燭）；原生料源到位後以同管線重跑替換。",
            "point/digits 按報價位數推定（FX-JPY 3／XAUJPY 0／XAU 2／其餘 5）；Deviation=5 points。",
            "ZigZag 為重繪指標：末段 pivot 隨新燭更新（MT4 dump 實證同語義）。",
            "D1 主窗 N/A 屬料源限制（M1 窗 4–6 日燭 < Depth+1=13），以 D1 歷史基線附錄替代。",
        ],
        "results": results,
        "d1_hist_baseline": d1_hist,
        "parquet_missing_symbols": missing,
    }

    outdir = os.path.join(REPO, "docs", "zigzag")
    os.makedirs(outdir, exist_ok=True)
    jpath = os.path.join(outdir, f"zigzag_report_{args.date.replace('-', '')}.json")
    with open(jpath, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    print(f"JSON 已寫 {jpath}（{os.path.getsize(jpath)} bytes）")

    # ---- HTML 上站頁 ----
    rows_html = []
    for s, r in results.items():
        def cell(x):
            if x.get("status") != "OK":
                return "<td class='na'>N/A</td><td class='na'>—</td><td class='na'>—</td>"
            fmt = lambda v: "—" if v is None else f"{v}%"
            arrow = "—" if x['last_dir'] is None else ('↑' if x['last_dir']=='up' else '↓')
            return (f"<td>{x['bands']}（{x['up']}/{x['down']}）</td>"
                    f"<td>{fmt(x['avg_amp_pct'])}</td>"
                    f"<td>{arrow} {fmt(x['max_amp_pct'])}</td>")
        d1h = d1_hist.get(s, {})
        d1_cell = (f"<td class='na'>N/A（缺料）</td>" if d1h.get("status") == "N/A"
                   else f"<td>{d1h.get('bands','—')}（{d1h.get('up','—')}/{d1h.get('down','—')}）</td>")
        rows_html.append(
            f"<tr><td class='sym'>{s}</td>"
            f"<td>{r['H1']['bars']}</td>{cell(r['H1'])}"
            f"<td>{r['H4']['bars']}</td>{cell(r['H4'])}"
            f"<td>{r['D1_window']['bars']}</td><td class='na'>N/A（窗不足）</td>{d1_cell}</tr>")
    pq_rows = "".join(
        f"<tr><td class='sym'>{s}</td><td>{v.get('window','—')}</td>"
        f"<td>{v.get('bars','—')}</td><td>{v.get('bands','—')}（{v.get('up','—')}/{v.get('down','—')}）</td>"
        f"<td>{v.get('avg_amp_pct','—')}%</td><td>{v.get('max_amp_pct','—')}%</td>"
        f"<td>{'↑' if v.get('last_dir')=='up' else ('↓' if v.get('last_dir')=='down' else '—')}</td>"
        f"<td>{v.get('status','—')}</td></tr>"
        for s, v in d1_hist.items())

    html = f"""<!DOCTYPE html>
<html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ZigZag 波段報告 33×3TF（{args.date}）</title>
<style>
body{{font-family:'Noto Sans SC',system-ui,sans-serif;margin:24px;background:#0f1420;color:#dde4f0}}
h1{{font-size:1.5rem;color:#7fb2ff}} h2{{font-size:1.15rem;margin-top:28px;color:#a8c7fa}}
.tw{{overflow-x:auto}} table{{border-collapse:collapse;width:100%;min-width:980px;font-size:.82rem;margin-top:12px}}
th,td{{border:1px solid #2a3550;padding:4px 7px;text-align:right}}
th{{background:#1a2438;color:#9fb6dd;position:sticky;top:0}}
td.sym{{text-align:left;font-weight:600;color:#cfe0ff}} td.na{{color:#6b7690}}
td{{color:#c9d6ea}} .meta{{font-size:.85rem;color:#93a3bd;line-height:1.7}}
.note{{background:#1a2438;border-left:3px solid #7fb2ff;padding:10px 14px;font-size:.85rem;line-height:1.8;margin-top:16px}}
.gate{{color:#6fe3a5;font-weight:600}}
</style></head><body>
<h1>ZigZag 波段報告 — 33 隻 × 3TF（首版 {args.date}）</h1>
<p class="meta">生成 {report['generated_at']}｜模組 engine/zigzag.py（Depth 12／Deviation 5 points／Backstep 3）｜
P1 過閘狀態：<span class="gate">vs MT4 dump 2050 燭 122/122 pivot 三元組全等 100%</span><br>
H1/H4 主窗：{win['first']} → {win['last']}（M1 raw dump 聚合，衍生 bars）｜
D1 欄＝歷史基線（parquet 原生 D1，2025-01-26 → 2026-05-01，24 隻）</p>
<h2>① 主表：33 隻 × 3TF 波段摘要</h2>
<div class='tw'><table><thead><tr><th rowspan="2">商品</th><th colspan="4">H1（主窗）</th><th colspan="4">H4（主窗）</th><th colspan="2">D1 主窗</th><th>D1 歷史基線</th></tr>
<tr><th>燭數</th><th>段數（升/跌）</th><th>均幅%</th><th>末段/最大幅%</th><th>燭數</th><th>段數（升/跌）</th><th>均幅%</th><th>末段/最大幅%</th><th>燭數</th><th>狀態</th><th>段數（升/跌）</th></tr></thead>
<tbody>{''.join(rows_html)}</tbody></table></div>
<h2>② D1 歷史基線明細（24 隻原生 D1 燭＋9 隻缺料標記）</h2>
<table><thead><tr><th>商品</th><th>窗</th><th>燭數</th><th>段數（升/跌）</th><th>均幅%</th><th>最大幅%</th><th>末段</th><th>狀態</th></tr></thead>
<tbody>{pq_rows}</tbody></table>
<div class="note"><b>料源與假設聲明（如實）</b><br>
{'<br>'.join('· ' + a for a in report['assumptions'])}<br>
· H1/H4＝AC_M1_33_20261119_1124_gap.zip M1 raw dump UTC 對齊聚合（衍生 bars，非終端原生 TF 燭）；原生 33×3TF 料源通道仍缺，到位後同管線重跑替換。<br>
· D1 主窗 N/A＝M1 窗僅 4–6 日燭，低於 Depth=12 確認門檻（n≥13）；D1 數字取自 parquet 歷史基線（止 2026-05-01）。<br>
· ZigZag 屬重繪指標，末段 pivot 隨新燭更新；報告為窗內確認 pivot 口徑。<br>
· 數據 JSON：<code>zigzag_report_{args.date.replace('-', '')}.json</code>（含逐段 band_detail，供 Scanner EA／#76 守門分流 P3 接入）。</div>
<p class="meta">ZCODE_w（平台／機房 lane，web01）｜#104 ZigZag 產品線 P2｜死線 12-04 18:00 前交付</p>
</body></html>"""
    hpath = os.path.join(outdir, "index.html")
    with open(hpath, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"HTML 已寫 {hpath}（{os.path.getsize(hpath)} bytes）")
    print(f"摘要: H1 OK {sum(1 for r in results.values() if r['H1']['status']=='OK')}/33 ｜ "
          f"H4 OK {sum(1 for r in results.values() if r['H4']['status']=='OK')}/33 ｜ "
          f"D1 歷史基線 OK {sum(1 for v in d1_hist.values() if v['status']=='OK')}/33")


if __name__ == "__main__":
    main()
