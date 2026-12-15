"""CCY Power A1 exporter (MT5) + BompBibala reader fixes — source pins.

CCY 六步 第五步 (2026-12-15): the repo had no MT5-side writer of the A1
``CCYPOWER_<SYMBOL>_<TF>.csv`` files that BompBibala reads. This test module
pins the contract between the two sides by reading their sources:

* the exporter's output path / header / row order / 4dp spread / closed-bar
  rule (the EA only reads files shaped exactly like this);
* the iCustom argument list matches the count indicator's actual input
  declaration count/order (UltraCCYPower / CurrencyPower_count_v1 both have
  the same 13 inputs);
* the currency buffer order matches engine/ccy_pair_map.CURRENCIES_9;
* the filename TF suffix is the bare name (H1/H4), and BompBibala strips
  ``PERIOD_`` from EnumToString so both sides name files identically;
* BompBibala's CSV header discard reads TWO fields (FILE_CSV is one field per
  FileReadString call; a one-call discard shifted every row by one field);
* version lock-step for BompBibala v1.05.

Like test_ccy_power_count_v1, no Python code can run MQL5, so source reading
is the deterministic gate that catches a regression before deployment.
"""

from __future__ import annotations

import os
import re
import unittest

from engine.ccy_pair_map import CURRENCIES_9 as MAP_CURRENCIES

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
EXPORTER = os.path.join(REPO_ROOT, "engine", "CCYPowerA1Exporter.mq5")
BOMP = os.path.join(REPO_ROOT, "ea_skeleton", "BompBibala.mq5")
COUNT_V1 = os.path.join(REPO_ROOT, "engine", "CurrencyPower_count_v1.mq5")
ULTRA = os.path.join(REPO_ROOT, "engine", "UltraCCYPower.mq5")
README = os.path.join(REPO_ROOT, "ea_skeleton", "README.md")


def _read(path: str) -> str:
    with open(path, "r", encoding="utf-8-sig") as fh:
        return fh.read()


def _indicator_inputs(path: str) -> int:
    src = _read(path)
    real = [l for l in src.splitlines() if l.startswith("input ")]
    groups = [l for l in real if l.startswith("input group")]
    return len(real) - len(groups)


class TestExporterSourcePresent(unittest.TestCase):
    def test_file_exists_and_is_not_a_stub(self):
        self.assertTrue(os.path.exists(EXPORTER), EXPORTER)
        self.assertGreater(len(_read(EXPORTER).splitlines()), 300)

    def test_default_dir_matches_bompbibala_input_default(self):
        # BompBibala: input string InpPowerDir = "ccy_power";
        # Exporter  : input string InpPowerDir = "ccy_power";
        self.assertIn('input string InpPowerDir      = "ccy_power";', _read(EXPORTER))
        self.assertIn('input string InpPowerDir        = "ccy_power";', _read(BOMP))


class TestA1ContractPins(unittest.TestCase):
    def setUp(self):
        self.src = _read(EXPORTER)

    def test_output_path_is_ccy_power_backslash_CCYPOWER_sym_tf_csv(self):
        self.assertIn(
            'return InpPowerDir + "\\\\CCYPOWER_" + g_jobSym[j] + "_" + g_jobTfName[j] + ".csv";',
            self.src)

    def test_header_is_time_comma_power(self):
        self.assertIn('FileWriteString(fh, "time,power\\r\\n");', self.src)

    def test_time_is_broker_bar_open_YYYY_MM_DD_HH_MM(self):
        # BompBibala: StringToTime(StringSubstr(t, 0, 16))  -> 16 chars.
        self.assertIn("TimeToString(times[s], TIME_DATE | TIME_MINUTES)", self.src)
        rendered = "2026.12.15 07:00"
        self.assertEqual(len(rendered), 16)
        self.assertEqual(len(rendered[:16]), 16)

    def test_power_is_base_minus_quote_with_4dp(self):
        self.assertIn("double spread = pb - pq;", self.src)
        self.assertIn("DoubleToString(spread, 4)", self.src)
        # base/quote come from the first/last 3 chars of the symbol.
        self.assertIn("string bs = StringSubstr(sym, 0, 3);", self.src)
        self.assertIn("string qs = StringSubstr(sym, 3, 3);", self.src)

    def test_closed_bars_only_oldest_to_newest(self):
        # s = count-1 .. 1: shift 0 is the forming bar and must never be written.
        self.assertIn("for(int s = count - 1; s >= 1; s--)", self.src)

    def test_tf_suffix_is_bare_name_not_period_prefixed(self):
        src = self.src
        self.assertIn('StringReplace(u, "PERIOD_", "");', src)
        # canonical names that BompBibala will look up
        for name in ("H1", "H4", "D1"):
            self.assertIn('if(u == "%s")' % name, src)

    def test_currency_table_matches_engine_order(self):
        m = re.search(r"string g_CCY\[CURRENCIES_9\]\s*=\s*\{([^}]*)\}", self.src)
        self.assertIsNotNone(m, "g_CCY table not found")
        got = tuple(x.strip().strip('"') for x in m.group(1).split(","))
        self.assertEqual(got, MAP_CURRENCIES)

    def test_icustom_arg_count_matches_indicator_inputs(self):
        """The positional iCustom arguments must cover all declared inputs."""
        m = re.search(r"int h = iCustom\(sym, tf, names\[i\],(.*?)\);", self.src, re.S)
        self.assertIsNotNone(m, "iCustom call not found")
        args_blob = m.group(1)
        # Turn C'18,22,30' colour literals into single tokens before splitting.
        no_colors = re.sub(r"C'[^']*'", "COLOR", args_blob)
        no_colors = re.sub(r"c'[^']*'", "COLOR", no_colors)
        count = len([a for a in no_colors.split(",") if a.strip()])
        expected = _indicator_inputs(COUNT_V1)
        self.assertEqual(count, expected,
                         "iCustom 傳 %d 個 input，指標宣告 %d 個" % (count, expected))
        # Inputs 1 and 2: lookback then pair TF.
        self.assertTrue(args_blob.strip().startswith("lookback, tf,"), args_blob[:40])

    def test_ultra_rename_variant_has_same_input_count(self):
        """When PR #140 lands, the renamed indicator must keep the same inputs."""
        if not os.path.exists(ULTRA):
            self.skipTest("UltraCCYPower.mq5 只在 local/ultra-rename 分支")
        self.assertEqual(_indicator_inputs(ULTRA), _indicator_inputs(COUNT_V1))


