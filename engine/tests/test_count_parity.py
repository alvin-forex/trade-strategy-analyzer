"""`engine/count_parity.py` 的測試——鎖住「口徑全部由參數明示」同折疊語義。"""
import datetime as dt
import tempfile
import os
import unittest

from engine.count_parity import (
    FoldError,
    TF_MINUTES,
    _epoch_close,
    _parse_truth_epoch,
    evaluate,
    fold_closes,
    read_truth,
    summarise,
)


def _iso(y, mo, d, h, mi):
    return int(dt.datetime(y, mo, d, h, mi, tzinfo=dt.timezone.utc).timestamp())


class EpochCloseTests(unittest.TestCase):
    def test_five_column_row(self):
        """`load_m1_dir` 出的是 (epoch, o, h, l, c)——必須取最後一格。"""
        self.assertEqual(_epoch_close((100, 1.0, 2.0, 0.5, 1.5)), (100, 1.5))

    def test_two_column_row(self):
        self.assertEqual(_epoch_close((100, 1.5)), (100, 1.5))


class FoldClosesTests(unittest.TestCase):
    def test_hour_bucket_takes_last_m1(self):
        series = [(_iso(2026, 11, 26, 12, m), 1.0 + m / 100.0) for m in range(60)]
        got = fold_closes(series, "H1", _iso(2026, 11, 26, 12, 59))
        self.assertEqual(len(got), 1)
        self.assertAlmostEqual(got[-1], 1.59, places=9)

    def test_forming_keeps_partial_bucket(self):
        """target 12:25 ⇒ 最後一桶只到 12:25，close = 12:25 的價（forming bar）。"""
        series = [(_iso(2026, 11, 26, 12, m), 1.0 + m / 100.0) for m in range(30)]
        got = fold_closes(series, "H1", _iso(2026, 11, 26, 12, 25), include_forming=True)
        self.assertAlmostEqual(got[-1], 1.25, places=9)

    def test_closed_only_drops_partial_bucket(self):
        series = [(_iso(2026, 11, 26, 12, m), 1.0 + m / 100.0) for m in range(30)]
        # 12:25 那桶未收 ⇒ closed_only 冇任何完整桶 ⇒ 明確報錯，唔准靜靜回 []
        with self.assertRaises(FoldError):
            fold_closes(series, "H1", _iso(2026, 11, 26, 12, 25), include_forming=False)

    def test_closed_only_keeps_last_complete_bucket(self):
        series = ([(_iso(2026, 11, 26, 11, m), 2.0) for m in range(60)]
                  + [(_iso(2026, 11, 26, 12, m), 3.0) for m in range(30)])
        got = fold_closes(series, "H1", _iso(2026, 11, 26, 12, 25), include_forming=False)
        self.assertEqual(len(got), 1)
        self.assertAlmostEqual(got[-1], 2.0, places=9)

    def test_bars_after_target_are_ignored(self):
        series = [(_iso(2026, 11, 26, 12, m), 1.0 if m < 10 else 99.0) for m in range(60)]
        got = fold_closes(series, "H1", _iso(2026, 11, 26, 12, 9))
        self.assertAlmostEqual(got[-1], 1.0, places=9)

    def test_unknown_timeframe_raises(self):
        with self.assertRaises(FoldError):
            fold_closes([(_iso(2026, 11, 26, 12, 0), 1.0)], "W1", _iso(2026, 11, 26, 12, 0))

    def test_empty_series_raises(self):
        with self.assertRaises(FoldError):
            fold_closes([], "H1", _iso(2026, 11, 26, 12, 0))

    def test_all_timeframes_known(self):
        self.assertEqual(TF_MINUTES["H1"], 60)
        self.assertEqual(TF_MINUTES["D1"], 1440)


class TruthEpochTests(unittest.TestCase):
    def test_server_plus_two_maps_to_utc(self):
        """真值 15:36 是 server 時間（MT4 冬令 +2）⇒ 真 UTC 13:36。"""
        self.assertEqual(_parse_truth_epoch("2026.11.26 15:36", 2),
                         _iso(2026, 11, 26, 13, 36))

    def test_zero_offset_is_identity(self):
        self.assertEqual(_parse_truth_epoch("2026.11.26 15:36", 0),
                         _iso(2026, 11, 26, 15, 36))


