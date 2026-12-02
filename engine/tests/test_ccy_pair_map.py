"""`engine.ccy_pair_map` 嘅測試。

重點：
1. 常數必須同倉庫內兩份源碼逐字一致（唔靠人手抄）；
2. 分母結構必須重現 8×5 ＋ 7×3 ＋ 5 = 66；
3. 金交叉「0.5 權重但分母 +1」嘅不對稱必須鎖住——呢個係源碼原樣行為；
4. 缺失金交叉要被明確標示，唔可以被靜靜吞掉。
"""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine import ccy_pair_map as pm  # noqa: E402


REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MQ5 = os.path.join(REPO, "engine", "CurrencyPower_v3.mq5")
MQ4 = os.path.join(
    REPO, "exchange", "from_openclaw",
    "20261106_1820_回批_R12_B7靜態驗證PASS_MT4源碼補供_板面兩卡更新",
    "CurrencyPower_v3_MQ4.mq4")


class TestSourceConstants(unittest.TestCase):
    def test_pairs_count_is_28(self):
        self.assertEqual(len(pm.SOURCE_PAIRS), 28)

    def test_pairs_all_fiat_no_xau(self):
        for base, quote in pm.SOURCE_PAIRS:
            self.assertNotEqual(base, "XAU", f"{base}{quote} 唔應該喺 Pairs")
            self.assertNotEqual(quote, "XAU", f"{base}{quote} 唔應該喺 Pairs")

    def test_pairs_unique(self):
        names = [b + q for b, q in pm.SOURCE_PAIRS]
        self.assertEqual(len(set(names)), 28, "28 條對有重複")

    def test_goldq_is_7(self):
        self.assertEqual(len(pm.SOURCE_GOLD_Q), 7)
        # GoldQ 係「XAU 以外、USD 以外」嘅 7 隻（XAUUSD 另外獨立處理）
        self.assertEqual(set(pm.SOURCE_GOLD_Q),
                         set(pm.CURRENCIES_9) - {"XAU", "USD"})

    def test_constants_match_mq5_source(self):
        self.assertTrue(os.path.exists(MQ5), f"缺源碼 {MQ5}")
        self.assertEqual(pm.verify_against_source([MQ5]), [])

    def test_constants_match_mq4_source(self):
        self.assertTrue(os.path.exists(MQ4), f"缺源碼 {MQ4}")
        self.assertEqual(pm.verify_against_source([MQ4]), [])

    @unittest.skipUnless(os.path.exists(MQ4) and os.path.exists(MQ5), "缺源碼")
    def test_mq4_and_mq5_agree(self):
        with open(MQ4, encoding="utf-8", errors="replace") as fh:
            p4, g4 = pm.parse_source(fh.read())
        with open(MQ5, encoding="utf-8", errors="replace") as fh:
            p5, g5 = pm.parse_source(fh.read())
        self.assertEqual(p4, p5, "MT4 同 MT5 版 Pairs 唔一致")
        self.assertEqual(g4, g5, "MT4 同 MT5 版 GoldQ 唔一致")

    def test_verify_reports_missing_file(self):
        problems = pm.verify_against_source([os.path.join(REPO, "no_such.mq5")])
        self.assertEqual(len(problems), 1)
        self.assertIn("讀取失敗", problems[0])

    def test_verify_reports_broken_source(self):
        problems = pm.verify_against_source([MQ5])
        self.assertEqual(problems, [])
        # 用一段亂碼驗證真係會報錯，唔係永遠 PASS
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".mq5", delete=False,
                                        encoding="utf-8") as fh:
            fh.write("string Nothing[1] = {\"A\"};")
            bad = fh.name
        try:
            self.assertEqual(len(pm.verify_against_source([bad])), 1)
        finally:
            os.unlink(bad)


