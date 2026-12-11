# 原始報告：批次 `12100843`（2026-12-11）

Round 3 回測原檔，**未加工、未改名、原 TaskID**。

| 項目 | 值 |
|---|---|
| BatchName | `12100843` |
| 執行時間 | 2026-12-10 21:38 → 2026-12-11 05:14（本機時間） |
| run 數 | 73（`.htm` ＋ `.json` 各 73） |
| 去重後有效 | 60 |
| 規格 | `Spread=-1`、`UseTickData=true`、`TestModel=0`、$5,000、`2024-01-01`→`2026-12-08` |
| 圖表 TF | **M5**（全部 73 個，派工表原要求 H1／H4／M30） |

## 檔案說明

- `*.htm.gz`：MT4 原始報告（Backtest report），**逐檔 gzip 無損壓縮**（compresslevel 9）。解壓後與 `C:\BTMatrixBase\Reports\12100843\*.htm` 位元組完全相同。
- `*.json`：BT Matrix 的 TaskInfo，未壓縮，記錄實際參數（`Spread`、`UseTickData`、`TestPeriod`、`FromDate`／`ToDate`、`SetFilePath` 等），是規格核實的唯一權威來源。

## 校驗

- 抽樣 6 個 `.htm.gz` 解壓後比對 SHA-256：**6/6 MATCH**
- 抽樣 3 個 `.json` 比對 SHA-256：**3/3 MATCH**
- 全部路徑使用正斜線，**0 個含反斜線**

## 重要提示

73 個 run 之中有 **12 組重跑**（同一 base TaskID 執行多次），同一 set 同一品種的結果差異可達 **4,800**。詳見 `exchange/from_bt/20261211_BT_RESULT_12100843.md` 第二節。**下結論前必須先解決重跑差異。**
