"""Tests for the #37 clone-panel generator (RED-first, TDD).

Review-driven cases: server/UTC offset, forming bar cut at the truth minute,
minute-level anti-fabrication guard, partial labelling, precision, and the
series/parity loader contract. Synthetic M1 only -- no terminal, no network.
Run: python -m unittest discover -s engine/tests -t . -p test_clone_panel.py
"""

from __future__ import annotations

import datetime as dt
import gzip
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from ccy_backtest import series as bt_series

from engine.clone_panel import (
    load_m1_dir, targets_from_truth, build_h1_data, compute_clone_panels,
    write_clone_csv, display_scale, clone_meta, MissingM1Error,
    TargetOutsideM1Error, detect_epoch_offset_from_dump,
)

UTC = dt.timezone.utc
EPOCH = 1764153600  # 2025-11-26 10:40 UTC (verified) => server 12:40 at +2h
OFFSET = 2   # 真值牆上時間 = 真UTC + 2（MT4 server 冬令）；模組已無此常數，測試自持


def utc(e: int) -> dt.datetime:
    return dt.datetime.fromtimestamp(e, UTC)


def truth_stamp(e_utc: int) -> str:
    """UTC epoch -> MT4 server-time truth string."""
    return (utc(e_utc) + dt.timedelta(hours=OFFSET)).strftime("%Y.%m.%d %H:%M")


def write_m1_gz(path: str, symbol: str, n: int = 3000, start: int = EPOCH) -> None:
    rows = ["time,iso_utc,open,high,low,close"]
    for i in range(n):
        e = start + i * 60
        base = 1.10 + 0.0002 * (i % 40)
        rows.append(f"{e},{utc(e):%Y-%m-%d %H:%M},{base:.5f},{base + 0.0003:.5f},"
                    f"{base - 0.0003:.5f},{base + 0.0001:.5f}")
    with gzip.open(path, "wt", encoding="utf-8", newline="") as fh:
        fh.write("\n".join(rows) + "\n")


class DisplayScaleTests(unittest.TestCase):
    def test_oc_candidate_endpoints_and_precision(self):
        self.assertAlmostEqual(display_scale(-50), 0.0, places=9)
        self.assertAlmostEqual(display_scale(0), 4.5, places=9)
        self.assertAlmostEqual(display_scale(50), 9.0, places=9)
        # No premature 2dp rounding: a 0.001 change must survive the 1e-4 gate.
        self.assertAlmostEqual(display_scale(1.011), display_scale(1.010) + 0.00009,
                               places=9)

    def test_none_propagates(self):
        self.assertIsNone(display_scale(None))


class LoadM1Tests(unittest.TestCase):
    def test_loads_gz_dump(self):
        with tempfile.TemporaryDirectory() as d:
            write_m1_gz(os.path.join(d, "EURUSD_M1_60d.csv.gz"), "EURUSD", n=120)
            data = load_m1_dir(d)
            self.assertIn("EURUSD", data)
            self.assertEqual(len(data["EURUSD"]), 120)
            self.assertEqual(data["EURUSD"][0][0], EPOCH)

    def test_missing_dir_is_error(self):
        with self.assertRaises(FileNotFoundError):
            load_m1_dir(os.path.join(tempfile.gettempdir(), "no_such_m1_dir_xyz"))


class OffsetTests(unittest.TestCase):
    def test_truth_server_time_maps_to_utc(self):
        from engine.clone_panel import _truth_epoch
        e_utc = EPOCH + 150 * 60  # 13:10 UTC
        self.assertEqual(_truth_epoch(truth_stamp(e_utc), OFFSET), e_utc)
        self.assertEqual(_truth_epoch(truth_stamp(e_utc), 3), e_utc - 3600)


class TargetTests(unittest.TestCase):
    def test_targets_from_truth(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "truth.csv")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("time,tf,EUR,USD\n")
                fh.write("2026.11.26 15:36,H1,7.13,5.50\n")
                fh.write("2026.11.26 15:41,H1,7.00,5.50\n")
            self.assertEqual(targets_from_truth(p),
                             [("2026.11.26 15:36", "H1"),
                              ("2026.11.26 15:41", "H1")])