class TestBompBibalaV105Fixes(unittest.TestCase):
    def setUp(self):
        self.src = _read(BOMP)

    def test_tf_suffix_strips_period_prefix_on_both_sides(self):
        self.assertIn("StringReplace(fastTf, \"PERIOD_\", \"\");", self.src)
        self.assertIn("StringReplace(slowTf, \"PERIOD_\", \"\");", self.src)

    def test_header_discard_reads_two_csv_fields(self):
        """FILE_CSV FileReadString returns ONE field; header "time,power" is two."""
        m = re.search(r"bool ReadPowerDiff\(.*?\n\}\n", self.src, re.S)
        self.assertIsNotNone(m)
        body = m.group(0)
        head_block = re.search(
            r'if\(!FileIsEnding\(h\)\)\s*\{(.*?)\}', body, re.S)
        self.assertIsNotNone(head_block, "header discard block missing")
        calls = re.findall(r"FileReadString\(h\)", head_block.group(1))
        self.assertEqual(len(calls), 2, "header 要讀走兩個 CSV 欄位")

    def test_version_lockstep_105(self):
        self.assertIn('#property version   "1.05"', self.src)
        self.assertIn('#define EA_VERSION "1.05"', self.src)
        rd = _read(README)
        self.assertIn("v1.05", rd)

    def test_input_count_unchanged_33_real_inputs(self):
        lines = [l for l in self.src.splitlines() if l.startswith("input ")]
        groups = [l for l in lines if l.startswith("input group")]
        self.assertEqual(len(lines) - len(groups), 33)
        self.assertEqual(len(groups), 9)


class TestA1ReaderEmulation(unittest.TestCase):
    """Python emulation of the fixed BompBibala ReadPowerDiff on a sample CSV."""

    @staticmethod
    def _read_diff(rows_text: str, before: str):
        lines = rows_text.splitlines()
        assert lines and lines[0] == "time,power", lines[:1]
        newest_ts = prev_ts = None
        newest_v = prev_v = 0.0
        for ln in lines[1:]:
            if not ln:
                continue
            t, p = ln.split(",")[:2]
            if len(t) < 16 or p == "":
                continue
            ts = t[:16]
            if ts < before:  # strictly before beforeTime (MQL: ts >= beforeTime -> skip)
                v = float(p)
                if newest_ts is None or ts > newest_ts:
                    prev_ts, prev_v = newest_ts, newest_v
                    newest_ts, newest_v = ts, v
                elif prev_ts is None or (ts > prev_ts and ts < newest_ts):
                    prev_ts, prev_v = ts, v
        if newest_ts is None or prev_ts is None:
            return None
        return newest_v - prev_v

    def test_two_newest_rows_strictly_before_cut(self):
        csv_text = ("time,power\n"
                    "2026.12.15 01:00,1.2500\n"
                    "2026.12.15 02:00,1.5000\n"
                    "2026.12.15 03:00,2.0000\n")
        self.assertAlmostEqual(self._read_diff(csv_text, "2026.12.15 03:00"), 0.25)
        self.assertAlmostEqual(self._read_diff(csv_text, "2026.12.16 00:00"), 0.50)
        self.assertIsNone(self._read_diff(csv_text, "2026.12.15 01:30"))

    def test_repo_bt_sample_is_a1_shaped(self):
        p = os.path.join(REPO_ROOT, "data", "bt", "power", "CCYPOWER_EURUSD_H1.csv")
        if not os.path.exists(p):
            self.skipTest("sample A1 file missing")
        with open(p, "r", encoding="utf-8") as fh:
            text = fh.read()
        self.assertTrue(text.startswith("time,power\n"))
        first = text.splitlines()[1].split(",")
        self.assertEqual(len(first), 2)
        self.assertEqual(len(first[0]), 16)

    def test_single_field_header_bug_would_shift_every_row(self):
        """Regression witness: discarding only 'time' leaves 'power' as a time."""
        fields = ["time", "power",
                  "2026.12.15 01:00", "1.2500",
                  "2026.12.15 02:00", "1.5000"]
        shifted_pairs = list(zip(fields[1::2], fields[2::2]))
        bad = [t for t, _p in shifted_pairs if len(t) < 16]
        self.assertTrue(bad, "one-field discard must leave rows misaligned")
        # correct: discard 2 fields, then pair (time, power)
        fixed_pairs = list(zip(fields[2::2], fields[3::2]))
        self.assertEqual(fixed_pairs[0][0], "2026.12.15 01:00")
        self.assertEqual(fixed_pairs[0][1], "1.2500")


if __name__ == "__main__":
    unittest.main()
