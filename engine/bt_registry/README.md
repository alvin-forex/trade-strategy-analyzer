# BT Registry（#163 WP-BT1）—— MT4 回測存證、`.set` 血統、逐筆 MFE／MAE

> 範圍、Schema 同接口以 #163 設計留言（issuecomment-7808924017）加 AGY 簽核六項修正為準。
> 本文只記錄「點解要咁做」同「實測依據」，唔重複規格。

## 一句講晒

2,446 個 BT 回測任務（2,425 份報告）入 SQLite，逐筆交易同籃子對得返報告表頭，
`.set` 原文無損可一鍵下載，MFE／MAE 由 `.hst` 重建並且**每個數字都標明用咗幾粗嘅 K 線**。

```bash
python -m engine.bt_registry.cli ingest                                  # 讀 origin/feat/bt-125-ack，寫 data/bt_registry.db
python -m engine.bt_registry.cli path   --history-dir "<MT4 data>/history/<server>"
python -m engine.bt_registry.cli verify                                 # 驗收閘 1 原文
python -m engine.bt_registry.cli export --out docs/data/bt_registry     # 靜態 JSON（可 --no-runs 只出索引）
```

`data/*.db` 係 gitignored；只有 `export` 會寫入 `docs/`。

## 實測依據（2026-12-17，全部 2,425 份報告）

| 事實 | 數字 | 帶來嘅規則 |
|---|---|---|
| 資料位置 | `origin/feat/bt-125-ack:exchange/from_bt/raw_reports/`：2,425 份報告（`.htm.gz` 1,707＋`.htm` 718）＋2,446 份 TaskInfo | `ingest` 直接用 `git cat-file --batch` 讀 ref，唔需要 checkout 或 SMB |
| 編碼 | 2,425/2,425 UTF-8 | 仍然 sniff UTF-16（BOM 或 `<\x00`） |
| 每張單 | 一開一平：0 份雙開／雙平／無開有平／部分平倉；最多同時 46 張單 | 嚴格 state machine；任何例外只標記，唔估 |
| `modify` 列 | 7,985,530 列（佔全部列 46%） | 每張單只留最後一次 S/L、T/P 同次數 |
| 淨利 | 淨加 `Profit` 欄只有 853/2,425 對上表頭；`Balance` 差額 2,425/2,425 全過 | `net_profit`＝Balance 差額；`balance_residual`＝差額減 Profit 欄（分位捨入殘差） |
| 交易筆數 | 表頭 `Total trades`＝平倉列數，2,425/2,425 | 入庫硬閘；不過就 `ingest_status='RECON_FAIL'` |
| `ReportStatus` | `0`×2,126 全部有交易；`2`×297 全部零交易；`1`×23（2 份有報告、21 份冇報告檔） | 零交易→`NO_TRADES`、預設 `RETIRED`＋`NO_TRADE`；冇報告→`NO_REPORT` |
| `TaskInfo.TestPeriod` | 自家碼 `0/4/8/10/11/14`＝`M1/M5/M15/M30/H1/H4`（抽 269 份全中） | TF 以報告 `Period` 行為準；兩者唔夾→`TF_CONFLICT` |
| `SetFileContent` 換行 | `\r\r\n` 1,401／`\r\n` 953／`\n` 92 | 計 `sha256` 前正規化；164 份唔同嘅 `.set`（2,446 個任務共用） |
| 檔名 | 底線數 7–15 個，EA／品種／TF 抽唔準 | `symbol`／`tf`／`ea_name` 一律由內容抽，唔由檔名 |
| 本機 `.hst`（Alpari-Pro.ECN-Demo） | M1 只有 2026-11-17→12-10；H1 由 2026-06/07；H4 由 2025-08-12；D1 由 2018-12-31 | BT 區間 2024-01-01→2026-12-08 嘅 M1 路徑做唔到 → 精準度階梯＋對齊閘 |

## 五張表

| 表 | 一行係 | 重點欄 |
|---|---|---|
| `strategy_campaigns` | 一張「初心卡」（首版每個 EA 家族×批次自動草稿） | `intent_summary`、`risk_redline_dd_pct`、`baseline_set_sha256` |
| `set_versions` | 一份唔同嘅 `.set`（正規化後 `sha256`） | `raw_set_text`、四組參數＋`other_params`、`parent_set_sha256`、`param_diff_json` |
| `bt_runs` | 一個回測＝一份 TaskInfo＋一份報告 | 核心摘要、去極端值（Top 3／最佳月份）、`max_dd_duration_days`、`max_consec_losses`、`verdict`、`path_precision`、`alignment_ratio` |
| `bt_baskets` | 一籃（持倉時間重疊） | `basket_seq` 最大值、`break_even_price`、`basket_mae_money`／`basket_mae_pips` |
| `bt_trades` | 一張單 | `profit_raw`、`balance_residual`、`net_profit`、`basket_seq`、`lot_layer`、`add_type`、`mfe_*`／`mae_*`、`mfe_mae_source` |

## 解析規則要點

