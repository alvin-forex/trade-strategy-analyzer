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
        r = classify(["2026.11.26 15:36", "2026.11.26 17:11"], self.bounds, SYMS, label_offset_hours=2)
        self.assertEqual(r["out_of_m1"], 2)
        self.assertEqual(r["covered"], 0)
        self.assertEqual(r["verdict"], "NO_OVERLAP")

    def test_epoch_uses_timegm_not_local_time(self):
        """`time.mktime` 在 UTC+8 會多算 8 小時，令「範圍外」可能變「範圍內」。
        鎖住正確換算：server 15:36 (GMT+2) → UTC 13:36。"""
        r = classify(["2026.11.26 15:36"], self.bounds, SYMS, label_offset_hours=2)
        self.assertEqual(r["stamps"][0]["epoch_utc"], TRUTH_1336)

    def test_summary_line_states_cannot_parity(self):
        r = classify(["2026.11.26 15:36"], self.bounds, SYMS, label_offset_hours=2)
        line = summarise_line(r)
        self.assertIn("唔可以對拍", line)
        self.assertIn("1 個真值時點", line)


class TestClassifyCovered(unittest.TestCase):
    def test_full_cover_is_runnable(self):
        bounds = {s: (TRUTH_1336 - 3600, TRUTH_1511 + 3600) for s in SYMS}
        r = classify(["2026.11.26 15:36", "2026.11.26 17:11"], bounds, SYMS, label_offset_hours=2)
        self.assertEqual(r["verdict"], "RUNNABLE")
        self.assertEqual(r["covered"], 2)
        self.assertIn("可以對拍", summarise_line(r))

    def test_partial_when_one_symbol_missing(self):
        bounds = {"EURUSD": (TRUTH_1336 - 3600, TRUTH_1511 + 3600),
                  "USDJPY": (TRUTH_1336 - 3600, TRUTH_1511 + 3600)}
        r = classify(["2026.11.26 15:36"], bounds, SYMS, label_offset_hours=2)
        self.assertEqual(r["verdict"], "PARTIAL")
        self.assertEqual(r["stamps"][0]["state"], "NO_M1")
        self.assertIn("XAUUSD", r["stamps"][0]["missing_symbols"])

    def test_no_dump_at_all(self):
        r = classify(["2026.11.26 15:36"], {}, SYMS, label_offset_hours=2)
        self.assertEqual(r["verdict"], "NO_OVERLAP")
        self.assertIsNone(r["m1_window"])

    def test_stamp_before_window_is_out(self):
        bounds = {s: (M1_FIRST, M1_LAST) for s in SYMS}
        r = classify(["2026.09-01 10:00".replace("-", ".")], bounds, SYMS, label_offset_hours=2)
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


class TestClassifyMidWindowHole(unittest.TestCase):
    """bounds 覆蓋但 target 桶內冇真 bar ⇒ 唔可以判 COVERED／RUNNABLE。

    `dump_bounds_labels` 刻意取跨檔聯集，所以「首尾範圍」可以包住一大段
    完全冇 bar 的空白。只靠 bounds 判覆蓋 ⇒ 舊碼判 RUNNABLE ⇒
    `fold_closes` 逐時點拋 FoldError ⇒ `hits 0/0` 假綠。
    """

    def setUp(self):
        # dump label = 真UTC − 4 ⇒ 真UTC 21:00 = label 17:00
        self.bounds = {s: (TRUTH_1336 - 86400 * 5, TRUTH_1511 + 86400 * 5)
                       for s in SYMS}

    def _epochs(self, labels):
        import calendar
        import datetime as _dt
        return sorted(
            calendar.timegm(_dt.datetime.strptime(x, "%Y-%m-%d %H:%M").timetuple())
            - (-4) * 3600 for x in labels)

    def test_hole_in_middle_is_no_bars_not_runnable(self):
        # target 真UTC 13:36 ⇒ dump label 09:36；桶 09:00–09:36 冇 bar
        bars = {s: self._epochs(["2026-11-26 07:00", "2026-11-26 08:00",
                                 "2026-11-26 15:00"]) for s in SYMS}
        r = classify(["2026.11.26 15:36"], self.bounds, SYMS,
                     label_offset_hours=2, bar_epochs=bars,
                     bar_width_seconds=3600)
        self.assertEqual(r["verdict"], "NO_BARS_AT_TARGET")
        self.assertEqual(r["no_bars"], 1)
        self.assertTrue(all(r["stamps"][0]["no_bar_symbols"]))
        self.assertIn("空白段", summarise_line(r))

    def test_bar_inside_target_bucket_is_covered(self):
        bars = {s: self._epochs(["2026-11-26 09:36"]) for s in SYMS}
        r = classify(["2026.11.26 15:36"], self.bounds, SYMS,
                     label_offset_hours=2, bar_epochs=bars,
                     bar_width_seconds=3600)
        self.assertEqual(r["verdict"], "RUNNABLE")

    def test_bar_before_bucket_does_not_count(self):
        """桶前一格的 bar 唔可以用——`fold_closes` 亦拒絕代替上一個桶。"""
        bars = {s: self._epochs(["2026-11-26 08:59"]) for s in SYMS}
        r = classify(["2026.11.26 15:36"], self.bounds, SYMS,
                     label_offset_hours=2, bar_epochs=bars,
                     bar_width_seconds=3600)
        self.assertEqual(r["verdict"], "NO_BARS_AT_TARGET")

    def test_bounds_only_mode_kept_for_backward_compat(self):
        """唔傳 bar_epochs 時退化為舊行為（只作粗略預檢）。"""
        r = classify(["2026.11.26 15:36"], self.bounds, SYMS, label_offset_hours=2)
        self.assertEqual(r["verdict"], "RUNNABLE")
        self.assertEqual(r["no_bars"], 0)


