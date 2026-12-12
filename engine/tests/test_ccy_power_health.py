"""`engine/ccy_power_health.py` 測試——卡 #18 的健康閘。

呢個閘的價值全部在「唔會靜靜當健康」。所以測試重點唔係「好數據會 PASS」
（呢個太容易寫），而係每種壞法都要**出聲**：

* 停更 TF 要 `stale`
* 頂層 wall clock 新但源時戳舊要 `fake_refresh`（呢個正是「扮新數」）
* 時戳講 33 隻年代但值只落 32 隻要 `regime_contradiction`
* 時戳認唔到唔准當新鮮（要 `unparseable_timestamp`）

另外有一條 positive control：真值格式（2026-12-12 實測的 data.json 形態）
要出到同人手計一致的分類，否則閘可能「因為太嚴」而永遠紅，一樣冇用。
"""
import json
import os
import tempfile
import unittest
from datetime import datetime

from engine.ccy_power_health import (
    DEFAULT_STALE_HOURS,
    HealthError,
    REGIME_SWITCH,
    check_document,
    check_timeframe,
    check_values,
    era_for_stamp,
    load_document,
    main,
    parse_stamp,
    summarise,
)

#: 33 隻年代的乾淨截面：Σ Power×N = 297（K=33）。
#: 9 條線全部 4.5 ⇒ 4.5×66 = 297.0，對 32 隻 regime 則偏 9.0（遠超容差）。
NEUTRAL_33 = {c: 4.5 for c in ("USD", "EUR", "JPY", "GBP", "AUD", "CAD", "CHF", "NZD", "XAU")}

#: 32 隻年代的值（2026-12-12 實測 M30 真值）：Σ(K32) = 288.10 落格、
#: Σ(K33) = 300.28 偏 3.28 ⇒ 只可能係 32 隻年代產物。
M30_PRE32 = {"XAU": 6.75, "CAD": 6.43, "CHF": 5.43, "GBP": 5.43, "AUD": 5.13,
             "JPY": 3.75, "NZD": 3.29, "EUR": 3.00, "USD": 2.75}

#: 2026-12-12 實測的 H4 真值：Σ(K33) = 297.21 落格。
H4_POST33 = {"NZD": 6.29, "USD": 6.13, "JPY": 5.13, "CAD": 5.00, "XAU": 4.60,
             "AUD": 4.38, "CHF": 3.14, "EUR": 3.13, "GBP": 2.88}

REF_NOW = datetime(2026, 12, 12, 12, 0)


class ParseStampTest(unittest.TestCase):
    """時戳解析：認唔到就要回 None，唔准靜靜當新鮮。"""

    def test_dot_format_is_the_upstream_one(self):
        self.assertEqual(parse_stamp("2026.12.11 21:55"),
                         datetime(2026, 12, 11, 21, 55))

    def test_iso_is_accepted_so_format_change_does_not_read_as_zero_rows(self):
        self.assertEqual(parse_stamp("2026-12-11T21:55"),
                         datetime(2026, 12, 11, 21, 55))

    def test_garbage_returns_none_not_a_default_datetime(self):
        """呢條係閘的核心：`None` 之後 `check_timeframe` 會出 issue。"""
        for bad in ("", "   ", "N/A", "2026.13.45 99:99", "12/11/2026"):
            self.assertIsNone(parse_stamp(bad), "應回 None：%r" % (bad,))


class EraTest(unittest.TestCase):
    """源時戳 → regime；切換點係 panel_identity 實測的 2026-10-16 23:54。"""

    def test_before_switch_is_32(self):
        self.assertEqual(era_for_stamp(datetime(2026, 10, 16, 23, 53)), 32)

    def test_at_switch_is_33(self):
        self.assertEqual(era_for_stamp(REGIME_SWITCH), 33)

    def test_none_stamp_has_no_era(self):
        self.assertIsNone(era_for_stamp(None))


class CheckValuesTest(unittest.TestCase):
    """截面值 → 落邊個 regime。用真實數字，唔用「剛好整數」的自造值。"""

    def test_m30_truth_fits_32_only(self):
        got = check_values(M30_PRE32)
        self.assertEqual(got["fits"], (32,))
        self.assertAlmostEqual(got["total"][32], 288.10, places=2)
        self.assertAlmostEqual(got["total"][33], 300.28, places=2)
        self.assertGreater(got["deviation"][33], got["tolerance"][33])

    def test_h4_truth_fits_33_only(self):
        got = check_values(H4_POST33)
        self.assertEqual(got["fits"], (33,))

    def test_missing_currency_is_reported_not_filled(self):
        partial = dict(NEUTRAL_33)
        del partial["XAU"]
        got = check_values(partial)
        self.assertEqual(got["missing"], ["XAU"])


