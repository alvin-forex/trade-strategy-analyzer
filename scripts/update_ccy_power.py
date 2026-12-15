#!/usr/bin/env python3
"""
Read MT4 forex_data.csv and update TSA CCY Power data.json + timeline.json
"""
import csv
import json
import os
import sys
from datetime import datetime
from collections import defaultdict

#: TFs the pipeline publishes. M30 retired 2026-12-15 (CCY six-step #4):
#: production never exported M30 — the last valid M30 row is 2026.10.16 17:56
#: and all 167 rows after it are corrupt (ccy3=BUY), so keeping M30 only
#: republished a 2-month-old block. D1 stays (stale-flagged until the
#: MT4-2 D1 chart is mounted; see docs/admin/ccy_power/D1_PIPELINE_OPS.md).
ACTIVE_TIMEFRAMES = ('D1', 'H4', 'H1')
RETIRED_TIMEFRAMES = ('M30',)

CSV_PATH = "/mnt/c/Users/Alvin/AppData/Roaming/MetaQuotes/Terminal/A06E6395D71C5597BD3D45E90C51C549/MQL4/Files/forex_data.csv"

# 響應式注入（卡 #147 generator 長修）：generator 寫頁前確保 <style id="tsa-rt" data-v=2>。
# 同 _health_module() 一樣，scripts/ 執行時 repo root 唔在 sys.path。
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)
try:
    from engine.responsive_fix import ensure_responsive
except Exception:  # pragma: no cover - generator run outside repo
    def ensure_responsive(html, page_path=''):
        return html

READER_CSV_PATH = "/mnt/c/Users/Alvin/AppData/Roaming/MetaQuotes/Terminal/A06E6395D71C5597BD3D45E90C51C549/MQL4/Files/ccy_power_reader.csv"
DATA_JSON = "/home/alvin/.openclaw/workspace/trade_strategy_analyzer/docs/ccy_power/data.json"
TIMELINE_JSON = "/home/alvin/.openclaw/workspace/trade_strategy_analyzer/docs/ccy_power/timeline.json"
PAIRS_JSON = "/home/alvin/.openclaw/workspace/trade_strategy_analyzer/docs/ccy_power/pairs.json"
DB_PATH = "/home/alvin/.openclaw/workspace/trade_strategy_analyzer/data/ccy_power_history.db"

def is_market_closed():
    """檢查是否為週末休市時間（以 HKT 為準）
    週六05:00 HKT（紐約週五收市）→ 週一08:00 HKT（悉尼週一開市）
    """
    now = datetime.now()
    weekday = now.weekday()  # 0=Mon, 5=Sat, 6=Sun
    hour = now.hour

    if weekday == 5 and hour >= 5:  # 週六 05:00 後
        return True, f"週末休市（週六 {hour:02d}:00 HKT）"
    if weekday == 6:  # 週日全天
        return True, "週末休市（週日）"
    if weekday == 0 and hour < 8:  # 週一 08:00 前
        return True, f"週末休市（週一 {hour:02d}:00 HKT，未開市）"
    return False, None

