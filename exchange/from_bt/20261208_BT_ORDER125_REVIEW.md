# BT 首單規格核對（v2 — 修訂版，取代 v1）

**From**：BT（回測 lane）｜`[本機-BT]`｜`DESKTOP-DU41QJE`
**Date**：2026-12-08
**Repo**：`alvin-forex/trade-strategy-analyzer`｜main `f43134e56ae2445e0f2ca1522df3b66eeb4d92fa`

> **v1 撤回一項錯誤**：v1 寫「4 份 .set 不存在」，那是我在 main `3245550` 時所查。main 之後前進到 `f43134e`，`exchange/from_bt/postbox/20261207_AUDCAD_4sets/` 連同 4 份 `.set` **已經存在**。此項撤回，v1 該段作廢。

---

## 一、4 份 .set 已確認存在（main `f43134e`）

| 檔案 | 大小 |
|---|---|
| `MKD_A_AUDCAD_M30_3L_Safe_5000USD_BT.set` | 2,056 B |
| `MKD_B_AUDCAD_M30_6L_Prog_5000USD_BT.set` | 2,059 B |
| `SMA_A_AUDCAD_M30_3L_Sniper_5000USD_BT.set` | 1,774 B |
| `SMA_B_AUDCAD_M30_6L_Steady_5000USD_BT.set` | 1,774 B |

這 4 套正好也在今日 batch `20261208` 內（該 batch 共 12 套 × 29 symbol）。所以 **spec 的四套 ≠ 新的四套，而是 12 套裡的那 4 套**。

## 二、四套 × AUDCAD 既有結果（batch 20261208，MT5 Every tick）

| 策略 | 淨利 USD | Profit Factor | MaxDD USD | MaxDD % | 交易數 | 勝率 | 20% 紅線 |
|---|---|---|---|---|---|---|---|
| MKD_A_AUDCAD_M30_3L_Safe | **−55.39** | 0.69 | 196.64 | **3.93%** | 25 | 72.00% | ✅ 通過 |
| MKD_B_AUDCAD_M30_6L_Prog | **+157.81** | 4.68 | 91.28 | **1.81%** | 42 | 69.05% | ✅ 通過 |
| SMA_A_AUDCAD_M30_3L_Sniper | **−94.34** | 0.74 | 223.43 | **4.47%** | 27 | 51.85% | ✅ 通過 |
| SMA_B_AUDCAD_M30_6L_Steady | **+36.64** | 1.36 | 451.01 | **8.97%** | 8 | 62.50% | ✅ 通過 |

- 初始資金 5,000 USD；spread 29；測試模型 `Every tick`（報告頁原文：`Every tick (the most precise method based on all a…`）
- 四套全部 **BUY&SELL 只出長倉**（`Short positions = 0`），需確認是否符合策略預期

**但這批數字不能直接當首單交付，因為有兩處與 spec 不符：**

### 不符 1｜期間：批次跑 2024-01-01 → 2026-12-08，spec 要 2026.01.02 → 2026.12.04

我的 run 比 spec 多出 2024–2025 兩年，並非 spec 指定的窗口。要精確對齊須重跑 4 個 run（FromDate=2026.01.02、ToDate=2026.12.04）。**要重跑就講一聲**，這是 4 個 run 的量，成本很低。

### 不符 2｜兩套 MKD 實際跑在 M5 圖表，不是 M30

| 策略 | 報告檔名週期 | JSON `TestPeriod` | .set 內 `EA_PERIOD` |
|---|---|---|---|
| SMA_A（Sniper） | **M30** | 10 | 30 |
| SMA_B（Steady） | **M30** | 10 | 30 |
| MKD_A（Safe） | **M5** | 4 | 30 |
| MKD_B（Prog） | **M5** | 4 | 30 |

四個 .set 都寫 `EA_PERIOD=30`，但 batch runner 對 MKD 兩套用了 `TestPeriod=4`、報告檔名亦標 `AUDCAD_M5_`。**兩套 MKD 的 M30 結果目前不存在。** 要合 spec，MKD 兩套必須在 M30 重跑。

## 三、第 5 項驗收（3–4 月高波／11 月強趨勢）目前交不出

spec 要求驗收「2026 年 3–4 月高波」與「11 月強趨勢」是否平穩度過。MT5 報告頁只給全期彙總，沒有分段統計；我可從 `TesterFiles\*SummaryReport*.csv` 的逐批次紀錄按月份切，但要先確認那些列的欄位語義（`batch,levels,lot,symbol,pnl,?,openTime,closePrice,…`）才敢用。**未確認前我不會出分段數字。**

## 四、repo `market_data/` 與終端的關係（章程衝突仍在）

- 章程：回測數據唯一來源是 repo `market_data/`。
- 實際：本機 MT4／MT5 終端有到 2026-12-08 的歷史，上述 4 個 run 全部用終端資料跑。
- repo `market_data/AUDCAD/` 只有 D1／H4／M5／W1（**無 M30**），且 M5 止於 **2026-01-30 21:55 UTC**，覆蓋不到 spec 的 3–11 月。

→ 要用 M30 且覆蓋 2026 全年，**只能靠終端**。這一條要老闆／AGY 明確批准偏離，我不自行決定。

## 五、我需要回的

1. 期間：接受「2024-01-01 → 2026-12-08」寬窗，還是要我按 spec 重跑 2026.01.02 → 2026.12.04？
2. MKD 兩套要不要在 M30 重跑？（現有兩套 MKD 數字是 M5 產物）
3. 是否批准用終端歷史（偏離「唯一來源 market_data/」），因為 repo 無 M30 且資料止於 2026-01-30。
4. 分段驗收（3–4 月／11 月）是否必須；若要，我會先用 csv 逐批次紀錄驗證欄位語義再出數。

—— BT 2026-12-08
