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
    PARITY_UNIVERSE,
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

    def test_xauusd_present_and_counts_toward_xau(self):
        """XAUUSD 必在名單內，且計入 XAU（XAU 需 5 對＝XAUUSD + 4 金叉）。"""
        self.assertIn("XAUUSD", INSTRUMENTS_36)
        r = coverage([])
        self.assertEqual(r["XAU"]["need"], 5)

    def test_usd_needs_eight_gbp_needs_eight(self):
        """⚠️ 2026-12-01 更正：USD = 8（7 主對 + XAUUSD），唔係 7。

        引擎 `parse_instrument("XAUUSD")` 回 (XAU, USD)、兩邊都累加 ⇒
        真值反解 USD 分母確為 8（180/180 命中）。原本寫 7 是 gate 抄白皮書
        「全部計入 XAU」一句而漏掉另一半。
        """
        r = coverage([])
        self.assertEqual(r["USD"]["need"], 8)
        self.assertEqual(r["GBP"]["need"], 8)

    def test_others_need_eight_but_goldless_currencies_seven(self):
        """33-universe：EUR/JPY/AUD 8；CAD/CHF/NZD 7（broker 無該金叉）。"""
        r = coverage([])
        for c in ("EUR", "JPY", "AUD"):
            self.assertEqual(r[c]["need"], 8, c)
        for c in ("CAD", "CHF", "NZD"):
            self.assertEqual(r[c]["need"], 7, c)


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
        self.assertEqual(len(r["USD"]["missing"]), 8)   # 7 主對 + XAUUSD
        self.assertEqual(len(r["XAU"]["missing"]), 5)   # XAUUSD + 4 金叉（33 universe）


class TestCoverageAcDelivery(unittest.TestCase):
    """實測情境：AC 2026-11-30 交付只得 EURUSD／USDJPY／XAUUSD。"""

    DELIVERED = ["EURUSD", "USDJPY", "XAUUSD"]

    def test_none_computable(self):
        r = coverage(self.DELIVERED)
        self.assertEqual([c for c in CURRENCIES_9 if r[c]["computable"]], [])

    def test_usd_has_three_of_eight(self):
        """EURUSD、USDJPY、XAUUSD 都計入 USD（XAUUSD 拆 XAU/USD）⇒ 3 有 8。"""
        r = coverage(self.DELIVERED)
        self.assertEqual(r["USD"]["have"], 3)
        self.assertEqual(len(r["USD"]["missing"]), 5)

    def test_eur_has_one_of_eight(self):
        r = coverage(self.DELIVERED)
        self.assertEqual(r["EUR"]["have"], 1)     # EURUSD
        self.assertEqual(len(r["EUR"]["missing"]), 7)

    def test_xau_has_one_of_five(self):
        """33-universe：XAU 需 5（XAUUSD + 4 金叉），有 1（XAUUSD）。"""
        r = coverage(self.DELIVERED)
        self.assertEqual(r["XAU"]["have"], 1)
        self.assertEqual(len(r["XAU"]["missing"]), 4)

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
        self.assertIn("3 / 33", line)

    def test_line_can_report_36_universe_explicitly(self):
        line = summarise_line(coverage(INSTRUMENTS_36), universe=INSTRUMENTS_36)
        self.assertIn("36 / 36", line)