def read_csv():
    """Read latest CCY Power data.
    Priority: ccy_power_reader.csv → ccy_power_v2 DB → forex_data.csv
    ccy_power_reader.csv = CCYPowerReader EA (reads chart objects from 3 TF charts)
    This gives REAL per-TF distinct values from CCY Power Indicator.
    """
    import sqlite3 as sq3
    
    CCY_NAMES = ["AUD", "CAD", "CHF", "EUR", "GBP", "JPY", "NZD", "USD", "XAU"]
    
    # Priority 1: ccy_power_reader.csv (CCYPowerReader EA - reads chart objects)
    if os.path.exists(READER_CSV_PATH):
        try:
            data = {}
            with open(READER_CSV_PATH, 'r') as f:
                reader = csv.DictReader(f)
                # Collect all rows, get latest per TF (retired TFs ignored)
                tf_rows = {tf: [] for tf in ACTIVE_TIMEFRAMES}
                retired_rows = 0
                for row in reader:
                    tf = row.get('timeframe', '')
                    if tf in tf_rows:
                        tf_rows[tf].append(row)
                    elif tf in RETIRED_TIMEFRAMES:
                        retired_rows += 1
                if retired_rows:
                    print(f"[SKIP] Retired TF rows ignored: {retired_rows} "
                          f"({','.join(RETIRED_TIMEFRAMES)})")
                # Valid CCY names whitelist
                VALID_CCYS = {'AUD', 'CAD', 'CHF', 'EUR', 'GBP', 'JPY', 'NZD', 'USD', 'XAU'}
                # Get latest VALID row for each TF (skip corrupted rows)
                picked_ts = {}
                for tf, rows in tf_rows.items():
                    latest = None
                    for r in reversed(rows):
                        # Check if row is valid (first CCY must be a real currency)
                        first_name = r.get('ccy1_name', '').strip()
                        third_name = r.get('ccy3_name', '').strip()
                        if first_name in VALID_CCYS and third_name in VALID_CCYS:
                            latest = r
                            break
                        else:
                            print(f"[SKIP] Corrupted {tf} row @ {r.get('timestamp','')}: ccy1={first_name} ccy3={third_name}")
                    if latest:
                        ccy = {}
                        for i in range(1, 10):
                            name = latest.get(f'ccy{i}_name', '').strip()
                            val = latest.get(f'ccy{i}_power', '0').strip()
                            if name in VALID_CCYS:
                                ccy[name] = float(val)
                        if len(ccy) >= 5:  # At least 5 valid currencies
                            data[tf] = ccy
                            # 時戳要跟「揀中那行」，唔係檔案最後一行（最後一行可能係壞行）
                            picked_ts[tf] = latest.get('timestamp', '').strip()
            if len(data) >= 2:  # At least 2 TFs with data
                print(f"[OK] Using ccy_power_reader.csv: {len(data)} TFs with distinct values")
                # Per-TF real source timestamps (don't fake refresh with datetime.now())
                ts_map = {tf: picked_ts[tf] for tf in picked_ts if tf in data}
                print(f"     Source ts: {ts_map}")
                print(f"     D1: {list(data.get('D1', {}).keys())[:3]} H4: {list(data.get('H4', {}).keys())[:3]} H1: {list(data.get('H1', {}).keys())[:3]}")
                return data, [], ts_map
        except Exception as e:
            print(f"[WARN] ccy_power_reader.csv read failed: {e}")
    
    # Priority 2: ccy_power_v2 DB
    if os.path.exists(DB_PATH):
        try:
            conn = sq3.connect(DB_PATH)
            c = conn.cursor()
            data = {}
            ts_map = {}
            for tf in ACTIVE_TIMEFRAMES:
                c.execute('''SELECT timestamp, AUD, CAD, CHF, EUR, GBP, JPY, NZD, USD, XAU
                             FROM ccy_power_v2 WHERE timeframe=? ORDER BY timestamp DESC LIMIT 1''', (tf,))
                row = c.fetchone()
                if row:
                    ts_map[tf] = row[0]
                    vals = {}
                    for i, name in enumerate(CCY_NAMES):
                        vals[name] = round(float(row[1+i]), 4) if row[1+i] else 0
                    data[tf] = vals
            conn.close()
            if len(data) >= 2:  # At least 2 TFs with distinct data
                print(f"[OK] Using ccy_power_v2 DB: {len(data)} TFs with distinct values")
                return data, [], ts_map
        except Exception as e:
            print(f"[WARN] ccy_power_v2 read failed: {e}")
    
    # Fallback: forex_data.csv (EA output, may have same values across TFs)
    if not os.path.exists(CSV_PATH):
        print(f"ERROR: CSV not found: {CSV_PATH}")
        return None
    
    data = {}
    all_rows = []
    with open(CSV_PATH, 'r') as f:
        reader = csv.DictReader(f)
        for row in reader:
            all_rows.append(row)
            tf = row.get('timeframe', '')
            if tf not in ACTIVE_TIMEFRAMES:
                continue
            if tf not in data:
                ccy = {}
                for i in range(1, 10):
                    name = row.get(f'ccy_{i}_name', '').strip()
                    val = row.get(f'ccy_{i}_power', '0').strip()
                    if name:
                        ccy[name] = float(val)
                if ccy:
                    data[tf] = ccy
    print(f"[WARN] Fallback to forex_data.csv (values may be identical across TFs)")
    ts_map = {}
    for row in all_rows:
        tf = row.get('timeframe', '')
        if tf in data and tf not in ts_map:
            ts_map[tf] = row.get('timestamp', '')
    return data, all_rows, ts_map


