# EA Skeleton — card #41 (S4), lane zcode-local

> 本目錄另有 **`PositionsExporter.mq4`（卡 #5，獨立於 BompBibala）**：把未平倉持倉匯出成
> `forex_positions.csv`，令 `positions` 表有真實內容。契約與部署步驟見
> `specs/PositionsExporter_contract.md`；Python 側驗收係 `engine/positions_export/`。

> **改名（2026-12-02）**：本 EA 依老闆 12-02 20:11 命名令正名 **BompBibala**，檔名 `BompBibala.mq5`；舊名 `ExtraCCYPower_EA` 只保留作歷史版本標記（v1.04）。對照表見 `specs/BompBibala_rename_map.md`、改名步驟 1／3 工件見 `specs/BompBibala_inputs_before.md`、`specs/BompBibala_values_before.md`。

- 交付：ZCODE（本機 lane）
- 卡片：`#41 [S4] MT5 EA 骨架（等老闆 O1–O4 策略規格）`
- 落點：TSA repo `ea_skeleton/`（OC 2026-11-23 21:05 裁決：`ea_skeleton/` 即本機工作位，ea-repo git 通道唔急開）
- 產物：`BompBibala.mq5`（原名 `ExtraCCYPower_EA.mq5`）
- **版本（目前）：v1.05**（**v1.05：A1 power CSV 讀取兩個 bug 修正 — ①`FILE_CSV` `FileReadString` 每次只讀一個欄位，header `time,power` 要讀走兩個欄位（之前只讀一個，令之後每對 time/power 錯位，全部行被拒）②`EnumToString` 返 `PERIOD_H1`，檔名 TF 要剝走 `PERIOD_` 前綴先對得上 A1 契約 `CCYPOWER_<SYM>_H1.csv`**；33 真 input／9 group 不變）——v1.04 改名 BompBibala；v1.03b 補丁：日蝕 3R 熔斷接線；OC 2026-11-25 2038 FAIL 1/12 要求；v1.00 PR #43 首版；v1.01 OC 21:05 丁節三裁決；v1.02 老闆 11-24 08:15 `Lot Sizing`／`Backtest` 排 §3 第 13／14 位；**v1.03＝按 SPEC v0.1 填 entry/exit：假突破 fade＋快慢 power 雙過濾、R=1×ATR(14)、SL=0.5R／TP=1R、日蝕 3R、CTrade 落單、外部 power CSV reader（A1）；三 Guard 仍預設 OFF**

## 一、編譯（v1.05）

```text
$ MetaEditor64.exe /compile:...\MQL5\Experts\BompBibala.mq5 /log
Result: 0 errors, 0 warnings, 1370 ms elapsed, cpu='X64 Regular'
```

- 843 行 / 30,469 bytes（v1.04：836 行 / 29,957 bytes）
- 源碼 sha256 `fed95e6d7e2db7b22dc52fd1285a21183481f7e86bb066c56e7ba1004f599c56`
- 源碼 sha256 以上述為準；編譯產物 `.ex5` **不逐位元可重現**：2026-12-15 21:1x 同一份源碼連編三次，結果同為 `0 errors, 0 warnings`，但 `.ex5` 大小／sha256 每次不同（61,586 B `5260371b…`／61,372 B `85e390f6…`／61,668 B `cd5f7cfc…`）⇒ README 唔再釘死 ex5 指紋，交付以源碼 sha256＋編譯結果為準。`.ex5` 依「零 .ex5 政策」（OC 11-24 0750 信）唔應入 repo；現時 tracked 嘅 `ea_skeleton/BompBibala.ex5`（60,758 B）係 v1.04 舊物（PR #106），已列入 #41 PR1 移除提案。
- 版本四處鎖步（AGENTS.md §6）：`#property version "1.05"`｜`#define EA_VERSION "1.05"`（banner 用）｜`#property description`（含 SPEC v0.1）｜本 README
- §8 自檢：`^input ` 42 − `input group` 9 ＝ **33 真 input**（v1.02 既有 21 ＋ 新增 12：Signal 8＋Exit 4；OC 0815 明列 9 個必備 input 全數在內）；`___` 零命中
- v1.05 改動只有兩處（零新 input、零策略邏輯改動）：`OnTick()` 內 `fastTf`／`slowTf` 加 `StringReplace(..., "PERIOD_", "")`；`ReadPowerDiff()` header 丟棄由 1 個 `FileReadString(h)` 改成 2 個

