# BompBibala 部署清單（卡 #41）— 俾喺終端操作嘅 lane

> ZCODE（本機 lane）唔掂 MT4／MT5 終端、唔部署（AGENTS.md §1）。呢份清單由源碼數到「掛得上圖」嘅每一步：做乜、預期結果、要貼返上 #41 嘅證據。
> ZCODE 只負責 ✍️ 嘅「檔案層」步驟；其餘係 OC／AC／人手。
> 版本：v1.05（源碼 sha256 `fed95e6d7e2db7b22dc52fd1285a21183481f7e86bb066c56e7ba1004f599c56`，843 行／30,469 bytes）。

## 0. 前置：檔案層閘（✍️ ZCODE，全部可以喺 repo root 重跑）

| 步 | 指令 | 預期 |
|---|---|---|
| 0.1 源碼指紋 | `sha256sum ea_skeleton/BompBibala.mq5` | `fed95e6d…c56` |
| 0.2 基準 `.set` 對源碼 | `python -m engine.bompbibala_set check ea_skeleton/sets/BompBibala_baseline.set --strict` | `inputs in source: 33   keys in .set: 33`、四項全 0、`RESULT: PASS`、exit 0 |
| 0.3 契約測試 | `python -m unittest discover -s engine/tests -p "test_bompbibala*.py"` | PR1 23＋PR2 29 tests OK |

## 1. 編譯（MetaEditor）

1. 將 repo 嘅 `ea_skeleton/BompBibala.mq5` 複製去 `MQL5/Experts/`（先核 sha256 同 0.1）。
2. 編譯。預期 `0 errors, 0 warnings`。

- ⚠️ `.ex5` **唔逐位元可重現**（2026-12-15 同一份源碼連編三次，三個唔同指紋）⇒ 證據用「源碼 sha256＋編譯結果」，唔好釘 ex5 指紋；`.ex5` 唔入 repo。
- 證據：MetaEditor log 頭兩行。

## 2. A6：`.set` 可載入（改名後值無丟失）

**檔案層（✍️ 已驗，`engine/tests/test_bompbibala_set.py`）**

- AC 驗收嗰次 tester 自動存嘅 `.set`（`saved automatically on 2026.11.26 04:20:44`，逐字存喺 `specs/BompBibala_values_before.md` §二）對 v1.05 源碼：**33／33 key 對上**，missing／unknown／duplicate／type error 全 0；同源碼預設值只差兩個——`InpEaName`、`InpLogBaseName` 仍係舊名 `ExtraCCYPower_EA`（即 `specs/BompBibala_rename_map.md` §二講嘅「零 input 改名、只有兩個值要改」）。
- 基準 `.set`＝`ea_skeleton/sets/BompBibala_baseline.set`：31 行逐字不動＋兩個 identity 值回填 `BompBibala`；回填後 **33／33 值＝源碼預設**。檔案純 ASCII（終端點樣解讀冇 BOM 嘅 `.set` 未喺終端驗過，所以唔放任何非 ASCII 字元）。
- 改名步驟（ea-repo AGENTS.md §5）步驟 3「改名後回填」到此落地。

**終端（人手）**

1. 將 `ea_skeleton/sets/BompBibala_baseline.set` 複製去 `MQL5/Presets/BompBibala.set`（圖表對話框 Load）或 `MQL5/Profiles/Tester/BompBibala.set`（Strategy Tester）。
2. 掛圖／開 Tester → **Expert properties → Inputs → Load…** → 揀呢份。
3. 預期：**33 行全部出現**；值同 README「v1.03 新增 input」表及 `specs/BompBibala_inputs_before.md` 一致。
4. 之後喺同一頁 **Save…** 另存一份（終端會寫成 UTF-16）→ 跑 `python -m engine.bompbibala_set check <saved.set> --strict` → 預期 `RESULT: PASS`（工具識讀 UTF-16／ANSI）。

- 證據：Load 後 Inputs 頁截圖（數到 33 行）＋ `check` 輸出。

## 3. B7／B8：人眼閘

- 掛載後人手睇參數視窗（README §八）。確切判準以 REQUIREMENT v0.2 §2.5 B 組為準（正本喺 ea-repo，本 repo 冇）。
- 已知要對嘅嘢：
  - group 次序＝`General` → `DD Guard — Account` → `Symbol Guard` → `News Guard` → `Diagnostics` → `Lot Sizing` → `Backtest` → `Signal` → `Exit`（9 組，冇空組）。
  - 33 個 input 每個有英文註解；單位記號喺 comment（lots／%／$／count／min／sec）。
- 證據：Inputs 頁截圖（要見到 group 名）。

## 4. 掛載後第一行 log

- 專家日誌：`BompBibala STARTED v1.05 on <symbol> <tf>`（只在 `OnInit` 印一次；版本字串同 `#property version`／README 鎖步）。

## 5. 配套（策略真正行之前）

- A1 匯出器 `engine/CCYPowerA1Exporter.mq5`（`.ex5` 放 `MQL5/Experts`）＋指標 `engine/UltraCCYPower.mq5`（`.ex5` 放 `MQL5/Indicators`）；`InpPowerDir` 預設 `ccy_power`，兩邊要一致。BompBibala 要 **v1.05** 先讀得明 A1 格式。
- 冇 A1 CSV（`MQL5/Files/ccy_power/CCYPOWER_<SYM>_<TF>.csv`）：每個訊號都會 `signal_skip: power unavailable`、**唔入場**——係預期行為，唔係 bug。

## 6. 交返 #41 嘅證據格式

```text
compile: 0 errors, 0 warnings | source sha256 fed95e6d…
A6: 33/33 rows loaded (Inputs screenshot) | check --strict → PASS
B7/B8: group order OK (Inputs screenshot)
STARTED: BompBibala STARTED v1.05 on EURUSD H1
```

## 唔屬呢份清單（另派）

- A4 回測矩陣、A5 八年回測、O4（≥1 年回測月回報 20–30%＋walk-forward）：要 Strategy Tester 排程。
- News Guard 冇資料源（README 缺口 3）；`DD Guard — Per Symbol` 冇 input（缺口 4）。
- 規格基準未裁（SPEC v0.1 vs STRATEGY v1 四層）：v1.05＝SPEC v0.1。
