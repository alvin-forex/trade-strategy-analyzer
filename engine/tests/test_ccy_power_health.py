"""`engine/ccy_power_health.py` 測試——卡 #18 的健康閘。

呢個閘的價值全部在「唔會靜靜當健康」。所以測試重點唔係「好數據會 PASS」
（呢個太容易寫），而係每種壞法都要**出聲**：

* 停更 TF 要 `stale`
* 頂層 wall clock 新但源時戳舊要 `fake_refresh`（呢個正是「扮新數」）
* 時戳講 33 隻年代但值只落 32 隻要 `regime_contradiction`
* 時戳認唔到唔准當新鮮（要 `unparseable_timestamp`）

另外有一條 positive control：真值格式（2026-12-12 實測的 data.json 形態）
要出到同人手計一致的分類，否則閘可能「因為太嚴」而永遠紅，一樣冇用。

## 2026-12-13 加的兩組測試：假紅燈

第一版閘在星期日一定紅，而且每個鐘次虛報 6 小時。兩個都是量測偽影：

* `BrokerOffsetTest` / `TradingHoursTest` / `MarketCalendarTest` 把校準釘死，
  唔准有人改回 wall-clock 量法而測試仍然綠。

⚠️ 所有 fixture 的源時戳都係 **broker 時間（UTC+2）**，`now` 係 **HKT（UTC+8）**，
   兩者差 `BROKER_TO_HKT_HOURS`＝6 小時。寫 fixture 時要記住呢件事，否則會
   出現「源時戳在未來」這種靜靜滑過去的假綠。
"""
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta

from engine.ccy_power_health import (
    BROKER_TO_HKT_HOURS,
    DEFAULT_STALE_HOURS,
    HealthError,
    OPEN_HOURS_PER_WEEK,
    REGIME_SWITCH,
    check_document,
    check_timeframe,
    check_values,
    era_for_stamp,
    is_market_closed,
    load_document,
    main,
    parse_stamp,
    summarise,
    to_hkt,
    trading_hours_between,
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

#: 參考時刻揀**平日開市時段**，令 open-hour 同 wall-clock 兩種量法都非零，
#: 唔會因為「未來時戳被夾成 0」而意外過關。2026-12-16 係星期三。
REF_NOW = datetime(2026, 12, 16, 12, 0)


def broker_ts(hkt: datetime) -> str:
    """由想要的 HKT 時刻反推 broker 時戳字串（上游格式）。"""
    return (hkt - timedelta(hours=BROKER_TO_HKT_HOURS)).strftime("%Y.%m.%d %H:%M")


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


class MarketCalendarTest(unittest.TestCase):
    """休市日曆——同 `scripts/update_ccy_power.py::is_market_closed` 同一規矩。"""

    def test_friday_before_close_is_open(self):
        self.assertFalse(is_market_closed(datetime(2026, 12, 18, 4, 59)))

    def test_saturday_at_close_line_is_closed(self):
        """週六 05:00 係界線：04:59 開市、05:00 收市。"""
        self.assertTrue(is_market_closed(datetime(2026, 12, 19, 5, 0)))

    def test_sunday_any_hour_is_closed(self):
        for h in (0, 6, 12, 23):
            self.assertTrue(is_market_closed(datetime(2026, 12, 20, h, 0)), h)

    def test_monday_reopens_at_0800(self):
        self.assertTrue(is_market_closed(datetime(2026, 12, 21, 7, 59)))
        self.assertFalse(is_market_closed(datetime(2026, 12, 21, 8, 0)))


class TradingHoursTest(unittest.TestCase):
    """開市小時數——停更判據用它取代 wall-clock，免得週末假紅。"""

    def test_full_week_matches_the_constant(self):
        """實測整整一週（週一 00:00 → 下週一 00:00）= 117.00h 常數。"""
        got = trading_hours_between(datetime(2026, 12, 14), datetime(2026, 12, 21))
        self.assertAlmostEqual(got, OPEN_HOURS_PER_WEEK, places=2)

    def test_weekend_contributes_nothing(self):
        """週六 12:00 → 週日 12:00 全屬休市，所以 0 小時。"""
        got = trading_hours_between(datetime(2026, 12, 19, 12),
                                    datetime(2026, 12, 20, 12))
        self.assertAlmostEqual(got, 0.0, places=6)

    def test_friday_evening_to_monday_morning_skips_the_weekend(self):
        """週五 21:55 → 週一 08:30（HKT）：wall 58.6h，開市只得 7.58h。

        7.58 = 週五 21:55→週六 05:00（7.08h）＋ 週一 08:00→08:30（0.5h）；
        中間 51h 全屬休市。呢個就係 12-13（週日）→ 12-14（週一）實測的形態。
        """
        got = trading_hours_between(datetime(2026, 12, 18, 21, 55),
                                    datetime(2026, 12, 21, 8, 30))
        self.assertAlmostEqual(got, 7.5833, places=2)

    def test_end_before_start_is_zero_not_negative(self):
        self.assertEqual(trading_hours_between(datetime(2026, 12, 16, 12),
                                               datetime(2026, 12, 16, 11)), 0.0)

    def test_ordinary_weekday_span_equals_wall_hours(self):
        """平日開市時段：開市小時數應該同 wall 差唔多（15 分鐘粒度）。"""
        got = trading_hours_between(datetime(2026, 12, 16, 9, 0),
                                    datetime(2026, 12, 16, 15, 0))
        self.assertAlmostEqual(got, 6.0, places=2)


class BrokerOffsetTest(unittest.TestCase):
    """broker(UTC+2) → HKT(UTC+8) 的 6 小時位移，由 160 個鐘次實測反解。"""

    def test_offset_is_six_hours(self):
        self.assertEqual(BROKER_TO_HKT_HOURS, 6.0)

    def test_to_hkt_shifts_and_passes_none_through(self):
        self.assertEqual(to_hkt(datetime(2026, 12, 11, 21, 55)),
                         datetime(2026, 12, 12, 3, 55))
        self.assertIsNone(to_hkt(None))

    def test_source_hkt_is_exposed_on_the_row(self):
        row = check_timeframe("H4", H4_POST33,
                              broker_ts(datetime(2026, 12, 16, 11, 55)), REF_NOW)
        self.assertEqual(row["source_hkt"], datetime(2026, 12, 16, 11, 55))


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
        """5 分鐘前的新鮮數：開市年齡同 wall 年齡都應該接近 5 分鐘。"""
        row = check_timeframe("H4", H4_POST33,
                              broker_ts(datetime(2026, 12, 16, 11, 55)), REF_NOW)
        self.assertEqual(row["issues"], [])
        self.assertFalse(row["stale"])
        self.assertTrue(row["invariant_ok"])
        self.assertAlmostEqual(row["age_hours"], 5 / 60, places=3)
        self.assertAlmostEqual(row["wall_hours"], 5 / 60, places=3)

    def test_old_tf_is_stale(self):
        """D1 實測真值（2026.06.12 15:17）：開市年齡、wall 年齡都遠超 24h。"""
        row = check_timeframe("D1", M30_PRE32, "2026.06.12 15:17", REF_NOW)
        self.assertIn("stale", row["issues"])
        self.assertTrue(row["stale"])
        self.assertGreater(row["age_hours"], 24 * 100)     # 開市小時
        self.assertGreater(row["wall_hours"], 24 * 180)    # wall 小時

    def test_weekend_wait_is_not_stale(self):
        """🔴 假紅燈回歸測試：週五 21:55 的數，到週一 08:30 睇。

        wall 差 58.6h（舊版閘會紅），但中間 56.5h 都係休市，開市只得 2.1h。
        管道按設計停寫，所以**唔准**報 stale。
        """
        row = check_timeframe("H4", H4_POST33, "2026.12.18 21:55",
                              datetime(2026, 12, 21, 8, 30))
        self.assertNotIn("stale", row["issues"])
        self.assertGreater(row["wall_hours"], 24)          # 證明 wall 真係超標
        self.assertLess(row["age_hours"], 3)               # 但開市只得 2.1h

    def test_wall_clock_newer_than_source_is_fake_refresh(self):
        """扮新數的形式化：頂層 timestamp 比源時戳新過門檻（開市小時數計）。

        ⚠️ 呢條用「源時戳一個星期前」的組合，令**開市**小時數都超標；如果只係
        差 30h wall（橫跨週末），新閘唔應該報——見下面 weekend 測試。
        """
        wall = {"text": "2026.10.27 04:00", "stamp": datetime(2026, 10, 27, 4, 0)}
        row = check_timeframe("M30", M30_PRE32, "2026.10.19 11:27", REF_NOW,
                              wall_clock=wall)
        self.assertIn("fake_refresh", row["issues"])
        self.assertIn("stale", row["issues"])

    def test_fake_refresh_ignores_weekend_gap(self):
        """源時戳週五晚、wall clock 週一早上：中間休市，唔算扮新數。"""
        wall = {"text": "2026.12.21 08:30", "stamp": datetime(2026, 12, 21, 8, 30)}
        row = check_timeframe("H4", H4_POST33, "2026.12.18 21:55",
                              datetime(2026, 12, 21, 8, 30), wall_clock=wall)
        self.assertNotIn("fake_refresh", row["issues"])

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
        self.assertIn("XAU", row["missing"])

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
        row = check_timeframe("H4", broken,
                              broker_ts(datetime(2026, 12, 16, 11, 55)), REF_NOW)
        self.assertIn("invariant_violation", row["issues"])

    def test_summer_offset_is_a_knob(self):
        """夏季 broker 轉 EEST（UTC+3）⇒ 位移 5h；用錯 6h 會令 age 差 1 小時。"""
        ts = broker_ts(datetime(2026, 12, 16, 11, 55))   # 以 6h 反推
        six = check_timeframe("H4", H4_POST33, ts, REF_NOW,
                              broker_offset_hours=6.0)
        five = check_timeframe("H4", H4_POST33, ts, REF_NOW,
                               broker_offset_hours=5.0)
        self.assertAlmostEqual(six["age_hours"], 5 / 60, places=3)
        self.assertAlmostEqual(five["age_hours"], 1 + 5 / 60, places=3)


class CheckDocumentTest(unittest.TestCase):
    """整份檔：四 TF 齊全、issues 會逐條點名。"""

    def _doc(self, **over):
        """一份全部新鮮、全部落 33 隻年代的檔（源時戳全部以 broker 時間寫）。"""
        doc = {
            "success": True,
            "timestamp": "2026.12.16 12:00",
            "data": {"D1": dict(NEUTRAL_33), "H4": dict(H4_POST33),
                     "H1": dict(NEUTRAL_33), "M30": dict(NEUTRAL_33)},
            "data_timestamps": {
                "D1": broker_ts(datetime(2026, 12, 16, 11, 0)),
                "H4": broker_ts(datetime(2026, 12, 16, 11, 55)),
                "H1": broker_ts(datetime(2026, 12, 16, 11, 59)),
                "M30": broker_ts(datetime(2026, 12, 16, 11, 30)),
            },
        }
        doc.update(over)
        return doc

    def test_all_fresh_and_consistent_is_ok(self):
        report = check_document(self._doc(), now=REF_NOW)
        self.assertTrue(report["ok"], report["summary"])
        self.assertEqual(report["issues"], [])

    def test_weekend_document_is_not_stale(self):
        """整份檔在週一早上睇（源時戳停在週五晚）——唔准紅。"""
        doc = self._doc()
        for tf in ("H4", "H1", "M30"):
            doc["data_timestamps"][tf] = broker_ts(datetime(2026, 12, 18, 22, 0))
        doc["data_timestamps"]["D1"] = broker_ts(datetime(2026, 12, 18, 21, 0))
        report = check_document(doc, now=datetime(2026, 12, 21, 8, 30))
        self.assertEqual(report["issues"], [], report["summary"])

    def test_issue_strings_name_the_timeframe(self):
        doc = self._doc()
        doc["data"]["M30"] = dict(M30_PRE32)
        doc["data_timestamps"]["M30"] = "2026.10.19 11:27"
        report = check_document(doc, now=REF_NOW)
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
        bridge = broker_ts(datetime(2026, 12, 15, 9, 0))   # 週二 09:00 HKT
        doc["data_timestamps"]["M30"] = bridge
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

    def _ok_doc(self):
        return {"timestamp": "2026.12.16 12:00",
                "data": {tf: dict(NEUTRAL_33) for tf in ("D1", "H4", "H1", "M30")},
                "data_timestamps": {tf: broker_ts(datetime(2026, 12, 16, 11, 30))
                                    for tf in ("D1", "H4", "H1", "M30")}}

    def test_fail_returns_1(self):
        doc = self._ok_doc()
        doc["data"]["D1"] = dict(M30_PRE32)
        doc["data_timestamps"]["D1"] = "2026.06.12 15:17"
        with tempfile.TemporaryDirectory() as d:
            path = self._write(d, doc)
            self.assertEqual(main(["--data", path, "--now", "2026.12.16 12:00"]), 1)

    def test_pass_returns_0(self):
        with tempfile.TemporaryDirectory() as d:
            path = self._write(d, self._ok_doc())
            self.assertEqual(main(["--data", path, "--now", "2026.12.16 12:00"]), 0)

    def test_missing_file_returns_2(self):
        self.assertEqual(main(["--data", "no_such_file.json"]), 2)

    def test_bad_now_returns_2(self):
        self.assertEqual(main(["--data", "x.json", "--now", "不是時間"]), 2)

    def test_json_output_is_parseable(self):
        with tempfile.TemporaryDirectory() as d:
            path = self._write(d, self._ok_doc())
            import io
            from contextlib import redirect_stdout
            buf = io.StringIO()
            with redirect_stdout(buf):
                main(["--data", path, "--now", "2026.12.16 12:00", "--json"])
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["ok"])
            self.assertEqual(set(payload["timeframes"]), {"D1", "H4", "H1", "M30"})
            # 校準參數要落 JSON，CI 才可以在 log 看到用咗邊個時區假設
            self.assertEqual(payload["broker_offset_hours"], BROKER_TO_HKT_HOURS)

    def test_broker_offset_cli_knob(self):
        with tempfile.TemporaryDirectory() as d:
            path = self._write(d, self._ok_doc())
            self.assertEqual(
                main(["--data", path, "--now", "2026.12.16 12:00",
                      "--broker-offset-hours", "5"]), 0)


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
        # Active TFs must always be judged; M30 may be present (before the
        # 2026-12-15 retirement) or absent (after) — both are valid.
        self.assertTrue({"D1", "H4", "H1"} <= set(report["timeframes"]))
        self.assertTrue(set(report["timeframes"]) <= {"D1", "H4", "H1", "M30"})
        for tf, row in report["timeframes"].items():
            self.assertTrue(row["issues"] or row["invariant_ok"], tf)


