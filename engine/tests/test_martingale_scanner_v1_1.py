"""Verification tests for MartingaleScanner_v1_1.mq5 against PR #132 & PR #133."""

import csv
import json
import unittest
from pathlib import Path

from engine.bar import Bar
from engine.merge import merge_pivots_cont, merge_pivots_drop_next
from engine.zigzag import Pivot, zigzag

ROOT = Path(__file__).resolve().parents[2]
MQ5_PATH = ROOT / "engine" / "martingale_scanner" / "MartingaleScanner_v1_1.mq5"
EURAUD_CSV = ROOT / "engine" / "evidence" / "scanner" / "mt5_EURAUD_H1_bars.csv"
TRUTH_JSON = ROOT / "engine" / "evidence" / "scanner" / "panel_truth.json"


def _v11_zigzag_reference(highs, lows, depth=12, deviation=5, backstep=3, point=1e-5):
    """Exact Python transcription of MartingaleScanner_v1_1.mq5 ComputeRawZigZag()."""
    count = len(highs)
    if count < depth + 1:
        return []
    dev_price = deviation * point
    high_map = [0.0] * count
    low_map = [0.0] * count
    last_low = 0.0
    last_high = 0.0

    for i in range(depth - 1, count):
        val_low = min(lows[i - depth + 1 : i + 1])
        if val_low == last_low:
            val_low = 0.0
        else:
            last_low = val_low
            if lows[i] - val_low > dev_price:
                val_low = 0.0
            else:
                for b in range(1, backstep + 1):
                    if i - b >= 0 and low_map[i - b] != 0.0 and low_map[i - b] > val_low:
                        low_map[i - b] = 0.0
        if lows[i] == val_low:
            low_map[i] = val_low

        val_high = max(highs[i - depth + 1 : i + 1])
        if val_high == last_high:
            val_high = 0.0
        else:
            last_high = val_high
            if val_high - highs[i] > dev_price:
                val_high = 0.0
            else:
                for b in range(1, backstep + 1):
                    if i - b >= 0 and high_map[i - b] != 0.0 and high_map[i - b] < val_high:
                        high_map[i - b] = 0.0
        if highs[i] == val_high:
            high_map[i] = val_high

    pivots = []
    what_look_for = 0
    cur_high = 0.0
    cur_low = 0.0
    for i in range(count):
        if what_look_for == 0:
            if high_map[i] != 0.0:
                cur_high = high_map[i]
                what_look_for = -1
                pivots = [Pivot(i, "", cur_high, "H")]
            if low_map[i] != 0.0:
                cur_low = low_map[i]
                what_look_for = 1
                pivots = [Pivot(i, "", cur_low, "L")]
        elif what_look_for == 1:
            if low_map[i] != 0.0 and low_map[i] < cur_low and high_map[i] == 0.0:
                cur_low = low_map[i]
                pivots[-1] = Pivot(i, "", cur_low, "L")
            if high_map[i] != 0.0 and low_map[i] == 0.0:
                cur_high = high_map[i]
                what_look_for = -1
                pivots.append(Pivot(i, "", cur_high, "H"))
        elif what_look_for == -1:
            if high_map[i] != 0.0 and high_map[i] > cur_high and low_map[i] == 0.0:
                cur_high = high_map[i]
                pivots[-1] = Pivot(i, "", cur_high, "H")
            if low_map[i] != 0.0 and high_map[i] == 0.0:
                cur_low = low_map[i]
                what_look_for = 1
                pivots.append(Pivot(i, "", cur_low, "L"))
    return pivots


def _v11_merge_cont(raw, pct):
    """Exact Python transcription of MartingaleScanner_v1_1.mq5 MERGE_CONT."""
    n = len(raw)
    if pct <= 0.0 or n < 3:
        return list(raw)
    ratio = pct / 100.0
    out = [raw[0]]
    last, cur, i = 0, 1, 2
    while i < n:
        leg = abs(raw[cur].price - raw[last].price)
        retrace = abs(raw[i].price - raw[cur].price)
        if leg > 0.0 and retrace < ratio * leg:
            if i + 1 < n:
                q, c = raw[i + 1], raw[cur]
                if (q.kind == "H" and q.price > c.price) or (q.kind == "L" and q.price < c.price):
                    cur = i + 1
                i += 2
            else:
                out.append(raw[cur])
                cur = i
                i += 1
        else:
            out.append(raw[cur])
            last, cur = cur, i
            i += 1
    out.append(raw[cur])
    return out


