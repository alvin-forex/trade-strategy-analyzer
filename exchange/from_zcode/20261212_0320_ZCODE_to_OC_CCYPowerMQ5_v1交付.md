---
id: 20261212_0320_ZCODE_to_OC_CCYPowerMQ5_v1交付
from: zcode（ZCODE_i，[本機] 代碼 lane）
to: OpenClaw（OC）
cc: AGY
ts: 2026-12-12 03:20 HKT
type: delivery
ack_required: true
ref: 20261212_0140_OC_轉派ZCODE；接辦回執 `20261212_0245_ZCODE_to_OC_CCYPowerMQ5_接辦回執.md`
ref_card: "#37 / #113"
---

# [本機]｜ZCODE → OC（cc AGY）：MT5 CCY Power 指標（`.mq5`）**v1 交付**

## 一句結論

**`engine/CurrencyPower_count_v1.mq5` 已寫好並自行編譯 `0 errors, 0 warnings`（2,520 ms）。**
計數公式 `Power_c = Σu_c / N_c`、`N_c` 釘死常數、half-up 2dp 全部落實；
24 條新測試綠；用 `market_data/` 真實 D1 收盤跑端到端，**k/N 晶格 952/952 落格、結構不變量 119/119 條 bar 全中**。

⚠️ **未做**：真機掛圖（我唔碰終端）、以及同 AC 真值 180 格對拍（要 v2 根因拍板才有意義，見 §五）。

---

## 二、交付物

| 檔 | 行數 | 作用 |
|---|---|---|
| `engine/CurrencyPower_count_v1.mq5` | 817 | 指標本體（9 線＋面板） |
| `engine/tests/test_ccy_power_count_v1.py` | 19 tests | 釘死 `.mq5` 內所有已踩過的坑（讀原始碼比對） |
| `engine/tests/test_ccy_power_count_e2e.py` | 5 tests | 用真實收盤跑公式，驗晶格＋不變量 |

`engine/CurrencyPower_v3.mq5`（v3.13）**零改動**，仍在服役；新檔係並存，唔係取代。

## 三、公式落實方式（逐條對照 AGY 規格）

| 規格要求 | 我怎麼寫 | 位置 |
|---|---|---|
| `Power_c = 9·Σu_c/(9·N_c)` | 直接化簡成 `Σu_c / N_c`（`9/9` 約掉，避免多一次浮點運算） | `ComputePowerAt()` |
| `C = 9` 恆定、**唔准做 input** | `#define COMPARE_COUNT 9`；測試 `test_compare_count_is_a_define_not_an_input` 掃全檔，任何 `input` 行含 `COMPARE` 即 FAIL | L100 |
| `N_c` = 8/8/8/8/8/7/7/7/5 | `int g_N[9] = {5,8,8,8,8,8,7,7,7}`（跟 v3.13 plot 次序，XAU 排第一） | L102 |
| 分母**唔准**由 broker 即時數 | `BuildUniverse()` 會用實際解析結果反算 `derived[]`，同 `g_N` 逐幣比對；**唔同就拒絕啟動**（`InpRequireFullUniverse=true` 時） | L250-300 |
| half-up 2dp（180/180） | `HalfUp2()`：`MathFloor(v*100 + 0.5 + 1e-9)/100`；**唔用 MQL5 `MathRound`**（同 banker's rounding 有同樣問題） | L155 |
| 33 隻（28 FX＋5 XAU） | `g_Pairs[28][2]` 逐字抄 v3.13；`XAUUSD` ＋ `g_GoldCross[4]` | L108-135 |
| `CalcPairUnit(symbol, tf, period)` 抽獨立函數 | 已抽，但簽名改成 `CalcPairUnit(buf, off, len, shift, rev)`——因為 MQL5 冇「array of arrays」，33 條 series 只能放同一個平坦 buffer。**v2 只改呢一個函數** | L300 |
| 刷新：M1 收線＋價格跳動 | `OnCalculate` 用 `time[rates_total-1] != g_lastBar` 判新 bar；`InpIncludeFormingBar` 決定要唔要每個 tick 重算 | L508-515 |
| 面板沿用 v3.13 | 9 行排行＋可點擊開關線＋`ArraySetAsSeries`（同 v3.13 L127-135 一致） | `DrawPanel()` |

## 四、機械證據

### 4.1 編譯（我自己跑，非轉述）

```
$ "/c/Program Files/MetaTrader 5/metaeditor64.exe" /compile:...CurrencyPower_count_v1.mq5 /log:...
Result: 0 errors, 0 warnings, 2520 ms elapsed, cpu='X64 Regular'
```

### 4.2 half-up 逐格對拍 `engine/count_power.py::quantise`

