"""Card #113 / #37: the MT5 CCY Power count-model indicator's pinned constants.

``engine/CurrencyPower_count_v1.mq5`` is compiled and deployed on the MT5 side,
so no Python test can exercise its maths. What *can* be pinned deterministically
is everything that has already gone wrong once in this repo's parity work:

* the ``N_c`` divisor drifting (8/8/8/8/8/7/7/7/5, total 66) — recomputing it
  from whatever the broker happens to list is what made earlier attempts
  unmatchable, so the indicator must hold it as a constant and verify, not derive;
* the 28-pair list drifting from ``engine/ccy_pair_map.SOURCE_PAIRS``, which is
  itself locked to the v3 source;
* ``COMPARE_COUNT`` becoming an input;
* banker's rounding sneaking back in (half-up matches 180/180 truth cells,
  ``round()`` only 156/180);
* the chart-object prefix not being used for cleanup.

Each of those is a single line in the ``.mq5``, so reading the source is the only
gate that catches a regression before it ships to a terminal.
"""

from __future__ import annotations

import os
import re
import unittest

from engine.ccy_pair_map import CURRENCIES_9 as MAP_CURRENCIES, SOURCE_GOLD_Q, SOURCE_PAIRS
from engine.count_power import COMPARE_COUNT, quantise

MQ5 = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), "engine", "CurrencyPower_count_v1.mq5")

#: The pinned divisor table. Kept here as literal expected values on purpose:
#: a test that recomputes them from the .mq5 would agree with any mistake.
EXPECTED_N = {"XAU": 5, "USD": 8, "EUR": 8, "JPY": 8, "GBP": 8,
              "AUD": 8, "CAD": 7, "CHF": 7, "NZD": 7}

#: Broker reality: only 4 of GoldQ[7] exist, which is why N_XAU is 5 not 8.
EXPECTED_GOLD_CROSS = ("XAUEUR", "XAUGBP", "XAUAUD", "XAUJPY")


def _source() -> str:
    with open(MQ5, "r", encoding="utf-8-sig") as fh:
        return fh.read()


class TestSourcePresent(unittest.TestCase):
    def test_file_exists_and_is_not_a_stub(self):
        self.assertTrue(os.path.exists(MQ5), MQ5)
        src = _source()
        self.assertGreater(len(src.splitlines()), 300)

    def test_v3_is_untouched_alongside_it(self):
        v3 = os.path.join(os.path.dirname(MQ5), "CurrencyPower_v3.mq5")
        self.assertTrue(os.path.exists(v3), "v3.13 must stay in service")
        with open(v3, "r", encoding="utf-8-sig") as fh:
            self.assertIn('#property version   "3.13"', fh.read())


class TestPinnedConstants(unittest.TestCase):
    def test_compare_count_is_a_define_not_an_input(self):
        src = _source()
        self.assertIn("#define COMPARE_COUNT  9", src)
        self.assertEqual(COMPARE_COUNT, 9)
        for line in src.splitlines():
            if line.startswith("input ") and "COMPARE" in line.upper():
                self.fail(f"COMPARE_COUNT must not be adjustable: {line}")

    def test_divisor_table_matches_the_pinned_values(self):
        src = _source()
        m = re.search(r"int\s+g_N\[N_CURRENCIES\]\s*=\s*\{([^}]*)\}", src)
        self.assertIsNotNone(m, "g_N table not found")
        got = [int(x) for x in m.group(1).split(",")]
        self.assertEqual(got, [EXPECTED_N[c] for c in MAP_CURRENCIES])

    def test_divisors_sum_to_66_which_is_33_instruments_times_2(self):
        self.assertEqual(sum(EXPECTED_N.values()), 66)
        self.assertEqual(sum(EXPECTED_N.values()), 33 * 2)

    def test_structure_invariant_is_297(self):
        # SUM Power*N == 9*33. With 2dp rounding the worst-case drift is
        # 9 * 0.005 * 8 = 0.36, so the panel tolerance must be 0.36.
        self.assertEqual(COMPARE_COUNT * 33, 297)
        src = _source()
        self.assertIn("297", src)
        self.assertIn("0.36", src)

    def test_currency_order_matches_the_engine(self):
        src = _source()
        m = re.search(r"string\s+g_CCY\[N_CURRENCIES\]\s*=\s*\{([^}]*)\}", src)
        self.assertIsNotNone(m)
        got = tuple(x.strip().strip('"') for x in m.group(1).split(","))
        self.assertEqual(got, MAP_CURRENCIES)
        # The .mq5 mirrors the v3.13 plot order (XAU first), which is also
        # ccy_pair_map's order -- not count_power's (XAU last).
        self.assertEqual(got[0], "XAU")


