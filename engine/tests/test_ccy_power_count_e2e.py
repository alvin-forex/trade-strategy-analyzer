"""End-to-end check of the count model on the repo's own price data.

``test_ccy_power_count_v1`` pins the .mq5's constants by reading its source. This
module goes one step further and *runs* the same arithmetic over real closes, so
the two claims the indicator makes on its panel are verified numerically rather
than asserted:

* every reading lands on the ``k/N`` lattice (the original panel's 180 truth
  cells do, which is how the count model was identified in the first place);
* ``SUM Power*N`` equals ``C * instruments`` within the 2dp rounding budget.

``market_data`` carries D1/H4/M5/W1 but no H1, and no XAU, so this runs the
28 fiat pairs only. The invariant constant is therefore derived from the
universe actually present -- that is the *test's* constant, not the indicator's
(which is pinned to the 33-symbol universe and must never be derived).
"""

from __future__ import annotations

import os
import unittest

from engine.count_power import quantise

MARKET = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), "market_data")

COMPARE_COUNT = 9

PAIRS = (
    ("EUR", "USD"), ("GBP", "USD"), ("AUD", "USD"), ("NZD", "USD"),
    ("USD", "JPY"), ("USD", "CHF"), ("USD", "CAD"),
    ("EUR", "GBP"), ("EUR", "JPY"), ("EUR", "CHF"), ("EUR", "AUD"),
    ("EUR", "CAD"), ("EUR", "NZD"),
    ("GBP", "JPY"), ("GBP", "CHF"), ("GBP", "AUD"), ("GBP", "CAD"),
    ("GBP", "NZD"),
    ("AUD", "JPY"), ("AUD", "CHF"), ("AUD", "CAD"), ("AUD", "NZD"),
    ("NZD", "JPY"), ("NZD", "CHF"), ("NZD", "CAD"),
    ("CAD", "JPY"), ("CAD", "CHF"), ("CHF", "JPY"),
)

CCY = ("USD", "EUR", "JPY", "GBP", "AUD", "CAD", "CHF", "NZD")


def _load_closes():
    """{symbol: [close, ...]} for every pair with a D1 parquet on disk."""
    try:
        import pandas as pd
    except ImportError:  # pragma: no cover
        return None
    out = {}
    for base, quote in PAIRS:
        sym = base + quote
        path = os.path.join(MARKET, sym, "D1.parquet")
        if not os.path.exists(path):
            continue
        out[sym] = [float(x) for x in pd.read_parquet(path)["Close"].tolist()]
    return out


def _up_count(closes, index, rev=False):
    """Mirror of the .mq5 ``CalcPairUnit``: ties count 0."""
    if index < COMPARE_COUNT:
        return None
    cur = closes[index]
    n = 0
    for j in range(1, COMPARE_COUNT + 1):
        prev = closes[index - j]
        if rev:
            if cur < prev:
                n += 1
        else:
            if cur > prev:
                n += 1
    return n


def _power_at(series, universe, index):
    """One bar of the count model; ``universe`` is [(sym, base, quote), ...]."""
    total = {c: 0.0 for c in CCY}
    count = {c: 0 for c in CCY}
    for sym, base, quote in universe:
        u = _up_count(series[sym], index)
        if u is None:
            return None
        total[base] += u
        count[base] += 1
        total[quote] += (COMPARE_COUNT - u)
        count[quote] += 1
    return {c: quantise(total[c] / count[c]) for c in CCY if count[c] > 0}, count


@unittest.skipUnless(os.path.isdir(MARKET), "market_data not present")
class TestCountModelOnRealData(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.series = _load_closes()
        if not cls.series:
            raise unittest.SkipTest("no D1 parquet under market_data")
        cls.universe = [(b + q, b, q) for b, q in PAIRS if b + q in cls.series]
        cls.n = {c: 0 for c in CCY}
        for _, b, q in cls.universe:
            cls.n[b] += 1
            cls.n[q] += 1
        cls.bars = min(len(cls.series[s]) for s, _, _ in cls.universe)

    def test_universe_is_non_trivial(self):
        self.assertGreaterEqual(len(self.universe), 20)
        self.assertGreater(self.bars, COMPARE_COUNT + 50)

    def test_every_reading_lands_on_the_k_over_n_lattice(self):
        """The whole basis of the count model: values are k/N, not continuous."""
        checked = 0
        for off in range(1, 120):
            i = self.bars - 1 - off
            if i < COMPARE_COUNT:
                break
            got = _power_at(self.series, self.universe, i)
            self.assertIsNotNone(got)
            pw, count = got
            for c, v in pw.items():
                scaled = v * count[c]
                self.assertLessEqual(
                    abs(scaled - round(scaled)), 0.005 * count[c] + 1e-9,
                    f"{c} at bar {i}: {v} is not k/{count[c]}")
                checked += 1
        # 119 bars x 8 currencies = 952 lattice points actually exercised.
        self.assertGreater(checked, 900)

    def test_structure_invariant_holds_on_every_bar(self):
        """SUM Power*N == C * instruments, within the 2dp rounding budget."""
        expected = COMPARE_COUNT * len(self.universe)
        budget = COMPARE_COUNT * 0.005 * 8
        seen = 0
        for off in range(1, 120):
            i = self.bars - 1 - off
            if i < COMPARE_COUNT:
                break
            pw, count = _power_at(self.series, self.universe, i)
            total = sum(pw[c] * count[c] for c in pw)
            self.assertLessEqual(abs(total - expected), budget,
                                 f"bar {i}: SUM P*N={total:.3f} expected {expected}")
            seen += 1
        self.assertGreater(seen, 100)

    def test_readings_are_in_range_and_not_a_constant(self):
        pw, _ = _power_at(self.series, self.universe, self.bars - 2)
        for c, v in pw.items():
            self.assertGreaterEqual(v, 0.0, c)
            self.assertLessEqual(v, float(COMPARE_COUNT), c)
        # A flat series would make every currency read the same number; the
        # model must actually discriminate.
        self.assertGreater(len(set(pw.values())), 1)

    def test_ties_count_zero_for_both_sides(self):
        # A perfectly flat series has no strict increase, so u == 0 and the
        # quote side gets the full C -- this is the documented convention.
        flat = [1.0] * 40
        self.assertEqual(_up_count(flat, 20), 0)
        rising = [float(i) for i in range(40)]
        self.assertEqual(_up_count(rising, 20), COMPARE_COUNT)


if __name__ == "__main__":
    unittest.main()
