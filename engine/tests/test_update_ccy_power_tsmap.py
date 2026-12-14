"""`scripts/update_ccy_power.py` 的 ts_map 測試（2026-12-15，CCY 六步 第一步）。

背景（卡 #18 發現 2）：
  `read_csv()` 逐行倒掃揀「ccy1_name、ccy3_name 都係真幣」嘅最新有效行，
  但舊版 `ts_map` 用 `rows[-1]['timestamp']`（檔案最後一行）。
  真機 ccy_power_reader.csv 嘅 M30 最後幾行係壞行（`BUY/SELL` 唔係幣），
  所以 M30 時戳被報成 `2026.10.19 11:27`，實際揀中嗰行係 `2026.10.16 17:56`
  —— 時戳錯 3 日，同數值（32 隻年代）互相矛盾。

測試全部離線：用 tempfile 建 fixture CSV，唔依賴任何 live 檔案。
"""
import os
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO_ROOT, "scripts"))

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
        self._orig = (ucp.READER_CSV_PATH, ucp.DB_PATH, ucp.CSV_PATH)
        tmp = tempfile.mkdtemp()
        missing = os.path.join(tmp, "does_not_exist")
        ucp.READER_CSV_PATH = missing
        ucp.DB_PATH = missing
        ucp.CSV_PATH = missing

    def tearDown(self):
        ucp.READER_CSV_PATH, ucp.DB_PATH, ucp.CSV_PATH = self._orig


class TsMapPickedRowTests(_PatchedPaths):
    def test_m30_timestamp_follows_picked_valid_row_not_corrupt_last_row(self):
        with tempfile.TemporaryDirectory() as d:
            text = HEADER
            # H1：正常幾行
            text += VALID_ROW.format(ts="2026.12.14 21:55", tf="H1")
            # M30：兩行有效，之後三行壞行（模擬真機）
            text += VALID_ROW.format(ts="2026.10.16 17:50", tf="M30")
            text += VALID_ROW.format(ts="2026.10.16 17:56", tf="M30")
            text += CORRUPT_ROW.format(ts="2026.10.19 11:19", tf="M30")
            text += CORRUPT_ROW.format(ts="2026.10.19 11:24", tf="M30")
            text += CORRUPT_ROW.format(ts="2026.10.19 11:27", tf="M30")
            ucp.READER_CSV_PATH = _write_csv(d, text)

            data, _rows, ts_map = ucp.read_csv()

        # 時戳要係揀中嗰行（17:56），唔係檔案最後一行（10-19 11:27）
        self.assertEqual(ts_map["M30"], "2026.10.16 17:56")
        self.assertEqual(ts_map["H1"], "2026.12.14 21:55")
        # 數值都係嗰行（XAU 6.75 / USD 2.75）
        self.assertAlmostEqual(data["M30"]["XAU"], 6.75)
        self.assertAlmostEqual(data["M30"]["USD"], 2.75)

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

    def test_reference_reader_csv_m30_picked_ts(self):
        """repo 內真參考檔（ccy_backtest/ref/ccy_power_reader.csv）回歸：
        M30 揀中行 = 2026.10.16 17:56，唔係壞行 2026.10.19 11:27。"""
        ref = os.path.join(REPO_ROOT, "ccy_backtest", "ref", "ccy_power_reader.csv")
        if not os.path.exists(ref):
            self.skipTest("reference reader csv not in tree")
        ucp.READER_CSV_PATH = ref
        data, _rows, ts_map = ucp.read_csv()

        self.assertEqual(ts_map["M30"], "2026.10.16 17:56")
        self.assertEqual(ts_map["D1"], "2026.06.12 15:17")
        self.assertAlmostEqual(data["M30"]["XAU"], 6.75)
        self.assertAlmostEqual(data["M30"]["GBP"], 5.43)


if __name__ == "__main__":
    unittest.main()
