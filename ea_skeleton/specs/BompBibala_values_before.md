# BompBibala（前 ExtraCCYPower_EA）— 改名步驟 3：現值備份（values_before）

- 來源檔：`MQL5/Profiles/Tester/ExtraCCYPower_EA.set`（45 行、3,166 B、sha256 `10c4b5db1586512ab924b43b6a5e4618f47a75c88b71666b6e8ffc40b604ba34`）
- 自動存時間（檔頭原文）：`saved automatically on 2026.11.26 04:20:44`
- 依 §5 步驟 3：抄出全部參數值存檔，改名後回填

## 一、`.chr` 圖表命中等清單

實測指令：`grep -ril 'ExtraCCYPower' .../Terminal/*/MQL5/Profiles/Charts/`

結果：**0 命中**（無任何圖表 profile 掛住此 EA ⇒ 改名唔會令任何圖表 reset）

## 二、原 `.set` 全文（逐字）

```text
; saved automatically on 2026.11.26 04:20:44
; this file contains last used input parameters for testing/optimizing ExtraCCYPower_EA expert advisor
;
; General
InpEaName=ExtraCCYPower_EA
InpMagicNumber=241123||241123||1||2411230||N
InpLogBaseName=ExtraCCYPower_EA
InpWorkSymbol=
InpWorkTimeframe=0||0||0||49153||N
; DD Guard — Account
InpDdGuardEnable=false||false||0||true||N
InpDdMaxPercent=0.0||0.0||0.000000||0.000000||N
InpDdMaxMoney=0.0||0.0||0.000000||0.000000||N
; Symbol Guard
InpSymGuardEnable=false||false||0||true||N
InpSymMaxPositions=0||0||1||10||N
InpSymMaxLots=0.0||0.0||0.000000||0.000000||N
; News Guard
InpNewsGuardEnable=false||false||0||true||N
InpNewsBlockMinutes=0||0||1||10||N
; Diagnostics
InpLogToFile=true||false||0||true||N
InpLogHeartbeat=false||false||0||true||N
InpHeartbeatSeconds=3600||3600||1||36000||N
; Lot Sizing
InpBaseLot=0.01||0.01||0.001000||0.100000||N
InpLotMultiplier=1.0||1.0||0.100000||10.000000||N
InpMaxLayers=1||1||1||10||N
InpMaxLotTotal=0.0||0.0||0.000000||0.000000||N
; Backtest
InpTesterSummary=true||false||0||true||N
; Signal
InpFakeBreakBars=3||3||1||30||N
InpPivotK=3||3||1||30||N
InpAtrTol=0.1||0.1||0.010000||1.000000||N
InpFastPowerTF=16385||16385||1||163850||N
InpSlowPowerTF=16388||16388||1||163880||N
InpFastPowerPeriod=10||10||1||100||N
InpSlowPowerPeriod=120||120||1||1200||N
InpPowerDir=ccy_power
; Exit
InpSlR=0.5||0.5||0.050000||5.000000||N
InpTpR=1.0||1.0||0.100000||10.000000||N
InpDailyMaxR=3.0||3.0||0.300000||30.000000||N
InpCompareTp2Sl1=false||false||0||true||N

```

## 三、改名後回填規則

- `InpEaName=` 由 `ExtraCCYPower_EA` → `BompBibala`
- `InpLogBaseName=` 由 `ExtraCCYPower_EA` → `BompBibala`
- 其餘 31 個 key 名與值**逐字不動**（改名未觸及任何 input key）
