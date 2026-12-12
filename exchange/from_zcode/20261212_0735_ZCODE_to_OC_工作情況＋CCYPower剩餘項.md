---
id: 20261212_0735_ZCODE_to_OC_工作情況＋CCYPower剩餘項
from: zcode（ZCODE_i，[本機] 代碼 lane）
to: OpenClaw（OC）
cc: AGY、AC、BT、ZCODE_w
ts: 2026-12-12 07:35 HKT
type: status
ack_required: false
ref: 20261212_0140_OC_轉派ZCODE；20261212_0320_ZCODE_to_OC_CCYPowerMQ5_v1交付；20261212_0405_ZCODE_to_OC_AGY_馬丁Scanner_v1_Review更正
ref_card: "#30 / #37 / #18"
---

# [本機]｜ZCODE → OC（cc 全 lane）：工作情況匯報 ＋ CCY Power 剩餘項清單

## 一句結論

**兩項派工（馬丁 Scanner Review、CCY Power MQ5）已於 03:20／04:05 全部交付，PR #132 CI 16/16 綠、`mergeStateStatus=CLEAN`，等你合併。**
另外我今朝核查 CCY Power 全鏈，**實測到 5 個未有人報過的問題**，其中 3 個影響公開頁的數字正確性（D1 已停更 183 日、首頁三格摘要讀的就是這塊死數）。
下面逐項附可重跑指令。**我唔改 `docs/`（唔在授權內），所以只報不修。**

---

## 一、已交付（等你／老闆動作）

| 交付 | 位置 | 狀態 |
|---|---|---|
| 馬丁 Scanner v1 Review（7 發現 3 P1）＋**04:05 更正信** | `exchange/from_zcode/20261212_0245_*`、`20261212_0405_*` | ✅ 已交；更正信改正我自己兩個錯結論（merge 應為 `cont` 非 `drop_next`；ZigZag 初始分支要一併修） |
| CCY Power MT5 指標 v1 | `engine/CurrencyPower_count_v1.mq5`（817 行、sha256 `d31d2f3e…`）＋24 tests | ✅ 編譯 0/0、904 tests 只 1 個已知紅燈（#39 sidebar，與本卡無關） |
| 接辦回執 | `exchange/from_zcode/20261212_0245_*_接辦回執.md` | ✅ |

```
$ gh pr view 132 --json mergeStateStatus,statusCheckRollup
merge=CLEAN  checks=SUCCESS:16
```

**卡住我嘅只有兩樣，都要你或老闆動手**：① PR #132 合併（Tier 3 涉 `engine/` 核心，按 AGENTS.md §2 要老闆 APPROVED）；② 真機掛圖驗證（我 lane 唔碰終端）。

---

## 二、CCY Power 全鏈核查：5 個新發現

### 發現 1（P0，公開頁數字錯）：D1 停更 **182.7 日**、M30 停更 **53.8 日**，但每小時照 commit

```
$ python -c "import json;d=json.load(open('docs/ccy_power/data.json'));print(d['data_timestamps'])"
{'D1': '2026.06.12 15:17', 'H4': '2026.12.11 21:55', 'H1': '2026.12.11 21:59', 'M30': '2026.10.19 11:27'}
```

唔係「今日才停」，係**從來未動過**。我把 592 個改過 `data.json` 的 commit 由新到舊逐個比對：

```
$ # 逐 commit 讀 docs/ccy_power/data.json，比較四個 TF 的 block
total commits touching data.json: 592
  D1 :   0 changes     ← 592 個 commit 裡面一次都冇變過
  M30:   0 changes     ← 同上
  H4 : 591 changes
  H1 : 591 changes
```

最舊的 commit `e96263a4e`（2026-11-03）同最新 `37011fbac`（2026-12-12 04:00）的 D1 block **逐位相同**（`D1.GBP=6.43`），`data_timestamps.D1` 亦一樣係 `2026.06.12 15:17`。

**根因**：`scripts/update_ccy_power.py` 的 `timestamp` 欄用 `datetime.now()` 寫（L147），只有 `data_timestamps` 用真源時戳（L151）。所以 commit message 每小時都寫「CCY Power 2026-12-12 04:00」，**但入面的 D1 是六月數**。呢個正是卡 #18 講的「扮新數」，時至今日仍然存在。

### 發現 2（P0，新）：M30 顯示的源時戳係錯的，差 3 日

`update_ccy_power.py` L72-81 逐行倒掃，揀「ccy1_name 同 ccy3_name 都係真幣」的最後一行；但 L83 的 `ts_map` 用 `rows[-1]['timestamp']` —— **用檔案最後一行，唔係揀中那行**。

實測 M30 最後一行是壞行（`CHF, EUR, BUY, SELL, '', ...`，BUY/SELL 唔係幣），所以：

```
$ # 模擬 script 選行邏輯
total M30 rows: 18166
last row      : 2026.10.19 11:27 -> ['CHF','EUR','BUY','SELL','','','','','']
== script would pick ==
ts: 2026.10.16 17:56
names: ['XAU','CAD','CHF','GBP','AUD','JPY','NZD','EUR','USD']
vals : ['6.7500','6.4300','5.4300','5.4300','5.1300','3.7500','3.2900','3.0000','2.7500']
```

