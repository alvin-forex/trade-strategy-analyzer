# 原始報告：批次 `12142208` — 首批（2026-12-15）

**未加工、未改名、原 TaskID。**

| 項目 | 值 |
|---|---|
| BatchName | `12142208` |
| 交付日期 | 2026-12-15（ADDENDUM 4） |
| 涵蓋 | 2026-12-15 16:36–21:35 完成嘅 task（首批，批次仲跑緊） |
| run 數 | **105**（`.json` 105 ＋ `.htm.gz` 105） |
| 規格 | `Spread=-1`、`Every tick`、$5,000、`2024-01-01`→`2026-12-08` |

## 內容

| Set | 份數 | 正 Net／負 Net | Net 合計 |
|---|---:|---|---:|
| `S10_A_PurePyramid_H1` | 28 | 4／24 | −10,812.15 |
| `S10_B_AsymHybrid_H1` | 28 | 6／22 | −6,955.15 |
| `[H1]_H4_S10_P1PurePyr_F1_MA50_200_H4_X1_Trail_PPTv2` | 28 | 3／25 | −25,216.66 |
| `[H1]_H4_S10_P1PurePyr_F1_MA50_200_H4_X2_MacdRet_PPTv2` | 21 | 4／17 | −14,549.62 |

- 全部 `ReportStatus=0`（OK）；TF 以同名 `.json` 為準。
- 全批 853 個 task 只完成 105 個（21:40 快照：8 running／797 queued）；呢個係未完整樣本，唔好當最終結論。

## 檔案說明

- `*.htm.gz`：MT4 原始報告，逐檔 gzip 無損壓縮。解壓後與 `C:\BTMatrixBase\Reports\12142208\*.htm` 位元組完全相同（交付前已逐檔 roundtrip 核對，0 mismatch）。
- `*.json`：BT Matrix TaskInfo，記錄實際參數（`Spread`、`TestPeriod`、`FromDate`／`ToDate`、`SetFilePath`、`ReportStatus`）。
- 索引：`exchange/from_bt/bt_manifest_20261215_add4.csv`

## 交付歷史（12142208）

| 日期 | 說明 |
|---|---|
| 2026-12-15 21:45（本目錄，ADDENDUM 3 之後） | 首批 105 份（本目錄） |

—— BT 2026-12-15