class ReadTruthTests(unittest.TestCase):
    def test_reads_time_and_currencies(self):
        body = ("time,tf,AUD,CAD,CHF,EUR,GBP,JPY,NZD,USD,XAU\n"
                "2026.11.26 15:36,H1,4.38,2.43,3.0,7.13,5.75,3.75,3.86,5.5,4.0\n")
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.csv")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(body)
            rows = read_truth(p)
        self.assertEqual(len(rows), 1)
        label, values = rows[0]
        self.assertEqual(label, "2026.11.26 15:36")
        self.assertAlmostEqual(values["EUR"], 7.13)
        self.assertAlmostEqual(values["USD"], 5.5)

    def test_blank_currency_skipped(self):
        body = "time,tf,AUD,USD\n2026.11.26 15:36,H1,4.38,\n"
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.csv")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(body)
            values = read_truth(p)[0][1]
        self.assertIn("AUD", values)
        self.assertNotIn("USD", values)


class EvaluateTests(unittest.TestCase):
    def _m1(self, rising: bool, minutes: int = 1200):
        """由 11-26 00:00 UTC 起每分鐘一根；預設 20 小時（夠 10 根 H1）。"""
        step = 0.0001 if rising else -0.0001
        base = _iso(2026, 11, 26, 0, 0)
        return [(base + 60 * i, 1.0 + step * i) for i in range(minutes)]

    def test_perfect_match_scores_full_hits(self):
        """單一 instrument、真值等於模型值 ⇒ 全中。"""
        m1 = {"EURUSD": self._m1(True)}
        truth = [("2026.11.26 12:00", {"EUR": 9.0, "USD": 0.0})]   # server+2 ⇒ UTC 10:00
        res = evaluate(m1, truth, ["EURUSD"], truth_offset_hours=2)
        self.assertEqual(res["total"], 2)
        self.assertEqual(res["hits"], 2)
        self.assertAlmostEqual(res["mean_gap"], 0.0, places=9)

    def test_gap_reported_per_currency(self):
        m1 = {"EURUSD": self._m1(True)}
        truth = [("2026.11.26 12:00", {"EUR": 5.0, "USD": 0.0})]
        res = evaluate(m1, truth, ["EURUSD"], truth_offset_hours=2)
        self.assertEqual(res["total"], 2)
        self.assertEqual(res["hits"], 1)
        self.assertAlmostEqual(res["mean_gap"], 2.0, places=9)

    def test_insufficient_history_yields_no_cells(self):
        """只有 5 根 H1 ⇒ up_count 回 None ⇒ 唔計入 total（唔准當 0）。"""
        m1 = {"EURUSD": self._m1(True, minutes=300)}      # 00:00–04:59 ⇒ 5 桶
        truth = [("2026.11.26 12:00", {"EUR": 9.0, "USD": 0.0})]
        res = evaluate(m1, truth, ["EURUSD"], truth_offset_hours=2)
        self.assertEqual(res["total"], 0)
        self.assertEqual(res["hits"], 0)

    def test_closed_only_uses_one_fewer_bar(self):
        """forming 含 target 桶、closed 唔含 ⇒ 兩邊 H1 根數差 1。"""
        series = self._m1(True)
        target = _iso(2026, 11, 26, 10, 0)
        forming = fold_closes(series, "H1", target, include_forming=True)
        closed = fold_closes(series, "H1", target, include_forming=False)
        self.assertEqual(len(forming) - len(closed), 1)

    def test_truth_offset_shifts_target_into_or_out_of_coverage(self):
        """同一句真值時間，offset 唔同 ⇒ target 可以落出資料範圍（唔可以當預設）。"""
        m1 = {"EURUSD": self._m1(True, minutes=1200)}      # 至 UTC 19:59
        # 22:00 − 2h = UTC 20:00 ⇒ 桶內零根 M1 ⇒ FoldError ⇒ 唔計格
        outside = evaluate(m1, [("2026.11.26 22:00", {"EUR": 9.0})], ["EURUSD"], 2)
        # 22:00 − 12h = UTC 10:00 ⇒ 桶內有 M1 且足夠 10 根歷史 ⇒ 可算
        inside = evaluate(m1, [("2026.11.26 22:00", {"EUR": 9.0})], ["EURUSD"], 12)
        self.assertEqual(outside["total"], 0)
        self.assertEqual(inside["total"], 1)


class SummariseTests(unittest.TestCase):
    def test_declares_every_parameter(self):
        res = {"hits": 1, "total": 9, "mean_gap": 0.6311, "corr": 0.9, "slope": 1.2}
        line = summarise(res, -4, None, "H1", 9, True)
        for token in ("c=9", "tf=H1", "mode=forming", "epoch_offset=-4"):
            self.assertIn(token, line)
        self.assertIn("1/9", line)
        self.assertIn("0.6311", line)

    def test_closed_mode_label(self):
        res = {"hits": 0, "total": 0, "mean_gap": float("nan"),
               "corr": float("nan"), "slope": float("nan")}
        self.assertIn("mode=closed", summarise(res, 0, None, "H1", 9, False))


if __name__ == "__main__":
    unittest.main()