class BuildDataTests(unittest.TestCase):
    def test_forming_bar_close_is_cut_at_truth_minute_not_hour_end(self):
        series = [(EPOCH + i * 60, 1.10, 1.11, 1.09, 1.10 + i * 0.00001)
                  for i in range(1200)]
        # Target near end of the series: enough H1 warm-up before it.
        e_target = EPOCH + 1190 * 60
        data = build_h1_data(series, truth_stamp(e_target), OFFSET)
        self.assertEqual(data["d"][-1], truth_stamp(e_target).replace(".", "-").replace(" ", "T"))
        expected_close = 1.10 + 1190 * 0.00001
        self.assertAlmostEqual(data["c"][-1], expected_close, places=9)
        self.assertGreater(len(data["d"]), 14)  # warm-up present

    def test_two_targets_in_same_hour_get_different_forming_values(self):
        series = [(EPOCH + i * 60, 1.10, 1.11, 1.09, 1.10 + i * 0.00001)
                  for i in range(1200)]
        e1, e2 = EPOCH + 150 * 60, EPOCH + 155 * 60  # same H1 bucket, 5 min apart
        d1 = build_h1_data(series, truth_stamp(e1), OFFSET)
        d2 = build_h1_data(series, truth_stamp(e2), OFFSET)
        self.assertNotAlmostEqual(d1["c"][-1], d2["c"][-1], places=9)


class AntiFabricationTests(unittest.TestCase):
    def test_target_past_last_m1_bar_same_bucket_refused(self):
        series = [(EPOCH + i * 60, 1.10, 1.11, 1.09, 1.105) for i in range(20)]
        # dump ends at EPOCH+19min, target 3 min later in the SAME H1 bucket
        with self.assertRaises(TargetOutsideM1Error):
            build_h1_data(series, truth_stamp(EPOCH + 22 * 60), OFFSET)

    def test_target_before_first_m1_bar_refused(self):
        series = [(EPOCH + i * 60, 1.10, 1.11, 1.09, 1.105) for i in range(20)]
        with self.assertRaises(TargetOutsideM1Error):
            build_h1_data(series, truth_stamp(EPOCH - 30 * 60), OFFSET)


class ClonePanelTests(unittest.TestCase):
    def test_compute_write_and_loader_contract(self):
        with tempfile.TemporaryDirectory() as d:
            for sym in ("EURUSD", "USDJPY", "XAUUSD"):
                write_m1_gz(os.path.join(d, f"{sym}_M1_60d.csv.gz"), sym, n=3000)
            e_target = EPOCH + 2900 * 60
            target = truth_stamp(e_target)
            panels = compute_clone_panels(d, [(target, "H1")], truth_offset_hours=OFFSET,
                                          epoch_offset_hours=0)
            self.assertIn(target, panels)
            self.assertEqual(set(panels[target]), {"EUR", "USD", "JPY", "XAU"})
            self.assertTrue(all(0 <= v <= 9 for v in panels[target].values()))
            out = os.path.join(d, "clone.csv")
            write_clone_csv(panels, out)
            rows = bt_series.read_cp_power_history(out)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["ts"], target)
            self.assertEqual(rows[0]["tf"], "H1")
            self.assertIsNotNone(rows[0]["power"]["EUR"])
            with open(out + ".meta.json", encoding="utf-8") as fh:
                meta = json.load(fh)
            self.assertEqual(meta["coverage"], "partial 3/33")
            for have in ("EURUSD", "USDJPY", "XAUUSD"):
                self.assertNotIn(have, meta["missing_instruments"])
            self.assertIn("partial", meta["note"].lower())

    def test_missing_symbol_reported_not_silently_dropped(self):
        with tempfile.TemporaryDirectory() as d:
            target = truth_stamp(EPOCH + 2900 * 60)
            with self.assertRaises(MissingM1Error):
                compute_clone_panels(d, [(target, "H1")], symbols=("EURUSD",), truth_offset_hours=OFFSET,
                                epoch_offset_hours=0)

    def test_real_m1_dump_with_26nov_truth_is_refused_not_faked(self):
        truth = (r"C:\Users\alvin\tsa-work\exchange\from_autoclaw"
                 r"\20261126_2140_[AC]Scanner對拍真值_首批H1\panel_truth_H1_last20.csv")
        m1 = (r"C:\Users\alvin\tsa-work\exchange\from_autoclaw"
              r"\20261124_0930_[AC]M1dump")
        if not (os.path.exists(truth) and os.path.isdir(m1)):
            self.skipTest("real AC supply not present in this checkout")
        targets = targets_from_truth(truth)[:1]
        with self.assertRaises(TargetOutsideM1Error):
            compute_clone_panels(m1, targets, truth_offset_hours=OFFSET)