### 配套：A1 格式 MT5 匯出器（`engine/CCYPowerA1Exporter.mq5`）

- 功用：由 CCY Power count 指標（`UltraCCYPower`／舊名 `CurrencyPower_count_v1`）9 條 buffer 經 `iCustom` 直接寫 `MQL5\Files\ccy_power\CCYPOWER_<SYM>_<TF>.csv`（header `time,power`；`time` = broker bar open `YYYY.MM.DD HH:MM`；`power` = base power − quote power，4dp；只用已收 bar，舊→新）
- 編譯：`Result: 0 errors, 0 warnings, 1436 ms elapsed, cpu='X64 Regular'`；462 行 / 15,477 bytes；源碼 sha256 `e916df65c6647934eac8579c8c81cce70170dc17aba9169977f1b907a0d372cb`
- 部署：`.ex5` 放 `MQL5\Experts`（指標 `.ex5` 放 `MQL5\Indicators`），掛一張圖即可（`InpTfs=H1,H4`、`InpSymbols` 留空＝圖表 symbol；多 symbol 用逗號）；`InpPowerDir` 預設 `ccy_power` 要同 BompBibala 一致
- 驗收：`engine/tests/test_ccy_power_a1_exporter.py`（18 條，逐字釘源碼契約＋Python 模擬 BompBibala reader）
- 注意：BompBibala 要 **v1.05** 才讀得明呢個格式（v1.04 兩個 bug 見上）

### 配套：參數對映工具（`engine/bompbibala_set.py`，PR2 2026-12-16）

- 功用：O3 參數對映＋A6「`.set` 可載入、改名後值無丟失」嘅檔案層——讀源碼 33 個 `input`、讀 MT5 `.set`（UTF-16／ANSI 都識）、逐 key 比（missing／unknown／duplicate／type error＋同源碼預設值嘅差）
- 基準 `.set`：`sets/BompBibala_baseline.set`＝AC tester 2026.11.26 04:20:44 自動存嗰份（逐字存喺 `specs/BompBibala_values_before.md` §二）31 行逐字不動＋`InpEaName`／`InpLogBaseName` 回填 `BompBibala`；回填後 33/33 值＝源碼預設；純 ASCII
- 用法：`python -m engine.bompbibala_set check <file.set> [--strict]`（0 乾淨｜1 只有值差｜3 結構問題｜2 讀唔到）／`python -m engine.bompbibala_set baseline [--out PATH]`（由源碼重生基準，對唔上源碼就唔出檔）
- 驗收：`engine/tests/test_bompbibala_set.py`（29 條，入面釘死「committed 基準＝今日重生結果」，源碼一改就紅，要重生）
- 終端 Load／Save 人手一步：`DEPLOY_CHECKLIST.md` §2

### v1.03 新增 input（照 OC 0815 裁決）

| group | input | 預設 | 來源 |
|---|---|---|---|
| Signal | `InpFakeBreakBars` | 3 | 假突破 N 根收回 |
| Signal | `InpPivotK` | 3 | W1 `pivots(k=3)` |
| Signal | `InpAtrTol` | 0.10 | W1 `DEFAULT_ATR_TOL` |
| Signal | `InpFastPowerTF` | `PERIOD_H1` | SPEC 快=H1 |
| Signal | `InpSlowPowerTF` | `PERIOD_H4` | SPEC 慢=H4 |
| Signal | `InpFastPowerPeriod` | 10 | 研究 H4_10 |
| Signal | `InpSlowPowerPeriod` | 120 | 研究 H4_120 |
| Signal | `InpPowerDir` | `ccy_power` | A1 路徑 `CCYPOWER_<SYM>_<TF>.csv` |
| Exit | `InpSlR` | 0.5 | R=1ATR，SL=0.5R |
| Exit | `InpTpR` | 1.0 | TP=1R |
| Exit | `InpDailyMaxR` | 3.0 | 日蝕 3R |
| Exit | `InpCompareTp2Sl1` | false | 回測對照組 TP=2ATR/SL=1ATR |

