"""Original Martingale Scanner: the reference model must reproduce the panel.

Run: python -m unittest discover -s engine/tests -t .

Ground truth = two screenshots of the ORIGINAL MT4 panel, transcribed in
``engine/evidence/scanner/panel_truth.json``:

* EURUSD H1 2026-11-18, bars of the MT4 chart itself  -> every cell must match;
* EURAUD H1 2026-12-12, MT5 feed of this machine      -> pinned, not a match
  (the bars of the MT4 chart that made the screenshot are not on this machine).
"""

from __future__ import annotations

import json
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from engine.bar import Bar, load_bars_csv, slice_window
from engine.merge import merge_pivots_cont
from engine.scanner_orig import format_summary, half_up, summary
from engine.zigzag import Pivot, zigzag

EVID = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "evidence")
EURUSD_BARS = os.path.join(EVID, "a1", "mt4_EURUSD_H1_bars.csv")
EURAUD_BARS = os.path.join(EVID, "scanner", "mt5_EURAUD_H1_bars.csv")
TRUTH = os.path.join(EVID, "scanner", "panel_truth.json")

ROW_KEYS = (
    "total_bars", "total_pips", "avg_bars", "avg_pips",
    "long_bars", "long_pips", "short_bars", "short_pips",
)


def _truth(name):
    with open(TRUTH, "r", encoding="utf-8") as fh:
        return json.load(fh)[name]


def _cells(res):
    """Flatten a ScanSummary into the 26 comparable cells of the panel."""
    out = {"counts": list(res.counts), "edges": list(res.edges)}
    for t in range(3):
        s = res.tiers[t]
        for k in ROW_KEYS:
            out[f"{t}.{k}"] = getattr(s, k) if s else None
    return out


def _truth_cells(tr):
    out = {"counts": list(tr["counts"]), "edges": list(tr["edges"])}
    for t in range(3):
        for k, v in zip(ROW_KEYS, tr["rows"][t]):
            out[f"{t}.{k}"] = v
    return out


def _compare(model, expected):
    """Return (equal, total, names of the cells that differ)."""
    names = [k for k in expected if k not in ("counts", "edges")]
    bad = []
    for k in names:
        if model[k] is None or abs(float(model[k]) - float(expected[k])) > 1e-9:
            bad.append(k)
    for k in ("counts", "edges"):
        if list(model[k]) != list(expected[k]):
            bad.append(f"{k}{list(model[k])}!={list(expected[k])}")
    return 26 - len(bad), 26, bad


