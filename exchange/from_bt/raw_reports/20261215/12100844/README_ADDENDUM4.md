# 原始報告：批次 `12100844` — ADDENDUM 4 新增（2026-12-15 晏晝）

**未加工、未改名、原 TaskID。** 本檔只描述 ADDENDUM 4 新增嘅 79 份；ADDENDUM 3（同日 08:15，122 份 S10）見同目錄 `README.md`。

| 項目 | 值 |
|---|---|
| BatchName | `12100844` |
| 交付 | 2026-12-15 21:45（ADDENDUM 4；上次 `10c999ba` ADDENDUM 3） |
| 新增 run 數 | **79**（`.json` 79 ＋ `.htm.gz` 79） |
| 規格 | `Spread=-1`、`Every tick`、$5,000、`2024-01-01`→`2026-12-08` |

## 內容（本輪新增）

| Expert | Set | 份數 | 正 Net／負 Net | Net 合計 |
|---|---|---:|---|---:|
| Dragon Wave v2.10 | `[M15]_Elite_DW_21698_ATR150_VirtTP` | 19 | 16／3 | +8,273.18 |
| Dragon Wave v2.10 | `[M15]_Elite_DW_34259_Fib1618_VirtTP` | 19 | 17／2 | +8,423.33 |
| Dragon Wave v2.10 | 其餘 13 個 `H3_DW` sets（6 個 H1＋7 個 M15） | 23 | 18／5 | +2,084.00 |
| S10 v3.00 | `S10_C_XAU_Pyramid` | 8 | 4／4 | +1,612.09 |
| S10 v3.00 | `[H1]_Elite_S10_C_XAU_Pyramid_Spread50` | 10 | 2／8 | −3,934.91 |

- 79 份全部 `ReportStatus=0`（OK）。
- 最差一份：`12100844_AUDNZD_M15_[M15]_Elite_DW_21698_ATR150_VirtTP_1797308629853`（Net −4,740.49）；最好一份：`12100844_GBPCAD_M15_[M15]_Elite_DW_21698_ATR150_VirtTP_1797312647437`（Net +1,748.56）。

## 檔案說明

- `*.htm.gz`：MT4 原始報告，逐檔 gzip 無損壓縮，解壓後與 `C:\BTMatrixBase\Reports\12100844\*.htm` 位元組相同（roundtrip 0 mismatch）。
- `*.json`：BT Matrix TaskInfo 原檔。
- 索引：`exchange/from_bt/bt_manifest_20261215_add4.csv`

—— BT 2026-12-15