if __name__ == "__main__":
    unittest.main()


class RealFrameTests(unittest.TestCase):
    """實測框架（2026-11-30 晚）：dump 的 time 欄唔係真 UTC。

    新批 11-30 dump：label = 真UTC − 4、time 欄 = 真UTC − 6（engine.m1_clock 反解）。
    clone_panel 原本把 `int(r["time"])` 當真 UTC ⇒ 所有 target 都會被
    `TargetOutsideM1Error` 誤拒。呢個係實質 bug，唔係保守。
    """

    def _write_frame_dump(self, d, symbol, label_off, epoch_off, days=5):
        """造一段帶真實框架的 dump（維護缺口落喺真UTC 22:00–22:21）。"""
        base = dt.datetime(2026, 11, 16, 0, 0, tzinfo=UTC)
        rows = ["time,iso_utc,open,high,low,close"]
        for m in range(days * 24 * 60):
            real = base + dt.timedelta(minutes=m)
            if 22 * 60 <= real.hour * 60 + real.minute < 22 * 60 + 21:
                continue
            label = real + dt.timedelta(hours=label_off)
            epoch = int((real + dt.timedelta(hours=epoch_off) - dt.datetime(1970, 1, 1, tzinfo=UTC)).total_seconds())
            o = 1.10 + 0.0002 * (m % 40)
            rows.append(f"{epoch},{label:%Y-%m-%d %H:%M},{o:.5f},{o+0.0003:.5f},{o-0.0003:.5f},{o+0.0001:.5f}")
        with gzip.open(os.path.join(d, f"{symbol}_M1_60d.csv.gz"), "wt",
                       encoding="utf-8", newline="") as fh:
            fh.write("\n".join(rows) + "\n")

    def test_load_m1_dir_returns_real_utc_when_epoch_offset_given(self):
        """epoch_offset=−6 ⇒ 回傳的真UTC = time欄 + 6h。"""
        d = tempfile.mkdtemp()
        self._write_frame_dump(d, "EURUSD", -4, -6, days=1)
        series = load_m1_dir(d, ["EURUSD"], epoch_offset_hours=-6)["EURUSD"]
        first = series[0][0]
        # 維護缺口落喺真UTC 22:00，所以首行就係 base（11-16 00:00）
        expect = int(dt.datetime(2026, 11, 16, 0, 0, tzinfo=UTC).timestamp())
        self.assertEqual(first, expect)

    def test_load_m1_dir_rejects_wrong_epoch_offset(self):
        """用錯 offset（當 time 欄係 UTC）⇒ 真UTC 會偏移，唔可以靜靜過。"""
        d = tempfile.mkdtemp()
        self._write_frame_dump(d, "EURUSD", -4, -6, days=1)
        wrong = load_m1_dir(d, ["EURUSD"], epoch_offset_hours=0)["EURUSD"]
        right = load_m1_dir(d, ["EURUSD"], epoch_offset_hours=-6)["EURUSD"]
        self.assertNotEqual(wrong[0][0], right[0][0])
        self.assertEqual(right[0][0] - wrong[0][0], 6 * 3600)

    def test_detect_epoch_offset_from_dump(self):
        """由 dump 目錄自動偵測 epoch offset，唔使人手寫。"""
        from engine.clone_panel import detect_epoch_offset_from_dump
        d = tempfile.mkdtemp()
        self._write_frame_dump(d, "EURUSD", -4, -6, days=5)
        self.assertEqual(detect_epoch_offset_from_dump(d), -6)

    def test_truth_offset_has_no_default(self):
        """OC 新規：禁硬編碼 offset ⇒ `_truth_epoch` 唔准有預設值。"""
        import inspect
        from engine.clone_panel import _truth_epoch
        p = inspect.signature(_truth_epoch).parameters
        self.assertIn("truth_offset_hours", p)
        self.assertIs(p["truth_offset_hours"].default, inspect.Parameter.empty)

    def test_no_module_level_default_offset_constant(self):
        import engine.clone_panel as cp
        self.assertFalse(hasattr(cp, "DEFAULT_SERVER_OFFSET_HOURS"),
                         "clone_panel 仍有 DEFAULT_SERVER_OFFSET_HOURS 硬編碼")


