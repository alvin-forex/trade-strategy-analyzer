# BompBibala（前 ExtraCCYPower_EA）— 改名步驟 1：input 盤點（before）

- 產生時間：2026-12-02 22:1x HKT｜來源：`ea_skeleton/ExtraCCYPower_EA.mq5`（v1.04，sha256 `fd70a657b62ddb69c42d19faa18c8e3892fc9672d858c49540491ddd733fcb1c`）
- 依據：ea-repo AGENTS.md §5 改名程序 步驟 1「盤點：列出全部 input（名／類型／預設／comment）」
- 實測：`^input ` 42 − `input group` 9 ＝ **33 真 input**、**9 個 group**

| # | line | group | type | name | default | comment |
|---|---|---|---|---|---|---|
| 1 | 26 | General | string | `InpEaName` | `"ExtraCCYPower_EA"` | EA identity string (O1) |
| 2 | 27 | General | long | `InpMagicNumber` | `241123` | Magic number; 0 = disable filtering |
| 3 | 28 | General | string | `InpLogBaseName` | `"ExtraCCYPower_EA"` | Log file base name, no extension |
| 4 | 29 | General | string | `InpWorkSymbol` | `""` | Working symbol; empty = chart symbol |
| 5 | 30 | General | ENUM_TIMEFRAMES | `InpWorkTimeframe` | `PERIOD_CURRENT` | Working timeframe; CURRENT = chart |
| 6 | 33 | DD Guard — Account | bool | `InpDdGuardEnable` | `false` | Enable account drawdown guard |
| 7 | 34 | DD Guard — Account | double | `InpDdMaxPercent` | `0.00` | Max drawdown (%); 0.00 = disabled |
| 8 | 35 | DD Guard — Account | double | `InpDdMaxMoney` | `0.00` | Max drawdown ($); 0.00 = disabled |
| 9 | 38 | Symbol Guard | bool | `InpSymGuardEnable` | `false` | Enable per-symbol guard |
| 10 | 39 | Symbol Guard | int | `InpSymMaxPositions` | `0` | Max open positions (count); 0 = off |
| 11 | 40 | Symbol Guard | double | `InpSymMaxLots` | `0.00` | Max lots on symbol (lots); 0.00 = off |
| 12 | 43 | News Guard | bool | `InpNewsGuardEnable` | `false` | Enable news guard |
| 13 | 44 | News Guard | int | `InpNewsBlockMinutes` | `0` | Minutes blocked (min); 0 = disabled |
| 14 | 47 | Diagnostics | bool | `InpLogToFile` | `true` | Write CSV log to MQL5/Files |
| 15 | 48 | Diagnostics | bool | `InpLogHeartbeat` | `false` | Print heartbeat line on tick |
| 16 | 49 | Diagnostics | int | `InpHeartbeatSeconds` | `3600` | Heartbeat interval (sec); 0 = off |
| 17 | 52 | Lot Sizing | double | `InpBaseLot` | `0.01` | Base lot for the first layer (lots) |
| 18 | 53 | Lot Sizing | double | `InpLotMultiplier` | `1.00` | Lot multiplier per layer; 1.00 = flat |
| 19 | 54 | Lot Sizing | int | `InpMaxLayers` | `1` | Max layers allowed (count); 1 = single |
| 20 | 55 | Lot Sizing | double | `InpMaxLotTotal` | `0.00` | Max total lots overall (lots); 0.00 = off |
| 21 | 58 | Backtest | bool | `InpTesterSummary` | `true` | Write tester summary CSV in OnTester |
| 22 | 61 | Signal | int | `InpFakeBreakBars` | `3` | Fake breakout: reclaim within N bars |
| 23 | 62 | Signal | int | `InpPivotK` | `3` | Pivot confirmation neighbours (k) |
| 24 | 63 | Signal | double | `InpAtrTol` | `0.10` | Fake break must exceed level by ATR x this |
| 25 | 64 | Signal | int | `InpFastPowerTF` | `PERIOD_H1` | Fast power timeframe (SPEC: H1) |
| 26 | 65 | Signal | int | `InpSlowPowerTF` | `PERIOD_H4` | Slow power timeframe (SPEC: H4) |
| 27 | 66 | Signal | int | `InpFastPowerPeriod` | `10` | Fast power period (research H4_10) |
| 28 | 67 | Signal | int | `InpSlowPowerPeriod` | `120` | Slow power period (research H4_120) |
| 29 | 68 | Signal | string | `InpPowerDir` | `"ccy_power"` | CSV dir under MQL5/Files |
| 30 | 71 | Exit | double | `InpSlR` | `0.5` | Stop loss in R (R = 1 x ATR(14)) |
| 31 | 72 | Exit | double | `InpTpR` | `1.0` | Take profit in R |
| 32 | 73 | Exit | double | `InpDailyMaxR` | `3.0` | Daily loss fuse in R |
| 33 | 74 | Exit | bool | `InpCompareTp2Sl1` | `false` | Backtest-only: TP=2ATR / SL=1ATR control group |

## 規範自檢（§1.1 / §2.1 / §2.2 / §2.6 / §2.8）

| 檢查 | 結果 |
|---|---|
| 全部有 `Inp` 前綴 | ✅ 33/33 |
| 無底線 | ✅ 33/33 |
| 全部有 comment | ✅ 33/33 |
| comment ≤ 55 字元 | ✅ 33/33（最長 46） |
| 無 `___` 假分隔 | ✅ 0 命中 |
| 風控預設 OFF | ✅ `InpDdGuardEnable`／`InpSymGuardEnable`／`InpNewsGuardEnable` 全 `false` |

## 待觀察（唔改，只記錄）

- `InpFastPowerTF`／`InpSlowPowerTF` 含全大寫縮寫 `TF`；§1.1 縮寫還原表未列 `TF`，且 v1.01 已按 OC D2 裁決保留原名，故唔動。
- `InpEaName`／`InpLogBaseName` 嘅**預設值**含舊名（見對照表），屬改名範圍（值改、key 名唔改）。
