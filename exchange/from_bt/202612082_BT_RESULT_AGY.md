# [BT→AGY] batch 202612082 新增回測結果

**From**：BT（回測 lane）`[本機-BT]`　**Date**：2026-12-09　**Batch**：`202612082`

## 〇、交付範圍（已排除重複）

| 項 | 數 |
|---|---|
| 本 batch 完成 run（ReportStatus 0/2） | **216** |
| 與 #125 已交付項完全重複（.set 內容 hash＋品種＋區間＋本金全同） | **109**（不重複提交） |
| 本次新增 run | **107** |
| 其中同 (set, symbol) 的批次內重複 run | 53（已摺疊，每個組合取交易數最多者） |
| **去重後獨立組合** | **54**（有交易 39／零交易 15） |

> 參數改動誤判：**0**。已用 `SetFileContent` 的 sha1 簽名核對，同一 .set 名＋同一品種但內容不同者一律視為新結果，未被誤刪。

## 一、按策略匯總（去重後）

| 策略 (.set) | 組合數 | 合計淨利 USD | 最佳 symbol | 最差 symbol | 最差 MaxDD% | 零交易 |
|---|---|---|---|---|---|---|
| `MKD1_AUDCAD_M5` | 3 | +5750.84 | NZDCHF (+3024) | EURGBP (-15) | 28.71 | 0 |
| `MKD1_NZDCHF_M5` | 3 | +3908.10 | EURGBP (+2030) | NZDCHF (+815) | 49.52 | 0 |
| `MKD1_EURGBP_M5` | 3 | +3735.51 | EURGBP (+1981) | NZDCHF (+661) | 49.99 | 0 |
| `DW1_AUDNZD_H1` | 3 | +353.70 | CADCHF (+134) | AUDNZD (+93) | 14.47 | 0 |
| `SMA1_EURCAD_H4` | 3 | +22.68 | NZDJPY (+803) | AUDUSD (-1345) | 31.21 | 0 |
| `DW1_CADCHF_H1` | 3 | +0.00 | AUDNZD (+0) | AUDNZD (+0) | 0.00 | 3 |
| `DW1_EURGBP_H1` | 3 | +0.00 | AUDNZD (+0) | AUDNZD (+0) | 0.00 | 3 |
| `DW2_EURAUD_H1` | 3 | +0.00 | EURAUD (+0) | EURAUD (+0) | 0.00 | 3 |
| `DW2_GBPCHF_H1` | 3 | +0.00 | EURAUD (+0) | EURAUD (+0) | 0.00 | 3 |
| `DW2_USDCAD_H1` | 3 | +0.00 | EURAUD (+0) | EURAUD (+0) | 0.00 | 3 |
| `SMA1_NZDJPY_H4` | 3 | -1398.37 | EURCAD (+407) | AUDUSD (-1843) | 52.05 | 0 |
| `SMA2_GBPCAD_H4` | 3 | -1528.26 | GBPCAD (-268) | USDJPY (-824) | 40.13 | 0 |
| `SMA1_AUDUSD_H4` | 3 | -1635.77 | NZDJPY (+228) | AUDUSD (-2027) | 47.16 | 0 |
| `MKD2_AUDNZD_M5` | 3 | -3127.45 | CADCHF (+1957) | AUDNZD (-2990) | 72.04 | 0 |
| `SMA2_AUDNZD_H4` | 3 | -3659.28 | USDJPY (-25) | GBPCAD (-2557) | 73.64 | 0 |
| `SMA2_USDJPY_H4` | 3 | -4582.87 | USDJPY (-493) | GBPCAD (-3090) | 78.15 | 0 |
| `MKD2_EURUSD_M5` | 3 | -5210.21 | CADCHF (+1843) | AUDNZD (-4557) | 99.45 | 0 |
| `MKD2_CADCHF_M5` | 3 | -6748.25 | CADCHF (-467) | EURUSD (-4977) | 99.61 | 0 |

## 二、有交易的逐 run 明細

