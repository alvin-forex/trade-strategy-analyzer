#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
方案 A：共用純數字壓縮 K 線庫匯出器（scripts/export_shared_ohlc.py）
將 market_data/<SYM>/M5.parquet 壓縮為整數差值（Delta-Encoded Columnar JSON + Gzip），
供瀏覽器以原生 DecompressionStream('gzip') 即時解壓並由 docs/bt/bt_indicators.js
毫秒級重算 STC / RSI / MACD / ADX / ATR / 保力加通道 / 均線 / BE 線。

用法：
  python scripts/export_shared_ohlc.py --symbols AUDCAD
  python scripts/export_shared_ohlc.py --all
"""
import argparse
import gzip
import json
import pathlib
import sys
import pandas as pd

REPO = pathlib.Path(__file__).resolve().parent.parent
MD_DIR = REPO / "market_data"
OUT_DIR = REPO / "docs" / "data" / "bt_ohlc"


def digits_for(sym: str) -> int:
    s = sym.upper()
    if s == "XAUJPY":
        return 0
    if s.startswith("XAU") or s.startswith("BTC"):
        return 2
    if s.startswith("XAG"):
        return 3
    if "JPY" in s:
        return 3
    return 5


def export_symbol(sym: str, tf: str = "M5") -> dict:
    pq = MD_DIR / sym / f"{tf}.parquet"
    if not pq.exists():
        raise FileNotFoundError(f"Missing parquet: {pq}")

    df = pd.read_parquet(pq).sort_index()
    digits = digits_for(sym)
    scale = 10 ** digits
    tf_min = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}[tf]

    ts = [int(t.timestamp() // 60) for t in df.index]
    o = (df["Open"] * scale).round().astype(int).tolist()
    h = (df["High"] * scale).round().astype(int).tolist()
    l = (df["Low"] * scale).round().astype(int).tolist()
    c = (df["Close"] * scale).round().astype(int).tolist()

    n = len(ts)
    dt = [0] + [ts[i] - ts[i - 1] for i in range(1, n)]
    do = [0] + [o[i] - c[i - 1] for i in range(1, n)]
    dh = [h[i] - max(o[i], c[i]) for i in range(n)]
    dl = [min(o[i], c[i]) - l[i] for i in range(n)]
    dc = [c[i] - o[i] for i in range(n)]

    # Round-trip parity check (exact 0-point drift)
    rt_t, rt_c = ts[0], o[0] + dc[0]
    for i in range(n):
        if i > 0:
            rt_t += dt[i]
            rt_o = rt_c + do[i]
        else:
            rt_o = o[0]
        rt_c = rt_o + dc[i]
        top = max(rt_o, rt_c)
        bot = min(rt_o, rt_c)
        assert rt_t == ts[i] and rt_o == o[i] and (top + dh[i]) == h[i] and (bot - dl[i]) == l[i] and rt_c == c[i], \
            f"Round-trip mismatch at bar {i}"

    payload = {
        "v": 1,
        "sym": sym,
        "tf": tf_min,
        "digits": digits,
        "scale": scale,
        "n": n,
        "t0": ts[0],
        "o0": o[0],
        "dt": dt,
        "do": do,
        "dh": dh,
        "dl": dl,
        "dc": dc,
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    gz = gzip.compress(raw, compresslevel=9)
    out_path = OUT_DIR / f"{sym}_{tf}.json.gz"
    out_path.write_bytes(gz)

    first_iso = df.index[0].strftime("%Y-%m-%dT%H:%M")
    last_iso = df.index[-1].strftime("%Y-%m-%dT%H:%M")
    meta = {
        "sym": sym,
        "tf": tf,
        "tf_min": tf_min,
        "file": out_path.name,
        "bars": n,
        "digits": digits,
        "from": first_iso,
        "to": last_iso,
        "raw_bytes": len(raw),
        "gz_bytes": len(gz),
    }
    print(f"[OK] {sym}_{tf}.json.gz: {n} bars ({first_iso} -> {last_iso}) | raw={len(raw)/1024:.1f} KB -> gz={len(gz)/1024:.1f} KB (parity=0 drift)")
    return meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", nargs="*", default=[], help="List of symbols to export")
    ap.add_argument("--all", action="store_true", help="Export all available market_data symbols")
    ap.add_argument("--tf", default="M5", choices=["M1", "M5", "H4", "D1"])
    args = ap.parse_args()

    if args.all:
        syms = sorted(d.name for d in MD_DIR.iterdir() if d.is_dir() and (d / f"{args.tf}.parquet").exists())
    else:
        syms = args.symbols
    if not syms:
        print("Specify --symbols or --all", file=sys.stderr)
        sys.exit(1)

    manifest_path = OUT_DIR / "manifest.json"
    manifest = json.loads(manifest_path.read_text("utf-8")) if manifest_path.exists() else {"v": 1, "entries": {}}
    for s in syms:
        m = export_symbol(s.upper(), args.tf)
        manifest["entries"][f"{m['sym']}_{m['tf']}"] = m

    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[OK] Updated {manifest_path} ({len(manifest['entries'])} entries)")


if __name__ == "__main__":
    main()
