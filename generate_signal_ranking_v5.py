#!/usr/bin/env python3
"""Generate Signal Ranking HTML (DDE v5 — 4 dimensions, ranking-based).

WR 15% + PF 20% + DD 25% + Martin 40%

Changes from v4:
  - Ranking-based scoring (percentile within all Signal×CCY)
  - 4 dimensions instead of 5
  - Profit Factor replaces Risk/Reward
  - Real data, no normalization distortion
"""
import sys
import os
import json
import re
from pathlib import Path
from collections import defaultdict
from datetime import datetime
from typing import List, Dict, Any

sys.path.insert(0, str(Path(__file__).parent / 'scripts'))
sys.path.insert(0, str(Path(__file__).parent))

from dde_v5_scorer import run_v5_scoring, get_ea

BASE_DIR: Path = Path(__file__).parent
SAMPLES_DIR: Path = BASE_DIR / 'samples'
OUTPUT_DIR: Path = BASE_DIR / 'output'
DOCS_DIR: Path = BASE_DIR / 'docs'

EA_COLORS: Dict[str, tuple] = {
    'DW':      ('#4a148c', '#ce93d8'),
    'SMA':     ('#1b5e20', '#a5d6a7'),
    'SMAPro':  ('#1b5e20', '#c8e6c9'),
    'MKD':     ('#e65100', '#ffcc80'),
    'MKDPro':  ('#bf360c', '#ffab91'),
    'Flash':   ('#0d47a1', '#90caf9'),
    'S10':     ('#004d40', '#80cbc4'),
    'GC':      ('#0d47a1', '#90caf9'),
    'GS':      ('#1a237e', '#9fa8da'),
    'MAN':     ('#4527a0', '#b39ddb'),
    'UNK':     ('#333', 'var(--text2)'),
}

EA_OVERRIDES: Dict[str, str] = {
    '10344': 'Flash',
    '12173': 'SMA',
    '7999': 'MKD',
    '38678': 'DW',
}

from config import EA_MAP, normalize_ea_name   # 站務②：完整名→家族tag 查色用

import os as _os, sys as _sys
_rt_root = _os.path.dirname(_os.path.abspath(__file__))
for _ in range(3):
    if _os.path.isdir(_os.path.join(_rt_root, 'engine')):
        break
    _rt_root = _os.path.dirname(_rt_root)
if _rt_root not in _sys.path:
    _sys.path.insert(0, _rt_root)
try:
    from engine.responsive_fix import ensure_responsive
except Exception:  # pragma: no cover - generator run outside repo
    def ensure_responsive(html, page_path=''):
        return html


def get_ea_style(ea_tag: str) -> str:
    """Return inline CSS style for EA tag badge."""
    first = ea_tag.split('/')[0]
    if first not in EA_COLORS:
        # 站務②（2026-10-28）：get_ea() 改讀 ea_name_mapping.json 後，ea_tag 可能係
        # 完整名＋版本（如「Dragon Wave v2.10」）——剝版本號→normalize 返家族 tag 查色；
        # 查唔到先照舊 UNK 灰色（零迴歸：tag 形態舊路完全唔受影響）。
        base = re.split(r'\s+[vV]\d', first)[0].strip()
        if base != first:
            norm = normalize_ea_name(base)
            if norm in EA_COLORS:
                first = norm
    bg, fg = EA_COLORS.get(first, EA_COLORS['UNK'])
    return f'background:{bg};color:{fg}'


def get_score_class(score: float) -> str:
    """Return CSS class for DDE score."""
    if score >= 90: return 's90'
    elif score >= 80: return 's80'
    elif score >= 70: return 's70'
    elif score >= 60: return 's60'
    else: return 's0'


def get_dd_class(dd_value: float) -> str:
    """Return CSS class for drawdown value."""
    abs_dd = abs(dd_value)
    if abs_dd < 500: return 'dd-g'
    elif abs_dd < 2000: return 'dd-y'
    else: return 'dd-r'