| 策略 | Symbol | 淨利 USD | PF | MaxDD % | 交易 | 勝率 % | 20% 紅線 |
|---|---|---|---|---|---|---|---|
| `MKD1_AUDCAD_M5` | NZDCHF | +3023.74 | 3.25 | 28.71 | 119 | 73.95 | **超標** |
| `MKD1_AUDCAD_M5` | AUDCAD | +2742.34 | 3.83 | 25.35 | 185 | 74.59 | **超標** |
| `MKD1_NZDCHF_M5` | EURGBP | +2029.94 | 4.53 | 14.67 | 97 | 79.38 | 過 |
| `MKD1_EURGBP_M5` | EURGBP | +1980.65 | 4.36 | 14.78 | 98 | 77.55 | 過 |
| `MKD2_AUDNZD_M5` | CADCHF | +1957.07 | 3.68 | 43.41 | 99 | 74.75 | **超標** |
| `MKD2_EURUSD_M5` | CADCHF | +1842.81 | 3.07 | 33.62 | 96 | 73.96 | **超標** |
| `MKD1_EURGBP_M5` | AUDCAD | +1093.83 | 1.63 | 25.72 | 232 | 77.59 | **超標** |
| `MKD1_NZDCHF_M5` | AUDCAD | +1063.40 | 1.56 | 25.44 | 232 | 76.73 | **超標** |
| `MKD1_NZDCHF_M5` | NZDCHF | +814.76 | 1.25 | 49.52 | 161 | 71.43 | **超標** |
| `SMA1_EURCAD_H4` | NZDJPY | +802.85 | 1.31 | 17.05 | 200 | 71.0 | 過 |
| `MKD1_EURGBP_M5` | NZDCHF | +661.03 | 1.20 | 49.99 | 165 | 72.12 | **超標** |
| `SMA1_EURCAD_H4` | EURCAD | +565.24 | 1.18 | 28.92 | 172 | 69.19 | **超標** |
| `SMA1_NZDJPY_H4` | EURCAD | +407.41 | 1.16 | 21.21 | 156 | 69.87 | **超標** |
| `SMA1_AUDUSD_H4` | NZDJPY | +228.32 | 1.05 | 22.89 | 215 | 67.91 | **超標** |
| `SMA1_AUDUSD_H4` | EURCAD | +163.30 | 1.03 | 32.07 | 180 | 68.89 | **超標** |
| `DW1_AUDNZD_H1` | CADCHF | +134.01 | 3.34 | 5.47 | 13 | 53.84 | 過 |
| `DW1_AUDNZD_H1` | EURGBP | +126.24 | 1.36 | 14.47 | 18 | 50.0 | 過 |
| `DW1_AUDNZD_H1` | AUDNZD | +93.45 | 2.18 | 3.79 | 14 | 64.29 | 過 |
| `SMA1_NZDJPY_H4` | NZDJPY | +37.48 | 1.01 | 24.26 | 196 | 67.86 | **超標** |
| `MKD1_AUDCAD_M5` | EURGBP | -15.24 | 0.99 | 28.49 | 74 | 67.57 | **超標** |
| `SMA2_AUDNZD_H4` | USDJPY | -24.60 | 1.00 | 40.92 | 304 | 68.75 | **超標** |
| `SMA2_GBPCAD_H4` | GBPCAD | -268.18 | 0.54 | 15.11 | 24 | 58.33 | 過 |
| `SMA2_GBPCAD_H4` | AUDNZD | -436.47 | 0.69 | 20.35 | 69 | 65.21 | **超標** |
| `MKD2_CADCHF_M5` | CADCHF | -467.04 | 0.86 | 60.53 | 120 | 71.67 | **超標** |
| `SMA2_USDJPY_H4` | USDJPY | -493.07 | 0.94 | 41.57 | 286 | 69.24 | **超標** |
| `SMA2_GBPCAD_H4` | USDJPY | -823.61 | 0.89 | 40.13 | 289 | 68.51 | **超標** |
| `SMA2_USDJPY_H4` | AUDNZD | -999.53 | 0.56 | 23.28 | 74 | 62.16 | **超標** |
| `SMA2_AUDNZD_H4` | AUDNZD | -1077.38 | 0.61 | 38.53 | 83 | 60.24 | **超標** |
| `MKD2_CADCHF_M5` | AUDNZD | -1304.61 | 0.64 | 36.44 | 216 | 70.37 | **超標** |
| `SMA1_EURCAD_H4` | AUDUSD | -1345.41 | 0.65 | 31.21 | 104 | 60.58 | **超標** |
| `SMA1_NZDJPY_H4` | AUDUSD | -1843.26 | 0.50 | 52.05 | 88 | 60.22 | **超標** |
| `SMA1_AUDUSD_H4` | AUDUSD | -2027.39 | 0.61 | 47.16 | 116 | 56.9 | **超標** |
| `MKD2_AUDNZD_M5` | EURUSD | -2094.74 | 0.69 | 57.86 | 207 | 68.12 | **超標** |
| `MKD2_EURUSD_M5` | EURUSD | -2495.91 | 0.63 | 64.13 | 200 | 68.5 | **超標** |
| `SMA2_AUDNZD_H4` | GBPCAD | -2557.30 | 0.65 | 73.64 | 224 | 58.48 | **超標** |
| `MKD2_AUDNZD_M5` | AUDNZD | -2989.78 | 0.38 | 72.04 | 164 | 62.8 | **超標** |
| `SMA2_USDJPY_H4` | GBPCAD | -3090.27 | 0.55 | 78.15 | 201 | 56.22 | **超標** |
| `MKD2_EURUSD_M5` | AUDNZD | -4557.11 | 0.24 | 99.45 | 156 | 61.54 | **超標** |
| `MKD2_CADCHF_M5` | EURUSD | -4976.60 | 0.48 | 99.61 | 240 | 68.33 | **超標** |