def _health_module():
    """Import the repo's CCY Power health gate (engine/ccy_power_health.py).

    The script runs from the repo root in OC's workspace
    (/home/alvin/.openclaw/workspace/trade_strategy_analyzer/scripts/), so the
    repo root has to be on sys.path before `engine` is importable.
    """
    import importlib
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    return importlib.import_module('engine.ccy_power_health')


#: Live timeframes the public page's summary must depend on (card #18)
LIVE_TIMEFRAMES = ('H4', 'H1')


def build_data_document(ccy_data, ts_map=None, now=None):
    """Build the data.json document with per-TF freshness flags (card #18).

    * `stale` maps every TF to True/False (computed by engine.ccy_power_health,
      same rules as the CLI gate).
    * Top-level `timestamp` is the latest SOURCE timestamp among fresh TFs
      (real data time, never wall clock). Wall clock goes to `generated_at`.
    * `health` records the gate verdict + issues list.
    Returns (document, health_report).
    """
    now = now or datetime.now()
    # Retired TFs (M30) are dropped at the document boundary: the pipeline no
    # longer publishes them, and a stale M30 block in data.json only made the
    # public page carry a 2-month-old figure.
    ccy_data = {tf: v for tf, v in ccy_data.items() if tf in ACTIVE_TIMEFRAMES}
    ts_map = {tf: t for tf, t in (ts_map or {}).items() if tf in ACTIVE_TIMEFRAMES}
    out = {
        "success": True,
        "timestamp": now.strftime("%Y.%m.%d %H:%M"),
        "data": ccy_data,
    }
    if ts_map:
        out["data_timestamps"] = ts_map  # real source reading times (per TF)
    health = _health_module()
    report = health.check_document(out, now=now)
    stale = {}
    for tf, row in report["timeframes"].items():
        stale[tf] = bool(row["stale"])
    fresh = sorted(tf for tf in ccy_data if stale.get(tf) is False)
    stale_tfs = sorted(tf for tf, is_stale in stale.items() if is_stale)
    out["stale"] = stale
    out["fresh_timeframes"] = fresh
    out["stale_timeframes"] = stale_tfs
    out["generated_at"] = now.strftime("%Y.%m.%d %H:%M")
    fresh_ts = [(ts_map or {}).get(tf) for tf in fresh]
    fresh_ts = [t for t in fresh_ts if t]
    all_ts = [t for t in (ts_map or {}).values() if t]
    if fresh_ts:
        out["timestamp"] = max(fresh_ts)
        out["timestamp_kind"] = "latest_fresh_source"
    elif all_ts:
        out["timestamp"] = max(all_ts)
        out["timestamp_kind"] = "latest_source_all_stale"
    else:
        out["timestamp_kind"] = "generated_at"
    out["health"] = {"ok": bool(report["ok"]), "issues": list(report["issues"])}
    return out, report


def health_exit_code(report, strict=False):
    """Exit code for cron AFTER data.json has been written.

    Card #18 acceptance: the gate must not stop H1/H4 output while D1/M30 are
    still broken. So:
      * strict (env CCY_POWER_HEALTH_STRICT=1): any issue -> 1
      * default: 1 only when a LIVE TF (H4 or H1) has issues; stale-only
        issues on other TFs are written into data.json (`stale:true`) and
        exit 0 so cron keeps publishing H4/H1.
    """
    if report.get("ok"):
        return 0
    if strict:
        return 1
    rows = report.get("timeframes") or {}
    for tf in LIVE_TIMEFRAMES:
        if (rows.get(tf) or {}).get("issues"):
            return 1
    return 0


