"""#79 H1 parity 前置：instrument 覆蓋 → 逐貨幣可算判定（TDD）。

背景（2026-11-30 16:28 AC 交付後實測）：
  AC 交咗 M1 dump 但**只 3 個 instrument**（EURUSD／USDJPY／XAUUSD），
  而 CurrencyPower v3 白皮書 §3.1–§3.4 要 **36 個**（28 主要對 + XAUUSD + 7 黃金交叉盤），
  每個貨幣的 power = 50 + Σv / cnt，其中 cnt 就係「該貨幣的有效對數」。
  ⇒ 少一對，分母就細一，值必然唔同 ⇒ **partial 唔可以近似 full**。

呢個模組把「夠唔夠料」變成機器可重跑，唔靠人手數。

容易踩錯的兩點（實測踩過）：
  · 用 `startswith('XAU')` 分類會把 XAUUSD 當交叉盤，令 XAU 的 N 多算 1；
    必須先判 `XAUUSD` 這個特例。
  · 「有檔」≠「有數據」：覆蓋判定要有 instrument **同** 時間窗口兩層，
    呢個模組只做 instrument 層；窗口層見 `engine/parity_coverage.py`。
"""
import unittest

from engine.parity_instruments import (
    CURRENCIES_9,
    INSTRUMENTS_36,
    coverage,
    missing_instruments,
    summarise_line,
)


class TestInstrumentUniverse(unittest.TestCase):
    def test_universe_is_36(self):
        self.assertEqual(len(INSTRUMENTS_36), 36)

    def test_universe_is_unique(self):
        self.assertEqual(len(set(INSTRUMENTS_36)), 36)

    def test_nine_currencies(self):
        self.assertEqual(list(CURRENCIES_9),
                         ["USD", "EUR", "JPY", "GBP", "AUD", "CAD", "CHF", "NZD", "XAU"])

    def test_xauusd_present_and_not_treated_as_cross(self):
        """XAUUSD 係主要對，唔係黃金交叉盤——分類錯會令 XAU 的 N 多算 1。"""
        self.assertIn("XAUUSD", INSTRUMENTS_36)
        r = coverage([])
        # XAU 需 8 對：XAUUSD + 7 交叉
        self.assertEqual(r["XAU"]["need"], 8)

    def test_usd_and_gbp_need_seven(self):
        r = coverage([])
        self.assertEqual(r["USD"]["need"], 7)
        self.assertEqual(r["GBP"]["need"], 7)

    def test_others_need_eight(self):
        r = coverage([])
        for c in ("EUR", "JPY", "AUD", "CAD", "CHF", "NZD"):
            self.assertEqual(r[c]["need"], 8, c)


class TestCoverageNone(unittest.TestCase):
    """零 instrument ⇒ 9 個貨幣全部不可算。"""

    def test_nothing_computable(self):
        r = coverage([])
        self.assertEqual(sum(1 for c in CURRENCIES_9 if r[c]["computable"]), 0)

    def test_missing_lists_everything(self):
        r = coverage([])
        self.assertEqual(len(r["USD"]["missing"]), 7)
        self.assertEqual(len(r["XAU"]["missing"]), 8)


class TestCoverageAcDelivery(unittest.TestCase):
    """實測情境：AC 2026-11-30 交付只得 EURUSD／USDJPY／XAUUSD。"""

    DELIVERED = ["EURUSD", "USDJPY", "XAUUSD"]

    def test_none_computable(self):
        r = coverage(self.DELIVERED)
        self.assertEqual([c for c in CURRENCIES_9 if r[c]["computable"]], [])

    def test_usd_has_two_of_seven(self):
        r = coverage(self.DELIVERED)
        self.assertEqual(r["USD"]["have"], 2)     # EURUSD、USDJPY
        self.assertEqual(len(r["USD"]["missing"]), 5)

    def test_eur_has_one_of_eight(self):
        r = coverage(self.DELIVERED)
        self.assertEqual(r["EUR"]["have"], 1)     # EURUSD
        self.assertEqual(len(r["EUR"]["missing"]), 7)

    def test_xau_has_one_of_eight(self):
        r = coverage(self.DELIVERED)
        self.assertEqual(r["XAU"]["have"], 1)     # XAUUSD only，冇交叉盤
        self.assertEqual(len(r["XAU"]["missing"]), 7)

    def test_missing_count_is_33(self):
        self.assertEqual(len(missing_instruments(self.DELIVERED)), 33)


class TestCoverageFull(unittest.TestCase):
    def test_all_36_computable(self):
        r = coverage(INSTRUMENTS_36)
        for c in CURRENCIES_9:
            self.assertTrue(r[c]["computable"], c)
            self.assertEqual(r[c]["missing"], [])

    def test_unknown_symbol_ignored(self):
        r = coverage(list(INSTRUMENTS_36) + ["NOTAPAIR"])
        for c in CURRENCIES_9:
            self.assertTrue(r[c]["computable"], c)


class TestSummarise(unittest.TestCase):
    def test_line_says_cannot_parity(self):
        line = summarise_line(coverage(["EURUSD", "USDJPY", "XAUUSD"]))
        self.assertIn("唔可以對拍", line)
        self.assertIn("0 / 9", line)

    def test_line_says_can_parity(self):
        line = summarise_line(coverage(INSTRUMENTS_36))
        self.assertIn("可以對拍", line)
        self.assertIn("9 / 9", line)

    def test_line_mentions_instrument_counts(self):
        line = summarise_line(coverage(["EURUSD", "USDJPY", "XAUUSD"]))
        self.assertIn("3 / 36", line)


if __name__ == "__main__":
    unittest.main()
