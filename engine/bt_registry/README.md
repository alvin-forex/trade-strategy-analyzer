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
- **Pip**（老闆 2026-12-18 09:07 最終裁示，EA 官方 Pip Adjust）：28 對主要外匯 1 pip＝小數倒數第二位（EURUSD 0.0001、USDJPY 0.01，唔理券商幾多位）；黃金（XAU 非日圓）**一律 0.01**（2 位定 3 位小數都一樣；`PipStep=100` 即價格行 1.00）；其他（指數、白銀、XAUJPY）＝最後一位小數 `10^-digits`。`point`（`10^-digits`）係報價步長，spread 係價差，唔可以用嚟換算參數距離。**唔用** `engine/bar.py:pip_size`。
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

## WP-BT2：指標快照、防禦模擬、K 線切片（`SCHEMA_VERSION` 2）

```bash
python -m engine.bt_registry.cli indicators --history-dir "<MT4 data>/history/<server>" [--run … | --filter <batch> | --all]
python -m engine.bt_registry.cli whatif      --history-dir … [--run … | --filter … | --all]
python -m engine.bt_registry.cli board       [--family "MKD v3.00"] [--scope L1|L2]
python -m engine.bt_registry.cli slices      --history-dir … --run <run_id>
```
預設只揀觀察名單（`WATCHLIST_P0/P1`）嘅 run，同匯出口徑一樣；`--all` 先係全量。新表四張：`bt_trade_indicators`（每張單開倉前嘅快照）、`bt_whatif_runs`（每個 run 每個變體嘅結果）、`bt_filter_board`（排行榜）、`bt_chart_manifest`（切片清單）。

### 指標快照（`cross_ea_indicators.py`）——只讀已收線 K 線
- **時鐘**：訂單喺牆鐘 T 開倉、圖表週期 f → `t_open = floor(T/f)·f`；同週期只讀 `open ≤ t_open − f`（Bar t-1 同之前）；跨 TF（F＞f）只讀 `open + F ≤ t_open`（已收線）。改 Bar t 嘅 High／Low／Close，快照一個字都唔會變（`test_bt_whatif_indicators.py::TestGate2ZeroLookahead`）。
- **STC 係 MT4 `iStochastic`，唔係 Schaff**：`%K` 按 `Stochastic.mq4`——最近 `slowing` 根嘅 `Σ(Close−L)` 除 `Σ(H−L)`，範圍和為 0 時 `100.0`；MA 方法只平滑 `%D`。首單用 `entryStc*`（有先至用），加倉用 `effStc*`；另記以 Bar t-1 High／Low 代入嘅盤中極值 `stc_k_hi`／`stc_k_lo`（S10 Pro shift=0）。
- **保力加**：Dragon Wave（`MaPeriodA..O` 15 組）＝LWMA shift 1、Close、Dev 2.0；MKD Pro／SMA Pro／SMA 3.0＝`iBands`（SMA 中軌，支援 `ENUM_APPLIED_PRICE` 0–6 同 shift）。距離**有符號**：`bb_dist_upper_pips=(Upper−Close)/pip`、`bb_dist_lower_pips=(Close−Lower)/pip`——通道內為正、穿軌為負，所以「通道內防摸頂」（SMA Pro）同「穿軌緩衝」（MKD Pro）兩種濾網都測得到。
- **ADX**：Wilder RMA；Buy 要 `ADX > effAdx_MainAbove` **而且** `+DI−−DI > effAdx_DiDiff`（Sell 相反）。**Absolute Volatility**：手冊冇印底層算式，所以 `atr_points` 同 `hl_avg_points` 兩個都存，連 t-1 vs t-2 嘅升降號；`FollowVltTrend`＝`vlt[t-1] > vlt[t-2]`；`VltBelow > VltAbove` 係區間內（AND），`VltBelow < VltAbove` 係區間外（OR）。
- **CrossMA**：`fastMA_method`／`slowMA_method` 四種 MA 全支援（0 SMA／1 EMA／2 SMMA／3 LWMA；S10 原裝係 EMA）。**Vegas**：`BasicMaLine1/2/345/6_Period`（12／34／144／169）。**RSI**：重用 `ccy_backtest.indicators.rsi_wilder`（MT4 iRSI）。
- **`coreTF*`**：`{0:M1, 1:M5, 2:M30, 3:H1, 4:H4, 5:D1}`——**2 係 M30，冇 M15 槽**；≥6 回 `UNKNOWN_CORETF_<code>` 並記 warning，絕唔估。
- **跨品種**：CCY Power 重用 `engine/count_power.py:power_at`（9 幣、只含已收 bar）；相關係數＝同 base 幣嘅另一對（`CorrShift` 0／1）；`MaxCcy`＝該分鐘同批次橫跨 run 嘅每幣持倉數。新聞時窗讀 `docs/admin/news_guard.csv`（只有近期排程，2024–26 回測大多數日子係 `UNAVAILABLE`，唔補數）。
- 冇料嘅組別喺 `avail_json` 標 `UNAVAILABLE`，一行都唔作數。

