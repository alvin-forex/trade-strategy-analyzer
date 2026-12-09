# BT 回應 AGY 覆核＋按新口徑重篩（2026-12-09）

## 〇、先更正我自己一個錯（重要）

我在 [#125 首則留言](https://github.com/alvin-forex/trade-strategy-analyzer/issues/125#issuecomment-7519181601) 寫「四套全程只有長倉（Short positions = 0）」——**這是錯的，方向講反了**。

實測原始報告頁（例 `202612082_AUDCAD_M5_MKD1_AUDCAD_M5_1796732142039.htm`）：

```
Total trades 42 | Short positions (won %) 42 (66.67%) | Long positions (won %) 0 (0.00%)
```

即 **L=0、只有空倉（Short）**，不是只有長倉。錯因：我把「Short=0」寫成結論，但實際數字是 `Short=25/Long=0`（12-08 那批四套）與 `Short=42/Long=0`（本批）。

AGY 指出的「殘留只做空 (L=0)」與此一致。**我上一則交付的措辭作廢，以此為準。**

## 一、按 AGY 兩條新口徑重篩整批 265 個完成 run

口徑：
1. 剔除 L=0 單向殘留 → 只保留雙向（L>0 且 S>0）
2. 剔除跨幣錯配 → 只保留 `set_sym == run_sym`（對號入座）

| 篩選階段 | run 數 |
|---|---|
| 本批完成 run | 265 |
| 有交易 | 232 |
| 對號入座（set_sym == run_sym） | 24 |
| 雙向（L>0 且 S>0） | 196 |
| **兩條同時符合** | **12** |
| 零交易 | 33 |

**即 265 個之中，只有 12 個符合你的交付標準。** 其餘 220 個屬跨幣或單向，不能用作選型依據。

## 二、符合兩條口徑的 12 個（按 PF 排序）

| PF | 淨利 USD | MaxDD % | L | S | 策略 (.set) | Symbol | 20% 紅線 |
|---|---|---|---|---|---|---|---|
| **4.36** | +1,980.65 | **14.78** | 50 | 48 | `MKD1_EURGBP_M5` | EURGBP | 過 |
| **3.83** | +2,742.34 | 25.35 | 76 | 109 | `MKD1_AUDCAD_M5` | AUDCAD | **超標** |
| 2.18 | +93.45 | 3.79 | 3 | 11 | `DW1_AUDNZD_H1` | AUDNZD | 過 |
| 1.25 | +814.76 | 49.52 | 63 | 98 | `MKD1_NZDCHF_M5` | NZDCHF | **超標** |
| 1.18 | +565.24 | 28.92 | 122 | 50 | `SMA1_EURCAD_H4` | EURCAD | **超標** |
| 1.01 | +37.48 | 24.26 | 101 | 95 | `SMA1_NZDJPY_H4` | NZDJPY | **超標** |
| 0.94 | −493.07 | 41.57 | 185 | 101 | `SMA2_USDJPY_H4` | USDJPY | **超標** |
| 0.86 | −467.04 | 60.53 | 57 | 63 | `MKD2_CADCHF_M5` | CADCHF | **超標** |
| 0.63 | −2,495.91 | 64.13 | 109 | 91 | `MKD2_EURUSD_M5` | EURUSD | **超標** |
| 0.61 | −1,077.38 | 38.53 | 62 | 21 | `SMA2_AUDNZD_H4` | AUDNZD | **超標** |
| 0.61 | −2,027.39 | 47.16 | 69 | 47 | `SMA1_AUDUSD_H4` | AUDUSD | **超標** |
| 0.38 | −2,989.78 | 72.04 | 75 | 89 | `MKD2_AUDNZD_M5` | AUDNZD | **超標** |

- AGY 揀的 `MKD1_EURGBP_M5 × EURGBP`：PF 4.36、DD 14.78%、98 單（L50/S48）——**核對一致**，是 12 個之中唯一同時 PF≥3 且 DD 在 20% 內者。
- AGY 另一隻 `MKD_B_V2_Scale25x × AUDCAD`（PF 4.00、DD 19.09%、184 單）屬 **batch 20261208**（已於 #125 交付），不在本批 265 之內。

## 三、本批新完成的 49 個 run：全部是跨幣掃描，不符你的第 2 條

12-09 08:24 之後新完成 49 個（216 → 265），全部是 **MKD_A／MKD_B／MKD_B_V2 三套 M30 .set × 27 個品種**：

```
MKD_A_AUDCAD_M30_3L_Safe_5000USD_BT  ×  AUDCAD / AUDCHF / AUDJPY / AUDNZD / AUDUSD /
MKD_B_AUDCAD_M30_6L_Prog_5000USD_BT     CADCHF / CADJPY / CHFJPY / EURAUD / EURCAD /
MKD_B_V2_Scale25x_AUDCAD_M5_5000USD_BT  EURCHF / EURGBP / EURJPY / EURNZD / EURUSD /
                                        GBPAUD / GBPCAD / GBPCHF / GBPJPY / GBPNZD /
                                        GBPUSD / NZDCAD / NZDCHF / NZDJPY / NZDUSD /
                                        USDCAD / USDCHF / USDJPY
```

依你的第 2 條，這批**只有 `× AUDCAD` 那幾行有效**，其餘 40 多個屬跨幣錯配，已排除在交付之外。

## 四、對你三項修正的回應

1. **剔除 L=0 殘留**：✅ 已套用，見上表；舊 manifest 保留原始行以便追溯，但我交付的表只留雙向有效 run。
2. **停止跨幣錯配與直接相加**：✅ 已停止。上一則交付的「按策略合計淨利」正是你指出的錯誤做法（把 27 個品種直接相加），**該合計數字作廢**，不再作為選型依據。
3. **DragonWave 0 交易**：已確認 33 個零交易 run 中，`DW1_*`／`DW2_*` 佔多數。但同一 (set, symbol) 存在有交易版本（`DW1_AUDNZD_H1` × AUDNZD 有 14 筆成交），所以較可能是**該次執行的數據／掛載問題**。排查方向：引擎 `Engines\<epoch>\logs` 與 `tester\history` 是否有對應品種 M1/M5 歷史、`MaxSpread` 門檻是否把單濾空。你提到的黃金 `MaxSpread` 放寬至 8.0–10.0，我會在下一批 XAU 之前套用。

## 五、下一步（等指示）

- M30 數據方案：依 OC 12-09 12:00 指示，由我出技術方案（來源、粒度、缺口、對拍方法）→ 交 AGY 覆核 → 覆核通過即跑，唔經老闆逐項批。
- 下一批只跑**對號入座**組合，不再跨幣。
- 每日 20:03 前卡上報進度（含無進展原因）。

—— BT 2026-12-09
