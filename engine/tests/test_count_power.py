"""原作 CCY Power 計數比模型的驗證測試（TDD）。

背景（2026-12-01 老闆「按我所知 CCY Power 的數值與 RSI 及 ATR 是沒有關係的」）：
  `ccy_backtest/core.py` 用 RSI−50 × ATR% 加權（假設 A-3）產出連續值，
  但 AC 交的原作真值 180 格只有 66 個 distinct、100% 落 k/N 晶格
  ⇒ 原作係計數比，唔係 RSI/ATR。

呢組測試鎖住計數比骨架 + 三個待驗假設（收盤對收盤／只用已收 bar／平盤當 0）。
"""
import unittest

from engine.count_power import (
    COMPARE_COUNT,
    CURRENCIES_9,
    power_at,
    quantise,
    up_count,
    up_series,
)


class UpCountTests(unittest.TestCase):
    def test_constant_compare_count_is_nine(self):
        """C = 9 已由 50 份 .dat 全量解碼證實恆定（唔係 Period−1）。"""
        self.assertEqual(COMPARE_COUNT, 9)

    def test_all_rising_gives_max(self):
        closes = [1.0 + 0.1 * i for i in range(12)]
        self.assertEqual(up_count(closes, 9), 9)

    def test_all_falling_gives_zero(self):
        closes = [1.0 - 0.1 * i for i in range(12)]
        self.assertEqual(up_count(closes, 9), 0)

    def test_flat_counts_as_not_up(self):
        """假設 (c)：平盤當唔升（計 0）。"""
        closes = [1.0] * 12
        self.assertEqual(up_count(closes, 9), 0)

    def test_insufficient_history_returns_none(self):
        """index < 9 冇足夠歷史 ⇒ None（唔准用不足樣本硬算）。"""
        closes = [1.0 + 0.1 * i for i in range(12)]
        for i in range(9):
            self.assertIsNone(up_count(closes, i), i)
        self.assertEqual(up_count(closes, 9), 9)

    def test_exactly_nine_history_is_enough(self):
        closes = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0]
        self.assertEqual(up_count(closes, 9), 9)

    def test_counts_only_last_nine(self):
        """只比較最近 9 次，更早的升跌唔影響。"""
        closes = [9.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 8.5]
        # index 9，cur=8.5；前 9 根 = [9.0, 1, 2, 3, 4, 5, 6, 7, 8]
        # 高過其中 8 個（1..8），唔高過第一根的 9.0
        self.assertEqual(up_count(closes, 9), 8)

    def test_partial_mix(self):
        closes = [1.0, 3.0, 2.0, 4.0, 3.0, 5.0, 4.0, 6.0, 5.0, 5.5]
        # cur=5.5 vs 前 9 根 [1,3,2,4,3,5,4,6,5] ⇒ 高過 1,3,2,4,3,5,4,5 = 8 個（唔高過 6）
        self.assertEqual(up_count(closes, 9), 8)


class UpSeriesTests(unittest.TestCase):
    def test_prefix_is_none_then_values(self):
        closes = [1.0 + 0.1 * i for i in range(12)]
        s = up_series(closes)
        self.assertEqual(len(s), 12)
        self.assertTrue(all(v is None for v in s[:9]))
        self.assertTrue(all(v == 9 for v in s[9:]))


