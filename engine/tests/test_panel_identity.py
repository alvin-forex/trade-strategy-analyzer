"""Tests for engine/panel_identity.py.

The module makes two claims about the panel truth, and both of them replace a
long chain of failed hypotheses, so each claim needs a guard that fails loudly:

1. `Power_c × N_c` must be an integer. If the lattice test were too loose it would
   "confirm" any denominator, and the whole 32-vs-33 finding would be worthless.
2. `Σ_c Power_c × N_c ≡ 9K`. If the tolerance were too wide the identity would
   accept a row from the wrong regime, and the switch date would be undetectable.

The positive control mirrors the real failure mode from earlier in this task: a
search that cannot distinguish "found nothing" from "never looked".
"""
import os
import tempfile
import unittest

from engine.panel_identity import (CURRENCIES_9, PANEL_REGIMES, PanelRegimeError,
                                   classify_row, classify_rows, denominators,
                                   expected_total, lattice_denominators,
                                   read_panel_rows, rounding_bound, summarise,
                                   weighted_total)


def _row(**overrides):
    """A synthetic panel row that satisfies the K=33 identity exactly.

    選 4.5 係故意的：`4.5×N` 對 8、7、5 都係整數，所以呢一行兩邊 regime 都落格，
    正好用嚟測「分辨唔到唔等於出錯」。要分辨 regime 的行請用 :func:`_row33` / :func:`_row32`。
    """
    base = {"USD": 4.5, "EUR": 4.5, "JPY": 4.5, "GBP": 4.5, "AUD": 4.5,
            "CAD": 4.5, "CHF": 4.5, "NZD": 4.5, "XAU": 4.5}
    base.update(overrides)
    return base


def _row_from_counts(counts, instrument_count):
    """由「整數 count ÷ N」砌一行真值——真值本身就係咁嚟的。

    `counts` 的 key 係貨幣，value 係 `Σu_c`（即 `Power_c × N_c`）。
    `sum(counts.values())` 必須等於 `9·K`，否則呢行唔可能出現。
    """
    den = denominators(instrument_count)
    assert sum(counts.values()) == 9 * instrument_count
    return {c: round(counts[c] / den[c], 2) for c in CURRENCIES_9}


def _row33():
    """Σ counts = 297 ⇒ 只中 K=33（對 K=32 偏 −1.15，遠超 0.32 容差）。"""
    return _row_from_counts(
        {"USD": 33, "EUR": 33, "JPY": 33, "GBP": 44, "AUD": 33,
         "CAD": 33, "CHF": 33, "NZD": 33, "XAU": 22}, 33)


def _row32():
    """Σ counts = 288 ⇒ 只中 K=32（對 K=33 偏 −1.06）。"""
    return _row_from_counts(
        {"USD": 34, "EUR": 34, "JPY": 34, "GBP": 28, "AUD": 34,
         "CAD": 36, "CHF": 36, "NZD": 36, "XAU": 16}, 32)


class RegimeTableTests(unittest.TestCase):
    def test_denominators_are_consistent_with_instrument_count(self):
        """Σ N_c == 2K，因為每隻 instrument 貢獻兩條腿。"""
        for k in PANEL_REGIMES:
            self.assertEqual(sum(denominators(k).values()), 2 * k)

    def test_regime_table_is_reproduced_by_the_parity_universe(self):
        """K=33 的分母表要同 `PARITY_UNIVERSE` 實算一模一樣；K=32 要由抽走
        **一隻** instrument 重現，而且只有 XAUGBP 抽得走。

        呢個測試把「加咗 XAUGBP」由散文變成可重跑的事實——regime 表係人手抄
        落 module 的常數，抄錯一個數字就全靠呢條測試擋。
        """
        from engine.parity_instruments import PARITY_UNIVERSE, _contributors

        universe = list(PARITY_UNIVERSE)

        def counts(instruments):
            out = {c: 0 for c in CURRENCIES_9}
            for inst in instruments:
                for ccy in _contributors(inst):
                    out[ccy] += 1
            return out

        self.assertEqual(counts(universe), denominators(33))
        self.assertEqual(sum(counts(universe).values()), 2 * 33)

        target = denominators(32)
        drops = [inst for inst in universe
                 if counts([x for x in universe if x != inst]) == target]
        self.assertEqual(drops, ["XAUGBP"])

    def test_expected_total_is_compare_count_times_k(self):
        self.assertEqual(expected_total(32), 288.0)
        self.assertEqual(expected_total(33), 297.0)

    def test_unknown_regime_raises(self):
        with self.assertRaises(PanelRegimeError):
            denominators(31)

    def test_denominators_returns_a_copy(self):
        first = denominators(33)
        first["USD"] = 999
        self.assertEqual(denominators(33)["USD"], 8)


