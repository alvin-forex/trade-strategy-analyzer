"""M1 dump 時間框架偵測（TDD）——唔准再靠假設。

背景（2026-11-30 我親手踩過的錯）：
  我喺 PR #82 用「dump 的 time 欄 = 真 UTC」這個**未經驗證的假設**去切真值窗口，
  得出「XAUUSD 窗內 0 根、USDJPY 缺 3 根、預切窗檔早 2 小時」三個結論。
  全部係**假象**——因為該欄其實唔係真 UTC。

正確做法：用經紀商的**物理不變量**反解時間框架，唔靠任何假設：
  不變量 1：每日維護停機（每日同一個 wall-clock 時刻，真 UTC 22:00）
  不變量 2：週末休市（Fri 收 → Sun 開，真 UTC 22:00 前後）

兩條不變量必須指向同一個 offset，否則偵測失敗（唔准估）。
"""
import datetime as dt
import unittest

from engine.m1_clock import (
    BREAK_LAST_BAR_REAL_UTC_MIN,
    detect_break_minute,
    detect_label_offset_hours,
    detect_epoch_offset_hours,
    label_to_real_utc,
    verify_frames,
    weekend_bounds,
)

_EPOCH = dt.datetime(1970, 1, 1)
_BREAK_LEN = 21          # 分鐘
_BREAK_START = 22 * 60          # 維護從真 UTC 22:00 開始
_BREAK_END = _BREAK_START + _BREAK_LEN
_LAST_BAR_BEFORE_BREAK = _BREAK_START - 1     # 21:59


def _mk(label_offset, epoch_offset, start_real="2026-11-20 00:00", days=5, skip_weekend=None):
    """造合成 M1（按**真 UTC** 生成，維護缺口落喺真 UTC 22:00–22:21）。

    ``skip_weekend`` = (start_real_datetime, end_real_datetime) 時挖走該段模擬週末。
    回傳 ``[(epoch_value, label_datetime), ...]``，label = 真UTC + label_offset。
    """
    base = dt.datetime.strptime(start_real, "%Y-%m-%d %H:%M")
    rows = []
    total = days * 24 * 60
    for m in range(total):
        real = base + dt.timedelta(minutes=m)
        if _BREAK_START <= real.hour * 60 + real.minute < _BREAK_END:
            continue
        if skip_weekend and skip_weekend[0] <= real < skip_weekend[1]:
            continue
        label = real + dt.timedelta(hours=label_offset)
        epoch = int((real + dt.timedelta(hours=epoch_offset) - _EPOCH).total_seconds())
        rows.append((epoch, label))
    return rows


class TestDetectBreak(unittest.TestCase):
    def test_finds_daily_break_label_minute(self):
        """label = 真UTC − 4 ⇒ 真 UTC 22:00 對應 label 18:00。"""
        rows = _mk(-4, -6)
        self.assertEqual(detect_break_minute(rows), _LAST_BAR_BEFORE_BREAK - 4 * 60)

    def test_detects_zero_offset(self):
        """label = 真UTC + 2 ⇒ 真 UTC 22:00 對應 label 24:00 → 0:00。"""
        rows = _mk(2, 0)
        self.assertEqual(detect_break_minute(rows), (_LAST_BAR_BEFORE_BREAK + 2 * 60) % 1440)

    def test_ignores_weekend_scale_gaps(self):
        """週末大缺口唔可以被當成每日維護。"""
        rows = _mk(-4, -6, days=7,
                   skip_weekend=(dt.datetime(2026, 11, 21, 0, 0), dt.datetime(2026, 11, 22, 22, 0)))
        self.assertEqual(detect_break_minute(rows), _LAST_BAR_BEFORE_BREAK - 4 * 60)