def update_data_json(ccy_data, ts_map=None, now=None):
    """Update data.json with latest CCY Power values + per-TF stale flags."""
    out, report = build_data_document(ccy_data, ts_map, now=now)
    with open(DATA_JSON, 'w') as f:
        json.dump(out, f, indent=2)
    
    print(f"[OK] data.json updated: {len(ccy_data)} TFs "
          f"(fresh={out['fresh_timeframes']} stale={out['stale_timeframes']})")
    for tf, vals in ccy_data.items():
        top = sorted(vals.items(), key=lambda x: -x[1])[:3]
        mark = " [STALE]" if out['stale'].get(tf) else ""
        print(f"  {tf}: {', '.join(f'{k}={v:.1f}' for k,v in top)}{mark}")
    print(report["summary"])
    return report

def save_to_db(ccy_data, ts_map=None):
    """Save CCY Power data to ccy_power_v3 for timeline history.
    Always write - this is our primary timeline data source.
    """
    import sqlite3
    
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    
    c.execute('''CREATE TABLE IF NOT EXISTS ccy_power_v3
                 (timestamp TEXT, timeframe TEXT,
                  AUD REAL, CAD REAL, CHF REAL, EUR REAL, GBP REAL,
                  JPY REAL, NZD REAL, USD REAL, XAU REAL,
                  UNIQUE(timestamp, timeframe))''')
    
    count = 0
    now = datetime.now().strftime("%Y.%m.%d %H:%M")
    warned_stale = False
    
    for tf, vals in ccy_data.items():
        try:
            ts = (ts_map or {}).get(tf) or now  # real source timestamp, not wall-clock
            c.execute('''INSERT OR REPLACE INTO ccy_power_v3 
                        (timestamp, timeframe, AUD, CAD, CHF, EUR, GBP, JPY, NZD, USD, XAU)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                     (ts, tf,
                      vals.get('AUD', 0), vals.get('CAD', 0), vals.get('CHF', 0),
                      vals.get('EUR', 0), vals.get('GBP', 0), vals.get('JPY', 0),
                      vals.get('NZD', 0), vals.get('USD', 0), vals.get('XAU', 0)))
            count += 1
        except Exception as e:
            print(f"[WARN] DB insert failed for {tf}: {e}")
    
    conn.commit()
    
    # Keep only last 30 days
    from datetime import timedelta
    cutoff = (datetime.now() - timedelta(days=30)).strftime("%Y.%m.%d %H:%M")
    c.execute("DELETE FROM ccy_power_v3 WHERE timestamp < ?", (cutoff,))
    conn.commit()
    
    conn.close()
    print(f"[OK] ccy_power_v3 updated: {count} TF entries")

def update_timeline_json():
    """Generate timeline.json from ccy_power_v3 (primary) and v2 (supplement).
    v3 = continuously updated by update_ccy_power.py (has 24h data).
    v2 = Pipeline 2 from CCY Power Indicator (may be stale but has per-TF distinct values).
    """
    import sqlite3
    
    if not os.path.exists(DB_PATH):
        print("[WARN] No DB for timeline")
        return
    
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    
    timeline = {}
    for tf in ACTIVE_TIMEFRAMES:
        entries = []
        seen_ts = set()
        
        # Primary: v3 (continuously updated)
        try:
            c.execute('''SELECT timestamp, AUD, CAD, CHF, EUR, GBP, JPY, NZD, USD, XAU 
                         FROM ccy_power_v3 
                         WHERE timeframe = ? 
                         ORDER BY timestamp DESC LIMIT 720''', (tf,))
            rows = c.fetchall()
            for row in reversed(rows):
                if row[0] not in seen_ts:
                    seen_ts.add(row[0])
                    entries.append({
                        "timestamp": row[0],
                        "currencies": {
                            "AUD": row[1], "CAD": row[2], "CHF": row[3],
                            "EUR": row[4], "GBP": row[5], "JPY": row[6],
                            "NZD": row[7], "USD": row[8], "XAU": row[9]
                        }
                    })
        except Exception as e:
            print(f"[WARN] v3 read failed for {tf}: {e}")
        
        # Supplement: v2 (has per-TF distinct values, fill gaps)
        try:
            c.execute('''SELECT timestamp, AUD, CAD, CHF, EUR, GBP, JPY, NZD, USD, XAU 
                         FROM ccy_power_v2 
                         WHERE timeframe = ? 
                         AND timestamp NOT IN ({})
                         ORDER BY timestamp DESC LIMIT 720'''.format(','.join(['?']*len(seen_ts))),
                      (tf,) + tuple(seen_ts))
            rows = c.fetchall()
            for row in reversed(rows):
                entries.append({
                    "timestamp": row[0],
                    "currencies": {
                        "AUD": row[1], "CAD": row[2], "CHF": row[3],
                        "EUR": row[4], "GBP": row[5], "JPY": row[6],
                        "NZD": row[7], "USD": row[8], "XAU": row[9]
                    }
                })
            entries.sort(key=lambda x: x['timestamp'])
        except Exception:
            pass
        
        if entries:
            timeline[tf] = entries
    
    conn.close()
    
    out = {
        "success": True,
        "hours": 720,
        "timeline": timeline
    }
    
    with open(TIMELINE_JSON, 'w') as f:
        json.dump(out, f, indent=2)
    
    total = sum(len(v) for v in timeline.values())
    print(f"[OK] timeline.json: {total} entries across {len(timeline)} TFs")

def update_pairs_json(all_rows):
    """Generate pairs.json with technical analysis from forex_data.csv"""
    if not all_rows:
        print("[WARN] No rows for pairs.json")
        return
    
    pairs = {}
    for row in all_rows:
        sym = row.get('symbol','').rstrip('.')
        tf = row.get('timeframe','')
        try:
            price = float(row.get('close','0'))
            o = float(row.get('open','0'))
            bb_u = float(row.get('bb_upper','0'))
            bb_m = float(row.get('bb_middle','0'))
            bb_l = float(row.get('bb_lower','0'))
            ema20 = float(row.get('ema20','0'))
            ema50 = float(row.get('ema50','0'))
            ema200 = float(row.get('ema200','0'))
            atr = float(row.get('atr14','0'))
            rsi = float(row.get('rsi14','0'))
            macd_h = float(row.get('macd_hist','0'))
        except:
            continue
        
        if sym not in pairs: pairs[sym] = {}
        
        # Signal calculation
        signals = []
        if rsi > 70: signals.append(-2)
        elif rsi > 60: signals.append(1)
        elif rsi > 40: signals.append(0)
        elif rsi > 30: signals.append(-1)
        else: signals.append(2)
        
        if macd_h > 0: signals.append(1)
        elif macd_h < 0: signals.append(-1)
        else: signals.append(0)
        
        if ema20 > ema50 > ema200: signals.append(2)
        elif ema20 > ema50: signals.append(1)
        elif ema20 < ema50 < ema200: signals.append(-2)
        elif ema20 < ema50: signals.append(-1)
        else: signals.append(0)
        
        # BB: 均值回歸邏輯（與前端 JS bbSignal 一致）
        if bb_u > bb_l:
            bb_pos = (price - bb_l) / (bb_u - bb_l)
            if bb_pos > 0.8: signals.append(-1)   # 接近上軌 = 超買
            elif bb_pos < 0.2: signals.append(1)  # 接近下軌 = 超賣
            else: signals.append(0)
        else:
            signals.append(0)
        
        total = sum(signals)
        if total >= 3: bias = "Strong Buy"
        elif total >= 1: bias = "Buy"
        elif total <= -3: bias = "Strong Sell"
        elif total <= -1: bias = "Sell"
        else: bias = "Neutral"
        
        change = round((price - o) / o * 10000, 1) if o > 0 else 0
        
        pairs[sym][tf] = {
            "o": o, "h": float(row.get('high','0')), "l": float(row.get('low','0')), "c": price,
            "bb_u": bb_u, "bb_m": bb_m, "bb_l": bb_l,
            "ema20": ema20, "ema50": ema50, "ema200": ema200,
            "atr": atr, "rsi": rsi,
            "macd_h": macd_h,
            "signal": total, "bias": bias, "change": change
        }
    
    # Sort by D1 signal
    sorted_pairs = dict(sorted(pairs.items(), key=lambda x: -(x[1].get('D1',{}).get('signal',0))))
    
    out = {"success": True, "pairs": sorted_pairs}
    with open(PAIRS_JSON, 'w') as f:
        json.dump(out, f)
    print(f"[OK] pairs.json: {len(sorted_pairs)} pairs")

if __name__ == "__main__":
    # 休市時間檢查
    closed, reason = is_market_closed()
    if closed:
        print(f"[SKIP] {reason}")
        sys.exit(0)  # 正常退出，不報錯
    
    result = read_csv()
    if result is None:
        sys.exit(1)
    
    ccy_data, all_rows, ts_map = result
    
    if not ccy_data:
        print("ERROR: No CCY Power data in CSV")
        sys.exit(1)
    
    # Warn loudly if source data is stale (MT4/EA stopped writing)
    if ts_map:
        try:
            src_latest = max(ts_map.values())
            src_dt = datetime.strptime(src_latest, "%Y.%m.%d %H:%M")
            age_h = (datetime.now() - src_dt).total_seconds() / 3600
            if age_h > 24:
                print(f"[WARN] ⚠️ SOURCE DATA STALE: latest source reading is {age_h:.0f}h old ({src_latest}). "
                      f"MT4/EA likely stopped — writing DB with REAL timestamps (no fake refresh).")
        except ValueError:
            pass

    report = update_data_json(ccy_data, ts_map)
    save_to_db(ccy_data, ts_map)
    update_timeline_json()
    
    # Generate pairs.json from forex_data.csv (EA data has all 29 pairs)
    csv_path = "/mnt/c/Users/Alvin/AppData/Roaming/MetaQuotes/Terminal/A06E6395D71C5597BD3D45E90C51C549/MQL4/Files/forex_data.csv"
    if os.path.exists(csv_path):
        pair_rows = []
        with open(csv_path) as f:
            reader = csv.DictReader(f)
            for row in reader: pair_rows.append(row)
        update_pairs_json(pair_rows)
    
    # Inject inline data into HTML
    HTML_PATH = "/home/alvin/.openclaw/workspace/trade_strategy_analyzer/docs/ccy_power/index.html"
    import re
    if os.path.exists(HTML_PATH):
        with open(HTML_PATH, 'r') as f: html = f.read()
        with open(DATA_JSON, 'r') as f: data_json = json.load(f)
        with open(TIMELINE_JSON, 'r') as f: timeline_json = json.load(f)
        # Fill H4/H1 from D1 if missing
        d1 = data_json.get('data', {}).get('D1', {})
        if d1:
            for tf in ['H4', 'H1']:
                if tf not in data_json.get('data', {}) or not data_json['data'][tf]:
                    data_json.setdefault('data', {})[tf] = dict(d1)
        # Remove existing inline script blocks
        html = re.sub(r'<script>window\.__CCY_POWER_DATA__\s*=\s*\{.*?\};</script>\n?', '', html, flags=re.DOTALL)
        html = re.sub(r'<script>window\.__CCY_TIMELINE_DATA__\s*=\s*\{.*?\};</script>\n?', '', html, flags=re.DOTALL)
        # Insert both before </head>
        inject = '<script>window.__CCY_POWER_DATA__ = ' + json.dumps(data_json) + ';</script>\n'
        inject += '<script>window.__CCY_TIMELINE_DATA__ = ' + json.dumps(timeline_json) + ';</script>\n'
        html = html.replace('</head>', inject + '</head>')
        html = ensure_responsive(html)
        with open(HTML_PATH, 'w') as f: f.write(html)
        print("[OK] HTML inline data injected (power + timeline)")

    # Staleness gate exit code (card #18): data.json is already written with
    # per-TF stale flags; only fail the cron when a LIVE TF (H4/H1) is broken.
    strict = os.environ.get('CCY_POWER_HEALTH_STRICT') == '1'
    rc = health_exit_code(report, strict=strict)
    if rc:
        print(f"[FAIL] CCY Power health gate: {'strict' if strict else 'live TF issue'} -> exit {rc}")
        sys.exit(rc)
    print("[DONE] CCY Power update complete")