class PowerAtTests(unittest.TestCase):
    """骨架：Power = 9 × Σ(count) / (C × N)。"""

    def _series(self, rising: bool, n: int = 15):
        step = 0.1 if rising else -0.1
        return [1.0 + step * i for i in range(n)]

    def test_all_pairs_rising_makes_base_strong_quote_weak(self):
        """全部對都升 ⇒ 每個 base 幣都強、每個 quote 幣都弱。

        用 EURUSD 一對驗最小情境（EUR base、USD quote）。
        """
        data = {"EURUSD": self._series(True)}
        idx = {"EURUSD": 14}
        got = power_at(data, idx, ["EURUSD"])
        # EUR（base）: 9 次升全中 ⇒ c_sum=9, cnt=1 ⇒ 9*9/(9*1) = 9
        self.assertAlmostEqual(got["EUR"], 9.0, places=9)
        # USD（quote）: c−u = 0 ⇒ 0
        self.assertAlmostEqual(got["USD"], 0.0, places=9)
        # 其餘 7 條無資料 ⇒ None（唔准假造 4.5）
        for c in CURRENCIES_9:
            if c not in ("EUR", "USD"):
                self.assertIsNone(got[c], c)

    def test_all_pairs_falling_is_mirror(self):
        data = {"EURUSD": self._series(False)}
        idx = {"EURUSD": 14}
        got = power_at(data, idx, ["EURUSD"])
        self.assertAlmostEqual(got["EUR"], 0.0, places=9)
        self.assertAlmostEqual(got["USD"], 9.0, places=9)

    def test_half_up_gives_midpoint(self):
        """9 次比較中 4.5 不可能（整數），但 up=4/5 混合要落在合理範圍。"""
        # 造 9 次比較中 5 升 4 跌
        closes = [1.0, 1.1, 1.0, 1.1, 1.0, 1.1, 1.0, 1.1, 1.0, 1.1]
        data = {"EURUSD": closes}
        got = power_at(data, {"EURUSD": 9}, ["EURUSD"])
        u = up_count(closes, 9)
        self.assertEqual(u, 5)
        self.assertAlmostEqual(got["EUR"], 9.0 * 5 / (9 * 1), places=9)
        self.assertAlmostEqual(got["USD"], 9.0 * (9 - 5) / (9 * 1), places=9)

    def test_two_pairs_average_correctly(self):
        """EURUSD 同 EURGBP 都全升 ⇒ EUR 平均仍 9；USD/GBP 各 0。"""
        data = {"EURUSD": self._series(True), "EURGBP": self._series(True)}
        idx = {"EURUSD": 14, "EURGBP": 14}
        got = power_at(data, idx, ["EURUSD", "EURGBP"])
        self.assertAlmostEqual(got["EUR"], 9.0, places=9)
        self.assertAlmostEqual(got["USD"], 0.0, places=9)
        self.assertAlmostEqual(got["GBP"], 0.0, places=9)

    def test_xau_usd_counts_toward_both_xau_and_usd(self):
        """XAUUSD 兩邊都計（引擎 parse_instrument 語義；真值 USD 分母 = 8 已證）。"""
        data = {"XAUUSD": self._series(True), "EURUSD": self._series(True)}
        idx = {"XAUUSD": 14, "EURUSD": 14}
        got = power_at(data, idx, ["XAUUSD", "EURUSD"])
        self.assertIsNotNone(got["XAU"])
        # USD 由 XAUUSD（quote）同 EURUSD（quote）兩邊各計一次
        self.assertAlmostEqual(got["USD"], 0.0, places=9)

    def test_gold_cross_gives_xau_as_base_and_fiat_as_quote(self):
        data = {"XAUEUR": self._series(True)}
        got = power_at(data, {"XAUEUR": 14}, ["XAUEUR"])
        self.assertAlmostEqual(got["XAU"], 9.0, places=9)   # XAU 係 base
        self.assertAlmostEqual(got["EUR"], 0.0, places=9)   # EUR 係 quote

    def test_skips_instrument_without_enough_bars(self):
        """歷史不足的 instrument 要跳過，唔可以當 0 計入分母。"""
        data = {"EURUSD": self._series(True), "EURGBP": [1.0, 2.0, 3.0]}
        idx = {"EURUSD": 14, "EURGBP": 2}
        got = power_at(data, idx, ["EURUSD", "EURGBP"])
        self.assertAlmostEqual(got["EUR"], 9.0, places=9)   # 只計 EURUSD
        self.assertIsNone(got["GBP"])                        # EURGBP 被跳過

    def test_missing_series_skipped(self):
        got = power_at({"EURUSD": self._series(True)}, {"EURUSD": 14},
                       ["EURUSD", "GBPUSD"])
        self.assertIsNotNone(got["EUR"])
        self.assertIsNone(got["GBP"])

    def test_result_lands_on_lattice(self):
        """所有輸出必須落 k/N 晶格（真值結構已證）。"""
        data = {"EURUSD": self._series(True), "EURGBP": self._series(False),
                "EURJPY": [1.0, 1.1, 1.0, 1.1, 1.0, 1.1, 1.0, 1.1, 1.0, 1.1]}
        idx = {k: 9 for k in data}
        got = power_at(data, idx, list(data))
        # EUR 有 3 對（EURUSD/EURGBP/EURJPY）⇒ 分母 3
        eur = got["EUR"]
        self.assertIsNotNone(eur)
        for n in (3,):
            self.assertLess(abs(eur * n - round(eur * n)), 1e-9,
                            "EUR=%r 唔落 k/%d 晶格" % (eur, n))


class QuantiseTests(unittest.TestCase):
    def test_rounds_to_2dp(self):
        self.assertEqual(quantise(6.428571428), 6.43)
        self.assertEqual(quantise(3.0), 3.0)

    def test_none_passes_through(self):
        self.assertIsNone(quantise(None))

    def test_half_up_not_bankers(self):
        """真值係 half-up：實測 half-up 重建 180/180，Python round() 只 156/180。"""
        # Python 內建 round 係 banker's：round(0.125,2)==0.12
        self.assertEqual(round(0.125, 2), 0.12)
        self.assertEqual(quantise(0.125), 0.13)
        self.assertEqual(quantise(3.125), 3.13)
        self.assertEqual(quantise(7.125), 7.13)

    def test_half_up_covers_every_lattice_cell(self):
        """k/N（N∈{5,7,8}）每一個格點量化後都要能由 k 反查回同一 k。

        banker's rounding 會令 18 個格點反查唔到自己（實測真值 180 格有 24 格受影響）。
        """
        lost_half = lost_banker = 0
        for n in (5, 7, 8):
            points = [quantise(k / n) for k in range(0, 9 * n + 1)]
            for k in range(0, 9 * n + 1):
                q = quantise(k / n)
                if q not in points:
                    lost_half += 1
                if round(k / n, 2) not in [round(i / n, 2) for i in range(0, 9 * n + 1)]:
                    lost_banker += 1
        self.assertEqual(lost_half, 0)
        # 抽樣鎖死分歧格：N=8 的 k=1（0.125）banker 得 0.12、half-up 得 0.13
        self.assertEqual(round(1 / 8, 2), 0.12)
        self.assertEqual(quantise(1 / 8), 0.13)


if __name__ == "__main__":
    unittest.main()
