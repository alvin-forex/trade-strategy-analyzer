"""`engine/route_b_probe.py` 的測試——鎖住指紋量測與間隔語義。"""
import datetime as dt
import gzip
import json
import os
import tempfile
import unittest

from engine.route_b_probe import (
    DENOMINATOR,
    ProbeError,
    _interior,
    acf1,
    clone_power_at,
    contiguous_run,
    covariance,
    fingerprint,
    k_effective,
    load_m1_60d,
    load_truth_timeline,
    pair_series,
    required_correlation,
    required_covariance,
    sd,
    sd_of_universe,
    sweep_universe,
    up_count_spaced,
    up_series_spaced,
    variance,
)


def _ts(h, m=0, d=17):
    return dt.datetime(2026, 11, d, h, m, tzinfo=dt.timezone.utc)


class StatsTests(unittest.TestCase):
    def test_sd_constant_is_zero(self):
        self.assertAlmostEqual(sd([5.0, 5.0, 5.0]), 0.0)

    def test_sd_known_value(self):
        self.assertAlmostEqual(sd([1.0, 3.0]), 1.0, places=9)

    def test_acf1_monotone_series_is_high(self):
        self.assertGreater(acf1([1.0, 2.0, 3.0, 4.0, 5.0]), 0.9)

    def test_acf1_alternating_is_negative(self):
        self.assertLess(acf1([1.0, 2.0, 1.0, 2.0, 1.0, 2.0]), 0)

    def test_acf1_needs_three_points(self):
        self.assertTrue(acf1([1.0, 2.0]) != acf1([1.0, 2.0]))  # nan != nan

    def test_fingerprint_keys(self):
        fp = fingerprint([1.0, 2.0, 4.0])
        self.assertEqual(set(fp), {"sd", "acf1", "sd_diff"})


class UpCountSpacedTests(unittest.TestCase):
    def _rising(self, n=40):
        return [1.0 + 0.01 * i for i in range(n)]

    def test_spacing_one_is_classic(self):
        closes = self._rising()
        self.assertEqual(up_count_spaced(closes, 9, 1), 9)

    def test_spacing_three_needs_more_history(self):
        closes = self._rising(40)
        # index 26 有 9*3=27 根歷史 ⇒ 唔夠
        self.assertIsNone(up_count_spaced(closes, 26, 3))
        self.assertEqual(up_count_spaced(closes, 27, 3), 9)

    def test_spacing_zero_is_invalid(self):
        self.assertIsNone(up_count_spaced(self._rising(), 30, 0))

    def test_negative_spacing_is_invalid(self):
        self.assertIsNone(up_count_spaced(self._rising(), 30, -1))

    def test_falling_series_gives_zero(self):
        closes = [10.0 - 0.01 * i for i in range(40)]
        self.assertEqual(up_count_spaced(closes, 30, 3), 0)

    def test_series_prefix_is_none(self):
        s = up_series_spaced(self._rising(40), 3)
        self.assertTrue(all(v is None for v in s[:27]))
        self.assertTrue(all(v == 9 for v in s[27:]))