class ParityUniverse33Tests(unittest.TestCase):
    """⚠️ 2026-12-01 01:01 老闆裁決方案 A：**覆蓋閘按 33/33 驗收**。

    OC 2358 已把「engine 貨幣完整性（XAU need 口徑）對齊 33-universe」
    列為另開細單；老闆 01:01 裁決即係開單。

    兩個獨立證據都指出 33 才是真值基準：
      ① 真值 180 格反解 `round_half_up(k/N,2)` 命中 180/180，分母
         USD8/EUR8/JPY8/GBP8/AUD8/CAD7/CHF7/NZD7/XAU5，合計 66 = 33×2
      ② 老闆確認 broker（Alpari）同 Vantage 都冇 XAUCHF/XAUCAD/XAUNZD

    另一項同源缺陷：`_contributors("XAUUSD")` 原本只回 ["XAU"]，但引擎
    `ccy_backtest/core.py` 的 `parse_instrument("XAUUSD")` 回 ("XAU","USD")、
    base/quote 兩邊都累加 ⇒ 真值 USD 分母係 8（7 主對 + XAUUSD），不是 7。
    兩處都要對齊，否則 33 隻齊都報「4 個貨幣不可算」。
    """

    #: 真值反解出來的分母（180/180 命中，見 exchange/from_zcode/20261201_0040）
    TRUTH_DENOMS = {"USD": 8, "EUR": 8, "JPY": 8, "GBP": 8, "AUD": 8,
                    "CAD": 7, "CHF": 7, "NZD": 7, "XAU": 5}

    def test_universe_is_33(self):
        self.assertEqual(len(PARITY_UNIVERSE), 33)

    def test_parity_universe_is_36_minus_three_gold_crosses(self):
        self.assertEqual(sorted(PARITY_UNIVERSE),
                         sorted(set(INSTRUMENTS_36) - {"XAUCHF", "XAUCAD", "XAUNZD"}))

    def test_need_matches_truth_denominators(self):
        """33-universe 下逐貨幣 need 必須等於真值實測分母（180/180 反解結果）。"""
        r = coverage(PARITY_UNIVERSE)
        got = {c: r[c]["need"] for c in CURRENCIES_9}
        self.assertEqual(got, self.TRUTH_DENOMS)

    def test_xauusd_counts_toward_both_xau_and_usd(self):
        """引擎 parse_instrument("XAUUSD") 回 (XAU, USD)，兩邊都累加。"""
        self.assertEqual(sorted(_contributors("XAUUSD")), ["USD", "XAU"])

    def test_33_all_computable(self):
        """33 隻齊 ⇒ 9 / 9 可算（老闆 01:01 的驗收口徑）。"""
        r = coverage(PARITY_UNIVERSE)
        for c in CURRENCIES_9:
            self.assertTrue(r[c]["computable"], "%s 應可算但報不可算：%s" % (c, r[c]["missing"]))
            self.assertEqual(r[c]["missing"], [])

    def test_33_summarise_line_says_can_parity(self):
        line = summarise_line(coverage(PARITY_UNIVERSE))
        self.assertIn("可以對拍", line)
        self.assertIn("9 / 9", line)
        self.assertIn("33 / 33", line)

    def test_33_missing_is_empty(self):
        self.assertEqual(missing_instruments(PARITY_UNIVERSE, universe=PARITY_UNIVERSE), [])

    def test_missing_instruments_defaults_to_36_universe(self):
        """唔傳 universe 時仍然以 36 為準（向後兼容，擋雜檔用途保留）。"""
        self.assertEqual(len(missing_instruments(PARITY_UNIVERSE)), 3)

    def test_ac_delivered_33_is_computable(self):
        """AC 2305 實交的 33 隻名單 ⇒ 9 / 9 可算。"""
        delivered = ["AUDCAD", "AUDCHF", "AUDJPY", "AUDNZD", "AUDUSD",
                     "CADCHF", "CADJPY", "CHFJPY",
                     "EURAUD", "EURCAD", "EURCHF", "EURGBP", "EURJPY", "EURNZD", "EURUSD",
                     "GBPAUD", "GBPCAD", "GBPCHF", "GBPJPY", "GBPNZD", "GBPUSD",
                     "NZDCAD", "NZDCHF", "NZDJPY", "NZDUSD",
                     "USDCAD", "USDCHF", "USDJPY",
                     "XAUAUD", "XAUEUR", "XAUGBP", "XAUJPY", "XAUUSD"]
        self.assertEqual(len(delivered), 33)
        r = coverage(delivered)
        self.assertEqual([c for c in CURRENCIES_9 if not r[c]["computable"]], [])


if __name__ == "__main__":
    unittest.main()