if __name__ == "__main__":
    unittest.main()


class TestNoHardcodedOffset(unittest.TestCase):
    """OC 2026-11-30 19:40 新規：禁硬編碼 offset、禁信欄名。

    背景：dump 時間欄語義隨批次變（11-24 批 +2/+2、11-30 批 −4/−6），
    所以任何切窗／對時必須先跑 `engine.m1_clock` 偵測框架。

    我呢個模組原本有 `DEFAULT_SERVER_OFFSET_HOURS = 2` 硬編碼——正是新規要禁的東西。
    """

    def test_no_module_level_default_offset_constant(self):
        """模組唔准再有預設 offset 常數（會令人靜靜雞用錯框架）。"""
        import engine.parity_coverage as pc
        self.assertFalse(
            hasattr(pc, "DEFAULT_SERVER_OFFSET_HOURS"),
            "parity_coverage 仍有 DEFAULT_SERVER_OFFSET_HOURS 硬編碼——應由 m1_clock 偵測後傳入")

    def test_classify_requires_explicit_offset(self):
        """`classify` 唔准有預設 offset——必須由呼叫端從 m1_clock 得來。"""
        import inspect
        from engine.parity_coverage import classify
        params = inspect.signature(classify).parameters
        self.assertIn("label_offset_hours", params)
        self.assertIs(
            params["label_offset_hours"].default, inspect.Parameter.empty,
            "label_offset_hours 唔可以有預設值（硬編碼 offset 會用錯框架）")

    def test_offset_is_applied_exactly(self):
        """offset 必須真係用嚟換算：同一真值時點在不同 offset 下結論要唔同。"""
        from engine.parity_coverage import classify
        # 只覆蓋 UTC 13:36 前後 30 分鐘
        bounds = {s: (TRUTH_1336 - 1800, TRUTH_1336 + 1800) for s in SYMS}
        # 真值 server 15:36 = UTC 13:36 ⇒ offset +2 命中
        hit = classify(["2026.11.26 15:36"], bounds, SYMS, label_offset_hours=2)
        self.assertEqual(hit["covered"], 1)
        # offset −4 ⇒ 當成 UTC 19:36，落在窗口外
        miss = classify(["2026.11.26 15:36"], bounds, SYMS, label_offset_hours=-4)
        self.assertEqual(miss["out_of_m1"], 1)

    def test_helper_detects_offset_from_dump_dir(self):
        """提供 helper：由 dump 目錄自動偵測 label offset，唔使人手寫。"""
        import csv
        import datetime as _dt
        import gzip as _gz
        from engine.parity_coverage import detect_label_offset_from_dump

        d = tempfile.mkdtemp()
        # 造合成 dump：label = 真UTC − 4；維護缺口落喺真UTC 22:00
        base = _dt.datetime(2026, 11, 16, 0, 0)
        rows = []
        for m in range(5 * 24 * 60):
            real = base + _dt.timedelta(minutes=m)
            if 22 * 60 <= real.hour * 60 + real.minute < 22 * 60 + 21:
                continue
            label = real - _dt.timedelta(hours=4)
            epoch = int((real - _dt.timedelta(hours=6) - _dt.datetime(1970, 1, 1)).total_seconds())
            rows.append((epoch, label.strftime("%Y-%m-%d %H:%M")))
        p = os.path.join(d, "EURUSD_M1_60d.csv.gz")
        with _gz.open(p, "wt", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["time", "iso_utc", "open", "high", "low", "close"])
            for e, lab in rows:
                w.writerow([e, lab, 1, 1, 1, 1])
        self.assertEqual(detect_label_offset_from_dump(d), -4)

    def test_helper_raises_when_no_dump(self):
        from engine.parity_coverage import detect_label_offset_from_dump
        with self.assertRaises(FileNotFoundError):
            detect_label_offset_from_dump(tempfile.mkdtemp())
