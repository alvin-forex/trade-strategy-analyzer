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
    _contributors,
    coverage,
    instruments_in_dir,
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

    def test_usd_needs_seven_gbp_needs_eight(self):
        """USD 7（28 主對內）；GBP 8＝7 主對 + XAUGBP（黃金交叉）。
        ⚠️ 2026-11-30 更正：原本寫 GBP=7，係因為白名單把 XAUGBP 誤寫成 XAUGPB，
        `_contributors` 推出 "GPB" 靜默消失，令 GBP 少算一對。
        """
        r = coverage([])
        self.assertEqual(r["USD"]["need"], 7)
        self.assertEqual(r["GBP"]["need"], 8)

    def test_others_need_eight(self):
        r = coverage([])
        for c in ("EUR", "JPY", "AUD", "CAD", "CHF", "NZD"):
            self.assertEqual(r[c]["need"], 8, c)


class GoldCrossSpellingTests(unittest.TestCase):
    """⚠️ 2026-11-30 23:1x 揭發：白名單把 XAUGBP 誤寫成 XAUGPB（字母對調）。

    後果兩個，都係靜默：
      ① `_contributors("XAUGPB")` 回 ["XAU","GPB"]——"GPB" 唔係貨幣，靜靜消失，
         令 GBP 的 need 少算 1（報 7，引擎真實係 8）。
      ② `instruments_in_dir()` 只認白名單，AC 照 broker 慣例交 `XAUGBP_*.csv`
         會被當成雜檔丟棄 ⇒ 永遠達不到 36/36。
    引擎真相源係 `ccy_backtest/universe.py: GOLD_CROSSES`，拼法為 XAUGBP。
    """

    def test_whitelist_matches_engine_universe(self):
        """parity 白名單必須同 ccy_backtest 的 36 個完全一致（逐個，包括拼法）。"""
        from ccy_backtest import universe as u
        self.assertEqual(sorted(INSTRUMENTS_36), sorted(u.INSTRUMENTS_36),
                         "parity_instruments 的 36 名單同引擎 universe 唔一致")

    def test_no_unknown_currency_in_contributors(self):
        """任何 instrument 的 contributors 必須全部落在 9 個貨幣內，唔准靜靜消失。"""
        for inst in INSTRUMENTS_36:
            got = _contributors(inst)
            unknown = [c for c in got if c not in CURRENCIES_9]
            self.assertEqual(unknown, [],
                             "%s 推出未知貨幣 %s——拼寫錯會靜默丟數據" % (inst, unknown))
            self.assertEqual(len(got), len(set(got)), "%s contributors 有重複" % inst)

    def test_delivered_xaugbp_filename_is_recognised(self):
        """AC 交 `XAUGBP_M1_...csv` 必須被認得（唔可以當雜檔丟）。"""
        import os
        import tempfile
        d = tempfile.mkdtemp()
        for name in ("XAUGBP_M1_20261126UTC.csv", "EURUSD_M1_20261126UTC.csv",
                     "ac_m1_all_report.csv", "coverage.csv"):
            open(os.path.join(d, name), "w").close()
        self.assertEqual(instruments_in_dir(d), ["EURUSD", "XAUGBP"])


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
