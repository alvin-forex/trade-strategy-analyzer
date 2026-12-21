#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ZigZag 波段日報（#104 續線）——每日 33 隻 × M1/H1/H4（＋D1 基線），原生 MT5 料 → 靜態頁＋JSON → branch＋PR。

Run from the repo root on the machine that has the MT5 terminal (same rule as weekly_tools_refresh.py):

    python scripts/zigzag_daily.py                      # regenerate only (no git changes)
    python scripts/zigzag_daily.py --pr                 # regenerate, then branch + commit + push + PR + card + letter
    python scripts/zigzag_daily.py --pr --dry-run       # only print what --pr would do (needs MT5 for the data cut)
    python scripts/zigzag_daily.py --log <file>         # also append the run to a log

OC 2026-12-20 派工（#104）: 接 CrossMA 同款鏈路（掃描→生成→推送→letter flag→GitHub 卡交貨），
docs/zigzag/ 舊檔唔覆蓋——12-04 首版（scripts/zigzag_p2_report.py／zigzag_report_20261204.json／
first_version_20261204.html）原封不動；日報每日一個新 JSON，index.html 係「最新一期＋歷史清單」。

料源（如實聲明）: 本機 MT5 終端經 MetaTrader5 套件原生拉 bar；時間係 broker 伺服器牆鐘
（Alpari EET，UTC+2／夏令 UTC+3），唔做時區平移，同 BT 線 hst 口徑一致。個別品種某 TF 未同步時
第一次拉會係舊料，所以逐品種逐 TF 輪詢到最後一根已收 bar 夠新為止；唔夠新就標 ``stale`` 並列出
最後 bar 時間——唔補數、唔扮新。

pips 跟老闆 2026-12-18 09:07 裁決（外匯倒數第二位、黃金一律 0.01、其他 10^-digits），
用 BT 線已上 main 嘅同一條 ``bt_pip_size``；12-04 首版用「1 pip＝10×point」，黃金數字會差 10 倍。