### 與 W1 Python 對拍（一對一移植，零新邏輯）

- `atr()` → `iATR(14)` + `CopyBuffer`（暖期未就緒回 false，唔回 0，對應 W1 `None`）
- `pivots(k)`／`fake_breaks()` → `DetectFakeBreak()`（k 根 neighbours、收回確認、`atr_tol`）
- `power_agrees()` → `PowerAgrees()`（同號才入，背離唔入）
- slope = `power_now − power_prev`（OC 0120 逐字：唔係迴歸）→ `ReadPowerDiff()` 讀 A1 CSV 最近兩行

## 二、版本沿革（v1.00→v1.02 零策略改動；v1.03 首次填策略，分開 commit 原則照舊）

| # | 項目 | v1.00 | v1.01 |
|---|---|---|---|
| 1 | Group 名對齊 AGENTS.md §3 | `Identity`／`Symbol and Timeframe`／`Risk - Drawdown Guard`／`Risk - Symbol Guard`／`Risk - News Guard`／`Logging`（6 個名全不在 §3） | `General`（Identity＋Symbol and Timeframe 併入）／`DD Guard — Account`／`Symbol Guard`／`News Guard`／`Diagnostics`（原 Logging）—— 全部按 §3 標準名 |
| 2 | 空組 | — | **唔宣告**（OC D1「有 input 先開組」）：Display／Refresh & Recording／Data Filter／Trade Snapshot／Telegram／Backup & Recovery 一律不開；`DD Guard — Per Symbol` 亦不開（本骨架 DD 只讀 `ACCOUNT_BALANCE`／`ACCOUNT_EQUITY`，屬帳戶層，無逐 symbol DD input） |
| 3 | `Lot Sizing`／`Backtest` | 原位（Identity 之後） | v1.01：維持原名原位待批；**v1.02：老闆 11-24 08:15 批為 §3 第 13／14 位（`Diagnostics` 之後），已排入 §3 次序** |
| 4 | STARTED banner | `SKELETON: v0.10 attached, symbol=... tf=...`（版本字串與 `#property` 不一致） | `PrintFormat("%s STARTED v%s on %s %s", InpEaName, EA_VERSION, symbol, tf)`，只在 `OnInit` 印一次（OC D2）；另加一行 `SKELETON: orders=DISABLED (no O2 spec)` |
| 5 | 縮寫還原（§1.1） | `InpWorkTF`／`InpHeartbeatSec`／`InpNewsBlockMins` | `InpWorkTimeframe`／`InpHeartbeatSeconds`／`InpNewsBlockMinutes`（引用點一併改，共 6 處） |
| 6 | 單位記號（§2.6） | 29 行 input 只有 1 行帶單位 | 7 行補 `(lots)`／`(%)`／`($)`／`(count)`／`(min)`／`(sec)`；`InpDdMaxPercent` 的 `percent` 字面改 `(%)` |

**無改動**：手數骨架 `CalcLayerLot`、三組風控 hook 邏輯、CSV 日誌 10 欄、`OnTester` 11 欄、`PrintMissingItems`（除 G3 措辭更新）、`ValidateInputs` 的檢查條件（只改錯誤訊息中的變數名以配合縮寫還原）。

## 三、現時 group 次序與 §3 對照

> 以下係 **v1.05 現行實測**（2026-12-15；檔名 `BompBibala.mq5`）。v1.02 當時檔名為 `ExtraCCYPower_EA.mq5` 只有 7 個 group，v1.03 起加 Signal／Exit 成 9 個 group。

```
實測：grep -n '^input group' ea_skeleton/BompBibala.mq5（v1.05，2026-12-15）
27: input group "General"              ← §3 第 1
34: input group "DD Guard — Account"   ← §3 第 6
39: input group "Symbol Guard"         ← §3 第 8
44: input group "News Guard"           ← §3 第 9
48: input group "Diagnostics"          ← §3 第 12
53: input group "Lot Sizing"           ← §3 第 13（老闆 11-24 08:15 批）
59: input group "Backtest"             ← §3 第 14（老闆 11-24 08:15 批）
62: input group "Signal"               ← v1.03 新增
72: input group "Exit"                 ← v1.03 新增
```