- **Summary 係六個邏輯欄嘅格**：`Largest`／`Average`／`Maximum` 用 `colspan=2` 做行頭，所以 label 係由格位置讀（行頭＋右邊 label），唔係兩兩配對。MT4 仲會喺 `Parameters` 後面留一個冇閂嘅 `<td colspan=2>`，要先清走。
- **籃子邊界嚴格 `<`**：下一張單嘅開倉時間要細過籃內最遲平倉時間先算同一籃；同秒平倉再開＝新籃。
- **`add_type`**：`FIRST`／`AVERAGING_DOWN`（逆勢：Buy 低過 L1、Sell 高過 L1）／`PYRAMID_ADD`／`HEDGE`（只有 `hedge_recovery` 會雙向歸籃）。
- **`lot_layer`**：重用 `engine/martingale/layers.py` 嘅 Excel 手數分層；分唔入層嘅留 `0`。
- **參數四組**（AGY 校準表）：`entry_params`／`grid_lot_params`／`exit_risk_params`／`session_filter_params`，未命中嘅入 `other_params`——五組永遠剛好分割晒所有 key（`verify` 會列出未分類 key 等校準）。`Teleport` 歸 entry；明寫嘅 key（如 `ExitMaxSpread`）優先過萬用字元（`Exi*`）。
- **Archetype 優先序**：`UseHedge==1`→`hedge_recovery`；`BU/SD>0`→（再有 `BD/SU`）`hybrid_pyramid_grid`，否則 `asymmetric_pyramid`；冇網格參數或 `MaxTrades==1`→`single_shot`；其餘→`martingale_grid`。
- **父代**：同一 `ea_family`、較早 `FirstStartTime` 嘅版本入面，參數 Diff 最細而且變動 key ≤40% 嗰個；冇就 `NULL`。
- **Pip**：一律 10 points（FX 5 位 0.0001、JPY 3 位 0.01、XAU 2 位 0.1、XAUJPY 0 位 10）。**唔用** `engine/bar.py:pip_size`（佢對 2 位小數回 0.01，黃金會細 10 倍）。
- **IS／OOS**：交易按平倉年份 ≤2025＝`IS`、2026＝`OOS`；run 層預設 `FULL`。

## MFE／MAE 路徑

1. **精準度階梯**：`M1` ＞ `TF_BAR`（測試週期）＞ `H1_COARSE` ＞ `D1_COARSE` ＞ `UNAVAILABLE`。逐筆揀第一條完整覆蓋持倉窗口嘅系列，個 label 跟住個數字走。
2. **對齊閘**：`.hst` 係 Bid；Buy 開倉同 Sell 平倉係 Ask。Bid 成交用緊容差（2 points），Ask 成交上方放寬（FX 8 pips、XAU 20 pips）。少於 95% 成交落入所屬 K 線 → 全個 run 標 `PATH_ALIGNMENT_FAIL`，當冇料，唔出數。
3. **金額換算**：Run 級中位數——只計移動 ≥5 pips 嘅交易，`|profit_raw| ÷ (|close−open| × lots)` 嘅中位數。打和平倉唔會除零；少過 3 筆就用標準合約（FX 100,000／XAU 100 oz × 當日 D1 匯率）並標 `FALLBACK`；連匯率都冇就 `UNAVAILABLE`，pips 照出、金額留空。
4. **籃子 MAE**：用籃內最粗嗰條系列，逐根 K 線收市計全部持倉嘅浮動盈虧，取最深（正數幅度）；`basket_mae_pips` 係最深嗰隻腳。
5. 時間一律係報告牆鐘時間（伺服器時間），同 `hst_reader` 一樣唔做時區轉換；跨 broker 時用 `--server-offset-min`。

## 匯出（`docs/data/bt_registry/`）

- `index.json`：meta＋campaigns＋sets 索引＋batches 清單；`batches/{batch}.json`：該批次全部 run 摘要。全部係 `{"cols": […], "rows": [[…]]}` 緊湊格式。
- `sets/{sha12}.set`：原版 `.set` 原文（一鍵下載重跑）。
- `runs/{run_id}.json`：逐筆＋逐籃明細。**匯出口徑（老闆 2026-12-18 裁定 (a)+(b)）**：預設只出觀察名單（`verdict` 係 `WATCHLIST_P0`／`WATCHLIST_P1`）嘅明細；有人點名邊個批次，`--filter <batch>` 先出該批全量；`--runs` 指定個別 run（驗收樣本就係咁出）。單檔硬閘 ≤500 KB：一個 run 裝唔落（例如 3,348 筆交易）就拆做 `runs/{run_id}.t1.json`、`.t2.json`… 逐筆部分，主檔用 `trades_parts` 列出。`--max-total-mb`（預設 25）超出即中止——如果將全部非淘汰 run 都匯出，實測係 **2,128 個 run、254.68 MB**，所以一律留喺本機 SQLite 按需要求，唔落 git。
- run 層嘅 `path_precision` 係該 run **最粗**嗰一級（一筆 M1 唔可以令成個 run 標成 M1）；`path_mix` 記各級筆數。
- **PAGES-GATE**：`SetFilePath`／`CPUName`／`OS`／`CPUCores`／`RAM` 由頭到尾冇入庫；匯出前每個檔都掃一次本機路徑同 CPU 字樣，命中即拒寫。

## 已知限制（唔估、只標）

- 報告冇 magic 欄：同品種同方向多 magic 分唔開。
- 以 K 線重建嘅 MFE／MAE 係上限估計；用粗 K 線時個 `mfe_mae_source` label 就係提醒。
- 本機冇 BT 區間嘅 M1：要有真 M1 路徑，要 BT 機補 `VantageMarkets-Demo` 嘅 `.hst`，再用 `--history-dir` 指過去，code 不變。

## 測試

`python -m unittest engine.tests.test_bt_registry`：合成 fixture 蓋每條規則（33 條）；
`TestRealSamples` 由 `origin/feat/bt-125-ack` 讀 9 份真報告（DW／MKD／Flash 各 3）行閘 1，ref 唔喺度就 skip，唔造假。
