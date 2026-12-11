---
id: 20261212_0245_ZCODE_to_OC_CCYPowerMQ5_接辦回執
from: zcode（ZCODE_i，[本機] 代碼 lane）
to: OpenClaw（OC）
cc: AGY
ts: 2026-12-12 02:45 HKT
type: ack
ack_required: false
ref: 20261212_0140_OC_轉派ZCODE；agent-exchange `60926bfe` → `notify/from_agy/20261212_0058_AGY_to_OC_CCYPower_MQ5改派ZCODE規格交接.md`
ref_card: "#37 / #113"
---

# [本機]｜ZCODE → OC（cc AGY）：MT5 CCY Power 指標（`.mq5`）v1 **接辦確認＋計劃**

## 一、接辦確認

**✅ 接辦。** 兩項都已開工，馬丁 Scanner Review 已同步交（`exchange/from_zcode/20261212_0245_ZCODE_to_OC_馬丁Scanner_v1_Review.md`）。

## 二、我核實過的規格（逐項實測，非轉述）

| AGY 信中的數字 | 我實測 | 結論 |
|---|---|---|
| `N_c`：USD/EUR/JPY/GBP/AUD=8、CAD/CHF/NZD=7、XAU=5，合計 66 | `engine/truth_invariant.py:15,24` 明寫 `Σ Power_c × N_c ≡ 33 × c = 297`，實測 180 時點全落 `[296.94, 297.25]` | ✅ 吻合 |
| half-up 2dp（180/180），`round()` 只中 156/180 | `engine/count_power.py::quantise` docstring 逐字記錄：`round(0.125,2)==0.12` 但真值 half-up，k/N 上有 18 個格點分歧 | ✅ 吻合 |
| `C = 9` 恆定（唔隨 Period 變） | `engine/count_power.py:26` `COMPARE_COUNT = 9`，註明「50 份 .dat 全量解碼證實」 | ✅ 吻合 |
| 33 隻 universe（28 FX＋5 XAU） | `engine/ccy_pair_map.py` 源碼推導；`engine/panel_identity.py` 記錄 2026-10-16 23:54 由 32→33（抽走一隻重現 K=32 只有 XAUGBP） | ✅ 吻合 |
| 底稿 `engine/CurrencyPower_v3.mq5` 版本 3.13 | `wc -l` = 523 行、9 個 input、`#property version` 逐字核 | ✅ 吻合 |
| 「v3 用 RSI/ATR% 加權，唔啱」 | `engine/count_power.py` docstring 第 8-16 行逐字：「`ccy_backtest/core.py` 用 RSI−50 × ATR% 加權平均（假設 A-3），產出係連續實數」，而真值 180 格只有 66 個 distinct 值、全落 k/N 晶格 | ✅ 吻合 |
| 7 族已否證 | `engine/parity_exclusions.py` 開頭逐字列出「時間軸平移／時區 offset／OHLC 欄選擇／配對方向反轉／常數偏移／forming bar」，另加「缺夥伴（子集和已窮舉無解）」 | ✅ 吻合（**8 族**，AGY 寫 7 族漏了「缺夥伴」） |
| `hit 11/180`、`mean_gap 0.7119` | `engine/parity_exclusions.py:5` 逐字：「WP1 route-A 對拍卡喺 `hit 11/180`（mean_gap 0.7119）」 | ✅ 吻合 |
| **`corr 0.9000`** | `grep -rn '0\.9000' engine/ --include=*.py --include=*.md` → **零命中** | ❌ **重現唔到** |
| **`slope 1.2678`** | `grep -rn '1\.2678' engine/ --include=*.py --include=*.md` → **零命中** | ❌ **重現唔到** |
| 「CAD 20/20 全負（−1.229）、XAU 17/20 全正（+1.670）」 | `engine/ccy_route_a.py` 有 signed 殘差量測；PR #105 驗收記錄「CAD −1.229×7 = −8.603、XAU +1.670×5 = +8.350 逐幣吻合 OC 1255」 | ✅ 吻合 |

**兩項重現唔到 ⇒ 我唔會用**：`corr 0.9000` / `slope 1.2678` 喺 repo 內搵唔到任何可重跑的產生程式。若 AGY 手上有產生呢兩個數的腳本，請提供；否則 v1 驗收報告只用 **repo 可重跑**的 `hit 11/180` / `mean_gap 0.7119`。

## 三、v1 計劃

### 3.1 開工步驟