class LatticeTests(unittest.TestCase):
    def test_genuine_lattice_is_accepted(self):
        values = [k / 7.0 for k in range(0, 10)]
        self.assertIn(7, lattice_denominators(values))

    def test_wrong_denominator_is_rejected(self):
        """k/7 落唔到 k/8 格——呢個係分辨 32 同 33 two regime 的關鍵。"""
        values = [round(k / 7.0, 2) for k in range(1, 10)]
        self.assertNotIn(8, lattice_denominators(values))

    def test_boundary_is_inclusive_at_the_2dp_bound(self):
        """殘差剛好等於 0.005·N 要接受，超少少要拒絕（捨入邊界唔可以差一粒）。

        N=8 的上界係 0.04：`0.13×8 = 1.04`（殘差 0.040）要收，
        `0.130125×8 = 1.041`（殘差 0.041）要拒。候選只傳 (8,)，否則大分母會
        接住落格，睇唔到邊界本身。
        """
        self.assertIn(8, lattice_denominators([0.13], candidates=(8,)))
        self.assertNotIn(8, lattice_denominators([0.130125], candidates=(8,)))

    def test_large_denominator_always_fits_so_pick_the_smallest(self):
        """N 越大格越密 ⇒ 一定「落格」。所以判 N 要睇最小嗰個，唔好睇最大。"""
        values = [round(k / 4.0, 2) for k in range(1, 9)]
        found = lattice_denominators(values)
        self.assertIn(4, found)
        self.assertEqual(found, sorted(found))
        self.assertEqual(found[0], 4)

    def test_empty_input_yields_nothing_rather_than_zero_division(self):
        self.assertEqual(lattice_denominators([]), [])


class IdentityTests(unittest.TestCase):
    def test_k33_row_classifies_as_k33(self):
        self.assertEqual(classify_row(_row33()), (33,))

    def test_k32_row_classifies_as_k32(self):
        self.assertEqual(classify_row(_row32()), (32,))

    def test_ambiguous_row_hits_both_regimes_by_design(self):
        """全部 4.5 ⇒ 兩邊都落格。分辨唔到係常態，唔可以當成 bug 收窄成一個。"""
        row = _row()
        self.assertAlmostEqual(weighted_total(row, denominators(32)), 288.0)
        self.assertAlmostEqual(weighted_total(row, denominators(33)), 297.0)
        self.assertEqual(classify_row(row), (32, 33))

    def test_row_off_both_regimes_returns_empty_tuple(self):
        """兩邊都唔中唔可以靜靜當「近 33」——要回空 tuple，等上面報紅燈。"""
        row = _row(XAU=9.0)
        self.assertEqual(classify_row(row), ())

    def test_rounding_bound_scales_with_denominator_sum(self):
        self.assertAlmostEqual(rounding_bound(denominators(32)), 0.32)
        self.assertAlmostEqual(rounding_bound(denominators(33)), 0.33)

    def test_tolerance_is_not_so_wide_that_it_swallows_a_real_shift(self):
        """一個完整 power 單位（Δ=1）要超出容差，否則恆等式測唔到任何嘢。"""
        row = _row(XAU=5.5)          # ΔXAU=1 ⇒ ΔΣ = 5
        self.assertEqual(classify_row(row), ())