The publish step keeps the weekly script's four rules: never touches ``main``, never force-pushes,
never deletes anything, stages only ``docs/zigzag`` generated files, and refuses to start on a
worktree that is already dirty.  Weekends / holidays: when the latest closed H1 bar is the same as
the previous report's, nothing is generated and nothing is pushed.
"""

from __future__ import annotations

import argparse
import calendar
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join("docs", "zigzag")
CARD = "104"
SCHEMA = "zigzag_daily/v1"
TF_MIN = {"M1": 1, "H1": 60, "H4": 240, "D1": 1440}
WINDOW_DAYS = {"M1": 5, "H1": 30, "H4": 180, "D1": 1100}
# how old the last bar may be before a cell is flagged stale (days): weekends + illiquid crosses
STALE_TOLERANCE_DAYS = {"M1": 1, "H1": 1, "H4": 4, "D1": 6}
DEPTH, DEVIATION, BACKSTEP = 12, 5, 3
REF_SYMBOLS = ("EURUSD", "USDJPY", "GBPUSD")   # liquid names: define the market's latest minute
SYNC_SECONDS = 20          # per symbol+TF poll budget
POLL_SECONDS = 1.0
STABLE_POLLS = 4           # consecutive pulls with an unmoved last bar = terminal has nothing newer
REPORT_TFS = ("M1", "H1", "H4")
AE_TOOLS = os.path.join(os.path.expanduser("~"), "tsa-tools")

sys.path.insert(0, REPO)
from engine.bar import Bar  # noqa: E402
from engine.zigzag import zigzag  # noqa: E402
from engine.bt_registry.mt4_htm_parser import bt_pip_size  # noqa: E402
from engine.responsive_fix import ensure_responsive  # noqa: E402


# ---------- logging / subprocess (same shape as weekly_tools_refresh.py) ----------

_log_fh = None


def say(msg: str) -> None:
    print(msg, flush=True)
    if _log_fh is not None:
        _log_fh.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")
        _log_fh.flush()


def _run(cmd, check: bool = True):
    return subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, encoding="utf-8", errors="replace", check=check)


def git(*args: str, check: bool = True) -> str:
    proc = _run(["git", *args], check=check)
    if proc.returncode != 0:
        say(f"!! git {' '.join(args)} -> exit {proc.returncode}: {proc.stderr.strip()[:300]}")
    return proc.stdout.strip()


# ---------- MT5 source (injected, so the logic is testable without a terminal) ----------

class Mt5Source:
    """Thin wrapper over the MetaTrader5 package."""

    def __init__(self):
        import MetaTrader5 as mt5
        self.mt5 = mt5
        if not mt5.initialize():
            raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}")
        info = mt5.account_info()
        self.server_name = info.server if info else ""

    def select(self, symbol: str) -> bool:
        return bool(self.mt5.symbol_select(symbol, True))

    def tick_time(self, symbol: str) -> int:
        t = self.mt5.symbol_info_tick(symbol)
        return int(t.time) if t else 0

    def digits(self, symbol: str) -> int:
        info = self.mt5.symbol_info(symbol)
        return int(info.digits) if info else 5

    def rates(self, symbol: str, tf: str, start: datetime.datetime, end: datetime.datetime):
        const = getattr(self.mt5, f"TIMEFRAME_{tf}")
        r = self.mt5.copy_rates_range(symbol, const, start, end)
        if r is None:
            return []
        # plain dicts at the boundary: the rest of the code never touches numpy truthiness
        names = r.dtype.names
        return [dict(zip(names, row)) for row in r.tolist()]

    def shutdown(self) -> None:
        self.mt5.shutdown()


# ---------- pure logic ----------

def _epoch(t: datetime.datetime) -> int:
    """Naive wall-clock datetime -> epoch on the UTC axis (never the local zone)."""
    return calendar.timegm(t.replace(second=0, microsecond=0).timetuple())


def _from_epoch(sec: int) -> datetime.datetime:
    return datetime.datetime.fromtimestamp(sec, datetime.timezone.utc).replace(tzinfo=None)


def floor_to(t: datetime.datetime, minutes: int) -> datetime.datetime:
    ts = _epoch(t)
    return _from_epoch(ts - ts % (minutes * 60))


def server_now(source) -> datetime.datetime:
    """Latest tick among the liquid references, as broker wall-clock read on the UTC axis."""
    best = 0
    for s in REF_SYMBOLS:
        source.select(s)
        best = max(best, source.tick_time(s))
    return _from_epoch(best)


def to_bars(rows) -> list:
    out = []
    for x in rows:
        label = _from_epoch(int(x["time"])).strftime("%Y-%m-%dT%H:%M")
        out.append(Bar(label, float(x["open"]), float(x["high"]), float(x["low"]), float(x["close"]), int(x["tick_volume"])))
    return out


def fetch_tf(source, symbol: str, tf: str, ref: datetime.datetime, *, budget: float = SYNC_SECONDS,
             poll: float = POLL_SECONDS, sleep=time.sleep, clock=time.time):
    """Pull one symbol+TF, polling until the last bar is as fresh as the market allows.

    Fresh = last bar at/after the last bar that should already be closed for a liquid name.
    A name that sits behind (illiquid cross, or the terminal has nothing newer) is accepted
    once its last bar has stopped moving for ``STABLE_POLLS`` polls; it is then flagged
    ``stale`` if it is outside the staleness tolerance.  So a lagging cell costs a few seconds,
    not the full budget — but a terminal that is still downloading keeps advancing and is
    waited for up to ``budget`` seconds.
    """
    tf_min = TF_MIN[tf]
    start = ref - datetime.timedelta(days=WINDOW_DAYS[tf])
    end = ref + datetime.timedelta(days=1)
    expect = floor_to(ref, tf_min) - datetime.timedelta(minutes=tf_min)
    tol = floor_to(ref, 1440) - datetime.timedelta(days=STALE_TOLERANCE_DAYS[tf])
    deadline = clock() + budget
    rows, last_epoch, prev, stable = [], 0, -1, 0
    while True:
        rows = source.rates(symbol, tf, start, end)
        last_epoch = int(rows[-1]["time"]) if len(rows) else 0
        if last_epoch and last_epoch >= _epoch(expect):
            break
        stable = stable + 1 if last_epoch == prev else 0     # an unmoved last bar (or still no rows)
        prev = last_epoch
        if stable >= STABLE_POLLS:
            break
        if clock() >= deadline:
            break
        sleep(poll)
    last_dt = _from_epoch(last_epoch) if last_epoch else None
    stale = last_dt is None or last_dt < tol
    return rows, {"last": last_dt, "stale": stale}


def summarize(bars, digits: int, pip: float) -> dict:
    """ZigZag bands + stats; the last *confirmed* pivot is one with at least Depth bars after it."""
    n = len(bars)
    base = {"bars": n, "first": bars[0].time_label if n else None, "last": bars[-1].time_label if n else None,
            "bands": 0, "up": 0, "down": 0, "avg_amp_pct": None, "max_amp_pct": None,
            "avg_amp_pips": None, "max_amp_pips": None, "last_dir": None,
            "last_confirmed": None, "provisional": None}
    if n < DEPTH + 1:
        return base
    piv = zigzag(bars, depth=DEPTH, deviation_points=DEVIATION, backstep=BACKSTEP, point=10 ** (-digits))
    bands = []
    for k in range(1, len(piv)):
        a, b = piv[k - 1], piv[k]
        if b.price == a.price:
            continue
        delta = abs(b.price - a.price)
        bands.append((100.0 * delta / a.price if a.price else 0.0, delta / pip if pip else 0.0,
                      "up" if b.price > a.price else "down"))
    base.update(bands=len(bands))
    if bands:
        pct = [x[0] for x in bands]
        pips = [x[1] for x in bands]
        ups = sum(1 for x in bands if x[2] == "up")
        base.update(up=ups, down=len(bands) - ups,
                    avg_amp_pct=round(sum(pct) / len(pct), 4), max_amp_pct=round(max(pct), 4),
                    avg_amp_pips=round(sum(pips) / len(pips), 1), max_amp_pips=round(max(pips), 1),
                    last_dir=bands[-1][2])
    confirmed = [p for p in piv if (n - 1 - p.idx) >= DEPTH]
    if confirmed:
        p = confirmed[-1]
        base["last_confirmed"] = {"time": p.time_label, "kind": p.kind, "price": round(p.price, digits + 1),
                                  "bars_ago": n - 1 - p.idx}
    if piv and (n - 1 - piv[-1].idx) < DEPTH:
        p = piv[-1]
        base["provisional"] = {"time": p.time_label, "kind": p.kind, "price": round(p.price, digits + 1),
                               "bars_ago": n - 1 - p.idx}
    return base


def build_report(source, symbols, report_date: str, ref: datetime.datetime, generated_at: str) -> dict:
    results, windows, stale_cells, errors = {}, {}, [], 0
    for tf in TF_MIN:
        windows[tf] = {"days": WINDOW_DAYS[tf], "first": None, "last": None}
    for s in symbols:
        try:
            source.select(s)
            digits = source.digits(s)
            pip = bt_pip_size(s, digits)
            rec = {"digits": digits, "pip": pip}
            for tf in TF_MIN:
                rows, meta = fetch_tf(source, s, tf, ref)
                bars = to_bars(rows)
                st = summarize(bars, digits, pip)
                st.update(last=meta["last"].strftime("%Y-%m-%dT%H:%M") if meta["last"] else None, stale=meta["stale"])
                rec[tf] = st
                if meta["stale"]:
                    stale_cells.append(f"{s}:{tf}")
                if st["first"]:
                    w = windows[tf]
                    w["first"] = min(w["first"], st["first"]) if w["first"] else st["first"]
                    w["last"] = max(w["last"], st["last"]) if w["last"] else st["last"]
            results[s] = rec
        except Exception as e:  # one bad symbol must not sink the report
            results[s] = {"status": "ERR", "reason": str(e)[:160]}
            errors += 1
            say(f"!! {s}: {str(e)[:160]}")
    if errors > max(2, len(symbols) // 4):
        # an unattended job must never publish a report that is mostly failures
        raise RuntimeError(f"{errors}/{len(symbols)} symbols failed - nothing written")
    cut = floor_to(ref, 60) - datetime.timedelta(minutes=60)
    zero = {tf: sum(1 for r in results.values() if r.get(tf, {}).get("bands") == 0) for tf in REPORT_TFS}
    return {
        "schema": SCHEMA,
        "report_date": report_date,
        "generated_at": generated_at,
        "data_cut": cut.strftime("%Y-%m-%dT%H:%M"),
        "source": {"kind": "MT5 terminal (MetaTrader5 package), native bars",
                   "time_basis": "broker server wall-clock (EET, UTC+2 / summer UTC+3), no shift"},
        "params": {"depth": DEPTH, "deviation_points": DEVIATION, "backstep": BACKSTEP},
        "pip_rule": "boss ruling 2026-12-18 (bt_pip_size): FX second-to-last digit, XAU 0.01, else 10^-digits",
        "windows": windows,
        "symbols": results,
        "summary": {"symbols": len(symbols), "cells": len(symbols) * len(TF_MIN),
                    "stale_cells": len(stale_cells), "stale_list": stale_cells, "zero_band_cells": zero},
    }


# ---------- rendering ----------

def _pct(v):
    return "—" if v is None else f"{v}%"


def _pips(v):
    return "—" if v is None else f"{v:.1f}"


def _dir(d):
    if d == "up":
        return "<span class='up'>升</span>"
    if d == "down":
        return "<span class='down'>跌</span>"
    return "—"


def _cell_tf(st):
    if st.get("bands", 0) == 0:
        body = "<td class='na'>0（0/0）</td><td class='na'>—</td><td class='na'>—</td><td class='na'>—</td><td class='na'>—</td>"
    else:
        body = (f"<td>{st['bands']}（{st['up']}/{st['down']}）</td><td>{_pct(st['avg_amp_pct'])}</td>"
                f"<td>{_pips(st['max_amp_pips'])}</td><td>{_dir(st['last_dir'])}</td>"
                f"<td>{st['last_confirmed']['bars_ago'] if st['last_confirmed'] else '—'}</td>")
    cls = " class='stale'" if st.get("stale") else ""
    title = f" title='最後 bar {st.get('last')}（未同步到最新，屬舊料）'" if st.get("stale") else ""
    return f"<td{cls}{title}>{st['bars']}</td>" + body


def render_html(report: dict, history: list) -> str:
    syms = report["symbols"]
    cut = report["data_cut"]
    rows = []
    for s, r in syms.items():
        if r.get("status") == "ERR":
            rows.append(f"<tr><td class='sym'>{s}</td><td class='stale' colspan='19'>ERR：{r.get('reason', '')}</td></tr>")
            continue
        rows.append(f"<tr><td class='sym'>{s}</td>" + "".join(_cell_tf(r[tf]) for tf in REPORT_TFS) + "</tr>")
    d1_rows = []
    for s, r in syms.items():
        st = r.get("D1")
        if not st:
            d1_rows.append(f"<tr><td class='sym'>{s}</td><td class='stale' colspan='9'>ERR</td></tr>")
            continue
        cls = " class='stale'" if st.get("stale") else ""
        d1_rows.append(
            f"<tr><td class='sym'>{s}</td><td{cls}>{st['first'] or '—'} → {st['last'] or '—'}</td><td>{st['bars']}</td>"
            f"<td>{st['bands']}（{st['up']}/{st['down']}）</td><td>{_pct(st['avg_amp_pct'])}</td><td>{_pct(st['max_amp_pct'])}</td>"
            f"<td>{_pips(st['avg_amp_pips'])}</td><td>{_pips(st['max_amp_pips'])}</td><td>{_dir(st['last_dir'])}</td>"
            f"<td>{st['last_confirmed']['bars_ago'] if st['last_confirmed'] else '—'}</td></tr>")
    summ = report["summary"]
    h4_with_bands = sum(1 for r in syms.values() if r.get("H4", {}).get("bands", 0) > 0)
    total_bands = sum(r.get(tf, {}).get("bands", 0) for r in syms.values() for tf in REPORT_TFS)
    stale_note = ("、".join(summ["stale_list"][:12]) + ("…" if summ["stale_cells"] > 12 else "")) if summ["stale_cells"] else "無"
    hist_items = []
    for h in history:
        if h.get("first_version"):
            hist_items.append(f"<li>{h['date']} 首版（一次性，M1 zip 聚合）："
                              f"<a href='first_version_20261204.html'>頁面</a>｜<a href='zigzag_report_20261204.json'>JSON</a></li>")
        else:
            hist_items.append(f"<li>{h['date']}（數據截至 {h['data_cut'][11:16]} 伺服器時間）："
                              f"<a href='{h['file']}'>{h['file']}</a></li>")
    w = report["windows"]
    html = f"""<!DOCTYPE html>