class RetiredTimeframeTest(unittest.TestCase):
    """2026-12-15 CCY 六步第四步：M30 停用，但唔准靜靜放過舊文件嘅 M30。"""

    def _doc_without_m30(self):
        return {
            "timestamp": "2026.12.16 12:00",
            "data": {"D1": dict(NEUTRAL_33), "H4": dict(H4_POST33),
                     "H1": dict(NEUTRAL_33)},
            "data_timestamps": {
                "D1": broker_ts(datetime(2026, 12, 16, 11, 0)),
                "H4": broker_ts(datetime(2026, 12, 16, 11, 55)),
                "H1": broker_ts(datetime(2026, 12, 16, 11, 59)),
            },
        }

    def test_absent_retired_m30_is_not_missing_tf(self):
        report = check_document(self._doc_without_m30(), now=REF_NOW)
        self.assertTrue(report["ok"], report["summary"])
        self.assertNotIn("M30", report["timeframes"])
        self.assertFalse(any("M30" in i for i in report["issues"]), report["issues"])
        self.assertNotIn("M30", report["summary"])

    def test_present_stale_m30_is_still_checked_and_named(self):
        """舊文件仍有 M30 → 照舊檢查（唔會因為 M30 退休而當佢冇事）。"""
        doc = self._doc_without_m30()
        doc["data"]["M30"] = dict(M30_PRE32)
        doc["data_timestamps"]["M30"] = "2026.10.19 11:27"
        report = check_document(doc, now=REF_NOW)
        self.assertIn("M30", report["timeframes"])
        self.assertIn("M30:stale", report["issues"])
        self.assertIn("M30:regime_contradiction", report["issues"])

    def test_m30_only_in_timestamps_is_still_not_skipped(self):
        """停用判斷要 data 同 timestamp 兩樣都冇；只係缺 data 仍然係 missing_tf。"""
        doc = self._doc_without_m30()
        doc["data_timestamps"]["M30"] = broker_ts(datetime(2026, 12, 16, 11, 30))
        report = check_document(doc, now=REF_NOW)
        self.assertIn("M30", report["timeframes"])
        self.assertIn("M30:missing_tf", report["issues"])

    def test_unknown_extra_tf_is_still_checked(self):
        doc = self._doc_without_m30()
        doc["data"]["M15"] = dict(NEUTRAL_33)
        doc["data_timestamps"]["M15"] = broker_ts(datetime(2026, 12, 16, 11, 45))
        report = check_document(doc, now=REF_NOW)
        self.assertIn("M15", report["timeframes"])
        self.assertIn("M15", report["summary"])


if __name__ == "__main__":
    unittest.main()
