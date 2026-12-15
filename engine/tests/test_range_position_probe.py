"""Tests for engine.research.range_position_probe (CCY 六步 第六步).

All tests are offline and deterministic: the score function is pure Python and
the fingerprint-law test uses a seeded random walk (no market data needed).
The end-to-end truth probe test is skipped when the `.dat` truth directory is
not on this machine.
"""

from __future__ import annotations

import math
import os
import random
import unittest

from engine.research.range_position_probe import (
    COMPARE_COUNT,
    MARKET_PAIRS,
    TRUTH_N,
    ccy_pair_names,
    ccy_score_sum,
    evaluate_series,
    range_position_score,
    range_position_series,
)


class TestRangePositionScore(unittest.TestCase):
    def test_extremes_are_zero_and_c(self):
        highs = [10.0, 11.0, 12.0, 13.0, 14.0]
        lows = [8.0, 9.0, 10.0, 11.0, 12.0]
        self.assertEqual(range_position_score(highs, lows, 14.0, 5), 9)
        self.assertEqual(range_position_score(highs, lows, 8.0, 5), 0)

    def test_midpoint_rounds_half_up(self):
        # range 0..9, close 4.5 -> x = 4.5 -> half-up = 5 (not banker's 4)
        highs = [9.0]
        lows = [0.0]
        self.assertEqual(range_position_score(highs, lows, 4.5, 1), 5)
        self.assertEqual(range_position_score(highs, lows, 4.49, 1), 4)

    def test_only_last_window_bars_matter(self):
        highs = [100.0, 10.0, 11.0]
        lows = [0.0, 8.0, 9.0]
        # with window=2 the old 100/0 bar is ignored -> close 10 in 8..11 -> 9*2/3=6
        self.assertEqual(range_position_score(highs, lows, 10.0, 2), 6)

    def test_clamps_outside_window(self):
        highs = [10.0, 10.0]
        lows = [5.0, 5.0]
        self.assertEqual(range_position_score(highs, lows, 12.0, 2), COMPARE_COUNT)
        self.assertEqual(range_position_score(highs, lows, 3.0, 2), 0)

    def test_insufficient_history_returns_none_not_neutral(self):
        self.assertIsNone(range_position_score([1.0], [0.0], 1.0, 2))
        self.assertIsNone(range_position_score([], [], 1.0, 1))

    def test_flat_window_and_nan_return_none(self):
        self.assertIsNone(range_position_score([5.0, 5.0], [5.0, 5.0], 5.0, 2))
        self.assertIsNone(range_position_score(
            [10.0, float("nan")], [5.0, 6.0], 7.0, 2))
        self.assertIsNone(range_position_score(
            [10.0, 9.0], [5.0, 6.0], float("nan"), 2))


class TestRangePositionSeries(unittest.TestCase):
    def setUp(self):
        # 12 ascending bars: close = 1..12, high = close+0.5, low = close-0.5
        n = 12
        self.bars = {
            "high": [i + 0.5 for i in range(1, n + 1)],
            "low": [i - 0.5 for i in range(1, n + 1)],
            "close": [float(i) for i in range(1, n + 1)],
        }

    def test_shift_one_uses_previous_closed_bar(self):
        s = range_position_series(self.bars, window=3, shift=1)
        # index 0..2 are warm-up (window-1+shift = 3)
        self.assertIsNone(s[0]); self.assertIsNone(s[1]); self.assertIsNone(s[2])
        # t=3 uses bar 2 (close=3.0) in window bars 0..2
        # (low 0.5, high 3.5): x = 9*2.5/3.0 = 7.5 -> half-up 8
        self.assertEqual(s[3], 8)

    def test_shift_zero_uses_current_bar(self):
        # A flat-then-spike bar: shift=1 sees the old bar, shift=0 sees the spike
        bars = {
            "high": [10.0, 10.0, 20.0],
            "low": [0.0, 0.0, 0.0],
            "close": [5.0, 5.0, 20.0],
        }
        s1 = range_position_series(bars, window=1, shift=1)
        s0 = range_position_series(bars, window=1, shift=0)
        self.assertEqual(s1[2], 5)     # previous bar close 5 in 0..10 -> 4.5 -> 5
        self.assertEqual(s0[2], 9)     # current bar close 20 in 0..20 -> 9 (clamped)

    def test_values_are_ints_in_range(self):
        s = range_position_series(self.bars, window=1, shift=1)
        vals = [v for v in s if v is not None]
        self.assertTrue(vals)
        for v in vals:
            self.assertIsInstance(v, int)
            self.assertGreaterEqual(v, 0)
            self.assertLessEqual(v, COMPARE_COUNT)

    def test_prices_helper_field_name_is_price_argument(self):
        bars = dict(self.bars)
        bars["open"] = self.bars["close"]
        s_close = range_position_series(bars, window=3, shift=1, price="close")
        s_open = range_position_series(bars, window=3, shift=1, price="open")
        self.assertEqual(s_close, s_open)