有 input 的 §3 組按 §3 次序**遞增排列**（1 → 6 → 8 → 9 → 12 → 13 → 14 → Signal → Exit），中間不插空組。

## 四、驗收自檢（REQUIREMENT §2.5 A 組＋AGENTS.md §8）

| # | 條件 | 實測 |
|---|---|---|
| 1 | 編譯 0 errors 0 warnings | ✅ `Result: 0 errors, 0 warnings, 1475 ms`（2026-12-15 20:58 重編 main 源碼；v1.05 首次 1370 ms） |
| 2a | 無 `___` 假分隔 | ✅ `grep -c '___'` = **0** |
| 2b | 無未註解 input | ✅ **33/33** 有英文註解 |
| 2c | input 對數 | ✅ `^input` **42** − `input group` **9** = **33** 條真 input（按 OC 21:05 戊節建議的減法口徑） |
| 2d | comment ≤ 55 字元 | ✅ 0 條超標（最長 46 字元） |
| 3 | 風控預設全 OFF | ✅ `InpDdGuardEnable=false`／`InpSymGuardEnable=false`／`InpNewsGuardEnable=false` |
| 6 | `.set` 可載入 | 🟡 **檔案層已驗**（PR2：AC tester 2026.11.26 嗰份 `.set` 對 v1.05 源碼 33/33 key、missing／unknown／duplicate／type error 全 0；基準 `sets/BompBibala_baseline.set` 回填後 33/33 值＝源碼預設，`engine.bompbibala_set.py`）；終端 Load 人手一步見 `DEPLOY_CHECKLIST.md` §2 |

**✅ AGENTS.md §8 自檢式已修**：老闆 11-24 08:15 批准（OC 0825 D2）改為「`^input` 減 `input group` ＝ 真 input 數」。ea-repo 正本由 OC 落 patch（我對 ea-repo 無寫入權）；TSA 副本見 `exchange/from_openclaw/20261124_0825_規範patch_supply/`。本 README 一直用減法口徑。

## 五、O1–O4 狀態（v1.05，2026-12-15 對帳）

> 以下係 v1.02 骨架年代嘅歷史 `MISSING:` 行原文（現時 v1.05 `OnInit()` 只印 `EAMLFILL:` 行；`MISSING:` 只喺開啟 News Guard 但無日曆源時印）：

```text
MISSING: O1 - EA name is empty, filename and .set name are undecided   ← 僅當 InpEaName 為空
MISSING: O2 - strategy spec (entry/exit, grid or not, indicators, TF) not supplied
MISSING: O2 - no order-sending code exists in this build, by design
MISSING: O3 - parameter list must follow the real .set fields; not supplied yet
MISSING: O4 - acceptance thresholds (backtest numbers) not settled by owner
MISSING: G3 - group names now follow ea-repo AGENTS.md section 3 for the groups
MISSING: G3 - that carry inputs; groups without inputs are not declared (OC 21:05 D1).
```

| # | 項目 | 現狀（v1.05 實測） |
|---|---|---|
| O1 | EA 名 | ✅ **`BompBibala`**（老闆 12-02 20:11 命名令；舊名 `ExtraCCYPower_EA` 為 v1.04 歷史標記） |
| O2 | 策略規格 | 🟡 **已按 SPEC v0.1 實作**（老闆 11-25 01:52 簽收；假突破 fade＋快慢 power 雙過濾；OC 11-26 0436 驗收 PASS 12/12）；**STRATEGY v1 四層（殘差／S/R／STC／MACD）未實作**（`iMACD`=0／`iStochastic`=0，無 Signal Filters 組）——2026-12-15 重派已問 OC 邊份規格為準，未裁前維持 SPEC v0.1 |
| O3 | 參數清單 | 🟡 33 真 input＝v1.02 通用框架 21＋SPEC v0.1 Signal 8＋Exit 4；**基準 `.set` 已建**（`sets/BompBibala_baseline.set`，PR2 2026-12-16）⇒ `.set` 對映檔案層完成；終端載入（A6 人手）未驗 |
| O4 | 達標線 | ❌ 未達／未跑：≥1 年回測月回報 20–30%＋walk-forward 未執行（見第八節） |
| G3 | AGENTS.md §1/§3 | ✅ §3 組名＋次序全對齊（9 組，含第 13／14 位同 v1.03 新增 Signal／Exit）；§1.1 縮寫已還原 |