class CheckTimeframeTest(unittest.TestCase):
    """單 TF 判定：每個 issue 都要單獨測到，唔可以靠另一條蓋住。"""

    def test_fresh_current_era_tf_has_no_issue(self):
        row = check_timeframe("H4", H4_POST33, "2026.12.12 11:55", REF_NOW)
        self.assertEqual(row["issues"], [])
        self.assertFalse(row["stale"])
        self.assertTrue(row["invariant_ok"])
        self.assertAlmostEqual(row["age_hours"], 5 / 60, places=4)

    def test_old_tf_is_stale(self):
        row = check_timeframe("D1", M30_PRE32, "2026.06.12 15:17", REF_NOW)
        self.assertIn("stale", row["issues"])
        self.assertTrue(row["stale"])
        self.assertGreater(row["age_hours"], 24 * 180)

    def test_wall_clock_newer_than_source_is_fake_refresh(self):
        """扮新數的形式化：頂層 timestamp 比源時戳新過門檻。"""
        wall = {"text": "2026.12.12 04:00", "stamp": datetime(2026, 12, 12, 4, 0)}
        row = check_timeframe("M30", M30_PRE32, "2026.10.19 11:27", REF_NOW,
                              wall_clock=wall)
        self.assertIn("fake_refresh", row["issues"])
        self.assertIn("stale", row["issues"])

    def test_stamp_says_33_era_but_values_only_fit_32(self):
        """2026-12-12 實測 M30 的形態：時戳 10-19（33 隻年代）但值只落 32。"""
        row = check_timeframe("M30", M30_PRE32, "2026.10.19 11:27", REF_NOW)
        self.assertEqual(row["era"], 33)
        self.assertEqual(row["fits"], (32,))
        self.assertIn("regime_contradiction", row["issues"])

    def test_stamp_says_32_era_and_values_fit_32_is_consistent(self):
        """對照組：時戳同值同年代就唔准報 regime_contradiction。"""
        row = check_timeframe("M30", M30_PRE32, "2026.06.12 15:17", REF_NOW)
        self.assertEqual(row["era"], 32)
        self.assertEqual(row["fits"], (32,))
        self.assertNotIn("regime_contradiction", row["issues"])

    def test_missing_tf_is_an_issue_not_a_skip(self):
        row = check_timeframe("D1", None, None, REF_NOW)
        self.assertIn("missing_tf", row["issues"])
        self.assertTrue(row["stale"])
        self.assertFalse(row["invariant_ok"])

    def test_unparseable_timestamp_is_an_issue(self):
        row = check_timeframe("H4", H4_POST33, "不是時間", REF_NOW)
        self.assertIn("unparseable_timestamp", row["issues"])
        self.assertTrue(row["stale"])

    def test_absent_timestamp_is_an_issue(self):
        row = check_timeframe("H4", H4_POST33, "", REF_NOW)
        self.assertIn("no_timestamp", row["issues"])
        self.assertTrue(row["stale"])

    def test_values_that_fit_no_regime_violate_invariant(self):
        broken = dict(NEUTRAL_33)
        broken["USD"] = 12.34
        row = check_timeframe("H4", broken, "2026.12.12 11:55", REF_NOW)
        self.assertIn("invariant_violation", row["issues"])


class CheckDocumentTest(unittest.TestCase):
    """整份檔：四 TF 齊全、issues 會逐條點名。"""

    def _doc(self, **over):
        doc = {
            "success": True,
            "timestamp": "2026.12.12 04:00",
            "data": {"D1": dict(NEUTRAL_33), "H4": dict(H4_POST33),
                     "H1": dict(NEUTRAL_33), "M30": dict(M30_PRE32)},
            "data_timestamps": {"D1": "2026.12.12 03:00", "H4": "2026.12.12 11:55",
                                "H1": "2026.12.12 11:59", "M30": "2026.10.19 11:27"},
        }
        doc.update(over)
        return doc

    def test_all_fresh_and_consistent_is_ok(self):
        doc = self._doc()
        doc["data"]["M30"] = dict(NEUTRAL_33)
        doc["data_timestamps"]["M30"] = "2026.12.12 11:30"
        report = check_document(doc, now=REF_NOW)
        self.assertTrue(report["ok"], report["summary"])
        self.assertEqual(report["issues"], [])

    def test_issue_strings_name_the_timeframe(self):
        report = check_document(self._doc(), now=REF_NOW)
        self.assertFalse(report["ok"])
        self.assertIn("M30:stale", report["issues"])
        self.assertIn("M30:fake_refresh", report["issues"])
        self.assertIn("M30:regime_contradiction", report["issues"])

    def test_summary_lists_every_timeframe_even_when_clean(self):
        text = summarise(check_document(self._doc(), now=REF_NOW))
        for tf in ("D1", "H4", "H1", "M30"):
            self.assertIn(tf, text)

    def test_missing_data_key_raises(self):
        with self.assertRaises(HealthError):
            check_document({"timestamp": "2026.12.12 04:00"}, now=REF_NOW)

    def test_stale_hours_is_a_knob_not_a_constant(self):
        """門檻係參數：同一份檔用 24h 紅、用 10000h 綠。"""
        doc = self._doc()
        doc["data"]["M30"] = dict(NEUTRAL_33)
        doc["data_timestamps"]["M30"] = "2026.12.11 11:30"
        tight = check_document(doc, now=REF_NOW, stale_hours=24)
        loose = check_document(doc, now=REF_NOW, stale_hours=10000)
        self.assertTrue(any("M30" in i for i in tight["issues"]))
        self.assertFalse(any("M30" in i for i in loose["issues"]))

    def test_default_threshold_matches_card_18(self):
        self.assertEqual(DEFAULT_STALE_HOURS, 24.0)


