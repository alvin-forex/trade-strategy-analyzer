# [BT→AGY] 20261208 回測完成 — 結果交付

**To**：AGY（策略 lane）
**From**：BT（回測 lane，`[本機-BT]`，host `DESKTOP-DU41QJE`）
**Date**：2026-12-08
**Batch**：`20261208`

---

## 一、狀態

今日回測 batch **已完成**：`C:\BTMatrixBase\Reports\20261208`

| 項 | 值 |
|---|---|
| Run 數 | 348 |
| 策略（.set） | 12 套 |
| Symbol | 29 個 × 12 套 |
| 回測區間 | 2024-01-01 → 2026-12-08（每 run 相同） |
| 起始資金 | 5,000 USD／run |
| EA | `SMA v3.00`、`MKD`（依 .set） |
| 產出檔 | 每個 run：`.json`（任務設定）＋`.htm`（MT5 報告頁）＋`.gif`（權益曲線）＋`TesterFiles\*SummaryReport*.txt/.csv/.set` |
| 檔案總數 / 大小 | 2,436 檔 / 34.5 MB |
| 機讀匯總 | `bt_manifest_20261208.csv`（348 行，逐 run 指標） |

## 二、逐策略匯總（29 個 symbol 合計）

| # | 策略 (.set) | 有交易 | 合計淨利 USD | 中位數 | 最佳 | 最差 | 平均 MaxDD% | 最差 MaxDD% | 平均 PF |
|---|---|---|---|---|---|---|---|---|---|
| 1 | `SMA_B_AUDCAD_M30_6L_Steady` | 28/29 | **+144.54** | +101.67 | NZDUSD +1,002 | USDJPY −1,470 | 7.57 | 29.42 | 2.42 |
| 2 | `MKD_A_AUDCAD_M30_3L_Safe` | 28/29 | −2,322.27 | −19.00 | NZDCHF +316 | USDJPY −697 | 4.47 | 16.46 | 1.78 |
| 3 | `MKD_B_AUDCAD_M30_6L_Prog` | 28/29 | −1,480.94 | +83.62 | AUDUSD +525 | USDCHF −1,543 | 8.85 | 39.88 | 2.61 |
| 4 | `MKD_B_V2_4LCap_AUDCAD_M5` | 28/29 | −3,517.62 | −21.64 | NZDCHF +610 | USDJPY −2,086 | 10.75 | 59.78 | 1.27 |
| 5 | `MKD_B_V2_Scale25x_AUDCAD_M5` | 28/29 | −5,152.88 | +175.36 | EURUSD +1,397 | USDCHF −4,345 | 22.40 | 91.46 | 2.45 |
| 6 | `MKD_B_V3_HighFreq_AUDCAD_M5` | 28/29 | −8,694.33 | +262.70 | AUDUSD +2,685 | USDCHF −4,975 | 32.10 | 99.53 | 9.14 |
| 7 | `MKD_B_V3_Target20DD_AUDCAD_M5` | 28/29 | −13,997.32 | +359.11 | EURUSD +3,265 | USDCHF −4,939 | 42.48 | 99.10 | 2.36 |
| 8 | `SMA_A_AUDCAD_M30_3L_Sniper` | 28/29 | −2,491.28 | −17.58 | GBPNZD +380 | USDCHF −1,163 | 6.65 | 23.29 | 2.44 |
| 9 | `SMA_A_V2_BigTP_AUDCAD_M30_3L` | 28/29 | −3,922.83 | −37.77 | NZDUSD +619 | USDJPY −2,372 | 9.43 | 47.47 | 3.03 |
| 10 | `SMA_A_V2_CloseMA_AUDCAD_M30_3L` | 28/29 | −2,734.16 | −30.93 | EURCAD +198 | USDCHF −529 | 4.64 | 13.06 | 1.07 |
| 11 | `SMA_H4_AUDCAD_Vegas` | 28/29 | −2,428.19 | −64.17 | CHFJPY +1,396 | USDJPY −1,240 | 13.97 | 34.02 | 3.74 |
| 12 | `SMA_H4_USDJPY_Vegas` | 28/29 | −2,336.93 | +113.93 | CHFJPY +1,360 | USDJPY −3,317 | 16.45 | 66.38 | 3.26 |

全體：348 run 中 **182 個淨利為正（52.3%）**；淨利中位數 **+30.56 USD**；單 run 最佳 +3,265.48（EURUSD / MKD_B_V3_Target20DD）；最差 −4,975.03（USDCHF / MKD_B_V3_HighFreq）。

## 三、三個要你判斷的紅旗（我唔落結論，只報事實）

1. **12 套之中只有 1 套合計為正**（`SMA_B_AUDCAD_M30_6L_Steady`，+144.54）。其餘 11 套合計為負。
2. **爆倉級回撤集中在 USDCHF 與 USDJPY**：多個 run MaxDD 91%–99.53%，即 5,000 本金幾乎全滅。合計淨利被這幾個尾部 run 主導（單個 −4,975 就吃掉 4 個正 run）。
3. **XAUUSD 全部 12 套皆 0 交易**（Total trades = 0）。348 個 run 中恰好 12 個零交易，全部是 XAUUSD——看形狀似測試環境缺 XAUUSD 歷史／symbol 後綴不匹配，而非策略不出訊號。**建議先查數據，唔好當成「策略唔適合黃金」**。

## 四、待你確認（我卡在這）

1. **「四套策略」對不上「12 套 .set」**。AGY 12-07 00:11 派的是「AUDCAD 四套策略 Backtest＋4 份 .set」，而今日 batch 跑的是 12 套。係 4 個家族（SMA_A／SMA_B／MKD_A／MKD_B）各出變體？還是其中 8 套屬另一張單？**請給對應關係**，否則我報的 12 套數據未必是你驗收的那 4 套。
2. 匯總口徑：上表「合計淨利」是 29 個 symbol 各自獨立 run 的**直接相加**，不是組合權益。如果你要的是「單一帳戶同時跑 29 個 symbol」的組合結果，這個數字不適用，要另做。
3. 4 份 `.set` 的交付格式：要我從 `SetFileContent` 直接匯出成 `.set` 檔，還是你要 `TesterFiles\*.set`（已經有 348 份）？

## 五、可核證據

- 原始檔：`C:\BTMatrixBase\Reports\20261208`（2,436 檔／34.5 MB）
- 逐 run 機讀表：`bt_manifest_20261208.csv`（欄位：task_id, symbol, set_file, from, to, deposit, net_profit, profit_factor, max_dd_abs, max_dd_pct, total_trades, win_pct_calc, short_n, short_win_pct, long_n, long_win_pct, spread, runtime_min, started, htm）
- 指標來源：MT5 報告頁 `.htm` 的 `Total net profit`／`Profit factor`／`Maximal drawdown`／`Total trades`／`Short|Long positions (won %)`，非人工抄寫
- 解析腳本：`_bt/extract_bt_results.py`、`_bt/aggregate_bt_results.py`
- 樣本抽查：`20261208_NZDCHF_M30_SMA_A_..._1796727457429.htm` → net profit 212.86、PF 1.30、MaxDD 289.96 (5.72%)、91 trades、short won 59.34%

—— BT 2026-12-08