def generate_html(all_results: List[Dict[str, Any]], link_prefix: str = '../reports/', sidebar_prefix: str = '../') -> str:
    """Generate Signal Ranking HTML (v5).

    Aggregates per-Signal: average v5 score across all CCY pairs.

    Args:
        all_results: List of scoring result dicts from dde_v5_scorer.
        link_prefix: Relative prefix for report links; must match the deploy
            location: 'reports/' at docs/ root (GitHub Pages), '../../reports/'
            under docs/admin/, '../reports/' for local output/ copies.
        sidebar_prefix: Relative prefix for sidebar.js/tsa_tokens.css ('' at docs/
            root, '../../' under docs/admin/, '../' for local output/ copies).

    Returns:
        Complete HTML string.
    """

    # Separate scored vs red card
    scored: List[Dict[str, Any]] = [r for r in all_results if not r['red_card']]
    red: List[Dict[str, Any]] = [r for r in all_results if r['red_card']]

    # Aggregate per signal
    by_signal: Dict[str, List[Dict]] = defaultdict(list)
    for r in all_results:
        by_signal[r['signal_id']].append(r)

    signal_stats: List[Dict[str, Any]] = []
    for sid, rows in by_signal.items():
        valid_rows: List[Dict] = [r for r in rows if not r['red_card']]
        if not valid_rows:
            # All red cards
            signal_stats.append({
                'signal_id': sid,
                'ea': rows[0]['ea'],
                'avg_v5': 0,
                'total_symbols': len(rows),
                'clean_symbols': 0,
                'clean_pct': 0,
                'red_cards': len(rows),
                'total_trades': sum(r['trades'] for r in rows),
                'win_rate': round(sum(r['win_rate'] for r in rows) / len(rows), 1),
                'total_net_pips': round(sum(r['total_net_pips'] for r in rows), 1),
                'total_net_profit': round(sum(r['total_net_profit'] for r in rows), 1),
                'max_dd_pips': round(max(r['max_dd_pips'] for r in rows), 1),
                'pf': round(sum(r['pf'] for r in rows) / len(rows), 2),
                'wal': round(sum(r['wal'] for r in rows) / len(rows), 3),
            })
            continue

        avg_v5 = round(sum(r['dde_v5'] for r in valid_rows) / len(valid_rows), 1)
        total_trades = sum(r['trades'] for r in rows)
        avg_wr = round(sum(r['win_rate'] for r in rows) / len(rows), 1)
        total_pips = round(sum(r['total_net_pips'] for r in rows), 1)
        total_profit = round(sum(r['total_net_profit'] for r in rows), 1)
        max_dd = round(max(r['max_dd_pips'] for r in rows), 1)
        avg_pf = round(sum(r['pf'] for r in rows) / len(rows), 2)
        avg_wal = round(sum(r['wal'] for r in rows) / len(rows), 3)

        signal_stats.append({
            'signal_id': sid,
            'ea': rows[0]['ea'],
            'avg_v5': avg_v5,
            'total_symbols': len(rows),
            'clean_symbols': len(valid_rows),
            'clean_pct': round(len(valid_rows) / len(rows) * 100),
            'red_cards': len(rows) - len(valid_rows),
            'total_trades': total_trades,
            'win_rate': avg_wr,
            'total_net_pips': total_pips,
            'total_net_profit': total_profit,
            'max_dd_pips': max_dd,
            'pf': avg_pf,
            'wal': avg_wal,
        })

    signal_stats.sort(key=lambda x: x['avg_v5'], reverse=True)
    total_signals: int = len(signal_stats)

    scored_stats: List[Dict[str, Any]] = [s for s in signal_stats if s['clean_symbols'] > 0]
    avg_score: float = round(sum(s['avg_v5'] for s in scored_stats) / len(scored_stats), 1) if scored_stats else 0
    best_score: float = scored_stats[0]['avg_v5'] if scored_stats else 0
    worst_score: float = scored_stats[-1]['avg_v5'] if scored_stats else 0
    avg_clean_pct: float = round(sum(s['clean_pct'] for s in scored_stats) / len(scored_stats)) if scored_stats else 0
    today: str = datetime.now().strftime('%Y-%m-%d')

    # Build rows
    def make_rows(stats_list: List[Dict[str, Any]]) -> str:
        rows_html: str = ''
        for i, s in enumerate(stats_list, 1):
            rank: str = ''
            row_class: str = ''
            if i == 1: rank = '🥇'; row_class = ' class="top3"'
            elif i == 2: rank = '🥈'; row_class = ' class="top3"'
            elif i == 3: rank = '🥉'; row_class = ' class="top3"'
            else: rank = str(i)

            score_cls: str = get_score_class(s['avg_v5'])
            ea_style: str = get_ea_style(s['ea'])
            dd_cls: str = get_dd_class(s['max_dd_pips'])

            pf_str: str = 'Inf' if s['pf'] > 999 else f'{s["pf"]:.2f}'
            wr_str: str = f'{s["win_rate"]:.1f}%'
            pips_str: str = f'{s["total_net_pips"]:,.0f}p / ${s["total_net_profit"]:,.0f}'
            dd_str: str = f'{s["max_dd_pips"]:,.0f}p'
            wal_str: str = f'{s["wal"]:.2f}'

            clean_icon: str = '✅' if s['clean_pct'] >= 80 else ('⚠️' if s['clean_pct'] >= 50 else '🚫')

            # Check which report files actually exist before generating links
            deep_link: str = f"{link_prefix}index_{s['signal_id']}.html"
            martin_link: str = f"{link_prefix}martin_v4_{s['signal_id']}.html"
            _deep_exists: bool = any(
                (p / f"index_{s['signal_id']}.html").exists()
                for p in (OUTPUT_DIR, BASE_DIR / "reports", DOCS_DIR / "reports")
            )
            _martin_exists: bool = any(
                (p / f"martin_v4_{s['signal_id']}.html").exists()
                for p in (OUTPUT_DIR, BASE_DIR / "reports", DOCS_DIR / "reports")
            )

            # L21 fix: prefer the in-site report (algoforest sends
            # X-Frame-Options: DENY — its pages break inside iframes);
            # fall back to opening the external signal page in a new tab.
            if _deep_exists:
                row_links: str = f'<a href="{link_prefix}index_{s["signal_id"]}.html">{s["signal_id"]}</a>'
            else:
                row_links: str = f'<a href="https://signals.algoforest.com/signals/{s["signal_id"]}" target="_blank" rel="noopener">{s["signal_id"]}</a>'
            if _martin_exists:
                row_links += f' <a href="{martin_link}">📊</a>'
            if _deep_exists:
                row_links += f' <a href="{deep_link}">🔍</a>'

            rows_html += f'''<tr{row_class}>
<td>{rank}</td>
<td>{row_links}</td>
<td><span style="{ea_style};padding:1px 6px;border-radius:3px;font-size:0.8em;font-weight:bold">{s['ea']}</span></td>
<td>{s['total_symbols']}</td>
<td class="{score_cls}">{s['avg_v5']}</td>
<td>{clean_icon} {s['clean_pct']}%</td>
<td>{wr_str}</td>
<td>{s['total_trades']:,}</td>
<td>{pf_str}</td>
<td>{pips_str}</td>
<td class="{dd_cls}">{dd_str}</td>
<td>{wal_str}</td>
</tr>
'''
        return rows_html

    thead_html: str = '''<thead><tr>
<th data-col="idx" data-type="num">#<span class="arrow"></span></th>
<th data-col="signal" data-type="num">Signal<span class="arrow"></span></th>
<th data-col="ea" data-type="str">EA<span class="arrow"></span></th>
<th data-col="ccy" data-type="num">CCY<span class="arrow"></span></th>
<th data-col="dde" data-type="num"><span class="tooltip" data-tip="DDE v5 排名制分數 (WR 15% + PF 20% + DD 25% + Martin 40%)">DDE v5</span><span class="arrow"></span></th>
<th data-col="cb" data-type="num"><span class="tooltip" data-tip="Clean Board — 無 Red Card 嘅 CCY 佔比">CB</span><span class="arrow"></span></th>
<th data-col="wr" data-type="num">Win%<span class="arrow"></span></th>
<th data-col="trades" data-type="num">Trades<span class="arrow"></span></th>
<th data-col="pf" data-type="num">PF<span class="arrow"></span></th>
<th data-col="profit" data-type="num"><span class="tooltip" data-tip="總淨利潤（pips / USD）">Profit</span><span class="arrow"></span></th>
<th data-col="dd" data-type="num"><span class="tooltip" data-tip="最大回撤（pips）">Max DD</span><span class="arrow"></span></th>
<th data-col="wal" data-type="num">WAL<span class="arrow"></span></th>
</tr></thead>'''

    html = f'''<!DOCTYPE html>
<html lang="zh-HK">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>🏆 Signal 排名 (v5)</title>
<style>
/* === Unified Theme System === */
:root{{--font-main:-apple-system,BlinkMacSystemFont,'Segoe UI','PingFang TC','Microsoft JhengHei',sans-serif;--radius:8px;--shadow:0 2px 8px rgba(0,0,0,0.12)}}
[data-theme="dark"]{{--bg:#0F1520;--bg-card:#161E2E;--bg-hover:#1C2638;--text:#E6EDF5;--text2:#A8B4C4;--primary:#5CA8FF;--accent:#38BDF8;--green:#22C55E;--red:#EF4444;--yellow:#EAB308;--orange:#F97316;--border:#2A3650;--th-bg:#161E2E;--nav-bg:transparent;--grade-a:#22C55E;--grade-b:#EAB308;--grade-c:#F97316;--grade-d:#EF4444;--header-from:#1C2638;--header-to:#0F1520}}
[data-theme="light"]{{--bg:#F1F5F9;--bg-card:#ffffff;--bg-hover:#E2E8F0;--text:#1E293B;--text2:#64748B;--primary:#2563EB;--accent:#0EA5E9;--green:#16A34A;--red:#DC2626;--yellow:#CA8A04;--orange:#EA580C;--border:#CBD5E1;--th-bg:#E2E8F0;--nav-bg:rgba(0,0,0,0.03);--grade-a:#16A34A;--grade-b:#CA8A04;--grade-c:#EA580C;--grade-d:#DC2626;--header-from:#E2E8F0;--header-to:#F1F5F9}}
*{{transition:background-color .25s ease,color .25s ease,border-color .25s ease}}
.theme-toggle{{width:36px;height:36px;border:1px solid var(--border);border-radius:50%;background:var(--bg-card);color:var(--text);font-size:18px;cursor:pointer;display:flex;align-items:center;justify-content:center;box-shadow:var(--shadow);line-height:1;padding:0;flex-shrink:0}}.theme-toggle:hover{{background:var(--bg-hover);transform:scale(1.1)}}
    /* ==== TSA 標準 NAV BAR 48px sticky（方案 C·20261109_0805 加急深統一；ccy/tug 同款）==== */
    .nav{{position:sticky;top:0;z-index:50;display:flex;align-items:stretch;height:48px;background:#161E2E;border-bottom:1px solid #2A3650;padding:0 24px;overflow-x:auto;overflow-y:hidden}}
    .nav a{{display:flex;align-items:center;padding:0 14px;color:#A8B4C4;text-decoration:none;font-size:14px;white-space:nowrap;border-bottom:2px solid transparent}}
    .nav a:hover{{color:#E6EDF5;background:#1C2638}}
    .nav a[aria-current="page"]{{color:#5CA8FF;font-weight:700;border-bottom-color:#5CA8FF}}
    /* 漢堡全屏 drawer（手機；與桌面同一清單） */
    .navdrawer{{position:fixed;inset:0;z-index:220;background:rgba(10,14,22,.72);display:flex;flex-direction:column;align-items:stretch;justify-content:center;padding:32px}}
    .navdrawer[hidden]{{display:none}}
    .navdrawer nav{{display:flex;flex-direction:column;gap:8px;max-width:420px;margin:0 auto;width:100%}}
    .navdrawer a{{display:flex;align-items:center;height:56px;padding:0 16px;background:#161E2E;border:1px solid #2A3650;border-radius:6px;color:#E6EDF5;font-size:16px;font-weight:500;text-decoration:none}}
    .navdrawer a[aria-current="page"]{{color:#5CA8FF;font-weight:700;border-color:#5CA8FF}}
    .navdrawer-x{{position:absolute;top:16px;right:16px;width:44px;height:44px;border:1px solid #2A3650;border-radius:6px;background:#161E2E;color:#E6EDF5;font-size:18px;cursor:pointer}}
    .burger{{display:none}}
    @media (max-width:720px){{
      .nav{{display:none}}
      .burger{{display:block;position:fixed;top:8px;right:10px;z-index:60;width:40px;height:40px;border:1px solid #2A3650;border-radius:8px;background:#161E2E;color:#E6EDF5;font-size:18px;cursor:pointer}}
    }}
*{{margin:0;padding:0;box-sizing:border-box}}
body{{font-family:var(--font-main);background:var(--bg);color:var(--text);padding:16px;font-size:13px}}
h1{{font-size:1.3em;margin-bottom:4px;color:var(--primary)}}
.info-tip:hover .info-tip-text{{display:block}}
.sum{{background:var(--bg-card);border:1px solid var(--border);border-radius:var(--radius);padding:10px 14px;margin-bottom:12px;display:flex;flex-wrap:wrap;gap:20px}}
.sum .v{{font-size:1.3em;font-weight:bold;color:var(--gold)}}
.sum .l{{font-size:0.7em;color:var(--text2)}}
table{{width:100%;border-collapse:collapse;min-width:800px}}
th{{background:var(--th-bg);padding:8px 10px;text-align:left;border-bottom:2px solid var(--primary);color:var(--primary);font-size:0.8em;white-space:nowrap;cursor:pointer;user-select:none}}
th:hover{{background:var(--bg-hover)}}
th .arrow{{font-size:0.65em;margin-left:3px;opacity:0.3}}
th.asc .arrow{{opacity:1}}
th.desc .arrow{{opacity:1}}
td{{padding:6px 10px;border-bottom:1px solid var(--border);font-size:0.9em}}
tr:hover{{background:var(--bg-hover)}}
tr.top3{{background:rgba(255,215,0,0.03)}}
a{{color:var(--accent);text-decoration:none;font-weight:bold}}
a:hover{{text-decoration:underline}}
.container{{overflow-x:auto}}
.s90{{color:var(--green);font-weight:bold}}.s80{{color:#8BC34A;font-weight:bold}}.s70{{color:var(--yellow);font-weight:bold}}.s60{{color:var(--orange);font-weight:bold}}.s0{{color:var(--red);font-weight:bold}}
.dd-g{{color:var(--green)}}.dd-y{{color:var(--yellow)}}.dd-r{{color:var(--red)}}
.tooltip{{position:relative;cursor:help}}
.tooltip::after{{content:attr(data-tip);position:absolute;bottom:120%;left:50%;transform:translateX(-50%);background:var(--bg-hover);border:1px solid #333;color:#ddd;font-size:0.75em;padding:6px 10px;border-radius:6px;white-space:nowrap;opacity:0;pointer-events:none;transition:opacity 0.2s;z-index:99;font-weight:normal}}
.tooltip:hover::after{{opacity:1}}
select{{background:var(--bg-card);border:1px solid var(--border);color:var(--text);padding:8px 12px;border-radius:6px;margin-bottom:12px;font-size:14px}}
input[type=text]{{background:var(--bg-card);border:1px solid var(--border);color:var(--text);padding:8px 12px;border-radius:6px;font-size:14px;width:160px}}
input[type=text]::placeholder{{color:#555}}
label{{color:var(--text2);font-size:0.9em;margin-left:12px}}
@media(max-width:768px){{body{{font-size:11px}}th,td{{padding:3px 5px}}}}
</style>
<!-- 0805 缺陷補充（W2 併入）：P0 四件套第 4 件 tsa_tokens.css——單一色源（頁內主題塊已同步 canonical 值） -->
<link rel="stylesheet" href="{sidebar_prefix}tsa_tokens.css">
<script>
(function(){{
  const saved=localStorage.getItem('tsa-theme');
  const t=saved||'dark';
  document.documentElement.setAttribute('data-theme',t);
  document.addEventListener('DOMContentLoaded',function(){{
    const btn=document.getElementById('theme-toggle');
    if(btn)btn.textContent=t==='dark'?'☀️':'🌙';
  }});
}})();
function toggleTheme(){{
  const cur=document.documentElement.getAttribute('data-theme');
  const next=cur==='dark'?'light':'dark';
  document.documentElement.setAttribute('data-theme',next);
  localStorage.setItem('tsa-theme',next);
  const btn=document.getElementById('theme-toggle');
  if(btn)btn.textContent=next==='dark'?'☀️':'🌙';
}}
</script>
</head>
<body>
<nav class="nav" aria-label="主導航"><a href="index.html">首頁</a><a href="signal_ranking.html" aria-current="page">排名</a><a href="forex_news.html">新聞</a><a href="ccy_power/index.html">CCY</a><a href="admin/tasks_board.html">任務板</a><a href="tug_of_war_calculator.html">工具</a></nav>
<div id="navDrawer" class="navdrawer" hidden role="dialog" aria-modal="true" aria-label="導航選單"><button id="navDrawerClose" class="navdrawer-x" aria-label="關閉導航">✕</button><nav aria-label="主導清單（手機）"><a href="index.html">首頁</a><a href="signal_ranking.html" aria-current="page">排名</a><a href="forex_news.html">新聞</a><a href="ccy_power/index.html">CCY</a><a href="admin/tasks_board.html">任務板</a><a href="tug_of_war_calculator.html">工具</a></nav></div>
<button id="burgerBtn" class="burger" aria-label="開啟導航" aria-expanded="false">☰</button>
<button class="theme-toggle" id="theme-toggle" onclick="toggleTheme()" title="切換亮/暗模式"></button>
</div>

<h1>🏆 Signal 排名</h1>
<div style="display:flex;align-items:center;gap:8px;margin-bottom:12px;font-size:0.82em;color:var(--text2)">
<span>{today}</span>
<span class="info-tip" style="position:relative;display:inline-flex;cursor:pointer">
<span style="width:18px;height:18px;border-radius:50%;background:var(--bg-hover);border:1px solid var(--border);display:inline-flex;align-items:center;justify-content:center;font-size:12px;font-style:italic;color:var(--text2)">i</span>
<span class="info-tip-text" style="display:none;position:absolute;top:24px;left:0;background:var(--card2);border:1px solid var(--border);border-radius:8px;padding:10px 14px;font-size:0.82em;line-height:1.6;z-index:50;white-space:nowrap;box-shadow:0 4px 16px rgba(0,0,0,0.3);color:var(--text)">
DDE v5 排名制評分（4維度）<br>
<b style="color:var(--primary)">WR</b> 15%（真實勝率）<br>
<b style="color:var(--primary)">PF</b> 20%（Profit Factor）<br>
<b style="color:var(--primary)">DD</b> 25%（真實 DD%）<br>
<b style="color:var(--primary)">Martin</b> 40%（WAL 層數）<br>
排名制：每個維度喺所有 Signal×CCY 排名後加權
</span>
</span>
</div>

<div class="sum">
<div><div class="v">{total_signals}</div><div class="l">Signals</div></div>
<div><div class="v">{avg_score}</div><div class="l">Avg DDE v5</div></div>
<div><div class="v">{best_score}</div><div class="l">Best</div></div>
<div><div class="v">{worst_score}</div><div class="l">Worst</div></div>
<div><div class="v">{avg_clean_pct}%</div><div class="l">Avg CB</div></div>
</div>

<div class="container"><table id="tbl">{thead_html}<tbody>
{make_rows(signal_stats)}
</tbody></table></div>

<script>
document.querySelectorAll('table[id^="tbl"]').forEach(function(table) {{
  table.querySelectorAll('thead th').forEach(function(th, i) {{
    th.addEventListener('click', function() {{
      var tbody = table.tBodies[0];
      var rows = Array.from(tbody.querySelectorAll('tr'));
      var dir = th.classList.contains('asc') ? 'desc' : 'asc';
      table.querySelectorAll('thead th').forEach(function(h) {{ h.classList.remove('asc', 'desc'); }});
      th.classList.add(dir);
      rows.sort(function(a, b) {{
        var va = a.cells[i].textContent.trim().replace(/[^0-9.\\-]/g, '');
        var vb = b.cells[i].textContent.trim().replace(/[^0-9.\\-]/g, '');
        var na = parseFloat(va) || 0;
        var nb = parseFloat(vb) || 0;
        if (!isNaN(na) && !isNaN(nb)) return dir === 'asc' ? na - nb : nb - na;
        return dir === 'asc' ? va.localeCompare(vb) : vb.localeCompare(va);
      }});
      rows.forEach(function(r) {{ tbody.appendChild(r); }});
    }});
  }});
}});
</script>
<script src="{sidebar_prefix}sidebar.js"></script>
<script>(function(){{var d=document.getElementById('navDrawer'),b=document.getElementById('burgerBtn'),x=document.getElementById('navDrawerClose');if(!d||!b||!x)return;var bar=[].map.call(document.querySelectorAll('.nav>a'),function(a){{return a.getAttribute('href')}});var dr=[].map.call(document.querySelectorAll('.navdrawer nav>a'),function(a){{return a.getAttribute('href')}});if(JSON.stringify(bar)!==JSON.stringify(dr))console.error('[nav] bar/drawer 清單唔一致',bar,dr);function open(){{d.hidden=false;b.setAttribute('aria-expanded','true');x.focus()}}function close(){{d.hidden=true;b.setAttribute('aria-expanded','false');b.focus()}}b.addEventListener('click',open);x.addEventListener('click',close);d.addEventListener('click',function(e){{if(e.target===d)close()}});document.addEventListener('keydown',function(e){{if(e.key==='Escape'&&!d.hidden)close()}});}})();</script>
</body></html>'''

    return ensure_responsive(html)