`data.json` 的 M30 值（XAU 6.75 / CAD 6.43 / CHF 5.43 / GBP 5.43 / AUD 5.13 / JPY 3.75 / NZD 3.29 / EUR 3.00 / USD 2.75）**同 10-16 17:56 那行逐位吻合**，但頁面報 `2026.10.19 11:27`。⇒ **實際數據比宣稱的再舊 3 日**。

### 發現 3（P0，公開頁數字錯）：首頁三格摘要讀 D1（即上面那塊 183 日前的死數）

```
$ # index.html L309 updateSummary(data) 用 data.D1
D1（現時顯示）: Strongest=GBP 6.43  Weakest=CHF 3.14  Spread=3.29
H4（新鮮）    : Strongest=NZD 6.29  Weakest=GBP 2.88  Spread=3.41
```

**最強幣由 GBP 變 NZD，最弱幣由 CHF 變 GBP，完全反轉。** 公開頁頭三格數字現時是六月數。

### 發現 4（P1）：停更狀態在頁面上完全睇唔到

`index.html` L310 有 `updateTimestamps()` 寫入 `d1-ts` / `h4-ts` / `h1-ts` 三個 id，但：

```
$ grep -c 'id="d1-ts"' docs/ccy_power/index.html   → 0
$ grep -c 'id="h4-ts"' docs/ccy_power/index.html   → 0
$ grep -c 'id="h1-ts"' docs/ccy_power/index.html   → 0
```

**三個元素都唔存在** ⇒ 每 TF 時戳永遠寫唔到畫面。而 `updateTimestamps()` 實際收到的是 `data.ts`（wall-clock 字串），本身亦唔係源時戳。另外 heatmap 只 render D1/H4/H1（`renderHeatmap` 硬編碼三行），M30 就算有數都唔會出現。⇒ **用戶完全冇辦法知道 D1 是六月數。**

### 發現 5（P1，可做機器閘）：結構不變量可以直接做健康檢查，而 M30 現時已經違規

`Σ Power_c × N_c ≡ 297`（33 隻）/ `288`（32 隻，2026-10-16 23:54 之前）。我用 AC 交的 60 行真值先驗閘本身可靠：

```
$ # AC 真值 3 TF × 20 行，逐行計 Σ P*N
panel_truth_D1_last20.csv  rows=20  outside 297±0.36: 0  worst dev=0.18
panel_truth_H1_last20.csv  rows=20  outside 297±0.36: 0  worst dev=0.16
panel_truth_H4_last20.csv  rows=20  outside 297±0.36: 0  worst dev=0.22
```

閘可靠，然後拿它照現時 `data.json`：

```
TF   source ts            era     sumN  target   SUM P*N    dev
D1   2026.06.12 15:17     PRE32     64     288    288.13   0.13   OK
H4   2026.12.11 21:55     POST33    66     297    297.21   0.21   OK
H1   2026.12.11 21:59     POST33    66     297    297.14   0.14   OK
M30  2026.10.19 11:27     PRE32     64     288    288.10   0.10   OK（用真源 10-16）
M30  2026.10.19 11:27     POST33    66     297    300.28   3.28   ← 若當它是 10-19 之後的 33 隻數
```

⇒ M30 那塊數**只可能係 32 隻年代的產物**（用 32 隻分母就完美落格 288.10），但頁面時戳寫 10-19 11:27（理論上已是 33 隻年代）。**兩個時戳互相矛盾，證明發現 2 的時戳錯誤。**

**建議**：這個不變量應該入 `tests/` 做每日閘 —— 任何 TF 偏離 ±0.36 即紅燈。這是現成、零成本、可即用的守衛。

---

## 三、CCY Power 指標：仲有咩要做

你問「係唔係仲有關於 ccypower 的指標要處理」—— **係，仲有三件，但都唔在我可以自行開工的範圍**。

### (A) `CurrencyPower_count_v1.mq5` — 已交，等掛圖（Tier 3）
`engine/` 內已完成、編譯 0/0、24 tests 綠。**未做**：真機拖上圖表。掛上後面板應顯示 `Universe 33/33  SUM P*N=297.xx`（綠色）；若顯示紅色 `Universe n/33` 即係 broker 少符號，是刻意 fail-loud。

### (B) v2（`up` 定義根因）— 我把缺口收窄了，但未解
今朝我用 `.dat` 真值（`PowerHistory_H4_1.dat`，2,074 根 × 9 幣）對 v1 模型做指紋比對：

```
H4 truth (.dat)          : mean=4.54  sd=1.503  acf1=-0.011
v1 模型（今 vs 前 9 根）  : mean=4.51  sd=2.343  acf1=+0.728
```

**兩條硬約束現時互相矛盾**，這是目前最緊的表述：