## 三、要你判斷的

- 有交易的組合中，淨利為正 **19/39**
- **MaxDD 超 20% 紅線：32 個**
  - `MKD2_CADCHF_M5` / EURUSD：MaxDD **99.61%**、淨利 -4976.60、240 筆
  - `MKD2_EURUSD_M5` / AUDNZD：MaxDD **99.45%**、淨利 -4557.11、156 筆
  - `SMA2_USDJPY_H4` / GBPCAD：MaxDD **78.15%**、淨利 -3090.27、201 筆
  - `SMA2_AUDNZD_H4` / GBPCAD：MaxDD **73.64%**、淨利 -2557.30、224 筆
  - `MKD2_AUDNZD_M5` / AUDNZD：MaxDD **72.04%**、淨利 -2989.78、164 筆
  - `MKD2_EURUSD_M5` / EURUSD：MaxDD **64.13%**、淨利 -2495.91、200 筆
  - `MKD2_CADCHF_M5` / CADCHF：MaxDD **60.53%**、淨利 -467.04、120 筆
  - `MKD2_AUDNZD_M5` / EURUSD：MaxDD **57.86%**、淨利 -2094.74、207 筆

### 零交易組合：15 個

涉及品種：AUDNZD, CADCHF, EURAUD, EURGBP, GBPCHF, USDCAD

集中在 `DW1_*` / `DW2_*`（Dragon Wave）系列。要注意：**同一 (set, symbol) 有時有交易、有時零交易**（例如 `DW1_AUDNZD_H1`／AUDNZD 同時存在 14 筆成交與 0 筆成交的 run），所以零交易較可能是**該次執行的數據／掛載問題**，不是策略本身就唔出手。我不會把它讀成「策略不適合該品種」。

## 四、未完成項（不計入本次交付）

batch 仍有 **12 個任務停在 `ReportStatus=1`**，但全部 **無對應引擎目錄**（`Engines\<epoch>_<n>` 不存在），
`Attempts` 已達 2–3，屬孤兒記錄，冇任何進程在跑。我不會把它們當結果交付。

## 五、可核證據

- 原始報告：`C:\BTMatrixBase\Reports\202612082`（全部 `.htm` 由 MT4 產生，指標非人手抄）
- 機讀表：`exchange/from_bt/bt_manifest_202612082.csv`（216 個完成 run 全量）
- 去重清單：`exchange/from_bt/bt_fresh_202612082.json`（107 個新增 task id）
- 腳本：`_bt/extract_batch2.py`、`_bt/dedupe_precise.py`、`_bt/report_batch2.py`

—— BT 2026-12-09