class FullUniverseSizeTests(unittest.TestCase):
    """⚠️ 2026-12-01 01:01 老闆裁決方案 A：對拍基準＝33 隻，唔係 36。

    `clone_meta` 的 coverage 字串原本硬寫 36（白皮書版本）；33 隻齊都會標
    「partial 33/36」，令全量報告永遠無法自稱 full。已改為由
    `engine.parity_instruments.PARITY_UNIVERSE` 推導。
    """

    def test_full_universe_size_is_33(self):
        from engine.clone_panel import FULL_UNIVERSE_SIZE
        self.assertEqual(FULL_UNIVERSE_SIZE, 33)

    def test_full_universe_size_matches_parity_universe(self):
        from engine.clone_panel import FULL_UNIVERSE_SIZE
        from engine.parity_instruments import PARITY_UNIVERSE
        self.assertEqual(FULL_UNIVERSE_SIZE, len(PARITY_UNIVERSE))

    def test_meta_says_full_when_33_given(self):
        from engine.clone_panel import clone_meta
        from engine.parity_instruments import PARITY_UNIVERSE
        meta = clone_meta({"2026.11.26 15:36": {}}, symbols=tuple(PARITY_UNIVERSE))
        self.assertEqual(meta["coverage"], "full 33/33")
        self.assertEqual(meta["missing_instruments"], [])
        self.assertNotIn("PARTIAL", meta["note"])

    def test_meta_still_says_partial_when_3_given(self):
        from engine.clone_panel import clone_meta
        meta = clone_meta({"2026.11.26 15:36": {}},
                          symbols=("EURUSD", "USDJPY", "XAUUSD"))
        self.assertEqual(meta["coverage"], "partial 3/33")
        self.assertEqual(len(meta["missing_instruments"]), 30)