class TestCcyScoreSum(unittest.TestCase):
    def _bars(self, n=6):
        return {
            "high": [10.0] * n,
            "low": [0.0] * n,
            "close": [0.0, 9.0, 9.0, 9.0, 9.0, 9.0],
        }

    def test_quote_side_is_mirrored(self):
        pair_bars = {"AUDEUR": self._bars(), "EURAUD": self._bars()}
        total_eur, n = ccy_score_sum(pair_bars, "EUR", window=1, shift=0)
        # AUDEUR: EUR is quote -> 9 - u ; EURAUD: EUR is base -> u
        # window=1, shift=0: bar's own low=0 high=10; close 9 -> u = 9
        # at t=1..5: total = (9-9) + 9 = 9
        self.assertEqual(n, 2)
        self.assertEqual(total_eur[1], 9)
        self.assertEqual(total_eur[2], 9)

    def test_any_missing_pair_makes_bar_none(self):
        ok = self._bars()
        short = {"high": [10.0], "low": [0.0], "close": [9.0]}
        # aligned frames must have same length; simulate missing with NaNs
        short = {"high": [float("nan")] * 2 + [10.0] * 4,
                 "low": [0.0] * 6, "close": [9.0] * 6}
        total, n = ccy_score_sum({"EURAUD": ok, "EURUSD": short}, "EUR",
                                 window=1, shift=0)
        self.assertEqual(n, 2)
        self.assertIsNone(total[0])
        self.assertIsNone(total[1])
        self.assertIsNotNone(total[2])

    def test_pair_names_for_chf_are_complete(self):
        names = ccy_pair_names("CHF")
        self.assertEqual(len(names), 7)
        self.assertEqual(set(names), {
            "AUDCHF", "CADCHF", "CHFJPY", "EURCHF", "GBPCHF", "NZDCHF", "USDCHF"})

    def test_market_pairs_sorted_and_unique(self):
        self.assertEqual(len(MARKET_PAIRS), 24)
        self.assertEqual(len(set(MARKET_PAIRS)), 24)

    def test_truth_denominators_sum_to_32_pairs_twice(self):
        self.assertEqual(sum(TRUTH_N.values()), 64)
        self.assertEqual(set(TRUTH_N), {
            "EUR", "GBP", "AUD", "NZD", "CHF", "JPY", "XAU", "CAD", "USD"})


class TestEvaluateSeries(unittest.TestCase):
    def test_perfect_match_is_full_hit(self):
        truth = [9 / 7, 18 / 7, 27 / 7, 36 / 7]
        model = [9, 18, 27, 36]
        r = evaluate_series(truth, model, 7)
        self.assertEqual(r["n"], 4)
        self.assertEqual(r["hit"], 1.0)
        self.assertAlmostEqual(r["corr"], 1.0)
        self.assertAlmostEqual(r["acf_model"], r["acf_truth"])

    def test_none_entries_are_skipped(self):
        r = evaluate_series([1.0, 2.0, 3.0, 4.0], [None, 14, 21, None], 7)
        self.assertEqual(r["n"], 2)

    def test_within1_counts_one_integer_unit(self):
        truth = [9 / 7, 18 / 7, 27 / 7]
        model = [10, 17, 27]  # diffs 1, 1, 0 integer units
        r = evaluate_series(truth, model, 7)
        self.assertEqual(r["within1"], 1.0)
        self.assertAlmostEqual(r["hit"], 1 / 3)

    def test_empty_returns_n_zero(self):
        self.assertEqual(evaluate_series([], [], 7), {"n": 0})


class TestPeriodLawFingerprint(unittest.TestCase):
    """The range-position family reproduces acf1(P) ~= (P-1)/(P+1.5).

    Seeded random walk; no market data. Tolerances are wide enough for the
    sampling noise of a 6000-bar walk, tight enough to reject a
    direction-count model (which gives acf1 >= 0.7 at P=1).
    """

    def test_acf1_rises_with_window_and_tracks_law(self):
        rng = random.Random(20261215)
        n = 6000
        walk = []
        x = 0.0
        for _ in range(n):
            x += rng.gauss(0.0, 1.0)
            walk.append(x)
        bars = {
            "high": [w + 0.001 for w in walk],
            "low": [w - 0.001 for w in walk],
            "close": list(walk),
            # high/low must bracket the close for a meaningful %K
        }
        def acf1(v):
            m = sum(v) / len(v)
            den = sum((a - m) ** 2 for a in v)
            return sum((v[i] - m) * (v[i - 1] - m) for i in range(1, len(v))) / den
        got = {}
        for P in (1, 2, 5, 9):
            s = range_position_series(bars, window=P, shift=1)
            vals = [float(v) for v in s if v is not None]
            got[P] = acf1(vals)
        self.assertLess(got[1], 0.05)
        self.assertGreater(got[9], 0.60)
        # monotone increasing with window from P=2 onwards (P=1 has almost
        # no variance in this synthetic series, so its acf is noise)
        self.assertLess(got[2], got[5])
        self.assertLess(got[5], got[9])
        # close to the empirical law (P-1)/(P+1.5) within 0.15
        for P in (5, 9):
            pred = (P - 1) / (P + 1.5)
            self.assertLess(abs(got[P] - pred), 0.15, (P, got[P], pred))


class TestTruthProbeOptional(unittest.TestCase):
    def test_probe_runs_when_truth_directory_exists(self):
        import datetime as _dt
        truth = os.path.join(os.path.expanduser("~"), "Downloads", "AutoClaw",
                             "Power History")
        if not os.path.exists(os.path.join(truth, "PowerHistory_H4_1.dat")):
            self.skipTest("Power History .dat not on this machine")
        try:
            import pandas  # noqa: F401
        except ImportError:  # pragma: no cover
            self.skipTest("pandas not installed")
        from engine.research.range_position_probe import run_truth_probe
        repo = os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))))
        rows = run_truth_probe(truth, os.path.join(repo, "market_data"),
                               "CHF", periods=(1, 9))
        self.assertEqual(len(rows), 2)
        by_p = {r["P"]: r for r in rows}
        self.assertGreater(by_p[1]["n"], 100)
        self.assertGreater(by_p[1]["acf_truth"], -0.2)
        self.assertLess(by_p[1]["acf_model"], 0.05)
        self.assertGreater(by_p[9]["acf_model"], 0.6)
        self.assertGreater(by_p[9]["corr"], 0.6)


if __name__ == "__main__":
    unittest.main()
