# 原始報告：批次 `12100844`（第三波更新）

**未加工、未改名、原 TaskID。**

| 項目 | 值 |
|---|---|
| BatchName | `12100844` |
| 執行時間 | 2026-12-12 04:42 → 仍在跑（快照 2026-12-13 13:00） |
| run 數 | **784**（`.htm` 782 ＋ `.json` 784） |
| 已建任務 | 793 |
| 無報告 | 2（`S10_C_XAU_Pyramid` × GBPAUD／USDJPY，M30） |
| 零交易 | 107 |
| 爆倉（DD ≥90%） | 5，全部 AUDCHF × H3_DW |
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
| 2026-12-13 通宵 | +476 | 第三波（H2／H3 擴品種、E2Deep／E3Fast 擴品種、H4_S10 擴品種） |

## 重要提示

1. **`AUDCHF` 係毒藥**：35 個 H3 run 合計 −42,878，全批 5 個爆倉（DD 90.6–105.5%）全部係佢。歷史檔正常（M1 2,214 KB ≈ CADCHF 2,210 KB），**唔係數據問題**。
2. **剔除 AUDCHF 後 H3_DW 轉正 +7,068.47**，且 FBE0 勝 FBE1（−2,494.72）。
3. **`H2_MKDFast3L` 收檔建議**：96 個 run 只有 14 個正，合計 −58,841。
4. **`H4_S10` 84 個 run 全部零交易**，佔全批 10.7%，疑與 `MaxSpread` 有關（未確認）。
5. **XAUEUR／XAUAUD／XAUJPY（11 個 run）零資訊量**：`.fxt` 全部 0 bytes，11 份報告於 15:24:33–15:24:50 十七秒內一齊寫出、全部 0 交易——被中止後寫的空報告。
6. **`12100843` 的 S10 全 NoTrade 係 `MaxSpread=0` 造成**（set 已改 5.0）。
7. 本批仍在跑，數字為快照。

詳見 `exchange/from_bt/20261212_BT_RESULT_12100844.md`、`..._ADDENDUM.md`、`20261213_..._ADDENDUM2.md`。
