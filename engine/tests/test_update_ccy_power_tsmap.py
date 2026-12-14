"""`scripts/update_ccy_power.py` 的 ts_map 測試（2026-12-15，CCY 六步 第一步）。

背景（卡 #18 發現 2）：
  `read_csv()` 逐行倒掃揀「ccy1_name、ccy3_name 都係真幣」嘅最新有效行，
  但舊版 `ts_map` 用 `rows[-1]['timestamp']`（檔案最後一行）。
  真機 ccy_power_reader.csv 嘅 M30 最後幾行係壞行（`BUY/SELL` 唔係幣），
  所以 M30 時戳被報成 `2026.10.19 11:27`，實際揀中嗰行係 `2026.10.16 17:56`
  —— 時戳錯 3 日，同數值（32 隻年代）互相矛盾。

測試全部離線：用 tempfile 建 fixture CSV，唔依賴任何 live 檔案。
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO_ROOT, "scripts"))
sys.path.insert(0, REPO_ROOT)

import update_ccy_power as ucp  # noqa: E402

HEADER = (
    "timestamp,timeframe,"
    "ccy1_name,ccy1_power,ccy2_name,ccy2_power,ccy3_name,ccy3_power,"
    "ccy4_name,ccy4_power,ccy5_name,ccy5_power,ccy6_name,ccy6_power,"
    "ccy7_name,ccy7_power,ccy8_name,ccy8_power,ccy9_name,ccy9_power\n"
)

VALID_ROW = (
    "{ts},{tf},XAU,6.7500,CAD,6.4300,CHF,5.4300,GBP,5.4300,AUD,5.1300,"
    "JPY,3.7500,NZD,3.2900,EUR,3.0000,USD,2.7500\n"
)
# 真機 M30 壞行形態：ccy3=BUY、ccy4=SELL，其餘空白
CORRUPT_ROW = (
    "{ts},{tf},CHF,6.1400,EUR,4.6300,BUY,0.0000,SELL,1.5200,"
    ",0.0000,,0.0000,,0.0000,,0.0000,,0.0000\n"
)


def _write_csv(d, text):
    p = os.path.join(d, "ccy_power_reader.csv")
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return p


class _PatchedPaths(unittest.TestCase):
    """把 script 嘅全域路徑指去唔存在嘅位置，避免讀到真機檔案。"""

    def setUp(self):
        self._orig = (ucp.READER_CSV_PATH, ucp.DB_PATH, ucp.CSV_PATH, ucp.DATA_JSON)
        tmp = tempfile.mkdtemp()
        missing = os.path.join(tmp, "does_not_exist")
        ucp.READER_CSV_PATH = missing
        ucp.DB_PATH = missing
        ucp.CSV_PATH = missing
        ucp.DATA_JSON = os.path.join(tmp, "data.json")

    def tearDown(self):
        ucp.READER_CSV_PATH, ucp.DB_PATH, ucp.CSV_PATH, ucp.DATA_JSON = self._orig


class TsMapPickedRowTests(_PatchedPaths):
    def test_retired_m30_rows_are_ignored_even_with_valid_rows(self):
        """CCY 六步第四步：M30 停用——reader CSV 內 M30 行（好行或壞行）
        一律唔再入 data / ts_map；其餘 TF 照讀。"""
        with tempfile.TemporaryDirectory() as d:
            text = HEADER
            text += VALID_ROW.format(ts="2026.12.14 21:55", tf="H1")
            text += VALID_ROW.format(ts="2026.12.14 21:58", tf="H4")
            text += VALID_ROW.format(ts="2026.10.16 17:50", tf="M30")
            text += VALID_ROW.format(ts="2026.10.16 17:56", tf="M30")
            text += CORRUPT_ROW.format(ts="2026.10.19 11:19", tf="M30")
            text += CORRUPT_ROW.format(ts="2026.10.19 11:24", tf="M30")
            text += CORRUPT_ROW.format(ts="2026.10.19 11:27", tf="M30")
            ucp.READER_CSV_PATH = _write_csv(d, text)

            data, _rows, ts_map = ucp.read_csv()

        self.assertEqual(set(data), {"H1", "H4"})
        self.assertEqual(ts_map, {"H1": "2026.12.14 21:55", "H4": "2026.12.14 21:58"})
        self.assertNotIn("M30", data)
        self.assertNotIn("M30", ts_map)

    def test_timestamp_only_valid_tf_reported(self):
        """一個 TF 全部係壞行 → 唔應該出現在 data 或 ts_map。"""
        with tempfile.TemporaryDirectory() as d:
            text = HEADER
            text += VALID_ROW.format(ts="2026.12.14 21:55", tf="H1")
            text += VALID_ROW.format(ts="2026.12.14 21:58", tf="H4")
            text += CORRUPT_ROW.format(ts="2026.10.19 11:27", tf="M30")
            ucp.READER_CSV_PATH = _write_csv(d, text)

            data, _rows, ts_map = ucp.read_csv()

        self.assertIn("H1", data)
        self.assertIn("H4", data)
        self.assertNotIn("M30", data)
        self.assertNotIn("M30", ts_map)

    def test_reference_reader_csv_drops_m30_and_keeps_d1_h4_h1(self):
        """repo 內真參考檔（ccy_backtest/ref/ccy_power_reader.csv）回歸：
        18,166 行 M30 全部唔入（最後有效 17:56、之後 167 行壞行）；
        D1/H4/H1 時戳用被揀中嗰行（D1 2026.06.12 15:17、H4/H1 2026.11.20 23:53）。"""
        ref = os.path.join(REPO_ROOT, "ccy_backtest", "ref", "ccy_power_reader.csv")
        if not os.path.exists(ref):
            self.skipTest("reference reader csv not in tree")
        ucp.READER_CSV_PATH = ref
        data, _rows, ts_map = ucp.read_csv()

        self.assertEqual(set(data), {"D1", "H4", "H1"})
        self.assertEqual(set(ts_map), {"D1", "H4", "H1"})
        self.assertEqual(ts_map["D1"], "2026.06.12 15:17")
        self.assertEqual(ts_map["H4"], "2026.11.20 23:53")
        self.assertEqual(ts_map["H1"], "2026.11.20 23:53")
        self.assertAlmostEqual(data["D1"]["GBP"], 6.43)
        self.assertAlmostEqual(data["H4"]["JPY"], 7.25)


class FreshnessDocumentTests(_PatchedPaths):
    """data.json 逐 TF stale 標記（卡 #18 驗收：D1/M30 帶 stale:true、頂層 timestamp
    唔再暗示全部即時、H1/H4 內容唔變）。"""

    NOW = datetime(2026, 12, 16, 12, 0)

    #: 2026-12-16 11:55 HKT = broker 05:55（UTC+2）
    def _fresh_data(self):
        h4 = {"NZD": 6.29, "USD": 6.13, "JPY": 5.13, "CAD": 5.00, "XAU": 4.60,
              "AUD": 4.38, "CHF": 3.14, "EUR": 3.13, "GBP": 2.88}   # Σ 297.21
        h1 = {c: 4.5 for c in ("USD", "EUR", "JPY", "GBP", "AUD", "CAD", "CHF", "NZD", "XAU")}
        d1 = {"GBP": 6.43, "USD": 5.88, "EUR": 5.75, "JPY": 4.88, "XAU": 4.25,
              "CAD": 3.29, "NZD": 3.29, "AUD": 3.25, "CHF": 3.14}       # 32 隻年代
        m30 = {"XAU": 6.75, "CAD": 6.43, "CHF": 5.43, "GBP": 5.43, "AUD": 5.13,
               "JPY": 3.75, "NZD": 3.29, "EUR": 3.00, "USD": 2.75}
        return ({"D1": d1, "H4": h4, "H1": h1, "M30": m30},
                {"D1": "2026.06.12 15:17", "H4": "2026.12.16 05:55",
                 "H1": "2026.12.16 05:59", "M30": "2026.10.16 17:56"})

    def test_stale_flags_match_health_gate_and_top_timestamp_is_source_time(self):
        data, ts_map = self._fresh_data()
        doc, report = ucp.build_data_document(data, ts_map, now=self.NOW)

        # M30 已停用：build_data_document 喺文件邊界丟走 M30（六步第四步）
        self.assertNotIn("M30", doc["data"])
        self.assertNotIn("M30", doc["data_timestamps"])
        self.assertNotIn("M30", doc["stale"])
        self.assertEqual(set(doc["data"]), {"D1", "H4", "H1"})
        self.assertEqual(doc["stale"], {"D1": True, "H4": False, "H1": False})
        self.assertEqual(doc["fresh_timeframes"], ["H1", "H4"])
        self.assertEqual(doc["stale_timeframes"], ["D1"])
        # 頂層 timestamp 係新鮮 TF 的真源時戳（唔係 wall clock 2026.12.16 12:00）
        self.assertEqual(doc["timestamp"], "2026.12.16 05:59")
        self.assertEqual(doc["timestamp_kind"], "latest_fresh_source")
        self.assertEqual(doc["generated_at"], "2026.12.16 12:00")
        # 健康報告同 CLI 閘同一份判據（D1 紅、H4/H1 綠）
        self.assertFalse(report["ok"])
        self.assertIn("D1:stale", report["issues"])
        self.assertFalse(any("M30" in i for i in report["issues"]), report["issues"])
        self.assertFalse(report["timeframes"]["H4"]["issues"])
        self.assertFalse(report["timeframes"]["H1"]["issues"])
        self.assertEqual(set(report["timeframes"]), {"D1", "H4", "H1"})
        # H1/H4 內容逐位不變
        self.assertEqual(doc["data"]["H4"], data["H4"])
        self.assertEqual(doc["data"]["H1"], data["H1"])

    def test_all_fresh_sets_ts_kind_and_no_issue(self):
        data, ts_map = self._fresh_data()
        ts_map = {"D1": "2026.12.16 05:50", "H4": "2026.12.16 05:55",
                  "H1": "2026.12.16 05:59"}
        data = {tf: {c: 4.5 for c in data["H4"]} for tf in ("D1", "H4", "H1")}
        doc, report = ucp.build_data_document(data, ts_map, now=self.NOW)
        self.assertTrue(report["ok"], report["summary"])
        self.assertEqual(doc["fresh_timeframes"], ["D1", "H1", "H4"])
        self.assertEqual(doc["stale_timeframes"], [])
        self.assertEqual(doc["timestamp"], "2026.12.16 05:59")
        self.assertEqual(doc["timestamp_kind"], "latest_fresh_source")

    def test_exit_code_zero_when_only_stale_tfs_have_issues(self):
        """卡 #18：D1 未修好前唔准停 H4/H1 出稿 ⇒ 預設 exit 0。"""
        data, ts_map = self._fresh_data()
        _doc, report = ucp.build_data_document(data, ts_map, now=self.NOW)
        self.assertFalse(report["ok"])
        self.assertEqual(ucp.health_exit_code(report), 0)
        # 嚴格模式（cron 想紅燈）先 exit 1
        self.assertEqual(ucp.health_exit_code(report, strict=True), 1)

    def test_exit_code_one_when_live_tf_broken(self):
        data, ts_map = self._fresh_data()
        # H4 時戳 3 日前 ⇒ H4 自己 stale（mock now 唔會令它 fresh）
        ts_map["H4"] = "2026.12.11 05:55"
        _doc, report = ucp.build_data_document(data, ts_map, now=self.NOW)
        self.assertIn("H4:stale", report["issues"])
        self.assertEqual(ucp.health_exit_code(report), 1)

    def test_update_data_json_writes_file_with_stale_flags(self):
        data, ts_map = self._fresh_data()
        with tempfile.TemporaryDirectory() as d:
            ucp.DATA_JSON = os.path.join(d, "data.json")
            ucp.update_data_json(data, ts_map, now=self.NOW)
            with open(ucp.DATA_JSON, encoding="utf-8") as fh:
                doc = json.load(fh)
        self.assertEqual(doc["stale"]["D1"], True)
        self.assertEqual(doc["stale"]["H4"], False)
        self.assertEqual(doc["timestamp"], "2026.12.16 05:59")
        # M30 已停用：唔再寫入 data / data_timestamps / health issues
        self.assertNotIn("M30", doc["data"])
        self.assertNotIn("M30", doc["data_timestamps"])
        # D1 stale + fake_refresh（M30 已退休，唔再有 M30 兩條）
        self.assertEqual(doc["health"]["issues"], ["D1:stale", "D1:fake_refresh"])


if __name__ == "__main__":
    unittest.main()
