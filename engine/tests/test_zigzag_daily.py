"""#104 ZigZag daily wave report — pure logic of ``scripts/zigzag_daily.py`` against a fake MT5 source.

OC 2026-12-20 派工：每日波段報告排程化（CrossMA 同款鏈路）。The report must never fake freshness:
a symbol+TF that is behind is flagged ``stale`` with its last bar time, and a day with no new
closed H1 bar produces nothing.  These tests pin that plus the UTC-axis time arithmetic, the
"confirmed pivot" rule (>= Depth bars after it), the compact JSON budget, and that the job writes
data only (never the hand-designed page shell — see test_zigzag_page.py for the page).
"""

from __future__ import annotations

import calendar
import datetime
import importlib.util
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]


def _load():
    spec = importlib.util.spec_from_file_location("zigzag_daily", ROOT / "scripts" / "zigzag_daily.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ZD = _load()
REF = datetime.datetime(2026, 12, 21, 19, 47)          # broker wall-clock (server) time


class FakeSource:
    """Deterministic bars: price steps up for 15 bars, down for 15 (period 30 > 2*Depth).

    ``lag`` holds a (symbol, tf)'s last bar back by N bars; ``missing`` returns no rows at all.
    """

    def __init__(self, lags=None, missing=()):
        self.lags = dict(lags or {})
        self.missing = set(missing)
        self.calls = []

    def select(self, symbol):
        return True

    def tick_time(self, symbol):
        return calendar.timegm(REF.timetuple())

    def digits(self, symbol):
        if symbol == "XAUJPY":
            return 0            # the real terminal prints 0 digits here -> bt_pip_size gives 1.0
        if symbol.startswith("XAU"):
            return 2
        return 3 if "JPY" in symbol else 5

    def rates(self, symbol, tf, start, end):
        self.calls.append((symbol, tf))
        if (symbol, tf) in self.missing:
            return []
        step = ZD.TF_MIN[tf]
        n = int((end - start).total_seconds() // (step * 60)) - self.lags.get((symbol, tf), 0)
        rows = []
        for i in range(max(n, 0)):
            px = 1.0100 if (i // 15) % 2 == 0 else 1.0000
            t = start + datetime.timedelta(minutes=step * i)
            rows.append({"time": calendar.timegm(t.timetuple()), "open": px, "high": px + 0.0005,
                         "low": px - 0.0005, "close": px, "tick_volume": 1})
        return rows


class TestTimeAxis(unittest.TestCase):
    def test_floor_to_uses_the_utc_axis_not_the_local_zone(self):
        self.assertEqual(ZD.floor_to(REF, 60), datetime.datetime(2026, 12, 21, 19, 0))
        self.assertEqual(ZD.floor_to(REF, 1), datetime.datetime(2026, 12, 21, 19, 47))
        self.assertEqual(ZD.floor_to(REF, 240), datetime.datetime(2026, 12, 21, 16, 0))
        self.assertEqual(ZD.floor_to(REF, 1440), datetime.datetime(2026, 12, 21, 0, 0))

    def test_last_closed_bar_rolls_back_across_midnight(self):
        at_midnight = datetime.datetime(2026, 12, 22, 0, 3)
        self.assertEqual(ZD.floor_to(at_midnight, 60) - datetime.timedelta(minutes=60),
                         datetime.datetime(2026, 12, 21, 23, 0))

    def test_epoch_round_trip(self):
        self.assertEqual(ZD._from_epoch(ZD._epoch(REF)), datetime.datetime(2026, 12, 21, 19, 47))


class TestFetchAndSummarize(unittest.TestCase):
    def test_fresh_when_the_last_closed_bar_is_there_and_polls_only_when_needed(self):
        src = FakeSource()
        rows, meta = ZD.fetch_tf(src, "EURUSD", "H1", REF, sleep=lambda s: None)
        self.assertFalse(meta["stale"])
        self.assertGreaterEqual(meta["last"], datetime.datetime(2026, 12, 21, 18, 0))
        self.assertEqual(src.calls, [("EURUSD", "H1")])  # synced on the first pull: no polling

    def test_stale_when_the_symbol_lags_beyond_tolerance(self):
        src = FakeSource(lags={("AUDJPY", "H1"): 72})        # 3 days of H1 behind, tolerance is 1 day
        rows, meta = ZD.fetch_tf(src, "AUDJPY", "H1", REF, sleep=lambda s: None)
        self.assertTrue(meta["stale"])
        self.assertLess(meta["last"], datetime.datetime(2026, 12, 20, 19, 0))

    def test_illiquid_lag_inside_tolerance_is_not_stale(self):
        src = FakeSource(lags={("AUDJPY", "H1"): 5})         # a few hours behind on an illiquid cross
        _rows, meta = ZD.fetch_tf(src, "AUDJPY", "H1", REF, sleep=lambda s: None)
        self.assertFalse(meta["stale"])

    def test_missing_rows_are_stale_with_no_last_bar(self):
        src = FakeSource(missing={("XAGUSD", "D1")})
        _rows, meta = ZD.fetch_tf(src, "XAGUSD", "D1", REF, sleep=lambda s: None)
        self.assertTrue(meta["stale"])
        self.assertIsNone(meta["last"])

    def test_confirmed_pivot_needs_depth_bars_after_it(self):
        rows = FakeSource().rates("EURUSD", "H1", REF - datetime.timedelta(days=30), REF + datetime.timedelta(days=1))
        st = ZD.summarize(ZD.to_bars(rows), 5, 0.0001)
        self.assertGreater(st["bands"], 0)
        self.assertEqual(st["bands"], st["up"] + st["down"])
        self.assertTrue(all(st[k] is not None for k in ("avg_amp_pct", "max_amp_pct", "avg_amp_pips", "max_amp_pips")))
        self.assertGreaterEqual(st["last_confirmed"]["bars_ago"], ZD.DEPTH)
        self.assertLess(st["provisional"]["bars_ago"], ZD.DEPTH)
        self.assertEqual(st["up"] + st["down"], len([1 for _ in range(st["bands"])]))

    def test_too_few_bars_gives_empty_stats_never_fake_numbers(self):
        st = ZD.summarize(ZD.to_bars(FakeSource().rates("EURUSD", "D1", REF - datetime.timedelta(days=5), REF)), 5, 0.0001)
        self.assertEqual(st["bands"], 0)
        self.assertIsNone(st["avg_amp_pct"])
        self.assertIsNone(st["last_confirmed"])


class TestReportAndOutputs(unittest.TestCase):
    SYMS = [f"S{i:02d}USD" for i in range(1, 32)] + ["EURUSD", "XAUJPY"]   # S** are not majors: pip = 10^-digits

    @staticmethod
    def _hist(day_dir):
        return json.loads(Path(day_dir, "reports_index.json").read_text(encoding="utf-8"))

    def _small_windows(self):
        patcher = mock.patch.dict(ZD.WINDOW_DAYS, {"M1": 1, "H1": 2, "H4": 30, "D1": 60})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_build_report_schema_stale_flags_and_json_budget(self):
        self._small_windows()
        src = FakeSource(lags={("S03USD", "H1"): 68}, missing={("XAUJPY", "D1")})   # ~44h behind, tolerance 24h
        rep = ZD.build_report(src, self.SYMS, "2026-12-22", REF, "2026-12-21T17:50 UTC")
        self.assertEqual(rep["schema"], ZD.SCHEMA)
        self.assertEqual(rep["data_cut"], "2026-12-21T18:00")
        self.assertEqual(rep["summary"]["cells"], len(self.SYMS) * 4)
        self.assertIn("S03USD:H1", rep["summary"]["stale_list"])
        self.assertIn("XAUJPY:D1", rep["summary"]["stale_list"])
        self.assertEqual(rep["symbols"]["XAUJPY"]["pip"], 1.0)        # bt_pip_size: XAUJPY -> 10^-digits
        self.assertEqual(rep["symbols"]["EURUSD"]["pip"], 0.0001)      # major pair: second-to-last digit
        self.assertEqual(rep["symbols"]["S01USD"]["pip"], 1e-05)       # not in the 28-pair list: 10^-digits
        self.assertLess(len(json.dumps(rep, ensure_ascii=False, separators=(",", ":"))), 60_000)

    def test_daily_run_never_touches_the_page_shell(self):
        """跑批只寫 JSON。index.html 係固定設計頁（主線 Batch 3 版面），日日覆寫會冲走設計系統改版。"""
        self._small_windows()
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ZD, "REPO", d):
            day_dir = os.path.join(d, "docs", "zigzag")
            os.makedirs(day_dir)
            shell = os.path.join(day_dir, "index.html")
            Path(shell).write_text("<!DOCTYPE html><html><body>hand-designed page</body></html>", encoding="utf-8")
            out = ZD.generate(FakeSource(), report_date="2026-12-22", symbols=self.SYMS[:5])
            self.assertFalse(out["skipped"])
            self.assertEqual(sorted(os.listdir(day_dir)),
                             ["index.html", "reports_index.json", "zigzag_report_20261222.json"])
            self.assertEqual(Path(shell).read_text(encoding="utf-8"),
                             "<!DOCTYPE html><html><body>hand-designed page</body></html>")
            self.assertFalse(hasattr(ZD, "render_html"), "the daily job must not render HTML at all")

    def test_write_outputs_history_and_weekend_skip(self):
        self._small_windows()
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ZD, "REPO", d):
            out = ZD.generate(FakeSource(), report_date="2026-12-22", symbols=self.SYMS[:5])
            self.assertFalse(out["skipped"])
            day_dir = os.path.join(d, "docs", "zigzag")
            self.assertTrue(os.path.exists(os.path.join(day_dir, "zigzag_report_20261222.json")))
            self.assertTrue(os.path.exists(os.path.join(day_dir, "reports_index.json")))
            self.assertFalse(os.path.exists(os.path.join(day_dir, "index.html")), "the daily job writes data only")
            hist = self._hist(day_dir)
            self.assertEqual([h["date"] for h in hist], ["2026-12-04", "2026-12-22"])
            self.assertTrue(hist[0]["first_version"])
            # same market minute again (weekend / holiday): nothing new, nothing written
            again = ZD.generate(FakeSource(), report_date="2026-12-23", symbols=self.SYMS[:5])
            self.assertTrue(again["skipped"])
            self.assertFalse(os.path.exists(os.path.join(day_dir, "zigzag_report_20261223.json")))
            # a new closed H1 bar -> a new report, newest first, old file untouched
            with mock.patch.object(ZD, "server_now", lambda src: REF + datetime.timedelta(minutes=60)):
                third = ZD.generate(FakeSource(), report_date="2026-12-23", symbols=self.SYMS[:5])
            self.assertFalse(third["skipped"])
            self.assertEqual(third["report"]["data_cut"], "2026-12-21T19:00")
            hist = self._hist(day_dir)
            self.assertEqual([h["date"] for h in hist], ["2026-12-04", "2026-12-23", "2026-12-22"])
            self.assertTrue(os.path.exists(os.path.join(day_dir, "zigzag_report_20261222.json")))

    def test_branch_name_gets_a_suffix_on_a_rerun(self):
        with mock.patch.object(ZD, "git", lambda *a, **k: ""), \
                mock.patch.object(ZD, "_branch_exists", side_effect=[True, False]):
            p = ZD.plan("2026-12-22")
        self.assertEqual(p["branch"], "local/zigzag-daily-20261222-2")


class TestRealOutputsIfPresent(unittest.TestCase):
    """When the first-day report is in the tree, it must obey the same contract."""

    def test_committed_report_is_schema_v1_and_under_budget(self):
        p = ROOT / "docs" / "zigzag" / "reports_index.json"
        if not p.exists():
            self.skipTest("no daily report in the tree yet")
        hist = json.loads(p.read_text(encoding="utf-8"))
        latest = next(h for h in hist if not h.get("first_version"))
        rp = p.parent / latest["file"]
        rep = json.loads(rp.read_text(encoding="utf-8"))
        self.assertEqual(rep["schema"], ZD.SCHEMA)
        self.assertEqual(rep["summary"]["cells"], rep["summary"]["symbols"] * 4)
        self.assertLess(rp.stat().st_size, 60_000)
        self.assertEqual(rep["data_cut"], latest["data_cut"])
        # the page shell is hand-designed and loads the JSON itself; every listed issue must be a real file
        for h in hist:
            if not h.get("first_version"):
                self.assertTrue((p.parent / h["file"]).is_file(), h["file"])
                self.assertRegex(h["file"], r"^zigzag_report_\d{8}\.json$")
        self.assertEqual(hist[0], {"date": "2026-12-04", "first_version": True})
        index = (p.parent / "index.html").read_text(encoding="utf-8")
        self.assertIn("fetchJson('reports_index.json')", index)
        self.assertIn('href="../sidebar.css"', index)


if __name__ == "__main__":
    unittest.main()