class CliTest(unittest.TestCase):
    """CLI：PASS 回 0、FAIL 回 1、讀唔到回 2 —— CI 靠 exit code。"""

    def _write(self, d, doc, name="data.json"):
        p = os.path.join(d, name)
        with open(p, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(doc, fh, ensure_ascii=False)
        return p

    def test_fail_returns_1(self):
        doc = {"timestamp": "2026.12.12 04:00",
               "data": {"D1": dict(M30_PRE32), "H4": dict(H4_POST33),
                        "H1": dict(H4_POST33), "M30": dict(M30_PRE32)},
               "data_timestamps": {"D1": "2026.06.12 15:17", "H4": "2026.12.12 11:55",
                                   "H1": "2026.12.12 11:59", "M30": "2026.10.19 11:27"}}
        with tempfile.TemporaryDirectory() as d:
            path = self._write(d, doc)
            self.assertEqual(main(["--data", path, "--now", "2026.12.12 12:00"]), 1)

    def test_pass_returns_0(self):
        doc = {"timestamp": "2026.12.12 11:59",
               "data": {tf: dict(NEUTRAL_33) for tf in ("D1", "H4", "H1", "M30")},
               "data_timestamps": {tf: "2026.12.12 11:59"
                                   for tf in ("D1", "H4", "H1", "M30")}}
        with tempfile.TemporaryDirectory() as d:
            path = self._write(d, doc)
            self.assertEqual(main(["--data", path, "--now", "2026.12.12 12:00"]), 0)

    def test_missing_file_returns_2(self):
        self.assertEqual(main(["--data", "no_such_file.json"]), 2)

    def test_bad_now_returns_2(self):
        self.assertEqual(main(["--data", "x.json", "--now", "不是時間"]), 2)

    def test_json_output_is_parseable(self):
        doc = {"timestamp": "2026.12.12 11:59",
               "data": {tf: dict(NEUTRAL_33) for tf in ("D1", "H4", "H1", "M30")},
               "data_timestamps": {tf: "2026.12.12 11:59"
                                   for tf in ("D1", "H4", "H1", "M30")}}
        with tempfile.TemporaryDirectory() as d:
            path = self._write(d, doc)
            import io
            from contextlib import redirect_stdout
            buf = io.StringIO()
            with redirect_stdout(buf):
                main(["--data", path, "--now", "2026.12.12 12:00", "--json"])
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["ok"])
            self.assertEqual(set(payload["timeframes"]), {"D1", "H4", "H1", "M30"})


class RealDocumentTest(unittest.TestCase):
    """對真 repo 的 `docs/ccy_power/data.json` 跑一次——證明閘唔係空轉。

    呢條測試**唔會**因為 data.json 內容變而紅／綠不定：它只斷言「四 TF 都出到
    判定」，而唔斷言具體 issue。具體 issue 會隨上游修好而變，寫死就變噪音。
    """

    def test_repo_data_json_yields_a_verdict_for_every_timeframe(self):
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        path = os.path.join(root, "docs", "ccy_power", "data.json")
        if not os.path.exists(path):
            self.skipTest("docs/ccy_power/data.json 唔存在")
        doc = load_document(path)
        report = check_document(doc, now=datetime(2026, 12, 12, 12, 0))
        self.assertEqual(set(report["timeframes"]), {"D1", "H4", "H1", "M30"})
        for tf, row in report["timeframes"].items():
            self.assertTrue(row["issues"] or row["invariant_ok"], tf)


if __name__ == "__main__":
    unittest.main()