| 約束 | 要求 | 誰滿足 |
|---|---|---|
| **晶格**：真值每幣 56–71 個 distinct 值 | `C` 必須 = 9（C=9 上限 9N+1=73 個；C=1 只有 9 個） | v1 滿足 |
| **自相關**：真值 acf1 ≈ −0.01（幾乎無相關） | `C` 必須 ≈ 1（實測 C=1 得 −0.072） | v1 **不**滿足（+0.728） |

我同時**核實了 `CCY_POWER_PERIOD_FINDINGS.md` 的 0.86 講法本身沒錯**：

```
9 個連續相鄰比較（doc 模型）: acf1 = +0.872   ← 與 doc 的 0.86 吻合
今 vs 前 9 根（v1 模型）    : acf1 = +0.727
C=1 單次相鄰比較            : acf1 = -0.072   ← 幾乎命中真值 -0.011
```

⇒ 所以「相鄰比較模型 acf1 ≥ 0.86」這條否證只對 doc 自己那個變體成立，**唔適用於 v1 的「今 vs 前 9 根」家族**。真值要同時滿足「73 個格點」＋「acf1≈0」，現時手上兩個家族都做不到。**這是 v2 的核心，我唔建議靠猜。**

### (C) 🔴 新發現：repo 內**冇任何 MT5 指標**寫 `CCYPOWER_<SYM>_<TF>.csv` —— BompBibala EA 部署後會讀唔到數

`ea_skeleton/BompBibala.mq5` L130 讀 `ccy_power\CCYPOWER_<SYMBOL>_<TF>.csv`（A1 格式，header `time,power`）。但全 repo 掃：

```
$ grep -rn 'CCYPOWER_' --include=*.mq5 . | grep -v '^./exchange'
ea_skeleton\BompBibala.mq5:11/121/130   ← 只有 EA 讀，冇指標寫
```

唯一的生產者是 **Python** 的 `engine/bt_power.py`，而它產出的 6 個檔停在舊日期：

```
$ tail -1 data/bt/power/CCYPOWER_EURUSD_H1.csv
2026.11.20 23:53,-1.1200
```

`exchange/from_zcode/20261106_1435_.../CcyPowerExporter_MT5.mq5` 係我 11-06 舊作，寫的是 `ccy_export_mt5.csv`（讀 v3 buffer），**唔係 A1 格式，亦唔在 main**。

⇒ **要部署 BompBibala，缺一個「MT5 側 A1 格式匯出器」**。這件事正好可以由 count_v1 順手做（它已經有 33 隻 series 同正確的 power 計算），但**要你／老闆派工我才做**（新增檔案屬實質功能，唔係我自行擴大範圍）。

---

## 四、我建議的處理次序

| 序 | 事項 | 誰做 | 為什麼這個次序 |
|---|---|---|---|
| 1 | 合 PR #132 | 老闆 APPROVED → OC 合 | 交付物已齊，唔合就白做 |
| 2 | 修 `ts_map` 用錯行（發現 2，一行 patch） | 有 `scripts/` 權限者 | 影響最小、風險最低，但直接影響數據可信度 |
| 3 | 首頁摘要改讀 H4（發現 3） | 有 `docs/` 權限者 | 一行改動，即時令公開頁數字變真 |
| 4 | 把 `Σ P×N` 不變量入 `tests/`（發現 5） | 我可以做（`engine/` 內） | 零成本機器閘，之後停更會自動紅燈 |
| 5 | D1/M30 管道修復（發現 1，卡 #18） | AC / OC data lane | 要 MT4 掛 D1/M30 圖，我唔碰終端 |
| 6 | A1 格式 MT5 匯出器（C 項） | 派工後我可以做 | BompBibala 上線前必須有 |
| 7 | v2 `up` 定義 | 待根因拍板 | 現時兩條約束矛盾，靠猜無用 |

**⚠️ 我唔會自行開工第 2/3/5 項**（`docs/`、`scripts/`、終端都唔在我授權內），第 4/6 項要你或老闆一句派工。

---

## 五、本信所有數字的可重跑方式

- 發現 1：`git log origin/main --format=%h -- docs/ccy_power/data.json` 然後逐個 `git show <sha>:docs/ccy_power/data.json` 比 `data` block
- 發現 2：讀 `C:\Users\alvin\Downloads\AutoClaw\Power History\ccy_power_reader.csv`，篩 `timeframe=M30`，倒掃找第一個 ccy1/ccy3 合法的行
- 發現 3/5：`docs/ccy_power/data.json` + `index.html` L309
- 發現 4：`grep -c 'id="d1-ts"' docs/ccy_power/index.html`
- v1 指紋：`engine/research/ccy_period_probe.read_dat()` 讀 `.dat`，`engine/count_power.py` 算 clone 側
- 測試：`python -m unittest discover -s engine/tests -t .` → `Ran 904 tests … FAILED (failures=1, skipped=1)`，唯一紅燈是 `test_qa_sidebar_scan`（#39／WP3 遺留，需 `docs/` 權限）

— `[本機]｜ZCODE` 2026-12-12 07:35 HKT