class LoadTests(unittest.TestCase):
    def _write_gz(self, d, name, rows):
        path = os.path.join(d, name)
        with gzip.open(path, "wt", encoding="utf-8", newline="") as fh:
            fh.write("time,iso_utc,open,high,low,close\n")
            for r in rows:
                fh.write(r + "\n")
        return path

    def test_iso_utc_is_true_utc_minus_four(self):
        """iso_utc 2026-11-26 08:00 ⇒ 真 UTC 12:00 ⇒ 桶 = 12:00。"""
        with tempfile.TemporaryDirectory() as d:
            p = self._write_gz(d, "EURUSD_M1_60d.csv.gz",
                               ["1795000000,2026-11-26 08:00,1,1,1,1.5",
                                "1795000060,2026-11-26 08:01,1,1,1,1.6"])
            buckets = load_m1_60d(p)
        epoch = int(dt.datetime(2026, 11, 26, 12, tzinfo=dt.timezone.utc).timestamp())
        self.assertIn(epoch, buckets)
        self.assertAlmostEqual(buckets[epoch], 1.6)   # 桶內最後一根

    def test_last_bar_in_bucket_wins(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._write_gz(d, "X.csv.gz",
                               ["0,2026-11-26 08:00,1,1,1,1.1",
                                "0,2026-11-26 08:59,1,1,1,1.9"])
            buckets = load_m1_60d(p)
        self.assertEqual(len(buckets), 1)
        self.assertAlmostEqual(list(buckets.values())[0], 1.9)

    def test_empty_file_raises(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._write_gz(d, "E.csv.gz", [])
            with self.assertRaises(ProbeError):
                load_m1_60d(p)

    def test_truth_timeline_epochs(self):
        blob = {"timeline": {"H1": [
            {"timestamp": "2026.11.26 15:36", "currencies": {"USD": 5.5}},
            {"timestamp": "2026.11.26 14:36", "currencies": {"USD": 4.0}},
        ]}}
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.json")
            with open(p, "w", encoding="utf-8") as fh:
                json.dump(blob, fh)
            rows = load_truth_timeline(p)
        self.assertEqual(len(rows), 2)
        # 排序後第一個應係 14:36（server）⇒ 真 UTC 12:36（當日 11-26）
        want = int(dt.datetime(2026, 11, 26, 12, 36, tzinfo=dt.timezone.utc).timestamp())
        self.assertEqual(rows[0][0], want - want % 3600)
        self.assertEqual(rows[0][1]["USD"], 4.0)

    def test_missing_tf_raises(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.json")
            with open(p, "w", encoding="utf-8") as fh:
                json.dump({"timeline": {}}, fh)
            with self.assertRaises(ProbeError):
                load_truth_timeline(p)


class ClonePowerTests(unittest.TestCase):
    def _buckets(self, rising=True, n=60):
        base = int(_ts(0).timestamp())
        step = 0.01 if rising else -0.01
        return {"EURUSD": {base + 3600 * i: 1.0 + step * i for i in range(n)}}

    def test_base_and_quote_are_mirrored(self):
        buckets = self._buckets(True)
        epoch = int(_ts(0).timestamp()) + 3600 * 40
        got = clone_power_at(buckets, epoch,
                             {"EUR": (("EURUSD", "b"),), "USD": (("EURUSD", "q"),)})
        self.assertAlmostEqual(got["EUR"], 9.0)   # base 全升
        self.assertAlmostEqual(got["USD"], 0.0)   # quote 全跌

    def test_missing_epoch_returns_none(self):
        buckets = self._buckets(True)      # 60 根，最尾 = 當日 59:00 = 翌日 11:00 UTC
        last = max(buckets["EURUSD"])
        got = clone_power_at(buckets, last + 3600, {"EUR": (("EURUSD", "b"),)})
        self.assertIsNone(got)

    def test_insufficient_history_returns_none(self):
        buckets = self._buckets(True)
        early = int(_ts(0).timestamp()) + 3600 * 5
        got = clone_power_at(buckets, early, {"EUR": (("EURUSD", "b"),)})
        self.assertIsNone(got)

    def test_multi_pair_average(self):
        base = int(_ts(0).timestamp())
        buckets = {
            "EURUSD": {base + 3600 * i: 1.0 + 0.01 * i for i in range(60)},
            "EURGBP": {base + 3600 * i: 1.0 - 0.01 * i for i in range(60)},
        }
        epoch = base + 3600 * 40
        got = clone_power_at(buckets, epoch, {"EUR": (("EURUSD", "b"), ("EURGBP", "b"))})
        # 一條全升 9、一條全跌 0 ⇒ 平均 4.5
        self.assertAlmostEqual(got["EUR"], 4.5)

    def test_larger_spacing_smooths(self):
        """S 越大，Δu 的 sd 應該越細（平滑效果）。"""
        base = int(_ts(0).timestamp())
        # 造鋸齒序列，令 S=1 時 u 跳得厲害
        closes = [1.0 + (0.01 if i % 2 else -0.01) * (i % 7) for i in range(300)]
        buckets = {"EURUSD": {base + 3600 * i: c for i, c in enumerate(closes)}}
        contrib = {"EUR": (("EURUSD", "b"),)}
        for spacing in (1, 3):
            pass
        sds = {}
        for spacing in (1, 3, 6):
            vals = []
            for i in range(len(closes)):
                epoch = base + 3600 * i
                got = clone_power_at(buckets, epoch, contrib, spacing=spacing)
                if got:
                    vals.append(got["EUR"])
            sds[spacing] = fingerprint(vals)["sd_diff"]
        self.assertGreater(sds[1], sds[6], "S=6 應比 S=1 平滑")


class DenominatorTests(unittest.TestCase):
    def test_matches_oc_lattice_ruling(self):
        self.assertEqual(DENOMINATOR["USD"], 8)
        self.assertEqual(DENOMINATOR["CAD"], 7)
        self.assertEqual(DENOMINATOR["XAU"], 5)
        self.assertEqual(sum(DENOMINATOR.values()), 66)   # = 33 × 2


class VarianceDecompositionTests(unittest.TestCase):
    """`sd_of_universe` / `k_effective` —— 宇宙大小校正的核心算式。"""

    def test_independent_pairs_reduce_to_sqrt_k(self):
        """cov=0 時必須退化為 sqrt(var/k)，否則同舊做法唔一致。"""
        self.assertAlmostEqual(sd_of_universe(4, 9.0, 0.0), 1.5)

    def test_positive_covariance_inflates(self):
        """pair 之間正相關 ⇒ sd 大過獨立假設。"""
        self.assertGreater(sd_of_universe(4, 1.0, 0.5), sd_of_universe(4, 1.0, 0.0))

    def test_perfect_correlation_gives_no_reduction(self):
        """cov=var（完全相關）⇒ 平均後 sd 不變（加再多 pair 都冇用）。"""
        self.assertAlmostEqual(sd_of_universe(8, 2.0, 2.0), 2.0 ** 0.5)

    def test_negative_variance_is_clamped(self):
        """極端負 cov 令括號變負 ⇒ 回 0，唔准 raise 或回 nan。"""
        self.assertEqual(sd_of_universe(8, 1.0, -1.0), 0.0)

    def test_k_one_returns_sqrt_var(self):
        self.assertAlmostEqual(sd_of_universe(1, 4.0, 0.0), 2.0)

    def test_k_effective_inverts_sd_of_universe(self):
        """反解一致性：sd_of_universe(k_eff) 要回到 target。"""
        var, cov, k = 10.0, -1.0, 8
        target = sd_of_universe(k, var, cov)
        self.assertAlmostEqual(k_effective(var, cov, target), k, places=6)

    def test_k_effective_smaller_than_k_when_clone_jumps_more(self):
        """clone 比 truth 跳得多 ⇒ 反解出 k_eff < k（需要更多 pair 才壓得住）。"""
        var, cov = 11.0, 0.2
        truth_sd = sd_of_universe(8, var, cov) * 1.3
        self.assertLess(k_effective(var, cov, truth_sd), 8)

    def test_variance_and_covariance_basic(self):
        self.assertAlmostEqual(variance([1.0, 3.0]), 1.0)
        self.assertAlmostEqual(covariance([1.0, 2.0], [1.0, 2.0]), 0.25)

    def test_required_covariance_inverts_sd_of_universe(self):
        """反解一致性：拿 sd_of_universe 的輸出反推 cov，要回到原 cov。"""
        var, k = 10.0, 8
        target = sd_of_universe(k, var, 1.8)
        self.assertAlmostEqual(required_covariance(var, target, k), 1.8, places=9)

    def test_required_covariance_negative_when_truth_smoother(self):
        """cov 越大平均後 sd 越大；所以要更平滑（sd 細過獨立基準）需要**負** cov。"""
        var, k = 10.0, 8
        independent = sd_of_universe(k, var, 0.0)
        self.assertLess(required_covariance(var, independent * 0.8, k), 0)
        self.assertAlmostEqual(required_covariance(var, independent, k), 0.0, places=9)

    def test_required_covariance_needs_two_pairs(self):
        with self.assertRaises(ProbeError):
            required_covariance(1.0, 1.0, 1)

    def test_required_correlation_is_cov_over_var(self):
        self.assertAlmostEqual(required_correlation(4.0, sd_of_universe(8, 4.0, 0.4), 8),
                               0.1, places=9)


class PairSeriesTests(unittest.TestCase):
    def _buckets(self, closes):
        base = int(_ts(0).timestamp())
        return {"EURUSD": {base + 3600 * i: c for i, c in enumerate(closes)}}

    def test_quote_role_is_mirrored_and_none_before_history(self):
        closes = [1.0 + 0.01 * i for i in range(40)]
        buckets = self._buckets(closes)
        epochs = sorted(buckets["EURUSD"])
        got = pair_series(buckets, "EURUSD", "q", 1, epochs)
        self.assertIsNone(got[0])                 # 歷史不足
        self.assertEqual(got[9], 9 - 9)           # 全升的 quote ⇒ 0
        self.assertAlmostEqual(got[39], 0.0)

    def test_missing_epoch_yields_none(self):
        buckets = self._buckets([1.0] * 40)
        got = pair_series(buckets, "EURUSD", "b", 1, [int(_ts(0).timestamp()) + 10 ** 6])
        self.assertEqual(got, [None])


class SweepUniverseTests(unittest.TestCase):
    def _setup(self, n=200):
        base = int(_ts(0).timestamp())
        # 三條走勢不同但同期 ⇒ 有可用樣本
        closes = {
            "EURUSD": [1.0 + 0.01 * (i % 11) + 0.001 * i for i in range(n)],
            "USDJPY": [150.0 - 0.02 * (i % 7) + 0.003 * i for i in range(n)],
            "XAUUSD": [2000.0 + 0.5 * (i % 13) for i in range(n)],
        }
        buckets = {k: {base + 3600 * i: v for i, v in enumerate(vs)}
                   for k, vs in closes.items()}
        truth = [(base + 3600 * i, {"USD": 5.0}) for i in range(40, 120, 4)]
        return buckets, truth

    def test_returns_one_row_per_spacing(self):
        buckets, truth = self._setup()
        contrib = (("EURUSD", "q"), ("USDJPY", "b"), ("XAUUSD", "q"))
        rows = sweep_universe(buckets, truth, "USD", contrib, 8, (1, 3))
        self.assertEqual([r["spacing"] for r in rows], [1, 3])
        self.assertTrue(all("sd_at_k" in r and "k_eff" in r for r in rows))

    def test_cov_known_false_when_single_pair(self):
        """單條 pair 無法量 cov ⇒ 必須標記，唔准靜靜當 0。"""
        buckets, truth = self._setup()
        rows = sweep_universe(buckets, truth, "USD", (("EURUSD", "b"),), 8, (1,))
        self.assertFalse(rows[0]["cov_known"])
        self.assertEqual(rows[0]["cov"], 0.0)

    def test_cov_known_true_with_two_pairs(self):
        buckets, truth = self._setup()
        contrib = (("EURUSD", "b"), ("USDJPY", "q"))
        rows = sweep_universe(buckets, truth, "USD", contrib, 8, (1,))
        self.assertTrue(rows[0]["cov_known"])

    def test_insufficient_samples_gives_nan_not_crash(self):
        buckets, truth = self._setup(n=20)      # 20 根 ⇒ spacing 3 要 27 根歷史 ⇒ 全 None
        contrib = (("EURUSD", "b"), ("USDJPY", "q"))
        rows = sweep_universe(buckets, truth, "USD", contrib, 8, (3,))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["n"], 0)
        self.assertNotEqual(rows[0]["var"], rows[0]["var"])   # nan


class ContiguousRunTests(unittest.TestCase):
    """truth timeline 的取樣間隔唔齊 ⇒ 量指紋前必須切斷點。

    實測 `timeline.json`：H1 的 409 個相鄰間隔分佈
    `{60: 218, 61: 111, 56: 29, 62: 7, 57: 6, 55: 4, …}`
    （面板快照按實際時鐘觸發，會漂移）。所以「Δ」有時跨 >60 分鐘、
    亦有同一個 H1 桶被取兩次（Δ=0）。
    """

    def _tl(self, offsets_h):
        base = int(_ts(0).timestamp())
        return [(base + 3600 * h, {"USD": float(h)}) for h in offsets_h]

    def test_interior_requires_both_neighbours_one_hour(self):
        base = int(_ts(0).timestamp())
        eps = [0, 3600, 3600 * 2, 3600 * 5, 3600 * 6]
        at = [base + e for e in eps]
        self.assertFalse(_interior(at[0], at))          # 頭：冇前鄰
        self.assertTrue(_interior(at[1], at))           # 中間且前後各 1h
        self.assertFalse(_interior(at[2], at))          # 下一個隔 3h
        self.assertFalse(_interior(at[3], at))          # 同上（前鄰隔 3h）
        self.assertFalse(_interior(at[4], at))          # 尾：冇後鄰

    def test_contiguous_run_drops_gap_neighbours(self):
        """1,2,3 連續；4 缺席；5,6,7 連續 ⇒ 兩段各自只保留中間點。"""
        rows = contiguous_run(self._tl([0, 1, 2, 2 + 3, 2 + 4, 2 + 5]), 3600)
        self.assertEqual([r[1]["USD"] for r in rows], [1.0, 6.0])

    def test_duplicate_epoch_breaks_run(self):
        """重複時戳（Δ=0）與其鄰居一齊被丟；只有再下一個（前後都 1h）留住。"""
        rows = contiguous_run(self._tl([0, 1, 1, 2, 3]), 3600)
        self.assertEqual([r[1]["USD"] for r in rows], [2.0])

    def test_too_short_returns_empty(self):
        self.assertEqual(contiguous_run(self._tl([0, 1]), 3600), [])


if __name__ == "__main__":
    unittest.main()
