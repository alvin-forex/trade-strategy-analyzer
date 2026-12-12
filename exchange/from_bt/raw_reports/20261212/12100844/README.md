# 原始報告：批次 `12100844`（第二波更新）

**未加工、未改名、原 TaskID。**

| 項目 | 值 |
|---|---|
| BatchName | `12100844` |
| 執行時間 | 2026-12-12 04:42 → 仍在跑（快照 18:50） |
| run 數 | **309**（`.htm` 305 ＋ `.json` 309） |
| 已建任務 | 318（待跑 10） |
| 無報告 | 4（`S10_C_XAU_Pyramid` × CHFJPY／EURAUD／GBPAUD／USDJPY，M30） |
| 零交易 | 24 |
| 規格 | `Spread=-1`、`TestModel=0`、$5,000、`2024-01-01`→`2026-12-08` |
| 圖表 TF | M5 為主，另有 H1／M15／M30 |

## 檔案說明

- `*.htm.gz`：MT4 原始報告，逐檔 gzip 無損壓縮。解壓後與 `C:\BTMatrixBase\Reports\12100844\*.htm` 位元組完全相同。
- `*.json`：BT Matrix TaskInfo，記錄實際參數（`Spread`、`TestPeriod`、`FromDate`／`ToDate`、`SetFilePath`），規格核實的唯一權威來源。

## 交付歷史

| 日期 | run 數 | 說明 |
|---|---:|---|
| 2026-12-12 早 | 196 | 首批（6 個 MKDB E1Std 變體 ＋ S10 A/B） |
| 2026-12-12 晚 | +109 | 第二波（H2 MKDFast3L、H3 DW 三系列、H4 S10、MKDB E2Deep/E3Fast、XAU 交叉盤） |

## 重要提示

1. **XAUEUR／XAUAUD／XAUJPY（11 個 run）零資訊量**：`.fxt` 全部 0 bytes（TDS 無該品種 tick 資料），11 份報告於 15:24:33–15:24:50 十七秒內一齊寫出，全部 0 交易——係被中止後寫的空報告，唔係回測結果。
2. **`H4_S10` 7 個 run 全部 0 交易**，疑與 `MaxSpread` 設定有關（未確認）。
3. **`12100843` 的 S10 全 NoTrade 係 `MaxSpread=0` 造成**（set 已改 5.0），詳見 `20261212_BT_RESULT_12100843_FULL.md` 與 `20261212_BT_RESULT_12100844.md` 第〇節。
4. 本批仍在跑，數字為快照。

詳見 `exchange/from_bt/20261212_BT_RESULT_12100844.md` 及 `..._ADDENDUM.md`。