class SingleDayIsoFormatTests(unittest.TestCase):
    """⚠️ 2026-12-01 03:0x 揭發：`load_m1_dir` 只認 `<SYM>_M1_60d.csv.gz`，
    而 OC 01:10 派 AC 的原料單寫「格式照 2305 慣例」——`<SYM>_M1_YYYYMMDDUTC.csv`，
    欄位只有 `iso_utc,open,high,low,close,volume`（**冇 `time` 欄**）。

    實測後果（main 上 e07a14 前）：
        load_m1_dir(ac33 目錄, ('EURUSD',)) → {}      ← 完全讀唔到
    33 隻多日料到手都會出「空」，30 分鐘承諾變成無限期除錯。
    呢組測試鎖住兩種格式都要讀得到。
    """

    def _write_single_day(self, d: str, sym: str, start_utc: str, n: int = 300) -> str:
        """造 2305 格式：只有 iso_utc 欄，無 time 欄。"""
        base = dt.datetime.strptime(start_utc, "%Y-%m-%d %H:%M").replace(tzinfo=UTC)
        rows = ["iso_utc,open,high,low,close,volume"]
        for i in range(n):
            t = base + dt.timedelta(minutes=i)
            b = 1.10 + 0.0002 * (i % 40)
            rows.append(f"{t:%Y-%m-%d %H:%M},{b:.5f},{b + 0.0003:.5f},"
                        f"{b - 0.0003:.5f},{b + 0.0001:.5f},{10 + i % 7}")
        path = os.path.join(d, f"{sym}_M1_20261126UTC.csv")
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write("\n".join(rows) + "\n")
        return path

    def test_loads_single_day_iso_only_file(self):
        """2305 格式（只有 iso_utc）必須讀得到，唔可以靜靜回空。"""
        d = tempfile.mkdtemp()
        self._write_single_day(d, "EURUSD", "2026-11-26 00:00")
        data = load_m1_dir(d, ["EURUSD"], epoch_offset_hours=0)
        self.assertIn("EURUSD", data, "load_m1_dir 讀唔到單日 iso 格式")
        self.assertEqual(len(data["EURUSD"]), 300)

    def test_single_day_iso_epoch_is_exact_and_sorted(self):
        """iso_utc 解析出的 epoch 必須精確，且按時間升序。"""
        d = tempfile.mkdtemp()
        self._write_single_day(d, "EURUSD", "2026-11-26 00:00", n=10)
        rows = load_m1_dir(d, ["EURUSD"], epoch_offset_hours=0)["EURUSD"]
        self.assertEqual(rows[0][0], int(dt.datetime(2026, 11, 26, 0, 0, tzinfo=UTC).timestamp()))
        self.assertEqual([r[0] for r in rows], sorted(r[0] for r in rows))
        self.assertEqual(rows[1][0] - rows[0][0], 60)

    def test_epoch_offset_applies_to_iso_format(self):
        """iso_utc 亦係「真UTC + offset」（實測 2305 批 iso = 真UTC − 4）。"""
        d = tempfile.mkdtemp()
        self._write_single_day(d, "EURUSD", "2026-11-26 00:00", n=5)
        zero = load_m1_dir(d, ["EURUSD"], epoch_offset_hours=0)["EURUSD"][0][0]
        shift4 = load_m1_dir(d, ["EURUSD"], epoch_offset_hours=-4)["EURUSD"][0][0]
        self.assertEqual(shift4 - zero, 4 * 3600)

    def test_ignores_non_m1_files(self):
        """coverage.csv／ac_m1_all_report.csv 唔可以當 instrument。"""
        d = tempfile.mkdtemp()
        self._write_single_day(d, "EURUSD", "2026-11-26 00:00", n=5)
        for name in ("coverage.csv", "ac_m1_all_report.csv"):
            open(os.path.join(d, name), "w").close()
        self.assertEqual(list(load_m1_dir(d, ["EURUSD", "XAUUSD"], epoch_offset_hours=0)), ["EURUSD"])

    def test_missing_symbol_is_skipped_not_fatal(self):
        """caller 決定邊個 symbol 必需；缺席者靜靜略過（現有語義不變）。"""
        d = tempfile.mkdtemp()
        self._write_single_day(d, "EURUSD", "2026-11-26 00:00", n=5)
        self.assertEqual(list(load_m1_dir(d, ["EURUSD", "GBPUSD"], epoch_offset_hours=0)),
                         ["EURUSD"])

    def test_iso_only_dump_is_detectable_by_m1_clock(self):
        """單日 iso 格式亦要能反解框架 —— 否則 AC 交貨當日就卡在第一步。

        m1_clock 需要 (time 欄 epoch, label)；iso-only 檔冇 time 欄，
        所以要用「iso 當 label、由 iso 自身換算 epoch」。這條測試確認
        detect_epoch_offset_from_dump 唔會因為缺 time 欄而爆。
        """
        d = tempfile.mkdtemp()
        # 造 5 日、帶維護缺口（每日 21:54–22:15 真UTC 無 bar）
        rows = ["iso_utc,open,high,low,close,volume"]
        base = dt.datetime(2026, 11, 20, 0, 0, tzinfo=UTC)
        for m in range(5 * 24 * 60):
            real = base + dt.timedelta(minutes=m)
            if 21 * 60 + 54 <= real.hour * 60 + real.minute < 22 * 60 + 15:
                continue
            if real.weekday() in (5, 6):
                continue
            lab = real - dt.timedelta(hours=4)      # label = 真UTC − 4
            b = 1.10 + 0.0002 * (m % 40)
            rows.append(f"{lab:%Y-%m-%d %H:%M},{b:.5f},{b + 0.0003:.5f},"
                        f"{b - 0.0003:.5f},{b + 0.0001:.5f},10")
        with open(os.path.join(d, "EURUSD_M1_20261126UTC.csv"), "w",
                  encoding="utf-8", newline="") as fh:
            fh.write("\n".join(rows) + "\n")
        got = detect_epoch_offset_from_dump(d, ["EURUSD"])
        self.assertEqual(got, -4)


