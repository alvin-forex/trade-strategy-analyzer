"""Build a local MT4 ``.hst`` cache from the MT5 terminal (#163 WP-BT2).

Why this exists: the BT reports were run on ``VantageMarkets-Demo`` for
2024-01-01..2026-12-08, while the local MT4 ``Alpari-Pro.ECN-Demo`` folder only
holds a few weeks of M1/H1 and a few months of H4.  The local MT5 terminal
(``Alpari-MT5-Demo``) already carries 2024-01-02..2026-12-18 for M15 / M30 /
H1 / H4 / D1 across all 32 traded symbols, plus ~100k bars (~17 months) of M5.

Pulling them once into a local cache directory as standard 148+60 ``.hst`` files
lets ``HistorySource`` (and ``indicators`` / ``whatif`` / ``slices``) run
offline in seconds without touching git or the MT4 folder.  When BT later ships
same-broker ``VantageMarkets-Demo`` ``.hst`` files, point ``--history-dir``
there instead -- no code changes needed.

Timestamps are written as MT5 server wall-clock seconds read as UTC, matching
``hst_reader.py`` (no timezone shift).  Cache files are marked in a
``_SOURCE.txt`` note so nobody mistakes an Alpari cache for VantageMarkets.
"""

from __future__ import annotations

import os
import struct
import sys
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional, Sequence, Tuple

HEADER_BYTES = 148
RECORD_BYTES = 60
# 2024-01-01 .. 2026-12-08 covers every BT run in the corpus; add a small tail
DEFAULT_START = datetime(2024, 1, 1)
DEFAULT_END = datetime(2026, 12, 10, 23, 59)
TIMEFRAMES: Tuple[Tuple[str, int], ...] = (
    ("M5", 5),
    ("M15", 15),
    ("M30", 30),
    ("H1", 60),
    ("H4", 240),
    ("D1", 1440),
)


def write_hst(path: str, symbol: str, period_min: int, digits: int, bars) -> int:
    """Write chronological MT5 rate rows into a standard MT4 148+60 ``.hst`` file."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    hdr = bytearray(HEADER_BYTES)
    struct.pack_into("<i", hdr, 0, 400)                   # version 400
    # copyright @4 (64), symbol @68 (16), period @84? no: hst_reader uses 68/80/84
    sym_b = symbol.encode("ascii", errors="replace")[:15]
    hdr[68:68 + len(sym_b)] = sym_b
    struct.pack_into("<ii", hdr, 80, int(period_min), int(digits))
    tmp = path + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(hdr)
        buf = bytearray()
        for b in bars:
            buf += struct.pack(
                "<i4x4d2i12x",
                int(b["time"]), float(b["open"]), float(b["high"]),
                float(b["low"]), float(b["close"]), int(b["tick_volume"]), int(b["spread"]),
            )
            if len(buf) >= 65536:
                fh.write(buf)
                buf.clear()
        if buf:
            fh.write(buf)
    os.replace(tmp, path)
    return len(bars)


def _pull_tf(mt5, sym: str, tf_const: int, tf_min: int, start: datetime, end: datetime) -> List:
    """Pull chronological bars without hitting MT5's 100k-bar single-call cap.

    High-frequency series (M5/M15) are fetched month by month; H1/H4/D1 by year.
    """
    out = []
    if tf_min >= 60:
        for y in range(start.year, end.year + 1):
            a = max(start, datetime(y, 1, 1))
            b = min(end, datetime(y, 12, 31, 23, 59))
            r = mt5.copy_rates_range(sym, tf_const, a, b)
            if r is not None and len(r):
                out.extend(r)
        return out
    # M5 / M15: walk month by month
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        a = max(start, datetime(y, m, 1))
        ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
        b = min(end, datetime(ny, nm, 1))
        r = mt5.copy_rates_range(sym, tf_const, a, b)
        if r is not None and len(r):
            out.extend(r)
        y, m = ny, nm
    # dedupe on bar timestamp just in case two windows share a boundary
    seen = {}
    for row in out:
        seen[int(row["time"])] = row
    return [seen[k] for k in sorted(seen)]


def build_cache(out_dir: str, symbols: Sequence[str], *, start: datetime = DEFAULT_START,
                end: datetime = DEFAULT_END, timeframes: Sequence[Tuple[str, int]] = TIMEFRAMES,
                log=print) -> Dict[str, int]:
    """Pull ``symbols`` x ``timeframes`` from the local MT5 terminal into ``out_dir``."""
    import MetaTrader5 as mt5

    if not mt5.initialize():
        raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}")
    t0 = time.time()
    summary: Dict[str, int] = {"files": 0, "bars": 0, "errors": 0}
    try:
        ai = mt5.account_info()
        ti = mt5.terminal_info()
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, "_SOURCE.txt"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(
                f"source=MT5 local read-only cache (NOT VantageMarkets-Demo)\n"
                f"server={ai.server if ai else ''}\n"
                f"terminal={ti.name if ti else ''} build={ti.build if ti else ''}\n"
                f"range={start:%Y-%m-%d}..{end:%Y-%m-%d}\n"
                f"generated_utc={datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}\n"
            )
        tf_const = {"M1": mt5.TIMEFRAME_M1, "M5": mt5.TIMEFRAME_M5, "M15": mt5.TIMEFRAME_M15,
                    "M30": mt5.TIMEFRAME_M30, "H1": mt5.TIMEFRAME_H1, "H4": mt5.TIMEFRAME_H4, "D1": mt5.TIMEFRAME_D1}
        for i, sym in enumerate(symbols, 1):
            if not mt5.symbol_select(sym, True):
                summary["errors"] += 1
                log(f"  !! {sym}: symbol_select failed")
                continue
            info = mt5.symbol_info(sym)
            digits = int(info.digits) if info else 5
            parts = []
            for nm, tf_min in timeframes:
                bars = _pull_tf(mt5, sym, tf_const[nm], tf_min, start, end)
                if not bars:
                    continue
                path = os.path.join(out_dir, f"{sym}{tf_min}.hst")
                n = write_hst(path, sym, tf_min, digits, bars)
                summary["files"] += 1
                summary["bars"] += n
                parts.append(f"{nm}={n}")
            log(f"  [{i:2d}/{len(symbols)}] {sym:6s} ({digits}d): " + ", ".join(parts))
        log(f"MT5 cache -> {out_dir}: {summary['files']} files, {summary['bars']:,} bars in {time.time() - t0:.1f}s")
    finally:
        mt5.shutdown()
    return summary


def main(argv: Optional[Sequence[str]] = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Build local MT4 .hst cache from MT5 for BT registry")
    ap.add_argument("--out", default=os.path.join(os.path.expanduser("~"), "AppData", "Local", "tsa-bt-mt5-hst"))
    ap.add_argument("--symbols", nargs="*", default=[])
    ap.add_argument("--tfs", nargs="*", default=[x[0] for x in TIMEFRAMES])
    args = ap.parse_args(argv)
    syms = list(args.symbols)
    if not syms:
        # default to the 33 TSA symbols
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
        from scripts.build_volatility_table_mt5 import SYMBOLS_33  # type: ignore
        syms = list(SYMBOLS_33)
    want = [(nm, dict(TIMEFRAMES)[nm]) for nm in args.tfs]
    build_cache(args.out, syms, timeframes=want)
    return 0


if __name__ == "__main__":
    sys.exit(main())
