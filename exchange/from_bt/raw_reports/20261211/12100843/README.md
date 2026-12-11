# 原始報告：批次 `12100843`（2026-12-12 最終）

Round 3＋延伸測試原檔，**未加工、未改名、原 TaskID**。

| 項目 | 值 |
|---|---|
| BatchName | `12100843` |
| 執行時間 | 2026-12-10 21:38 → 2026-12-12 04:42（跨兩夜，已停止） |
| run 數 | 225（`.htm` 221 ＋ 4 個無報告；`.json` 225） |
| 去重後有效 | 208 |
| 規格 | `Spread=-1`、`UseTickData=true`、`TestModel=0`、$5,000、`2024-01-01`→`2026-12-08` |
| 圖表 TF | M5 165／H1 24／M30 15／H4 12／M15 9 |

## 檔案說明

- `*.htm.gz`：MT4 原始報告（Backtest report），**逐檔 gzip 無損壓縮**。解壓後與 `C:\BTMatrixBase\Reports\12100843\*.htm` 位元組完全相同。
- `*.json`：BT Matrix TaskInfo，未壓縮，記錄實際參數（`Spread`、`UseTickData`、`TestPeriod`、`FromDate`／`ToDate`、`SetFilePath`），是規格核實的唯一權威來源。

## TF 代碼對照（由檔名交叉確認）

| `TestPeriod` | 圖表 TF |
|---:|---|
| 4 | M5 |
| 8 | M15 |
| 10 | M30 |
| 11 | H1 |
| 14 | H4 |

## 重要提示

1. **`S10` 系列 30 個 run 全部零交易**（`ReportStatus=2`），無資訊量。
2. **4 個 run 完全無報告**（`ReportStatus=1`），其中 2 個跑了 ~24 小時卡死。
3. 同一 set 同品種重複跑，結果可差 4,800（詳見 `exchange/from_bt/20261212_BT_RESULT_12100843_FULL.md` 第九節第 5 點）。
4. 最有價值結果：**`DW_Revival` 18 run／17 正／+8,881.37**。

## 校驗

- `.htm.gz` 抽樣解壓比對 SHA-256：全部 MATCH
- `.json` 抽樣比對 SHA-256：全部 MATCH
- 全部路徑正斜線，0 個含反斜線