class ClassifyRowsTests(unittest.TestCase):
    def _rows(self, spec):
        return [(label, _row(**over)) for label, over in spec]

    def test_unexplained_rows_are_reported_not_dropped(self):
        rows = self._rows([("t1", {}), ("t2", {"USD": 9.0})])
        result = classify_rows(rows)
        self.assertEqual(len(result["unexplained"]), 1)
        self.assertEqual(result["unexplained"][0][0], "t2")

    def test_switch_boundary_is_the_last_and_first_exclusive_rows(self):
        """切換點 = K32 最後一條「只中 32」同 K33 第一條「只中 33」之間的夾縫。"""
        rows = [("t0", _row32()), ("t1", _row()), ("t2", _row33())]
        result = classify_rows(rows)
        self.assertEqual(result["unexplained"], [])
        self.assertEqual(result["last_only"][32], "t0")
        self.assertEqual(result["first_only"][33], "t2")
        # 中間那條兩邊都中 ⇒ 唔可以當成任何一邊的邊界
        self.assertEqual(result["counts"], {"32": 1, "32+33": 1, "33": 1})

    def test_summarise_flags_unexplained_rows(self):
        rows = self._rows([("t1", {"USD": 9.0})])
        text = summarise(classify_rows(rows), source="synthetic")
        self.assertIn("兩邊 regime 都唔中", text)
        self.assertNotIn("全部落其中一個 regime", text)

    def test_summarise_says_all_clear_when_every_row_fits(self):
        rows = self._rows([("t1", {})])
        text = summarise(classify_rows(rows))
        self.assertIn("全部落其中一個 regime", text)
        self.assertNotIn("兩邊 regime 都唔中", text)


class ReadPanelRowsTests(unittest.TestCase):
    def _write(self, text):
        fd, path = tempfile.mkstemp(suffix=".csv")
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        self.addCleanup(os.remove, path)
        return path

    def test_reads_all_three_time_column_spellings(self):
        for field in ("time", "timestamp", "server_time", "timestamp_srv"):
            header = field + ",tf," + ",".join(CURRENCIES_9)
            body = "2026.11.26 15:36,H1," + ",".join(["4.5"] * 9)
            path = self._write(header + "\n" + body + "\n")
            rows = read_panel_rows(path)
            self.assertEqual(len(rows), 1, field)
            self.assertEqual(rows[0][0], "2026.11.26 15:36")

    def test_unknown_time_column_yields_zero_rows_not_garbage(self):
        """時間欄認唔到要靜靜回 0 行（CLI 會報「讀唔到」），唔好當成讀到。

        呢條係為了 AC 12-04 那批用 `timestamp_srv` 的檔案：欄名一漏就整份
        讀成空，而我當時靠手寫 parser 才發現——測試要釘住呢個行為。
        """
        header = "stamp,tf," + ",".join(CURRENCIES_9)
        body = "2026.11.26 15:36,H1," + ",".join(["4.5"] * 9)
        path = self._write(header + "\n" + body + "\n")
        self.assertEqual(read_panel_rows(path), [])

    def test_partial_rows_are_skipped_rather_than_zero_filled(self):
        """缺一幣就整行唔要——零填充會令恆等式假命中。"""
        header = "time,tf," + ",".join(CURRENCIES_9)
        body = "2026.11.26 15:36,H1," + ",".join(["4.5"] * 8) + ","
        path = self._write(header + "\n" + body + "\n")
        self.assertEqual(read_panel_rows(path), [])

    def _pair_csv(self, names=None, power="4.5"):
        """砌 reader 的 `ccyN_name/ccyN_power` 佈局；names 可換成自訂幣名序列。"""
        names = list(CURRENCIES_9) if names is None else list(names)
        header = ["timestamp", "timeframe"]
        for i in range(1, 10):
            header += [f"ccy{i}_name", f"ccy{i}_power"]
        body = ["2026.11.26 15:36", "H1"]
        for name in names:
            body += [name, power]
        return ",".join(header) + "\n" + ",".join(body) + "\n"

    def test_reader_pair_layout_is_recognised_by_header(self):
        """reader 直接輸出唔係一幣一欄；靠 `ccy1_name` 認得，唔靠檔名。"""
        path = self._write(self._pair_csv())
        rows = read_panel_rows(path)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "2026.11.26 15:36")
        self.assertEqual(rows[0][1]["XAU"], 4.5)

    def test_corrupted_currency_names_are_skipped(self):
        """reader 讀唔到面板格會寫空名／`BUY`——呢類行唔可以用位置補成 9 幣。"""
        path = self._write(self._pair_csv(names=["USD", "BUY", "JPY", "GBP", "AUD",
                                                "CAD", "CHF", "NZD", "XAU"]))
        self.assertEqual(read_panel_rows(path), [])

    def test_duplicate_currency_name_is_not_a_complete_row(self):
        """同一行寫兩次 USD ⇒ 得 8 條線，唔係截面，唔可以當 9 幣齊。"""
        path = self._write(self._pair_csv(names=["USD", "USD", "JPY", "GBP", "AUD",
                                                "CAD", "CHF", "NZD", "XAU"]))
        self.assertEqual(read_panel_rows(path), [])


if __name__ == "__main__":
    unittest.main()