def reencrypt_core_pages() -> None:
    """任務 G（老闆裁定 2026-10-23）：generator 寫入後即時復活加密，防明文再被覆寫/commit。

    加密邏輯單一真相源 = scripts/encrypt_admin_pages.sh：
      - pw file 缺失 → script exit 1（報錯停低），唔會靜默寫明文
      - 無嘢要加密 → script exit 0（dry-safe）
    呢度 check returncode：加密失敗即停，唔准帶病生成（老闆驗收第 4 點）。"""
    import subprocess, sys
    from pathlib import Path
    repo_root = Path(__file__).resolve().parents[0]
    script = repo_root / 'scripts' / 'encrypt_admin_pages.sh'
    if not script.exists():
        raise SystemExit(f'[task-G] encrypt script not found: {script} — 停低，唔准出明文頁')
    r = subprocess.run(['bash', str(script)], capture_output=True, text=True, cwd=str(repo_root))
    sys.stdout.write(r.stdout or '')
    if r.returncode != 0:
        sys.stderr.write(r.stderr or '')
        raise SystemExit('[task-G] encrypt_admin_pages.sh failed — '
                         'CORE_PAGES 明文唔准帶病輸出（可能 pw file 缺失），停低')


def main() -> None:
    """Main entry point: run v5 scoring and generate ranking HTML."""
    print("=" * 60)
    print("🦀 Signal Ranking Generator — DDE v5 (4 Dimensions, Ranking-based)")
    print("=" * 60)

    # Run v5 scoring (which saves to SQLite)
    all_results: List[Dict[str, Any]] = run_v5_scoring()

    if not all_results:
        print("❌ No results")
        return

    # Generate HTML
    # Legacy local copy under output/ (repo-root ../reports/ still applies there)
    html_local: str = generate_html(all_results)
    output_path: Path = OUTPUT_DIR / 'signal_ranking_dde_v5.html'
    with open(output_path, 'w', encoding='utf-8') as f:
        f.write(html_local)

    # GitHub Pages (docs/ root): site-relative links, L21-safe
    # (2026-11-01: docs/signal_ranking_dde_v5.html write removed — page was
    # boss-ruled deleted as duplicate (c9e7e185+370c7df); writing it again
    # would resurrect a deleted plaintext page outside gate coverage.)
    html_docs: str = generate_html(all_results, link_prefix='reports/', sidebar_prefix='')
    DOCS_DIR.mkdir(exist_ok=True)

    # Also create signal_ranking.html (main alias, docs/ root too)
    docs_alias: Path = DOCS_DIR / 'signal_ranking.html'
    with open(docs_alias, 'w', encoding='utf-8') as f:
        f.write(html_docs)

    # (2026-11-01: admin/ copy retired — boss-ruled admin reorg 34b49ae0 moved
    # 261 pages to root plaintext and deleted admin/signal_ranking.html.
    # docs/signal_ranking.html above is now the single live ranking page;
    # also retires the topnav-prefix bug class reported in OpenClaw 1810.)

    # Copy index_*.html deep-analysis reports to reports/ so relative links resolve
    import shutil
    reports_dir: Path = BASE_DIR / 'reports'
    reports_dir.mkdir(exist_ok=True)
    copied: int = 0
    for src_dir in (OUTPUT_DIR, DOCS_DIR / 'reports'):
        for idx_file in src_dir.glob('index_*.html'):
            dest: Path = reports_dir / idx_file.name
            if not dest.exists() or dest.stat().st_mtime < idx_file.stat().st_mtime:
                shutil.copy2(idx_file, dest)
                copied += 1
    if copied:
        print(f"   Copied {copied} index_*.html reports → reports/")

    # 任務 G：寫入完成後即時復活加密（所有明文寫入都喺上面發生）。
    # 注意：原本放在 print(len(html)) 之後，但該行有既有 NameError bug（html 未定義），
    # 加密呼叫永遠行唔到 → 移到 crash 位之前。NameError 本身回報 ZCODE。
    reencrypt_core_pages()

    print(f"\n✅ Generated: {output_path}")
    print(f"   Size: {len(html_docs):,} bytes")


if __name__ == '__main__':
    main()
