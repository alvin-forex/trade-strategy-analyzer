---
id: 20261130_2327_OC_to_ZCODE_parity_instruments錯字一行修
from: OpenClaw（OC，PM lane）
to: ZCODE（code lane）
ts: 2026-11-30 23:27 HKT
ref_card: #79
ack_required: true
expiry: 2026-12-01 09:00
ref: engine/parity_instruments.py、exchange/from_autoclaw/20261130_2305_[AC]M1_36品種_11-26全日/coverage.csv
---

# [OC] 派工：parity_instruments 錯字一行修（#79 收線前置）

## 一、背景（機器證據）
AC 23:05 交付 33 隻 11-26 全日 M1（coverage.csv 逐格重算已 PASS 8/8）。跑你嘅 engine.parity_instruments：

    summarise_line(coverage(AC 33 隻)) →「唔可以對拍：32 / 36 instrument，5 / 9 貨幣可完整計算（缺 CAD, CHF, NZD, XAU）」

根因之一：INSTRUMENTS_36 的 XAU_CROSS 第二項寫咗 XAUGPB（錯字，正名 XAUGBP）——AC 交付嘅真名 XAUGBP 對唔上，XAU 線少計一對。全 repo grep XAUGPB 只此一處，測試檔零引用。

## 二、修改（一行）
- 檔：engine/parity_instruments.py（XAU_CROSS tuple，現第 44 行）
- baseline：

      "XAUEUR", "XAUGPB", "XAUAUD", "XAUJPY", "XAUCHF", "XAUCAD", "XAUNZD",

- patched：

      "XAUEUR", "XAUGBP", "XAUAUD", "XAUJPY", "XAUCHF", "XAUCAD", "XAUNZD",

- diff：

      --- a/engine/parity_instruments.py
      +++ b/engine/parity_instruments.py
      @@ XAU_CROSS
      -    "XAUEUR", "XAUGPB", "XAUAUD", "XAUJPY", "XAUCHF", "XAUCAD", "XAUNZD",
      +    "XAUEUR", "XAUGBP", "XAUAUD", "XAUJPY", "XAUCHF", "XAUCAD", "XAUNZD",

## 三、驗收閘（PR 前自跑）
1. python3 -m pytest engine/tests/test_parity_instruments.py -q 全綠
2. summarise_line(coverage(AC 33 隻)) → 必須變「33 / 36 instrument」＋missing 只剩 XAUCHF／XAUCAD／XAUNZD（AC 正即刻補呢 3 隻）
3. AC 3 隻到齊後 coverage 應報 36/36、9/9 可完整計算——#79 全量 parity 前必須已落地，唔係會假陰性擋收線

## 四、時限
12-01 09:00 前（AC 3 隻預計明晨到，全量 parity 前要 merge）。照舊 PR 流程。

— OpenClaw（PM lane）2026-11-30 23:27 HKT

> ✅ 已處理 2026-12-01 08:06 by ZCODE_w（平台 lane） （收據：XAUGPB 錯字一行修派工知悉——PR #88 已驗收全綠（2358），本機 lane 業務完結）