class UtcTrueColumnTests(unittest.TestCase):
    """`utc_true` 欄：AC 承認 `iso_utc` 少 4 小時後新增的真 UTC 欄。

    OC 2026-12-08 07:30 裁決：新增 `utc_true` 並行、保留 `iso_utc` 標為 deprecated。
    修之前嘅實測（三情境探針）：
        ① 並存、iso_utc 照舊      → 正常（唔使改）
        ② 只剩 utc_true           → 讀 0 行、**零報錯**   ← 呢組測試擋住
        ③ 並存但 iso_utc 已修真   → 舊碼仍套 −4、偏 4h、**零報錯**
    兩個靜默失敗都係「有料讀唔到」，同 12-02 那次同一個形態（第三次）。
    """

    def _write(self, d: str, header: list, rows: list, name="EURUSD_M1_20261126UTC.csv"):
        path = os.path.join(d, name)
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(",".join(header) + "\n")
            for r in rows:
                fh.write(",".join(str(x) for x in r) + "\n")
        return path

    def _minutes(self, start_utc: str, n: int):
        base = dt.datetime.strptime(start_utc, "%Y-%m-%d %H:%M").replace(tzinfo=UTC)
        return [base + dt.timedelta(minutes=i) for i in range(n)]

    def test_utc_true_only_is_read_not_silently_empty(self):
        """情境②：只剩 `utc_true`——修之前讀 0 行。"""
        d = tempfile.mkdtemp()
        times = self._minutes("2026-11-26 00:00", 5)
        self._write(d, ["utc_true", "open", "high", "low", "close"],
                    [[f"{t:%Y-%m-%d %H:%M}", 1.1, 1.1003, 1.0997, 1.1001] for t in times])
        got = load_m1_dir(d, ["EURUSD"], epoch_offset_hours=-4)
        self.assertIn("EURUSD", got, "utc_true-only 檔又被讀成空")
        self.assertEqual(len(got["EURUSD"]), 5)

    def test_utc_true_is_taken_literally_ignoring_the_offset(self):
        """`utc_true` 係真 UTC ⇒ **唔准減 offset**；減咗就係把正確時間再推歪。"""
        d = tempfile.mkdtemp()
        times = self._minutes("2026-11-26 00:00", 3)
        self._write(d, ["utc_true", "open", "high", "low", "close"],
                    [[f"{t:%Y-%m-%d %H:%M}", 1.1, 1.1003, 1.0997, 1.1001] for t in times])
        rows = load_m1_dir(d, ["EURUSD"], epoch_offset_hours=-4)["EURUSD"]
        self.assertEqual(rows[0][0], int(times[0].timestamp()))

    def test_utc_true_wins_when_both_columns_disagree(self):
        """情境③：兩欄並存但 `iso_utc` 已經係修好的真 UTC ⇒ 要信 `utc_true`。

        呢條係最陰險的一個：並存時如果繼續用 `iso_utc` 減 −4，出嚟嘅時間
        整體偏 4 小時，而所有數字都「正常」——冇 exception、冇空行。
        """
        d = tempfile.mkdtemp()
        times = self._minutes("2026-11-26 00:00", 3)
        rows = []
        for t in times:
            wrong_iso = t  # 假設 AC 已把 iso_utc 修成真 UTC，但兩欄都寫同一時間
            rows.append([f"{t:%Y-%m-%d %H:%M}", f"{wrong_iso:%Y-%m-%d %H:%M}",
                         1.1, 1.1003, 1.0997, 1.1001])
        self._write(d, ["utc_true", "iso_utc", "open", "high", "low", "close"], rows)
        got = load_m1_dir(d, ["EURUSD"], epoch_offset_hours=-4)["EURUSD"][0][0]
        self.assertEqual(got, int(times[0].timestamp()),
                         "utc_true 優先級失效——又用 iso_utc 套了 offset")

    def test_iso_utc_still_honours_the_offset_when_utc_true_absent(self):
        """向後兼容：冇 `utc_true` 時，`iso_utc` 照舊套 offset（唔可以順手改壞）。"""
        d = tempfile.mkdtemp()
        times = self._minutes("2026-11-26 00:00", 3)
        self._write(d, ["iso_utc", "open", "high", "low", "close"],
                    [[f"{t:%Y-%m-%d %H:%M}", 1.1, 1.1003, 1.0997, 1.1001] for t in times])
        rows = load_m1_dir(d, ["EURUSD"], epoch_offset_hours=-4)["EURUSD"]
        self.assertEqual(rows[0][0], int(times[0].timestamp()) + 4 * 3600)

    def test_unknown_time_column_raises_instead_of_returning_empty(self):
        """一個時間欄都認唔到 ⇒ 硬錯，唔可以回空 dict 扮「冇交料」。

        呢個係 12-02／12-08 兩次事故的同一個形態：靜默丟棄令「有料」同
        「冇料」無法區分，錯的方向仲要係「以為冇料所以唔使做」。
        """
        from engine.clone_panel import UnrecognisedTimeColumnError
        d = tempfile.mkdtemp()
        self._write(d, ["stamp", "open", "high", "low", "close"],
                    [["2026-11-26 00:00", 1.1, 1.1003, 1.0997, 1.1001]])
        with self.assertRaises(UnrecognisedTimeColumnError) as ctx:
            load_m1_dir(d, ["EURUSD"], epoch_offset_hours=0)
        self.assertIn("stamp", str(ctx.exception))

    def test_absent_file_is_still_skipped_silently(self):
        """向後兼容：**冇檔**仍然靜靜略過（由 caller 決定邊個 symbol 必需）。"""
        d = tempfile.mkdtemp()
        self.assertEqual(load_m1_dir(d, ["EURUSD"], epoch_offset_hours=0), {})