### 防禦模擬（`whatif_simulator.py`）
- `basket_sl`：`("pips", x)`／`("atr", k)`／`("hl_pct", n, pct)`（動態跟隨波幅），對住籃子嘅移動打和價；觸價就全平，未開嘅腳唔會再開。
- `account_sl`：股權低過峰值 `pct`% 就全平，然後四種 `RestartMode`：1 即刻／2 等下一個伺服器 `HH:MM`／3 冷卻 `cooldown_minutes`（`PeriodRestart*` 嘅單位係分鐘）／4 永久停。觸發後峰值由止損後嘅股權重新起計。
- `lot_charge`（SMA Pro p.65–68）：籃內頭 `preOrderCount` 張單手數壓到 `preOrderLot`，扣起嘅差額喺第 `K+1` 張一次過釋放——`[0.02,0.03,0.05,0.07,0.10]`、K=2、0.01 → `[0.01,0.01,0.08,0.07,0.10]`。
- `hedge`（Flash Pro 乒乓）：每逆勢 `GapPoint×GapMul^level` 開一張反向倍大單（上限 `MaxHedge`）。止盈止蝕係**每 1.0 淨敞口手數嘅 points**（手冊 p.49–55：1.1 淨手數浮盈 $55.14＝50.12 points≥50 即全平；0.3 淨手數浮虧 $45.12＝150.4 points 觸 150 止蝕），目標金額＝`points × point × |淨手數| × unit_value`；`tp_points`／`sl_points` 可以係單值或者逐層清單（`"200,150,100,50"`，超出取末項）；`tp_money`／`sl_money` 係明確金額覆寫。`.set` 有 `UseHedge=1` 或 `GapPoint>0` 時 `standard_variants` 會多一行原生 `hedge` 對照（`hedge_variant`）。`GapPoint` 係 points，先乘 `point` 先傳入。
- `teleport`：訊號後逆勢行 `teleStart` 先掛 stop 單（固定 pips 或 N 根 H-L %），成交嗰下先算入場；退回 `Cancel%` 或超過 `Lifetime` 就取消。
- `cop`（跟勝）／`col`（跟虧）：**觸發率、勝率嘅分母係該層全部交易**（10 張單 3 張觸發＝0.30，永遠唔會變 1.00）。同一根 K 線入面止損先於止盈、入場嗰根唔評估出場——保守假設。
- `filter_board`：毒籃＝該組最差 20% 淨利嘅籃；好籃＝淨利＞0。L1 濾網掉走首單唔過嘅籃；L2 濾網掉走唔過嘅加倉再重計籃淨利（近似：抽走一張加倉會改打和價，只有真回測先講得準）。`n<30` 標 `grey`。冇快照（冇歷史）嘅籃出分母。**方向欄位由 `_side_columns()` 按買賣對稱生成**：`adx_direction_ok`（Buy 睇 `adx_buy_ok`、Sell 睇 `adx_sell_ok`）、`stc_not_extreme`（Buy `%K<高`、Sell `%K>低`）、`stc_extreme_reversal`（Buy `%K<低`、Sell `%K>高`）、`bb_beyond_ok`（Buy 跌穿下軌、Sell 升穿上軌）、`stc_reset_ok`（S10 Pro：Buy 加倉要 `stc_add_k<ExiStcResetLow`、Sell 要 `>ExiStcResetHigh`）。`COOLDOWN` 逐 run 計（一個回測嘅平倉唔會攔另一個回測嘅開倉）；回撤逐 run 計再平均。
- **資料前提**：模擬要用測試週期嘅 K 線；本機只有 D1 全覆蓋、H4 由 2025-08、H1 由 2026-06/07、M1 由 2026-11-17，所以 M5 回測嘅全量真值要等 BT 補 `VantageMarkets-Demo` hst。`whatif` 每行記 `bars_cover`（full／partial／none）。

### K 線切片（`chart_slicer.py`）
每籃 L1 開倉前 60 根到平倉後 20 根，連主圖疊加（保力加上中下帶／DW 前三組帶、CrossMA 或 Vegas、EMA50／EMA200）、副圖（STC K/D、RSI、MACD、ADX/DI、ATR）、開平倉標記、動態打和價虛線。一個 `baskets_{n}.json` ≤500 KB——**預算由外層 envelope 嘅實際 UTF-8 位元組起計**，裝唔落嘅切片先剪 `post`、再將 `pre` 逐半剪到最少 10 根，寫入時有斷言保證每個檔 ≤ 閘；剪到最少都仲大就喺 manifest 標 `skipped_too_large`。

## 已知限制（唔估、只標）

- 報告冇 magic 欄：同品種同方向多 magic 分唔開。
- 以 K 線重建嘅 MFE／MAE 係上限估計；用粗 K 線時個 `mfe_mae_source` label 就係提醒。
- 本機冇 BT 區間嘅 M1：要有真 M1 路徑，要 BT 機補 `VantageMarkets-Demo` 嘅 `.hst`，再用 `--history-dir` 指過去，code 不變。
- 手冊冇印嘅嘢（Absolute Volatility 底層算式、Band Peak 買賣方向細則）兩個版本都存，等 AGY 裁。

## 測試

`python -m unittest engine.tests.test_bt_registry`：合成 fixture 蓋 BT1 每條規則（35 條）；
`TestRealSamples` 由 `origin/feat/bt-125-ack` 讀 9 份真報告（DW／MKD／Flash 各 3）行閘 1，ref 唔喺度就 skip，唔造假。
`python -m unittest engine.tests.test_bt_whatif_indicators`：BT2 嘅 19 條——閘 2 零未來函數（圖表週期＋跨 TF）、CoP 分母、`iStochastic`／`iBands`／ADX／MACD 手算值、`coreTF` 表、蓄力手數、四種重啟模式、籃子止損、乒乓對沖、Teleport、排行榜、切片體積閘。