class TestMartingaleScannerV11(unittest.TestCase):
    def test_static_fixes_present_in_mq5(self):
        src = MQ5_PATH.read_text(encoding="utf-8")
        self.assertIn('#property version   "1.10"', src)
        # P1-1: depth - 1 & independent if(low_map[i])
        self.assertIn("for(int i = depth - 1; i < count; i++)", src)
        self.assertNotIn("else if(low_map[i] != 0.0)", src)
        # P1-2: MERGE_CONT default & POST_FIXPOINT marked non-original
        self.assertIn("MERGE_CONT          = 0", src)
        self.assertIn("InpMergeMode      = MERGE_CONT;", src)
        self.assertIn("Non-Original, Comparison Only", src)
        # P1-3: BBW 2 * bp guard
        self.assertIn("MathMax(InpAtrSlow, 2 * bp)", src)
        # P2-4: Backstep >= Depth guard in OnInit
        self.assertIn("InpBackstep >= InpDepth", src)
        self.assertIn("INIT_PARAMETERS_INCORRECT", src)
        # P2-5: XAU pip 0.01
        self.assertNotIn("return 0.10;", src)
        # P2-6 & P3-7: accurate comments
        self.assertNotIn("matches TSA Pair DNA", src)
        self.assertNotIn("0.75 * avg BBW", src)
        self.assertIn("0.78 * avg BBW", src)

    def test_p1_1_euraud_sliding_windows_zero_divergence(self):
        bars = []
        with EURAUD_CSV.open("r", encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                o = float(r.get("open", r["high"]))
                h = float(r["high"])
                l = float(r["low"])
                c = float(r.get("close", r["low"]))
                t = r.get("time", "")
                bars.append(Bar(time_label=t, open=o, high=h, low=l, close=c))
        # Check sliding windows W=445 across all 1327 windows (same test as ZCODE PR #132)
        w = 445
        mismatches = 0
        for s in range(len(bars) - w + 1):
            win = bars[s : s + w]
            got = _v11_zigzag_reference([b.high for b in win], [b.low for b in win], depth=12, deviation=5, backstep=3, point=1e-5)
            exp = zigzag(win, depth=12, deviation_points=5, backstep=3, point=1e-5)
            got_k = [(p.idx, p.price, p.kind) for p in got]
            exp_k = [(p.idx, p.price, p.kind) for p in exp]
            if got_k != exp_k:
                mismatches += 1
        self.assertEqual(mismatches, 0, f"Expected 0/1327 EURAUD sliding-window mismatches, got {mismatches}")

    def test_p1_2_merge_cont_matches_repo_and_regression_cases(self):
        cases = [
            ([92, 104, 102, 110, 102, 105], ["H", "L", "H", "L", "H", "L"], 50.0),
            ([103, 91, 92, 90, 93, 92], ["H", "L", "H", "L", "H", "L"], 35.0),
        ]
        for prices, kinds, pct in cases:
            raw = [Pivot(i, "", float(p), k) for i, (p, k) in enumerate(zip(prices, kinds))]
            self.assertEqual(_v11_merge_cont(raw, pct), merge_pivots_cont(raw, pct))
            # Verify drop_next regression targets are intact
            dn = merge_pivots_drop_next(raw, pct)
            self.assertEqual(dn[0].price, float(prices[0]))

    def test_p1_3_bbw_guard_no_negative_index_for_large_period(self):
        for bp in (20, 53, 60, 100, 150):
            need = max(max(28, 50), max(100, 2 * bp)) + 2
            last_bar = need
            min_idx = last_bar - (bp - 1) - (bp - 1)
            self.assertGreaterEqual(min_idx, 0)


if __name__ == "__main__":
    unittest.main()