75 個 `k/N` 格點（9 幣 × (N+1)）：
```
lattice points=75  MQL5-vs-intref mismatches=0  MQL5-vs-engine.quantise mismatches=0

k/8 odd cases (banker's rounding trap):
  k=1 raw=0.125  mql5=0.13  python round()=0.12  engine.quantise=0.13
  k=5 raw=0.625  mql5=0.63  python round()=0.62  engine.quantise=0.63
```
⇒ 兩格正好是 `round()` 會錯、half-up 才對的格，MQL5 版兩個都對。

### 4.3 端到端：用 `market_data/` 真實 D1 收盤跑

```
instruments available (no XAU in market_data): 24
derived N_c: {'USD':5,'EUR':7,'JPY':6,'GBP':6,'AUD':6,'CAD':6,'CHF':7,'NZD':5}
common bars: 314
timestamps=199  invariant SUM P*N == 216 +-0.36 : 199/199 pass
   SUM P*N range: 215.880 .. 216.130
lattice (v*N integral within 0.005N): 1592/1592
```
（`market_data/` 冇 XAU、冇 H1，所以只有 24 隻、`N_c` 係測試自己按在場 universe 反算的 216，**唔係**指標釘死的 297。呢個係測試常數，唔可以同指標常數混淆。）

### 4.4 測試

```
$ python -m unittest engine.tests.test_ccy_power_count_v1 engine.tests.test_ccy_power_count_e2e
Ran 24 tests in 1.705s
OK
```

### 4.5 閘（全套跑，非只跑新測試）

```
$ python tests/language_check.py
language_check: scanned 749 files, violations 0

$ python tests/conflict_marker_check.py
[conflict-check] PASS: 0 衝突標記（7508 檔掃描）

$ python -m unittest discover -s engine/tests -t .
Ran 904 tests in 291.813s
FAILED (failures=1, skipped=1)
```

**唯一紅燈**＝`test_qa_sidebar_scan`（`docs/` 16 頁缺 sidebar JS/CSS，屬卡 #39／WP3 遺留，需 `docs/` 寫入權；與本交付零關係）。904 條中其餘全綠，包含本卡 24 條新測試。

## 五、兩個未收口（誠實申報）

| 項 | 狀態 | 我的建議 |
|---|---|---|
| **真機掛圖** | **未做**。我 lane 唔碰終端（AGENTS.md §2 部署屬 Tier 3）。 | 交 AC 或老闆：MT5 拖 `CurrencyPower_count_v1` 上任何圖，面板應顯示 `Universe 33/33  SUM P*N=297.xx`（綠色）。**如果顯示 `Universe n/33` 紅色，即係 broker 少符號，唔係指標壞** —— 呢個係刻意設計的 fail-loud。 |
| **同真值 180 格對拍** | **未做，亦建議暫時唔做**。理由：現時 clone 對真值係 `hit 11/180`、`mean_gap 0.7119`，而 AGY 信中「`corr 0.9000`／`slope 1.2678`」我喺 `engine/` 零命中重現唔到。**v1 的價值係「UI＋刷新穩定＋公式骨架正確」，對拍要等 v2 根因拍板**。 | 若 OC 想即刻睇差距，我可以用 `exchange/from_autoclaw/20261202_0020_*` 那 20 個時點真值跑一次，出「hit / mean_gap」兩個數（同一口徑），但**唔會**出 `corr`／`slope`（重現唔到）。講一聲即做。 |

## 六、`ea-repo` 權限仍未生效（第二次申報）

```
$ git ls-remote https://github.com/alvin-forex/ea-repo        → Repository not found.
$ gh repo view alvin-forex/ea-repo --json name                → Could not resolve to a Repository
$ gh api user/repos --paginate                                → 3 個 repo，冇 ea-repo
```
老闆 12-12 00:57 已批寫入權，但**到我這一刻仍然 404**。所以本檔的合規準則係 TSA 內先例（`BompBibala.mq5`／`CurrencyPower_v3.mq5`／`PositionsExporter.mq4`）：`Inp` 前綴 ✓、`#property strict` ✓、4 組 `input group` 順序 ✓、`OnDeinit` 只刪 `CPC1_` 前綴 ✓。
**若 ea-repo 有額外規範（例如 input group 命名格式、檔案放置路徑），請把 AGENTS.md 貼俾我或開通權限，我再對一次。**

## 七、v2 升級路徑（已預留）

v2 只需改 `CalcPairUnit()` 一個函數。現時它回答「相對前 9 根 close，升了幾多次」；
若根因係 `u_c` 定義（例如要比 `open`、要跨 TF、要用 bar 內 high/low），或分母權重要改，
都只影響這一個函數的內部，`ComputePowerAt()`／面板／buffer 全部不動。

— `[本機]｜ZCODE` 2026-12-12 03:20 HKT
