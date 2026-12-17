"""BompBibala (card #41) source-contract pins — PR1 of the 2026-12-15 re-dispatch.

The EA is MQL5, so these tests read ``ea_skeleton/BompBibala.mq5`` and
``ea_skeleton/README.md`` and pin what the OC acceptance letters already
verified (v1.03 2038, v1.04 0436 12/12, v1.05 A1 fixes):

* identity / version lock-step (source, banner macro, description, README);
* README's recorded source fingerprint equals the actual file (stops silent
  drift between the EA and its documentation);
* AGENTS.md section 8 self-check: ``input`` lines minus ``input group`` lines
  equals 33, in the exact 9-group order, no ``___`` separators, every input
  has a commented line <= 55 chars;
* the three risk guards default to OFF;
* the SPEC v0.1 strategy contract: fake-break fade, fast/slow power agree,
  R = 1 x ATR(14), SL/Tp in R, CTrade entry, one open position, daily fuse
  wired through equity delta / R unit;
* the STRATEGY v1 four layers (residual / S-R / STC / MACD) are NOT present
  in this build — the re-dispatch asked OC to rule which spec baseline wins
  (see the #41 ACK comment, 2026-12-15); this pin makes that fact explicit so
  no one mistakes v1.05 for the four-layer implementation.

No Python can execute MQL5; source reading is the deterministic gate that
runs in CI before compile/deploy.
"""

from __future__ import annotations

import hashlib
import os
import re
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
SRC_PATH = os.path.join(REPO_ROOT, "ea_skeleton", "BompBibala.mq5")
README_PATH = os.path.join(REPO_ROOT, "ea_skeleton", "README.md")

EXPECTED_GROUPS = [
    "General",
    "DD Guard — Account",
    "Symbol Guard",
    "News Guard",
    "Diagnostics",
    "Lot Sizing",
    "Backtest",
    "Signal",
    "Exit",
]


def _read(path: str) -> str:
    with open(path, "r", encoding="utf-8") as fh:
        return fh.read()


class TestIdentityAndLockstep(unittest.TestCase):
    """AGENTS.md section 6: version string lives in four places, all equal."""

    @classmethod
    def setUpClass(cls):
        cls.src = _read(SRC_PATH)
        cls.readme = _read(README_PATH)

    def test_source_is_not_a_stub(self):
        self.assertGreater(len(self.src.splitlines()), 800)

    def test_version_105_in_property_and_macro(self):
        self.assertIn('#property version   "1.05"', self.src)
        self.assertIn('#define EA_VERSION "1.05"', self.src)

    def test_description_names_spec_v01(self):
        m = re.search(r'#property description\s+"([^"]*)"', self.src)
        self.assertIsNotNone(m)
        self.assertIn("SPEC v0.1", m.group(1))

    def test_readme_states_current_version_and_input_count(self):
        self.assertIn("v1.05", self.readme)
        self.assertIn("33 真 input", self.readme)
        self.assertIn("9 group", self.readme)

    def test_readme_source_fingerprint_matches_file(self):
        """README section 1 records lines / bytes / sha256; all must match."""
        with open(SRC_PATH, "rb") as fh:
            raw = fh.read()
        sha = hashlib.sha256(raw).hexdigest()
        self.assertIn(sha, self.readme, "README sha256 同源碼唔一致")
        self.assertIn("%d 行" % len(self.src.splitlines()), self.readme)
        self.assertIn("{:,} bytes".format(len(raw)), self.readme)


class TestSection8SelfCheck(unittest.TestCase):
    """AGENTS.md section 8: input lines minus group lines = real input count."""

    @classmethod
    def setUpClass(cls):
        cls.src = _read(SRC_PATH)
        cls.lines = cls.src.splitlines()

    def test_input_minus_groups_equals_33(self):
        inp = [l for l in self.lines if l.startswith("input ")]
        groups = [l for l in inp if l.startswith("input group")]
        self.assertEqual(len(inp), 42)
        self.assertEqual(len(groups), 9)
        self.assertEqual(len(inp) - len(groups), 33)

    def test_group_order_matches_section3(self):
        got = [re.match(r'input group "([^"]+)"', l).group(1)
               for l in self.lines if l.startswith("input group ")]
        self.assertEqual(got, EXPECTED_GROUPS)

    def test_no_fake_separator(self):
        self.assertEqual(self.src.count("___"), 0)

    def test_every_input_has_comment_and_comment_fits_55(self):
        real = [l for l in self.lines
                if l.startswith("input ") and not l.startswith("input group")]
        self.assertEqual(len(real), 33)
        bad_missing = [l for l in real if "//" not in l]
        self.assertEqual(bad_missing, [])
        too_long = []
        for l in real:
            comment = l.split("//", 1)[1].strip()
            if len(comment) > 55:
                too_long.append((len(comment), l))
        self.assertEqual(too_long, [])

    def test_three_risk_guards_default_off(self):
        self.assertIn("input bool   InpDdGuardEnable   = false;", self.src)
        self.assertIn("input bool   InpSymGuardEnable  = false;", self.src)
        self.assertIn("input bool   InpNewsGuardEnable = false;", self.src)

    def test_signal_and_exit_input_counts(self):
        """v1.03 added Signal 8 + Exit 4 on top of the 21 framework inputs."""
        signal_block = self.src.split('input group "Signal"')[1].split(
            'input group "Exit"')[0]
        exit_block = self.src.split('input group "Exit"')[1].split("//---")[0]
        n_signal = len([l for l in signal_block.splitlines()
                        if l.startswith("input ")])
        n_exit = len([l for l in exit_block.splitlines()
                      if l.startswith("input ")])
        self.assertEqual(n_signal, 8)
        self.assertEqual(n_exit, 4)