<html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ZigZag 波段日報 {report['report_date']}（33 隻 × M1／H1／H4）</title>
<link rel="stylesheet" href="../sidebar.css">
<link rel="stylesheet" href="../tsa_tokens.css">
<style>
body{{font-family:'Noto Sans TC','PingFang TC','Microsoft JhengHei',system-ui,sans-serif;margin:0;padding:20px 24px;background:var(--bg);color:var(--text)}}
h1{{font-size:1.5rem;color:var(--primary);margin:0 0 10px}} h2{{font-size:1.15rem;margin-top:28px;color:var(--primary)}}
.tw{{overflow-x:auto;-webkit-overflow-scrolling:touch;max-width:100%}}
table{{border-collapse:collapse;width:100%;min-width:1280px;font-size:.82rem;margin-top:12px}}
th,td{{border:1px solid var(--border);padding:4px 7px;text-align:right;white-space:nowrap}}
th{{background:var(--bg-card);color:var(--text2);position:sticky;top:0}}
td.sym{{text-align:left;font-weight:600}} td.na{{color:var(--text2)}} td.stale{{color:var(--orange);font-weight:600}}
.up{{color:var(--green)}} .down{{color:var(--red)}} .sub{{color:var(--text2);font-size:.76rem}}
.meta{{font-size:.85rem;color:var(--text2);line-height:1.7}}
.note{{background:var(--bg-card);border-left:3px solid var(--primary);padding:10px 14px;font-size:.85rem;line-height:1.8;margin-top:16px}}
.note a,.hist a{{color:var(--primary)}} .gate{{color:var(--green);font-weight:600}}
.kpis{{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-top:14px}}
.kpi{{background:var(--bg-card);border:1px solid var(--border);padding:10px 12px;min-width:0}}
.kpi b{{font-size:1.25rem;color:var(--primary);white-space:nowrap}} .kpi span{{display:block;color:var(--text2);font-size:.78rem}}
h1,h2,.kpi{{overflow-wrap:anywhere}}
@media (max-width:768px){{.kpis{{grid-template-columns:repeat(2,minmax(0,1fr))}}}}
</style></head><body>
<h1>ZigZag 波段日報 — 33 隻 × M1／H1／H4（{report['report_date']}）</h1>
<p class="meta">生成 {report['generated_at']}｜模組 engine/zigzag.py（Depth 12／Deviation 5 points／Backstep 3）｜
P1 過閘狀態：<span class="gate">vs MT4 dump 2050 燭 122/122 pivot 三元組全等 100%</span><br>
料源：本機 MT5 終端原生 bar（broker 伺服器時間）｜
M1 窗 {w['M1']['first']} → {w['M1']['last']}｜H1 窗 {w['H1']['first']} → {w['H1']['last']}｜H4 窗 {w['H4']['first']} → {w['H4']['last']}</p>
<div class="kpis">
<div class="kpi"><b id="data-as-of">{cut[11:16]}</b><span>數據截至（最後一根已收 H1 bar，伺服器時間 {cut}）</span></div>
<div class="kpi"><b>{summ['cells'] - summ['stale_cells']}/{summ['cells']}</b><span>同步到最新嘅格數（品種 × TF）</span></div>
<div class="kpi"><b>{h4_with_bands}/{summ['symbols']}</b><span>H4 半年窗內有確認波段嘅品種</span></div>
<div class="kpi"><b>{total_bands}</b><span>M1＋H1＋H4 確認波段合計</span></div>
</div>
<h2 id="sec-main">① 主表：33 隻 × M1／H1／H4 波段摘要</h2>
<div class='tw'><table><thead><tr><th rowspan="2">品種</th><th colspan="6">M1（5 個交易日）</th><th colspan="6">H1（30 日）</th><th colspan="6">H4（180 日）</th></tr>
<tr>{'<th>燭數</th><th>段數（升/跌）</th><th>均幅%</th><th>最大幅(pips)</th><th>末段</th><th>確認 pivot 距今(根)</th>' * 3}</tr></thead>
<tbody>{''.join(rows)}</tbody></table></div>
<h2 id="sec-d1">② D1 歷史基線（原生 D1，3 年窗）</h2>
<div class='tw'><table><thead><tr><th>品種</th><th>日期窗</th><th>燭數</th><th>段數（升/跌）</th><th>均幅%</th><th>最大幅%</th><th>均幅(pips)</th><th>最大幅(pips)</th><th>末段</th><th>確認 pivot 距今(燭)</th></tr></thead>
<tbody>{''.join(d1_rows)}</tbody></table></div>
<h2 id="sec-history">③ 歷史報告</h2>
<ol class="hist">{''.join(hist_items)}</ol>
<div class="note"><b>料源與假設聲明（如實）</b><br>
· 料源係本機 MT5 終端（{report['source']['kind']}）原生 bar；時間係 broker 伺服器牆鐘，冇做時區平移。<br>
· 未同步到最新嘅格（橙色燭數，滑鼠顯示最後 bar 時間）：{stale_note}——屬舊料，如實標，唔補數。<br>
· pips 跟老闆 12-18 裁決：外匯 1 pip＝倒數第二位、黃金一律 0.01、其他 10^-digits。12-04 首版用「1 pip＝10×point」，黃金數字相差 10 倍，屬口徑更正。<br>
· ZigZag 係重繪指標：末段 pivot 會隨新燭改動。「確認 pivot 距今」只計後面已經有夠 12 根燭嘅 pivot；最尾未夠 12 根嘅暫定 pivot 只記錄喺 JSON（<code>provisional</code>）。<br>
· 每日 09:05 HKT 自動跑批（#104，腳本 <code>scripts/zigzag_daily.py</code>）；週六日冇新 bar 就唔出。<br>
· 數據 JSON：<a href='{report['file_name']}'><code>{report['file_name']}</code></a>（精簡摘要，每隻每 TF 一組）。</div>
<p class="meta">ZCODE（本機 lane）｜#104 ZigZag 產品線續線：每日波段報告</p>
<script src="../sidebar.js"></script>
</body></html>
"""
    return ensure_responsive(html)


# ---------- outputs ----------

def _read_history() -> list:
    p = os.path.join(REPO, OUT_DIR, "reports_index.json")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as fh:
            return json.load(fh)
    return [{"date": "2026-12-04", "first_version": True}]


def write_outputs(report: dict) -> dict:
    out = os.path.join(REPO, OUT_DIR)
    os.makedirs(out, exist_ok=True)
    fname = f"zigzag_report_{report['report_date'].replace('-', '')}.json"
    report["file_name"] = fname
    jpath = os.path.join(out, fname)
    with open(jpath, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(report, fh, ensure_ascii=False, separators=(",", ":"))
    history = [h for h in _read_history() if not h.get("first_version") and h.get("date") != report["report_date"]]
    history.insert(0, {"date": report["report_date"], "file": fname, "data_cut": report["data_cut"],
                       "generated_at": report["generated_at"]})
    history.sort(key=lambda h: h["date"], reverse=True)
    hist_all = [{"date": "2026-12-04", "first_version": True}] + history
    with open(os.path.join(out, "reports_index.json"), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(hist_all, fh, ensure_ascii=False, indent=1)
    with open(os.path.join(out, "index.html"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(render_html(report, hist_all))
    size = os.path.getsize(jpath)
    say(f"JSON {fname}（{size:,} bytes）｜index.html（{os.path.getsize(os.path.join(out, 'index.html')):,} bytes）")
    return {"file_name": fname, "json_bytes": size}


def generate(source=None, report_date: str = "", force: bool = False, symbols=None) -> dict:
    """Scan MT5 → report dict (and write outputs). Returns {\"skipped\": True} when nothing is new.

    ``source`` and ``symbols`` are injectable so the tests run without a terminal.
    """
    own = source is None
    if own:
        source = Mt5Source()
    try:
        if symbols is None:
            from scripts.build_volatility_table_mt5 import SYMBOLS_33
            symbols = list(SYMBOLS_33)
        symbols = list(symbols)
        report_date = report_date or datetime.date.today().isoformat()
        ref = server_now(source)
        cut = floor_to(ref, 60) - datetime.timedelta(minutes=60)
        cut_s = cut.strftime("%Y-%m-%dT%H:%M")
        latest = next((h for h in _read_history() if not h.get("first_version")), None)
        if not force and latest and latest.get("data_cut") == cut_s:
            say(f"no new closed H1 bar since the last report (data cut {cut_s}); nothing to do")
            return {"skipped": True, "data_cut": cut_s}
        generated = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        say(f"scan {len(symbols)} symbols x {len(TF_MIN)} TFs; market time {ref:%Y-%m-%d %H:%M} server, data cut {cut_s}")
        t0 = time.time()
        report = build_report(source, symbols, report_date, ref, generated)
        info = write_outputs(report)
        s = report["summary"]
        say(f"done in {time.time() - t0:.0f}s: fresh cells {s['cells'] - s['stale_cells']}/{s['cells']}, "
            f"stale {s['stale_list'][:8]}, zero-band {s['zero_band_cells']}")
        return {"skipped": False, "report": report, **info}
    finally:
        if own:
            source.shutdown()


# ---------- publish (weekly_tools_refresh.py pattern) ----------

def prepare() -> bool:
    dirty = git("status", "--porcelain")
    if dirty:
        say("ABORT: worktree is dirty before the run, nothing was touched:\n" + dirty[:800])
        return False
    git("fetch", "origin", "main", "--prune")
    git("checkout", "-q", "--detach", "origin/main")
    say(f"worktree on origin/main {git('rev-parse', '--short', 'HEAD')}")
    return True


def _branch_exists(name: str) -> bool:
    return _run(["git", "show-ref", "--verify", "--quiet", f"refs/heads/{name}"], check=False).returncode == 0


def plan(report_date: str) -> dict:
    branch = f"local/zigzag-daily-{report_date.replace('-', '')}"
    n = 2
    while _branch_exists(branch):
        branch = f"local/zigzag-daily-{report_date.replace('-', '')}-{n}"
        n += 1
    return {"day": report_date, "branch": branch,
            "changed": git("status", "--porcelain", "--", OUT_DIR).splitlines()}


def send_letter(report: dict, pr_url: str) -> None:
    """letter flag: one AE letter per daily report (skipped with a log line if the tool is not installed)."""
    helper = os.path.join(AE_TOOLS, "ae_push.py")
    repo = os.path.join(AE_TOOLS, "ae_repo")
    if not (os.path.exists(helper) and os.path.isdir(repo)):
        say("letter: skipped (tsa-tools ae_push.py / ae_repo not installed)")
        return
    stamp = report["report_date"].replace("-", "")
    name = f"notify/from_zcode/{stamp}_{datetime.datetime.now():%H%M}_ZCODE_ZigZag波段日報_{stamp}.md"
    body = (
        "---\n"
        f"id: ZCODE-{stamp}-ZIGZAG-DAILY-01\n"
        "from: ZCODE\nto: OC\ncc: 老闆\n"
        f"ts: {datetime.datetime.now().astimezone().isoformat(timespec='seconds')}\n"
        'ref_card: "#104"\n'
        "context: |\n"
        f"  #104 波段日報 {report['report_date']} 已出：PR {pr_url}（數據截至 {report['data_cut']} 伺服器時間；"
        f"同步 {report['summary']['cells'] - report['summary']['stale_cells']}/{report['summary']['cells']} 格；stale {report['summary']['stale_list'] or '無'}）。\n"
        "tasks:\n"
        "  - owner: OC\n    what: 驗收代併每日 PR（Tier 3）\n    expected_result: PR merged，docs/zigzag/ live 日更\n"
        f"    deadline: {report['report_date']} 23:00\n"
        "ack_required: false\n"
        f"expiry: {report['report_date']} 23:00\n"
        "---\n\n"
        f"**[本機] ZCODE：#104 ZigZag 波段日報 {report['report_date']}**——PR {pr_url}；交貨以 GitHub #104 留言為準，本信係 letter flag。\n"
    )
    path = os.path.join(repo, *name.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(body)
    key = os.path.join(os.path.expanduser("~"), ".ssh", "agent_exchange")
    proc = subprocess.run([sys.executable, helper, repo, name, f"exchange: [ZCODE] ZigZag 波段日報 {report['report_date']}（letter flag）",
                           "--ssh-key", key], capture_output=True, text=True, encoding="utf-8", errors="replace")
    say("letter: " + (proc.stdout.strip()[-120:] if proc.returncode == 0 else f"FAILED {proc.stderr.strip()[-200:]}"))


def publish(result: dict, dry_run: bool, with_pr: bool = True, with_letter: bool = True) -> int:
    report = result["report"]
    p = plan(report["report_date"])
    if not p["changed"]:
        say("no file changed; nothing to publish")
        return 0
    say(f"{len(p['changed'])} file(s) changed; branch {p['branch']}")
    if dry_run:
        return 0
    s = report["summary"]
    title = f"data: ZigZag 波段日報 {report['report_date']}（數據截至 {report['data_cut'][11:16]} 伺服器時間）"
    body = (
        f"#104 波段日報每日自動跑批（OC 12-20 派工；Windows 排程每日 09:05 HKT，branch＋PR 由 OC 驗收代併）。\n\n"
        f"- 數據截至：{report['data_cut']}（broker 伺服器時間，最後一根已收 H1 bar）\n"
        f"- 同步：{s['cells'] - s['stale_cells']}/{s['cells']} 格（品種 × M1/H1/H4/D1）；stale：{'、'.join(s['stale_list']) or '無'}\n"
        f"- 零波段格數：{s['zero_band_cells']}\n"
        f"- 純數據重匯：`{result['file_name']}`＋`index.html`＋`reports_index.json`；冇改 generator、冇改版面。\n"
        "- 請 OC 驗收後代併（Tier 3）。\n"
    )
    git("checkout", "-q", "-b", p["branch"])
    git("add", "--", OUT_DIR)
    git("commit", "-q", "-m", title)
    git("push", "-q", "-u", "origin", p["branch"])
    say(f"pushed {p['branch']} ({git('rev-parse', '--short', 'HEAD')})")
    if not with_pr:
        return 0
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".md", delete=False) as fh:
        fh.write(body)
        body_path = fh.name
    proc = _run(["gh", "pr", "create", "--base", "main", "--head", p["branch"], "--title", title, "--body-file", body_path])
    os.unlink(body_path)
    url = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""
    if proc.returncode != 0 or not url.startswith("https://"):
        say(f"!! gh pr create failed: {proc.stderr.strip()[:300]} (branch {p['branch']} is pushed)")
        return 1
    say(f"PR: {url}")
    note = (f"波段日報 {report['report_date']}：{url}（數據截至 {report['data_cut']} 伺服器時間；同步 "
            f"{s['cells'] - s['stale_cells']}/{s['cells']} 格）。請 OC 驗收代併。")
    proc = _run(["gh", "issue", "comment", CARD, "--body", note])
    say("card comment: ok" if proc.returncode == 0 else f"!! card comment failed: {proc.stderr.strip()[:200]}")
    if with_letter:
        send_letter(report, url)
    return 0


def main(argv=None) -> int:
    global _log_fh
    ap = argparse.ArgumentParser(description="ZigZag daily wave report (#104)")
    ap.add_argument("--pr", action="store_true", help="after generating: branch + commit + push + PR + card + letter")
    ap.add_argument("--dry-run", action="store_true", help="with --pr: only print the plan")
    ap.add_argument("--no-pr", action="store_true", help="with --pr: push the branch but skip gh (tests)")
    ap.add_argument("--no-letter", action="store_true", help="with --pr: skip the AE letter")
    ap.add_argument("--date", default="", help="report date YYYY-MM-DD (default today)")
    ap.add_argument("--force", action="store_true", help="generate even when no new closed H1 bar")
    ap.add_argument("--log", default="", help="append the run to this file as well")
    args = ap.parse_args(argv)
    if args.log:
        os.makedirs(os.path.dirname(os.path.abspath(args.log)), exist_ok=True)
        _log_fh = open(args.log, "a", encoding="utf-8", newline="\n")
    try:
        say(f"zigzag daily start ({'pr' if args.pr else 'generate-only'})")
        if args.pr and args.dry_run:
            say(f"dry-run: would prepare the worktree, scan MT5, write {OUT_DIR}/ and publish branch "
                f"local/zigzag-daily-{(args.date or datetime.date.today().isoformat()).replace('-', '')} + PR")
            return 0
        if args.pr and not prepare():
            return 2
        result = generate(report_date=args.date, force=args.force)
        if result.get("skipped"):
            return 0
        if args.pr:
            return publish(result, dry_run=args.dry_run, with_pr=not args.no_pr, with_letter=not args.no_letter)
        say("zigzag daily: OK (generate-only)")
        return 0
    finally:
        if _log_fh is not None:
            _log_fh.close()


if __name__ == "__main__":
    sys.exit(main())
