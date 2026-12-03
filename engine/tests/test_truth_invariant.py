"""`engine/truth_invariant.py` 測試——守恆不變量唔准靠行情數據。

紅線：呢個檢查的價值在於**完全唔碰 M1**。若測試自己造 M1 再算，就變成
「自己驗自己」，冇獨立性。所以 fixture 只造真值數字＋分母表。
"""
import os
import tempfile
import unittest

from engine.count_power import CURRENCIES_9
from engine.parity_instruments import PARITY_UNIVERSE
from engine.three_tf_parity import currency_partners
from engine.truth_invariant import (
    InvariantError,
    check_file,
    check_row,
    expected_total,
    format_result,
    tolerance,
)

PARTNERS_33 = {"USD": 8, "EUR": 8, "JPY": 8, "GBP": 8, "AUD": 8,
               "CAD": 7, "CHF": 7, "NZD": 7, "XAU": 5}

#: 一個真時點：全部值 = 4.5（中位）⇒ Σ = 4.5 × 66 = 297
NEUTRAL = {k: 4.5 for k in CURRENCIES_9}


def _write(d, text, name="t.csv"):
    p = os.path.join(d, name)
    with open(p, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    return p


def _csv(rows, tcol="server_time"):
    head = tcol + ",tf," + ",".join(CURRENCIES_9) + "\n"
    return head + "".join(
        "%s,%s,%s\n" % (stamp, tf, ",".join("%.2f" % NEUTRAL[c] for c in CURRENCIES_9))
        for stamp, tf in rows)


class PartnerTableTests(unittest.TestCase):
    def test_33_universe_matches_hand_table(self):
        """不變量的分母必須同真值反解出嚟的一致，唔可以另立一套。"""
        self.assertEqual(currency_partners(PARITY_UNIVERSE), PARTNERS_33)

    def test_expected_total_is_297(self):
        self.assertEqual(expected_total(PARTNERS_33), 297)

    def test_tolerance_derives_from_quantisation(self):
        # 2dp ⇒ 每幣 |Δ| ≤ 0.005；ΣN = 66 ⇒ 上界 0.33
        self.assertAlmostEqual(tolerance(PARTNERS_33), 0.33, places=9)


class CheckRowTests(unittest.TestCase):
    def test_neutral_row_conserves(self):
        got = check_row(NEUTRAL, PARTNERS_33)
        self.assertTrue(got["ok"])
        self.assertAlmostEqual(got["total"], 297.0, places=6)

    def test_row_with_one_currency_shifted_breaks_invariant(self):
        """USD +1 ⇒ Σ 應偏 +8（N=8）——呢條就係抓「分母錯」的機制。"""
        bad = dict(NEUTRAL)
        bad["USD"] = 5.5
        got = check_row(bad, PARTNERS_33)
        self.assertFalse(got["ok"])
        self.assertAlmostEqual(got["deviation"], 8.0, places=6)

    def test_shifting_all_by_ratio_breaks_it(self):
        """若真值其實係 0..9 但被當成 k/N 的別的比例，Σ 會整體偏。"""
        bad = {k: 5.0 for k in CURRENCIES_9}
        got = check_row(bad, PARTNERS_33)
        self.assertFalse(got["ok"])
        self.assertAlmostEqual(got["total"], 330.0, places=6)

    def test_missing_currency_is_flagged_even_if_rest_conserves(self):
        part = {k: v for k, v in NEUTRAL.items() if k != "XAU"}
        got = check_row(part, PARTNERS_33)
        self.assertFalse(got["ok"])
        self.assertEqual(got["missing"], ["XAU"])

    def test_tolerance_boundary(self):
        """偏差剛好在上界內視為通過；超出即失敗（唔准憑感覺放寬）。"""
        # 令總和偏 +0.32：USD +0.04 ⇒ ×8 = +0.32 ≤ 0.33
        ok_row = dict(NEUTRAL)
        ok_row["USD"] = 4.54
        self.assertTrue(check_row(ok_row, PARTNERS_33)["ok"])
        # +0.05 ⇒ +0.40 > 0.33
        bad_row = dict(NEUTRAL)
        bad_row["USD"] = 4.55
        self.assertFalse(check_row(bad_row, PARTNERS_33)["ok"])


class CheckFileTests(unittest.TestCase):
    def test_all_rows_pass(self):
        d = tempfile.mkdtemp()
        p = _write(d, _csv([("2026.11.26 15:36", "H1"),
                            ("2026.11.26 15:41", "H1")]))
        r = check_file(p, PARTNERS_33)
        self.assertEqual(r["n"], 2)
        self.assertEqual(r["passed"], 2)
        self.assertEqual(r["failed"], [])
        self.assertIn("PASS", format_result("x", r))

    def test_accepts_all_three_time_column_names(self):
        """AC 三批分別用過 time／server_time；只認一個會靜靜讀 0 行。"""
        for tcol in ("server_time", "time", "timestamp"):
            d = tempfile.mkdtemp()
            p = _write(d, _csv([("2026.11.26 15:36", "H1")], tcol=tcol),
                       name=tcol + ".csv")
            self.assertEqual(check_file(p, PARTNERS_33)["n"], 1, tcol)

    def test_unknown_time_column_raises(self):
        d = tempfile.mkdtemp()
        p = _write(d, _csv([("2026.11.26 15:36", "H1")], tcol="when"))
        with self.assertRaises(InvariantError):
            check_file(p, PARTNERS_33)

    def test_empty_file_raises(self):
        d = tempfile.mkdtemp()
        p = _write(d, "server_time,tf," + ",".join(CURRENCIES_9) + "\n")
        with self.assertRaises(InvariantError):
            check_file(p, PARTNERS_33)

    def test_broken_row_named_in_result(self):
        d = tempfile.mkdtemp()
        good = ",".join("%.2f" % NEUTRAL[c] for c in CURRENCIES_9)
        bad = ",".join("%.2f" % (5.0 if c == "USD" else NEUTRAL[c])
                       for c in CURRENCIES_9)
        p = _write(d, "server_time,tf," + ",".join(CURRENCIES_9) + "\n"
                   "2026.11.26 15:36,H1,%s\n2026.11.26 15:41,H1,%s\n" % (good, bad))
        r = check_file(p, PARTNERS_33)
        self.assertEqual(r["passed"], 1)
        self.assertEqual(len(r["failed"]), 1)
        self.assertEqual(r["failed"][0]["stamp"], "2026.11.26 15:41")
        self.assertIn("FAIL", format_result("x", r))


if __name__ == "__main__":
    unittest.main()