class TestLabelOffset(unittest.TestCase):
    def test_recovers_minus_four(self):
        self.assertEqual(detect_label_offset_hours(_mk(-4, -6)), -4)

    def test_recovers_plus_two(self):
        self.assertEqual(detect_label_offset_hours(_mk(2, 0)), 2)

    def test_recovers_zero(self):
        self.assertEqual(detect_label_offset_hours(_mk(0, -2)), 0)

    def test_raises_when_no_daily_gap(self):
        from engine.m1_clock import FrameUndetermined
        rows = _mk(-4, -6, days=1)
        rows = [(e, l) for e, l in rows if not (l.hour == 18 and l.minute == 0)]
        # 只有一天 ⇒ 缺口只有一個，仍可定位；改為完全連續資料測報錯
        cont = [(i * 60, dt.datetime(2026, 11, 20) + dt.timedelta(minutes=i))
                for i in range(200)]
        with self.assertRaises(FrameUndetermined):
            detect_label_offset_hours(cont)


class TestEpochOffset(unittest.TestCase):
    def test_recovers_minus_six(self):
        self.assertEqual(detect_epoch_offset_hours(_mk(-4, -6)), -6)

    def test_recovers_zero(self):
        self.assertEqual(detect_epoch_offset_hours(_mk(2, 0)), 0)


class TestLabelToRealUtc(unittest.TestCase):
    def test_new_batch_frame(self):
        """新批（11-30 實測）：label = 真UTC − 4 ⇒ label 09:36 = 真UTC 13:36。"""
        lab = dt.datetime(2026, 11, 26, 9, 36)
        self.assertEqual(label_to_real_utc(lab, -4), dt.datetime(2026, 11, 26, 13, 36))

    def test_old_batch_frame(self):
        """舊批（11-24 實測）：label = server = 真UTC + 2 ⇒ label 15:36 = 真UTC 13:36。"""
        lab = dt.datetime(2026, 11, 26, 15, 36)
        self.assertEqual(label_to_real_utc(lab, 2), dt.datetime(2026, 11, 26, 13, 36))


class TestWeekendBounds(unittest.TestCase):
    def test_finds_fri_close_and_sun_open(self):
        rows = _mk(-4, -6, start_real="2026-11-20 00:00", days=4,
                   skip_weekend=(dt.datetime(2026, 11, 20, 22, 0), dt.datetime(2026, 11, 22, 22, 0)))
        b = weekend_bounds(rows)
        self.assertIsNotNone(b)
        close_label, open_label = b
        # 真UTC Fri 21:59 ⇒ label 17:59
        self.assertEqual(close_label, dt.datetime(2026, 11, 20, 17, 59))
        self.assertEqual(open_label, dt.datetime(2026, 11, 22, 18, _BREAK_LEN))

    def test_returns_none_without_weekend(self):
        rows = _mk(-4, -6, start_real="2026-11-23 00:00", days=3)
        self.assertIsNone(weekend_bounds(rows))


class TestVerifyFrames(unittest.TestCase):
    def test_both_invariants_agree(self):
        """維護斷點與週末換算必須一致，先算通過。"""
        rows = _mk(-4, -6, start_real="2026-11-20 00:00", days=4,
                   skip_weekend=(dt.datetime(2026, 11, 20, 22, 0), dt.datetime(2026, 11, 22, 22, 0)))
        info = verify_frames(rows)
        self.assertEqual(info["label_offset_hours"], -4)
        self.assertEqual(info["epoch_offset_hours"], -6)
        self.assertTrue(info["weekend_agrees"])
        self.assertEqual(info["weekend_close_utc"], dt.datetime(2026, 11, 20, 21, 59))
        self.assertEqual(info["weekend_open_utc"], dt.datetime(2026, 11, 22, 22, _BREAK_LEN))

    def test_raises_when_invariants_disagree(self):
        """人造矛盾：維護斷點講 −4，但把週末缺口搬到錯時刻 ⇒ 必須報錯，唔准靜靜過關。"""
        from engine.m1_clock import FrameUndetermined
        rows = _mk(-4, -6, start_real="2026-11-20 00:00", days=4,
                   skip_weekend=(dt.datetime(2026, 11, 20, 6, 0), dt.datetime(2026, 11, 22, 6, 0)))
        with self.assertRaises(FrameUndetermined):
            verify_frames(rows)


if __name__ == "__main__":
    unittest.main()
