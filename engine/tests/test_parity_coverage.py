"""Parity 原料覆蓋查核測試（TDD）

背景：OC 2026-11-30 01:36 派 H1 parity（死線 18:00）。我實測本機 M1 原料
最新只到 2026-11-19，而真值窗口係 2026-11-26 15:36–17:11（server）
⇒ 零重疊，無法對拍。本工具把呢個結論變成機器可重跑。

關鍵教訓（實測踩過）：
  · `time.mktime` 跟本機時區走 ⇒ 同一份資料在 UTC+8／UTC+0 兩部機算出
    唔同 epoch，覆蓋結論會隨機器漂移。必須用 `calendar.timegm`。
  · 「冇 dump」同「有 dump 但唔覆蓋」係兩種唔同狀態，唔可以合併。
"""
import gzip
import os
import tempfile
import unittest

from engine.parity_coverage import (
    classify,
    dump_bounds,
    parse_stamp,
    read_truth_stamps,
    summarise_line,
)

#: 真值窗口（server GMT+2）2026-11-26 15:36 → 17:11 ＝ UTC 13:36 → 15:11
TRUTH_1336 = 1795700160      # 2026-11-26 13:36:00 UTC
TRUTH_1511 = 1795705860      # 2026-11-26 15:11:00 UTC

#: 本機 M1 實測窗口
M1_FIRST = 1790293980        # 2026-09-24 23:53:00 UTC
M1_LAST = 1795063440         # 2026-11-19 04:44:00 UTC

SYMS = ("EURUSD", "USDJPY", "XAUUSD")


class TestParseStamp(unittest.TestCase):
    def test_server_stamp(self):
        d = parse_stamp("2026.11.26 15:36")
        self.assertEqual((d.year, d.month, d.day, d.hour, d.minute),
                         (2026, 11, 26, 15, 36))

    def test_tolerates_whitespace(self):
        self.assertEqual(parse_stamp("  2026.11.26 15:36 "),
                         parse_stamp("2026.11.26 15:36"))


class TestReadTruthStamps(unittest.TestCase):
    def test_reads_time_column(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "t.csv")
        with open(p, "w", encoding="utf-8", newline="") as fh:
            fh.write("time,tf,EUR\n2026.11.26 15:36,H1,7.13\n2026.11.26 15:41,H1,7.0\n")
        self.assertEqual(read_truth_stamps(p),
                         ["2026.11.26 15:36", "2026.11.26 15:41"])

    def test_missing_file_raises(self):
        with self.assertRaises(FileNotFoundError):
            read_truth_stamps("no/such/file.csv")


class TestClassifyNoOverlap(unittest.TestCase):
    """本機實況：真值 11-26、M1 只到 11-19 ⇒ 必須報 NO_OVERLAP。"""

    def setUp(self):
        self.bounds = {s: (M1_FIRST, M1_LAST) for s in SYMS}

    def test_truth_after_last_m1_is_out_of_range(self):
        r = classify(["2026.11.26 15:36", "2026.11.26 17:11"], self.bounds, SYMS)
        self.assertEqual(r["out_of_m1"], 2)
        self.assertEqual(r["covered"], 0)
        self.assertEqual(r["verdict"], "NO_OVERLAP")

    def test_epoch_uses_timegm_not_local_time(self):
        """`time.mktime` 在 UTC+8 會多算 8 小時，令「範圍外」可能變「範圍內」。
        鎖住正確換算：server 15:36 (GMT+2) → UTC 13:36。"""
        r = classify(["2026.11.26 15:36"], self.bounds, SYMS)
        self.assertEqual(r["stamps"][0]["epoch_utc"], TRUTH_1336)

    def test_summary_line_states_cannot_parity(self):
        r = classify(["2026.11.26 15:36"], self.bounds, SYMS)
        line = summarise_line(r)
        self.assertIn("唔可以對拍", line)
        self.assertIn("1 個真值時點", line)


class TestClassifyCovered(unittest.TestCase):
    def test_full_cover_is_runnable(self):
        bounds = {s: (TRUTH_1336 - 3600, TRUTH_1511 + 3600) for s in SYMS}
        r = classify(["2026.11.26 15:36", "2026.11.26 17:11"], bounds, SYMS)
        self.assertEqual(r["verdict"], "RUNNABLE")
        self.assertEqual(r["covered"], 2)
        self.assertIn("可以對拍", summarise_line(r))

    def test_partial_when_one_symbol_missing(self):
        bounds = {"EURUSD": (TRUTH_1336 - 3600, TRUTH_1511 + 3600),
                  "USDJPY": (TRUTH_1336 - 3600, TRUTH_1511 + 3600)}
        r = classify(["2026.11.26 15:36"], bounds, SYMS)
        self.assertEqual(r["verdict"], "PARTIAL")
        self.assertEqual(r["stamps"][0]["state"], "NO_M1")
        self.assertIn("XAUUSD", r["stamps"][0]["missing_symbols"])

    def test_no_dump_at_all(self):
        r = classify(["2026.11.26 15:36"], {}, SYMS)
        self.assertEqual(r["verdict"], "NO_OVERLAP")
        self.assertIsNone(r["m1_window"])

    def test_stamp_before_window_is_out(self):
        bounds = {s: (M1_FIRST, M1_LAST) for s in SYMS}
        r = classify(["2026.09-01 10:00".replace("-", ".")], bounds, SYMS)
        self.assertEqual(r["out_of_m1"], 1)


class TestDumpBounds(unittest.TestCase):
    def _write(self, d, sym, rows):
        import csv
        p = os.path.join(d, "%s_M1_60d.csv.gz" % sym)
        with gzip.open(p, "wt", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["time", "iso_utc", "open", "high", "low", "close"])
            for e in rows:
                w.writerow([e, "x", 1, 1, 1, 1])

    def test_reads_first_and_last(self):
        d = tempfile.mkdtemp()
        self._write(d, "EURUSD", [100, 200, 300])
        self.assertEqual(dump_bounds(d, ["EURUSD"]), {"EURUSD": (100, 300)})

    def test_missing_symbol_omitted(self):
        d = tempfile.mkdtemp()
        self._write(d, "EURUSD", [100, 200])
        self.assertEqual(dump_bounds(d, ["EURUSD", "XAUUSD"]),
                         {"EURUSD": (100, 200)})

    def test_corrupt_file_omitted(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "EURUSD_M1_60d.csv.gz")
        with open(p, "wb") as fh:
            fh.write(b"not gzip")
        self.assertEqual(dump_bounds(d, ["EURUSD"]), {})


if __name__ == "__main__":
    unittest.main()
