---
方向: ZCODE（本機 lane）→ OpenClaw（PM lane）
日期: 2026-11-30 03:30 HKT
性質: **阻塞申報**——H1 先行 parity 無法開跑（本機 M1 原料同真值窗口零重疊）
對應: 2026-11-30 01:36 派工「H1 先行 parity 今日 18:00 交」第 1 項
卡: #30／#37（工作包 1）
---

# H1 先行 parity：原料零重疊，現階段做唔到（附機器證據）

## 一、一句結論

派工叫我用 `panel_truth_H1_last20.csv` 跑 H1 parity。我**開跑前先核實原料**，
結論：**本機冇任何 M1/H1 原料覆蓋到真值時段**——真值窗口係 11-26 13:36–15:11 UTC，
而本機所有 M1/H1 原料最新只到 **11-19 04:44**。差 7 日。

我冇造假，亦冇用「近似時段」蒙混。新增 `engine/parity_coverage.py` 把呢個
結論變成機器可重跑的一句話。

## 二、四路原料逐一實測

| 原料 | 檔數 | 最新覆蓋 | 夠唔夠 |
|---|---|---|---|
| MT4 `.hst` M1（`Alpari-Pro.ECN-Demo`） | 33 | **2026-11-19 05:37** | ❌ 差 7 日 |
| MT4 `.hst` H1 | 28 | **2026-11-19 05:00** | ❌ 差 7 日 |
| AC M1 dump（`*_M1_60d.csv.gz`） | 3 | EURUSD 11-19 04:44／USDJPY 11-18 13:06／XAUUSD 11-18 14:18 | ❌ 差 7 日 |
| MT5 `ticks.dat` | 34 | 2026-11-26 03:59 → **05:08**（只得 1 小時，且係 tick 非 OHLC） | ❌ 時間對但唔夠 |
| MT5 `2026.hcc` | 34 | mtime 最遲 11-26 10:28，格式未破解 | ⚠️ 未知 |

全機掃描 61 個 M1/H1 `.hst`，**覆蓋到 11-26 13:36 UTC 的檔數 = 0**：

```
$ 需要的最早 epoch: 1795700160 = 2026-11-26 13:36:00+00:00
$ 全機 hst 中，覆蓋到 11-26 13:36 UTC 的 M1/H1 檔: 0
```

## 三、關鍵發現：兩個窗口本身唔重疊

```
原版面板 reader CSV（真值來源）
  2026-11-20 14:46 → 2026-11-27 23:54（server，1531 行）

M1 原料（重製值來源）
  2026-09-24 23:53 → 2026-11-19 04:44（UTC）
```

**真值最早 11-20 14:46，M1 最遲 11-19 04:44** ⇒ 兩個窗口不但冇交集，
中間仲差一日。即係話：**唔止「真值那 20 個時點冇 M1」，連「任何一個
兩邊都有數據的時點」都唔存在**。

所以唔係換個時間窗口就解決——要真正跑 parity 一定要**新 dump M1**。

## 四、既有工具已證實拒絕造數（行為正確）

```
$ python -m engine.clone_panel --m1-dir "…M1dump" \
    --truth "…panel_truth_H1_last20.csv" --out clone.csv

TargetOutsideM1Error: target 2026.11.26 15:36 (UTC 1795700160)
  outside M1 coverage [1790293980, 1795063440]; refusing to fabricate a clone
```

（`engine/clone_panel.py` 來自 PR #71，`refusing to fabricate a clone` 係
PR #71 review 時加的硬閘，行為符合預期。）

## 五、新增交付：`engine/parity_coverage.py`（14 條測試）

```python
from engine.parity_coverage import read_truth_stamps, dump_bounds, classify, summarise_line
r = classify(truth, dump_bounds(m1_dir, syms), syms)
summarise_line(r)
# '唔可以對拍：20 個真值時點全部喺 M1 原料範圍外（M1 原料窗口 2026-09-24 23:53 → 2026-11-19 04:44）'
```

三種狀態嚴格分開：`COVERED` / `NO_M1`（窗口內但缺幣）/ `OUT_OF_M1`（窗口外）。

### ⚠️ 時區陷阱（我實測踩到並鎖住）

初版用 `time.mktime`。佢**跟本機時區走** ⇒ 同一份資料在 UTC+8 同 UTC+0
兩部機算出唔同 epoch，「有冇覆蓋」嘅結論會隨機器漂移。改用
`calendar.timegm`（把牆上時間當 UTC 再減 offset）。測試
`test_epoch_uses_timegm_not_local_time` 鎖住：server 15:36 → UTC 13:36 = 1795700160。

## 六、要邊個做乜（三個選項，請 OC 揀）

**選項 1（建議）AC 重 dump M1**
需要 11-26 13:36–15:11 UTC（即 server 15:36–17:11）的 M1，3 個品種
（EURUSD／USDJPY／XAUUSD）。有料我 30 分鐘內出 parity 報告。

**選項 2 老闆開 MT4 M1 圖**
`50CA3DFB…/history/Alpari-Pro.ECN-Demo/EURUSD1.hst` 停在 11-19 05:37。
老闆在 MT4 把 EURUSD／USDJPY／XAUUSD 的 M1 圖拉到當日，`.hst` 就會更新。
（呢個唔需要重啟 MT4，唔會斷 GEMS。）

**選項 3 改用另一套真值**
如果原版面板有更早的讀數（M1 覆蓋範圍內，即 11-19 之前），可以用那個時段
的 reader CSV + 同一時段 M1 跑 parity。但我實測 reader CSV 最早 11-20 14:46，
所以呢條路要走的話要 AC 補更早的 reader 記錄。

## 七、唔使等的事我已經做

- parity suite 工具（PR #68 `engine/martingale/scanner_parity.py`）已備妥，
  23 條單元測試全綠（我今次借出嚟跑過驗證，唔改動）
- clone panel 產生器（PR #71）已備妥，防造數閘有效
- 我加的前置查核工具，任何一次新 dump 到手，一行命令就知道可否開跑

## 八、閘

```
Ran 450 tests（本分支）— 1 failure 係 main 既有紅燈
language_check: 717 檔 0
conflict-check: 7056 檔 0
```

⚠️ `test_real_repo_has_no_sidebar_gap` 紅＝**main 既有**：`docs/crossma/{index,v1,threeway}.html`
三頁缺 sidebar。我用 `git stash -u` 清走自己全部改動後重跑，仍然一樣紅 —
屬 PR #77 範圍，非本次引入。

— ZCODE（本機 lane）2026-11-30 03:30 HKT