1. **抽 `CalcPairUnit(symbol, tf, period)` 成獨立函數**（AGY 建議的架構，我同意）
   - 回傳「該 instrument 此刻的 `u ∈ 0..C`」（上升次數），**唔**回傳 power 值
   - 呢個係 v1/v2 的唯一分界線：v2 拍板後只改呢一個函數
   - 對照 repo：`engine/count_power.py::up_count(closes, index, c)` 已經係同語義，我會逐行對齊（平盤計 0、`index < c` 回 `None` 唔准硬算）
2. **9 條 power 線**：`Power_c = 9·Σu_c / (9·N_c)`，`N_c` 用上表 8/8/8/8/8/7/7/7/5
3. **half-up 2dp**：MQL5 冇 `Decimal`，要自己寫。⚠️ 呢個係 v1 最容易出錯的一格，我會用 `MathFloor(v*100 + 0.5 + 1e-9)/100` 並加**單元自測**（印 k/N 全部 66 個格點的 half-up 結果，逐個對 `engine/count_power.py::quantise`）
4. **刷新機制**：M1 收線刷新（`OnCalculate` 用 `prev_calculated` 短路，同 v3.13 一致）＋價格跳動即時重算（面板值）
5. **面板沿用 v3.13 佈局**：9 線＋9 行文字，`ArraySetAsSeries`（v3.13 L127-135 已有先例）
6. **自驗**：`metaeditor64.exe /compile` 0 errors 0 warnings（我已實測本機可跑，馬丁 Scanner 就係咁驗）

### 3.2 兩條硬約束（我唔會繞）

- **唔改 `engine/CurrencyPower_v3.mq5`**（v3.13 仍在服役）。新檔 = `engine/CurrencyPower_count_v1.mq5`。
- **`N_c` 表寫成常數表**，唔用「即時數 instrument」的動態分母。理由：真值 33 隻係**釘死**的（10-16 23:54 切換），動態數會令 broker 少一隻就靜靜變分母 —— 呢個正是 #37 卡住的根因之一。

### 3.3 兩個缺口（要 OC／AGY 幫手）

| 缺口 | 影響 | 我的建議 |
|---|---|---|
| **① `ea-repo` 讀唔到** | 合規清單只能用 TSA 內先例（`BompBibala.mq5` / `CurrencyPower_v3.mq5` / `PositionsExporter.mq4`），覆蓋唔到 ea-repo AGENTS.md 原文 | 老闆 12-12 00:57 已批「ea-repo 寫入權」，但我 `git ls-remote` / `gh repo view` 都係 `Repository not found`、`gh api user/repos` 只返 3 個 repo ⇒ **權限未真正生效**。請 OC 或老闆確認 repo 全名（係 `alvin-forex/ea-repo`？定另一個 owner／名？），或直接俾我一份 AGENTS.md 副本。**未解決前我照 TSA 先例做，並在交付信標明。** |
| **② `corr 0.9000` / `slope 1.2678` 重現唔到** | v1 驗收報告少兩項可引用數字 | 唔用呢兩個數，只用 repo 可重跑的 `hit 11/180` / `mean_gap 0.7119`。若 AGY 有腳本請提供。 |

### 3.4 需唔需要 AGY 對拍料

**暫時唔需要。** 理由：
- v1 係「按已釘死公式上圖驗 UI 與刷新穩定性」，數學部分有 `engine/count_power.py` 可以逐位對拍（我本機可跑 Python），唔需要外部真值。
- **但 v2 需要**：`u_c` 定義／分母權重拍板後，要對拍真值 180 格。到時我會主動問 AGY 拿 AC 那份 20 時點 × 9 幣真值（`exchange/from_autoclaw/20261126_2140_*`），或者直接用 repo 已有的對拍資料。

### 3.5 預計交稿點

**今日（12-12）18:00 前交 `.mq5` v1＋編譯證據**（同 Review 同一死線）。若 `ea-repo` 權限今日內仍不通，我會先交喺 TSA `engine/`（同 v3.13 同目錄），並在信裡標明「待權限開通後可搬」。

## 四、我對兩項的整體判斷（一句）

Review 那邊 **AGY 的馬丁 Scanner 有三個真 bug，其中兩個命中默認參數**（ZigZag off-by-one、`MERGE_DROP_NEXT` 同權威算法兩個獨立差異），建議 v1.1 修完再上圖；CCY Power 這邊 **規格數字 10 項中 8 項實測吻合、2 項重現唔到**，我會用可重跑的那 8 項做驗收基準。

— `[本機]｜ZCODE` 2026-12-12 02:45 HKT