class TestSpecV01StrategyContract(unittest.TestCase):
    """What OC verified in 2038/0436 is still wired the same way."""

    @classmethod
    def setUpClass(cls):
        cls.src = _read(SRC_PATH)

    def test_r_unit_is_atr14_and_warmup_returns_false(self):
        self.assertIn("iATR(g_symbol, PERIOD_CURRENT, 14)", self.src)
        m = re.search(r"bool CurrentR\(double &r\)(.*?)\n\}", self.src, re.S)
        self.assertIsNotNone(m)
        body = m.group(1)
        self.assertIn("CopyBuffer(g_hATR, 0, 1, 1, buf) != 1", body)
        self.assertIn("return(false)", body)

    def test_sl_tp_are_r_multiples(self):
        self.assertIn("double slDist = InpSlR * r;", self.src)
        self.assertIn("double tpDist = InpTpR * r;", self.src)

    def test_fake_break_fade_uses_closed_bar_only(self):
        self.assertIn("bool DetectFakeBreak(int k, double atrTol, int lookback",
                      self.src)
        self.assertIn("if(sigTime != closedBarTime)", self.src)

    def test_power_agrees_requires_same_sign(self):
        m = re.search(r"bool PowerAgrees\(double fastDiff, double slowDiff, int direction\)(.*?)\n\}", self.src, re.S)
        self.assertIsNotNone(m)
        body = m.group(1)
        self.assertIn("(fastDiff > 0) == up", body)
        self.assertIn("(slowDiff > 0) == up", body)

    def test_entry_uses_ctrade_and_one_position_guard(self):
        self.assertIn("g_trade.Buy(lot, g_symbol, ask,", self.src)
        self.assertIn("g_trade.Sell(lot, g_symbol, bid,", self.src)
        self.assertIn("CountSymbolPositions(posCount, posLots)", self.src)
        self.assertIn("if(CountSymbolPositions(posCount, posLots))\n      return;",
                      self.src)

    def test_daily_fuse_is_wired_both_ends(self):
        m = re.search(r"void UpdateDayFuse\(\)(.*?)\n\}", self.src, re.S)
        self.assertIsNotNone(m)
        body = m.group(1)
        self.assertIn("g_dailyRUnit = CurrentR(r0) ? r0 : 0.0;", body)
        self.assertIn("g_dailyR = delta / g_dailyRUnit;", body)
        self.assertIn("bool DayFuseAllows()", self.src)
        self.assertIn("return(g_dailyR > -InpDailyMaxR);", self.src)
        self.assertIn("!DayFuseAllows()", self.src)
        self.assertGreaterEqual(self.src.count("UpdateDayFuse();"), 2)

    def test_four_layer_strategy_v1_not_implemented_in_this_build(self):
        """v1.03-v1.05 follow the signed SPEC v0.1 (OC 0436 PASS 12/12).

        STRATEGY v1's four layers (residual / S-R / STC / MACD) are absent;
        the #41 re-dispatch ACK asked OC to rule which baseline wins.
        """
        self.assertEqual(self.src.count("iMACD"), 0)
        self.assertEqual(self.src.count("iStochastic"), 0)
        self.assertEqual(self.src.count("iRSI"), 0)
        self.assertNotIn('input group "Signal Filters"', self.src)


class TestA1ReaderContract(unittest.TestCase):
    """v1.05 fixes: two-field header discard and PERIOD_ prefix strip."""

    @classmethod
    def setUpClass(cls):
        cls.src = _read(SRC_PATH)

    def test_header_discard_reads_two_fields(self):
        m = re.search(r"bool ReadPowerDiff\(.*?\n\}\n", self.src, re.S)
        self.assertIsNotNone(m)
        head = re.search(r"if\(!FileIsEnding\(h\)\)\s*\{(.*?)\}", m.group(0), re.S)
        self.assertIsNotNone(head)
        self.assertEqual(len(re.findall(r"FileReadString\(h\)", head.group(1))), 2)

    def test_tf_prefix_stripped_on_both_sides(self):
        self.assertIn('StringReplace(fastTf, "PERIOD_", "");', self.src)
        self.assertIn('StringReplace(slowTf, "PERIOD_", "");', self.src)

    def test_power_dir_default(self):
        self.assertIn('input string InpPowerDir        = "ccy_power";', self.src)


class TestReadmeNoStaleClaims(unittest.TestCase):
    """README sections fixed in PR1 must not regress to skeleton-era text."""

    @classmethod
    def setUpClass(cls):
        cls.readme = _read(README_PATH)

    def test_no_skeleton_only_claim_for_o2(self):
        self.assertNotIn("❌ **未見**", self.readme)
        self.assertNotIn("現 21 個 input", self.readme)

    def test_redline_table_current_for_v105(self):
        # v1.03+ implements entry/exit per SPEC v0.1; stale "CTrade=0" text was
        # true only for v1.01 skeleton.
        self.assertNotIn("`CTrade`=0", self.readme)
        self.assertIn("SPEC v0.1", self.readme)


if __name__ == "__main__":
    unittest.main()