def _chain(prices, kinds=None):
    kinds = kinds or ("L", "H") * ((len(prices) + 1) // 2)
    return [
        Pivot(idx=2 * i, time_label=f"2026-01-01T{i:02d}:00", price=p, kind=k)
        for i, (p, k) in enumerate(zip(prices, kinds))
    ]


class TestMergeCont(unittest.TestCase):
    """merge_pivots_cont = the Merge Percentage rule of the original scanner."""

    def test_short_chain_is_returned_unchanged(self):
        piv = _chain([1.0, 1.01])
        self.assertEqual(merge_pivots_cont(piv, 35.0), piv)

    def test_retrace_of_at_least_the_percentage_confirms_the_pivot(self):
        # 1.0100 -> 1.0050 is a 50% retrace of the 100-pip leg: real turning point
        out = merge_pivots_cont(_chain([1.0000, 1.0100, 1.0050, 1.0200]), 35.0)
        self.assertEqual([p.price for p in out], [1.0000, 1.0100, 1.0050, 1.0200])

    def test_shallow_retrace_extends_the_leg_to_a_further_extreme(self):
        # 1.0100 -> 1.0070 is 30%: not a turn; the next high 1.0150 goes further
        out = merge_pivots_cont(_chain([1.0000, 1.0100, 1.0070, 1.0150, 1.0080]), 35.0)
        self.assertEqual([p.price for p in out], [1.0000, 1.0150, 1.0080])

    def test_shallow_retrace_pair_is_skipped_when_not_further(self):
        # same shallow pullback, but the next high 1.0080 stays below 1.0100
        out = merge_pivots_cont(_chain([1.0000, 1.0100, 1.0070, 1.0080, 1.0040]), 35.0)
        self.assertEqual([p.price for p in out], [1.0000, 1.0100, 1.0040])

    def test_chain_ending_inside_a_shallow_retrace_keeps_the_running_extreme(self):
        out = merge_pivots_cont(_chain([1.0000, 1.0100, 1.0070]), 35.0)
        self.assertEqual([p.price for p in out], [1.0000, 1.0100, 1.0070])

    def test_chain_ending_on_the_extending_extreme_drops_the_old_one(self):
        out = merge_pivots_cont(_chain([1.0000, 1.0100, 1.0070, 1.0150]), 35.0)
        self.assertEqual([p.price for p in out], [1.0000, 1.0150])

    def test_output_alternates_and_every_pivot_is_an_extreme(self):
        for seed in range(12):
            rng = random.Random(seed)
            price, bars = 1.0, []
            for i in range(400):
                o, c = price, price + rng.uniform(-0.004, 0.004)
                bars.append(Bar(f"2026-01-01T{i:02d}:00", o, max(o, c) + rng.uniform(0, 0.002),
                                min(o, c) - rng.uniform(0, 0.002), c))
                price = c
            out = merge_pivots_cont(zigzag(bars, 12, 5, 3, 1e-5), 35.0)
            for a, b in zip(out[:-1], out[1:]):
                self.assertNotEqual(a.kind, b.kind, f"seed {seed}: two {a.kind} in a row")
            for a, b, c in zip(out[:-2], out[1:-1], out[2:]):
                if b.kind == "H":
                    self.assertGreater(b.price, max(a.price, c.price), f"seed {seed}")
                else:
                    self.assertLess(b.price, min(a.price, c.price), f"seed {seed}")


class TestHalfUp(unittest.TestCase):
    """The panel rounds half-up; Python round() would give half-even (58.65 -> 58.6)."""

    def test_one_decimal(self):
        for x, want in ((58.65, 58.7), (128.45, 128.5), (0.05, 0.1), (2.25, 2.3),
                        (249.7, 249.7), (12.8043, 12.8)):
            self.assertEqual(half_up(x), want, x)

    def test_integer(self):
        for x, want in ((249.7, 250), (39.2, 39), (7.5, 8), (1.5, 2), (0.5, 1), (298.7, 299)):
            self.assertEqual(half_up(x, 0), want, x)


class TestOriginalPanel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eurusd = load_bars_csv(EURUSD_BARS)
        cls.euraud = load_bars_csv(EURAUD_BARS)

    def test_eurusd_20261118_every_cell_of_the_panel(self):
        """Bars of the MT4 chart itself: 26 / 26 cells of the screenshot."""
        tr = _truth("eurusd_20261118")
        bars = slice_window(self.eurusd, "2026-09-17T02:00", tr["window_last_bar"])
        self.assertEqual(len(bars), tr["n_bars"])
        res = summary(bars)
        equal, total, bad = _compare(_cells(res), _truth_cells(tr))
        self.assertEqual((equal, total), (26, 26), f"different cells: {bad}")

    def test_eurusd_panel_text(self):
        tr = _truth("eurusd_20261118")
        bars = slice_window(self.eurusd, "2026-09-17T02:00", tr["window_last_bar"])
        lines = format_summary(summary(bars), "EURUSD", "H1")
        self.assertEqual(lines[:3], [
            "Martingale Scanner (12)(5)(3)(35%)",
            "Analyzed from 2026.09.17 02:00 to 2026.11.16 16:00",
            "Symbol: EURUSD Period: H1",
        ])
        self.assertEqual(lines[4:9], [
            "Normal Wave Frequency [80%]: 12 pips - 110 pips",
            "Total: 630 bars with 2283.6 pips",
            "Average: 16.2 bars with 58.6 pips",
            "Longest: 48 bars with 99.9 pips",
            "Shortest: 3 bars with 60.4 pips",
        ])
        self.assertEqual(lines[-5:], [
            "Crazy Wave Frequency [5%]: 129 pips - 250 pips",
            "Total: 162 bars with 553.0 pips",
            "Average: 54.0 bars with 184.3 pips",
            "Longest: 99 bars with 249.7 pips",
            "Shortest: 29 bars with 165.7 pips",
        ])

    def test_date_range_end_is_exclusive(self):
        """The panel said 'to 2026.11.16 17:00' and the 17:00 bar is NOT analysed."""
        tr = _truth("eurusd_20261118")
        truth_cells = _truth_cells(tr)
        incl = slice_window(self.eurusd, "2026-09-17T02:00", "2026-11-16T17:00")
        self.assertEqual(len(incl), tr["n_bars"] + 1)
        equal_incl, _, _ = _compare(_cells(summary(incl)), truth_cells)
        equal_excl, _, _ = _compare(_cells(summary(incl[:-1])), truth_cells)
        self.assertEqual(equal_excl, 26)
        self.assertLess(equal_incl, 26)

    def test_euraud_20261212_mt5_feed_is_pinned_not_matched(self):
        """Second screenshot. The MT5 feed is not the MT4 chart: 15 / 26, pinned."""
        tr = _truth("euraud_20261212")
        bars = slice_window(self.euraud, "2026-10-14T02:00", tr["window_last_bar"])
        self.assertEqual(len(bars), tr["n_bars"])
        res = summary(bars)
        cells = _cells(res)

        model = tr["model_on_this_bars_file"]
        want_model = {"counts": model["counts"], "edges": model["edges"]}
        for t in range(3):
            for k, v in zip(ROW_KEYS, model["rows"][t]):
                want_model[f"{t}.{k}"] = v
        self.assertEqual(_compare(cells, want_model)[0], 26, "the model changed on the fixture")

        equal, total, bad = _compare(cells, _truth_cells(tr))
        self.assertEqual(equal, model["cells_exact"])
        # class counts and the whole Crazy class are exact; the rest is data-feed
        self.assertNotIn("2", {b.split(".")[0] for b in bad if not b.startswith(("counts", "edges"))})
        self.assertNotIn("counts", bad)

    def test_window_of_bars_shorter_than_depth_gives_no_wave(self):
        res = summary(self.eurusd[:5])
        self.assertEqual((res.waves, res.counts, res.edges), (0, (0, 0, 0), (0, 0, 0, 0)))
        self.assertEqual(summary([]).waves, 0)


if __name__ == "__main__":
    unittest.main()