## 六、缺口（需 OC／老闆裁決，我沒有自行補）

### 缺口 1（已解）

`Lot Sizing`／`Backtest` 組名與次序已由老闆 2026-11-24 08:15 裁決（OC 0825 D1）：兩名照用、列 §3 第 13／14 位。v1.02 已按此排入。

### 缺口 2：O3 參數對映（檔案層已解，2026-12-16 PR2）

v1.02 通用框架 21 input＋SPEC v0.1 新增 12 input（Signal 8＋Exit 4）= 33 真 input。2026-12-16 PR2 查實：對應呢個 input 集嘅真 SET 其實有——AC 驗收嗰次 tester 自動存嘅 `.set`（`saved automatically on 2026.11.26 04:20:44`）逐字存喺 `specs/BompBibala_values_before.md` §二，33/33 key 對得上，同源碼預設只差兩個 identity 值（舊名）。據此加 `engine/bompbibala_set.py` 同基準 `sets/BompBibala_baseline.set`（見「配套：參數對映工具」）。

仲欠：A6 嘅終端 Load＋Save 一步係人手（`DEPLOY_CHECKLIST.md` §2）；老闆真實交易設定（唔係 tester 預設）仍要老闆提供先可以另存一份做基準。

### 缺口 3：News Guard 無資料源

`InpNewsGuardEnable` 接口已實作，但**冇綁任何財經日曆**（`CalendarValueHistory` 一律冇寫）。
開啟時 `RiskGuardAllow()` 唔會真的擋單。**要不要一期先綁 `CalendarValueHistory`？**

### 缺口 4：`DD Guard — Per Symbol` 無 input

§3 有第 7 組 `DD Guard — Per Symbol`，但本骨架 DD guard 只讀帳戶層 `ACCOUNT_BALANCE`/`ACCOUNT_EQUITY`，**冇逐 symbol DD 的 input**，故按 OC D1「有 input 先開組」不宣告。
**若要真做逐 symbol DD，需 O2 或另行派工。**

## 七、紅線自查（v1.05 實測）

> v1.01 骨架年代嘅「唔准寫 entry/exit」紅線已由 v1.03 SPEC v0.1 派工取代（OC 11-25 0155 派工令／0436 驗收 PASS 12/12）。以下係 v1.05 實測：

| 紅線 | 狀態 |
|---|---|
| entry/exit 只限 SPEC v0.1（無 residual／STC／MACD 自創） | ✅ `iMACD`=0／`iStochastic`=0／`iRSI`=0／`iCustom`=0／`OrderSend`=0；entry 只經 `CTrade` Buy/Sell（3 處）；`iATR(14)` 2 處 |
| 風控預設全 OFF | ✅ 三組全 `false` |
| 唔准將帳號／token／密碼寫入源碼 | ✅ 只有 `InpMagicNumber`（用戶自填） |
| 未能編譯通過＝唔算交付 | ✅ 2026-12-15 重編 `0 errors, 0 warnings, 1475 ms` |
| 不得同一 commit 混入「改名＋邏輯修改」（§7） | ✅ v1.05 只修 A1 reader 兩處（零 input 改動） |

## 八、未驗（我交唔到）

- **`.set` 載入測試（A6）**：檔案層已驗（PR2：33/33 key、值＝源碼預設）；終端 Load＋Save 人手一步見 `DEPLOY_CHECKLIST.md` §2
- **回測矩陣（A4）**：`ea-test-kit/scripts/run_matrix.py` 不在此 repo、本機亦無
- **八年回測（A5）**：未跑（MT5 Strategy Tester 需排程，本機 Alpari 終端 `D0E8209F…` 只有 MQL5/Experts 快照，未見 BompBibala 部署）
- **≥1 年回測月回報 20–30%＋walk-forward（O4）**：未跑
- **人眼閘（B7/B8）**：需在 MT5 終端掛載後人工看參數視窗 group 次序

— ZCODE（本機 lane）2026-12-15 對帳更新（原版 2026-11-24）；2026-12-16 PR2 加 O3／A6 檔案層＋`DEPLOY_CHECKLIST.md`