class TestPairTableMatchesEngine(unittest.TestCase):
    def test_28_fiat_pairs_are_verbatim_from_the_v3_source(self):
        src = _source()
        m = re.search(r"string\s+g_Pairs\[28\]\[2\]\s*=\s*\{(.*?)\n  \};", src, re.S)
        self.assertIsNotNone(m, "g_Pairs table not found")
        got = tuple(re.findall(r'\{"([A-Z]{3})","([A-Z]{3})"\}', m.group(1)))
        self.assertEqual(len(got), 28)
        self.assertEqual(got, SOURCE_PAIRS)

    def test_gold_crosses_are_the_four_the_broker_actually_lists(self):
        src = _source()
        m = re.search(r"string\s+g_GoldCross\[4\]\s*=\s*\{([^}]*)\}", src)
        self.assertIsNotNone(m)
        got = tuple(x.strip().strip('"') for x in m.group(1).split(","))
        self.assertEqual(got, EXPECTED_GOLD_CROSS)
        # The 3 that do not exist are exactly why N_XAU is 5 rather than 8.
        missing = tuple("XAU" + q for q in SOURCE_GOLD_Q if "XAU" + q not in EXPECTED_GOLD_CROSS)
        self.assertEqual(len(missing), 3)
        self.assertEqual(1 + len(EXPECTED_GOLD_CROSS), EXPECTED_N["XAU"])

    def test_28_pairs_plus_xauusd_plus_4_crosses_is_33(self):
        self.assertEqual(28 + 1 + 4, 33)


class TestHalfUp(unittest.TestCase):
    """Port the .mq5's HalfUp2 and require it to agree with ``engine.quantise``."""

    @staticmethod
    def mql5_half_up_2(v: float) -> float:
        import math
        if v >= 0.0:
            return math.floor(v * 100.0 + 0.5 + 1e-9) / 100.0
        return -math.floor(-v * 100.0 + 0.5 + 1e-9) / 100.0

    def test_every_lattice_point_matches_the_engine(self):
        for ccy, n in EXPECTED_N.items():
            for k in range(n + 1):
                raw = k / n
                with self.subTest(ccy=ccy, k=k):
                    self.assertAlmostEqual(
                        self.mql5_half_up_2(raw), quantise(raw), places=12)

    def test_bankers_rounding_would_have_failed(self):
        # round(0.125, 2) == 0.12 in Python; the truth panel says 0.13.
        self.assertEqual(round(0.125, 2), 0.12)
        self.assertEqual(self.mql5_half_up_2(0.125), 0.13)
        self.assertEqual(quantise(0.125), 0.13)
        self.assertEqual(self.mql5_half_up_2(0.625), 0.63)
        self.assertEqual(round(0.625, 2), 0.62)

    def test_mq5_uses_that_expression(self):
        src = _source()
        self.assertIn("MathFloor(v * 100.0 + 0.5 + 1e-9)", src)


class TestSourceHygiene(unittest.TestCase):
    def test_strict_and_prefix_cleanup(self):
        src = _source()
        self.assertIn("#property strict", src)
        self.assertIn('g_Prefix            = "CPC1_"', src)
        # Cleanup must be scoped to our own prefix, never ObjectsDeleteAll(0).
        self.assertNotIn("ObjectsDeleteAll", src)
        self.assertIn("StringFind(name, g_Prefix) == 0", src)

    def test_inputs_are_inp_prefixed(self):
        src = _source()
        bad = [ln for ln in src.splitlines()
               if ln.startswith("input ") and not ln.startswith("input group")
               and not re.match(r'input\s+\S+\s+Inp\w+', ln)]
        self.assertEqual(bad, [], bad)

    def test_input_groups_are_numbered_and_ordered(self):
        src = _source()
        groups = [ln for ln in src.splitlines() if ln.startswith("input group")]
        self.assertGreaterEqual(len(groups), 3)
        for i, ln in enumerate(groups, start=1):
            self.assertIn(f"=== {i}.", ln)

    def test_universe_size_and_resolution_are_not_silently_tolerated(self):
        src = _source()
        self.assertIn("#define UNIVERSE_SIZE  33", src)
        self.assertIn("InpRequireFullUniverse", src)
        # The divisor must be the pinned constant, never the observed count.
        self.assertIn("g_N[c]", src)
        self.assertIn("cnt[c] != g_N[c]", src)

    def test_calc_pair_unit_is_isolated_for_the_v2_swap(self):
        src = _source()
        self.assertIn("int CalcPairUnit(", src)
        # v2 only replaces this one function; it must not touch the panel or
        # the buffer plumbing, so the aggregation loop must call it by name.
        self.assertIn("CalcPairUnit(buf,", src)


class TestNoFabricatedNeutralValue(unittest.TestCase):
    def test_insufficient_history_yields_empty_not_a_neutral_number(self):
        src = _source()
        # 4.5 / 50.0 as a "no data" fill would be indistinguishable from a real
        # reading; the count model must emit EMPTY_VALUE instead.
        self.assertIn("EMPTY_VALUE", src)
        self.assertNotIn("50.0", src.replace("50,20000", ""))


if __name__ == "__main__":
    unittest.main()
