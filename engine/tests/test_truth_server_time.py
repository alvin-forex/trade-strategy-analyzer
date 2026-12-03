"""`server_time` 欄位支援測試（紅先寫，後修）。

背景（實測 2026-12-02 23:xx）
----------------------------
AC 交過三批真值，欄名唔一致：

```
11-26 批  panel_truth_H1_last20.csv : time,tf,AUD,...
11-30 批  panel_truth_H4_last40.csv : server_time,tf,USD,...
12-01 批  panel_truth_H4_last20.csv : server_time,tf,USD,...
```

`read_truth_stamps()` 同 `read_truth()` 原本只認 `time` / `timestamp`，
所以 11-30 同 12-01 兩批**靜靜回傳空 list**。呢個唔係「冇料」——
而係「有料但讀唔到」，兩者必須分開。若唔修，三 TF 報表會把
「真值檔冇任何時點」當成 `MISSING_TRUTH`，令人以為 AC 冇交貨。
"""
import os
import tempfile
import unittest

from engine.count_parity import read_truth
from engine.parity_coverage import read_truth_stamps


def _write(text):
    d = tempfile.mkdtemp()
    p = os.path.join(d, "t.csv")
    with open(p, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    return p


class ReadTruthStampsServerTimeTests(unittest.TestCase):
    def test_reads_server_time_column(self):
        p = _write("server_time,tf,USD\n2026.11.30 07:08,H4,5.0\n2026.11.30 07:12,H4,5.1\n")
        self.assertEqual(read_truth_stamps(p),
                         ["2026.11.30 07:08", "2026.11.30 07:12"])

    def test_time_column_still_wins_first(self):
        """兩欄同時存在時，`time` 優先（保持既有行為）。"""
        p = _write("time,server_time,tf,USD\n2026.11.26 15:36,2026.11.26 17:36,H1,5.0\n")
        self.assertEqual(read_truth_stamps(p), ["2026.11.26 15:36"])


class ReadTruthServerTimeTests(unittest.TestCase):
    def test_read_truth_reads_server_time(self):
        p = _write("server_time,tf,USD,EUR\n2026.11.30 07:08,H4,5.0,4.5\n")
        rows = read_truth(p)
        self.assertEqual(len(rows), 1)
        label, values = rows[0]
        self.assertEqual(label, "2026.11.30 07:08")
        self.assertAlmostEqual(values["USD"], 5.0)
        self.assertAlmostEqual(values["EUR"], 4.5)

    def test_real_ac_h4_file_is_not_empty(self):
        """真實 AC 檔（若喺 repo 內）必須讀得到嘢——防止再次靜靜變空。"""
        p = os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
            "exchange", "from_autoclaw",
            "20261130_1730_[AC]M1補收＋H4D1真值收割", "truth",
            "panel_truth_H4_last40.csv")
        if not os.path.exists(p):
            self.skipTest("樣本檔唔喺 tree（CI 可能精簡過）")
        self.assertEqual(len(read_truth(p)), 40)
        self.assertEqual(len(read_truth_stamps(p)), 40)


if __name__ == "__main__":
    unittest.main()
