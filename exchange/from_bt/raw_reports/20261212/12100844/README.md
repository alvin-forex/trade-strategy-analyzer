# 原始報告：批次 `12100844`（MKDB 六變體 ＋ S10）

**未加工、未改名、原 TaskID。**

| 項目 | 值 |
|---|---|
| BatchName | `12100844` |
| 執行時間 | 2026-12-12 04:42 → 11:32（已停止） |
| run 數 | 196（`.htm` 196 ＋ `.json` 196） |
| 未完成 | 10（XAUEUR／XAUAUD／XAUJPY，TDS 無 tick 資料，見下） |
| 去重後有效 | 182 |
| 規格 | `Spread=-1`、`TestModel=0`、$5,000、`2024-01-01`→`2026-12-08` |
| 圖表 TF | M5 168／H1 14／M30 14 |

## 檔案說明

- `*.htm.gz`：MT4 原始報告，逐檔 gzip 無損壓縮。解壓後與 `C:\BTMatrixBase\Reports\12100844\*.htm` 位元組完全相同。
- `*.json`：BT Matrix TaskInfo，記錄實際參數（`Spread`、`TestPeriod`、`FromDate`／`ToDate`、`SetFilePath`），規格核實的唯一權威來源。

## 10 個未完成任務（重要）

`XAUEUR`／`XAUAUD`／`XAUJPY` 三個品種**冇 tick 資料**：

- 10/10 個 `.fxt` 都係 0 bytes（`\Engines\<id>\tester\history\<SYMBOL><TF>_0.fxt`）
- `C:\BTMatrixBase\Mother\config\tds.config` 只設定 `EURUSD`／`AUDCAD`／`XAUUSD`／`EURCHF`／`XAGUSD`
- CPU 實測 idle（每 90 秒升 <1 CPU 秒），非回測中

呢 10 個任務會永久佔住 terminal 同隊列，需在 BT Matrix GUI 人手 Remove。

## 重點結果

- **M2Strict_X1Trail**：+5,306.65（21/28 正，最差 −492.57，DD 全 ≤20.4%）— 建議列為基準線
- **M3NoMacd**：−9,977.03／−14,353.11 — 建議剔除
- **X1Trail > X2BEWide** 三組設定全勝（M2Strict 24/28）
- **S10**：843 全 NoTrade 係 set 的 `MaxSpread=0` 造成，已改 `5.0`，本批正常交易

詳見 `exchange/from_bt/20261212_BT_RESULT_12100844.md`。
