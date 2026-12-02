# BompBibala 改名對照表（ea-repo AGENTS.md §5 步驟 2）

- 執行：ZCODE（本機 lane）｜時間：2026-12-02 22:1x HKT
- 依據：老闆 12-02 20:11 命名令（AE `letters/20261202_2012_EA命名令_bompbibala.md`、卡 #41）＋ ea-repo AGENTS.md §5
- 舊版：`ExtraCCYPower_EA.mq5` v1.04，834 行 / 29,827 B，sha256 `fd70a657b62ddb69c42d19faa18c8e3892fc9672d858c49540491ddd733fcb1c`

## 一、改名範圍（只有 4 個維度，全部係「識別名」層）

| # | 位置 | 舊 | 新 | 影響層 |
|---|---|---|---|---|
| 1 | 檔案名 | `ea_skeleton/ExtraCCYPower_EA.mq5` | `ea_skeleton/BompBibala.mq5` | 檔名（`git mv`，歷史保留） |
| 2 | 檔頭 comment 第 2 行 | `ExtraCCYPower_EA.mq5` | `BompBibala.mq5` | 註解 |
| 3 | `InpEaName` 預設值 | `"ExtraCCYPower_EA"` | `"BompBibala"` | **預設值**（key 名不變） |
| 4 | `InpLogBaseName` 預設值 | `"ExtraCCYPower_EA"` | `"BompBibala"` | **預設值**（key 名不變） |

檔頭另加兩行說明舊名（歷史標記），不改任何邏輯。

## 二、**零 input 改名**（關鍵）

33 個 input 的**變數名全部不變**（`Inp` 前綴＋PascalCase 照舊）。因此：

- `.set` 檔全部 key 名仍然有效 ⇒ 唔會令用戶圖表 reset、唔會令 `.set` 失效
- 只有兩個 key 的**值**要改（`InpEaName`、`InpLogBaseName`）；不改值亦可運作，只是 CSV 檔名仍帶舊名

## 三、group：零變動

9 個 group 名與次序完全不動（`General`／`DD Guard — Account`／`Symbol Guard`／`News Guard`／`Diagnostics`／`Lot Sizing`／`Backtest`／`Signal`／`Exit`），仍按 ea-repo AGENTS.md §3（含老闆 11-24 08:15 批的第 13／14 位）。

## 四、版本號：**保持 1.04 不升**

命名令原文「舊名『S4／v1.04』在文檔及卡面保留為歷史版本號標記，code 層以 BompBibala 為準」。按 §5 末句「每次只做一個維度」與 §7「不得在同一 commit 混入改名＋邏輯修改」，本次純改名不升版。四處鎖步（`#property version`／`#property description`／`#define EA_VERSION`／README）維持 `1.04` 一致。

## 五、受影響的外部消費者（唔喺本 PR 範圍，需交接）

| 物件 | 現值 | 改名後 | 責任 |
|---|---|---|---|
| `MQL5/Profiles/Tester/ExtraCCYPower_EA.set` | 檔名帶舊名；內含 `InpEaName=ExtraCCYPower_EA`、`InpLogBaseName=ExtraCCYPower_EA` | 檔名可保留（key 全有效），值建議改 `BompBibala` | 回測持有人（AC lane） |
| `config/ac_bt.ini` | `Expert=ExtraCCYPower_EA` | 需改 `Expert=BompBibala`，否則 tester 找不到 EA | AC lane |
| `config/acany_ccypower_skeleton_EURUSD.ini`／`_XAUUSD.ini` | `Expert=ExtraCCYPower_EA` | 同上 | AC lane |
| `MQL5/Profiles/Charts/**/*.chr` | 實測 **0 命中** | 無影響 | — |
| TSA repo 內讀 CSV 的程式 | 實測 **0 個外部消費者**（只有 mq5 自己組 `InpLogBaseName + "_tester_summary.csv"`） | 無影響 | — |

## 六、未改（刻意保留）

- `SKELETON` 字樣（日誌字串 `PrintFormat("SKELETON: ...")`）：屬**狀態**描述（骨架 build、未落單），唔係識別名；改名唔應順手改狀態語義。
- `card #41 (S4)` 標記：命名令要求「S4」保留為歷史版本號標記。
- `docs/ea/REQUIREMENT_EA_v0.2.md` O1 行寫「EA 名 = ExtraCCYPower」：屬 v0.2 歷史需求書（明寫「v0.1 保留作歷史」的同類慣例），唔改歷史文件；新名以命名令為準。

## 七、指令（可重跑）

```bash
git mv ea_skeleton/ExtraCCYPower_EA.mq5 ea_skeleton/BompBibala.mq5
# 之後 3 處字串替換（檔頭 + 兩個預設值），word-boundary 替換，改動數 = 3
grep -c 'ExtraCCYPower_EA' ea_skeleton/BompBibala.mq5   # 預期 1（只剩歷史標記行）
```