class TestUniverse(unittest.TestCase):
    def test_universe_is_33(self):
        self.assertEqual(len(pm.build_universe()), 33)

    def test_universe_matches_parity_universe(self):
        from engine.parity_instruments import PARITY_UNIVERSE
        # 內容必須一致；順序唔同（本模組跟源碼順序，PARITY_UNIVERSE 係排序後）
        self.assertEqual(set(pm.build_universe()), set(PARITY_UNIVERSE))

    def test_universe_order_follows_source(self):
        # 前 28 隻必須係 Pairs 源碼順序，XAUUSD 排 29
        univ = pm.build_universe()
        self.assertEqual(univ[:28], [b + q for b, q in pm.SOURCE_PAIRS])
        self.assertEqual(univ[28], "XAUUSD")

    def test_universe_contains_xauusd_and_four_cross(self):
        univ = pm.build_universe()
        for sym in ("XAUUSD",) + pm.BROKER_GOLD_CROSS:
            self.assertIn(sym, univ)

    def test_universe_rejects_junk(self):
        with self.assertRaises(pm.PairMapError):
            pm.build_universe(["EURUSD"])

    def test_universe_with_all_seven_cross(self):
        seven = tuple("XAU" + q for q in pm.SOURCE_GOLD_Q)
        self.assertEqual(len(pm.build_universe(seven)), 36)


class TestDenominators(unittest.TestCase):
    def test_each_fiat_denominator(self):
        d = pm.denominators()
        for c in ("USD", "EUR", "JPY", "GBP", "AUD"):
            self.assertEqual(d[c], 8, c)
        for c in ("CAD", "CHF", "NZD"):
            self.assertEqual(d[c], 7, c)
        self.assertEqual(d["XAU"], 5)

    def test_total_is_66(self):
        self.assertEqual(pm.denominator_total(), 66)
        self.assertEqual(pm.denominator_total(), 33 * 2)

    def test_total_with_seven_cross_would_be_72(self):
        # 7 隻金交叉全部存在 ⇒ 九幣全部 N=8（XAU 亦係 1+7）⇒ 8×9 = 72
        seven = tuple("XAU" + q for q in pm.SOURCE_GOLD_Q)
        self.assertEqual(pm.denominator_total(seven), 72)
        d = pm.denominators(seven)
        self.assertEqual(set(d.values()), {8})


class TestContributions(unittest.TestCase):
    def test_fiat_pair_both_count(self):
        items = [i for i in pm.contributions() if i.instrument == "EURUSD"]
        self.assertEqual(len(items), 2)
        self.assertEqual({(i.ccy, i.sign) for i in items},
                         {("EUR", 1), ("USD", -1)})
        for i in items:
            self.assertEqual(i.weight, 1.0)
            self.assertTrue(i.counts_denominator)

    def test_gold_cross_quote_side_is_half_weight_but_counts(self):
        items = [i for i in pm.contributions() if i.instrument == "XAUEUR"]
        self.assertEqual(len(items), 2)
        xau = next(i for i in items if i.ccy == "XAU")
        eur = next(i for i in items if i.ccy == "EUR")
        self.assertEqual(xau.sign, 1)
        self.assertEqual(xau.weight, 1.0)
        self.assertEqual(eur.sign, -1)
        self.assertEqual(eur.weight, 0.5)
        # 關鍵不對稱：0.5 權重但分母照 +1
        self.assertTrue(eur.counts_denominator)

    def test_xauusd_plural_denominator(self):
        items = [i for i in pm.contributions() if i.instrument == "XAUUSD"]
        self.assertEqual({i.ccy for i in items}, {"XAU", "USD"})

    def test_every_instrument_has_contribution(self):
        insts = {i.instrument for i in pm.contributions()}
        self.assertEqual(insts, set(pm.build_universe()))

    def test_missing_gold_cross_is_reported(self):
        self.assertEqual(set(pm.MISSING_GOLD_CROSS),
                         {"XAUCHF", "XAUCAD", "XAUNZD"})
        insts = {i.instrument for i in pm.contributions()}
        for sym in pm.MISSING_GOLD_CROSS:
            self.assertNotIn(sym, insts)


class TestMarkdown(unittest.TestCase):
    def test_table_has_33_rows(self):
        md = pm.to_markdown_table()
        rows = [ln for ln in md.splitlines() if ln.startswith("| ") and
                ln.split("|")[1].strip().isdigit()]
        self.assertEqual(len(rows), 33)

    def test_table_states_denominator_total(self):
        md = pm.to_markdown_table()
        self.assertIn("合計 66", md)

    def test_table_marks_missing_cross(self):
        md = pm.to_markdown_table()
        for sym in pm.MISSING_GOLD_CROSS:
            self.assertIn(sym, md)


if __name__ == "__main__":
    unittest.main()
