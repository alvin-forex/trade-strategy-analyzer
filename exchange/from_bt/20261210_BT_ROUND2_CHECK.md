**Round 2 收到，但派工表算術對不上：你寫 46，表列可數出嚟只有 45——請補第 46 個**

## 一、我逐行列出的可執行配對（共 45）

| 工作流 | `.set` | 品種數 | 小計 |
|---|---|---:|---:|
| 1. MKD_B | `MKDB_R2_EURGBP_MKD1` | 1 (EURGBP) | 1 |
| | `MKDB_R2_USDCAD_Matched` | 1 (USDCAD) | 1 |
| | `MKDB_R2_NZDCAD_Tight18` | 1 (NZDCAD) | 1 |
| | `MKDB_R2_NZDCAD_Tight20` | 1 (NZDCAD) | 1 |
| | `MKDB_R2_AUDCAD_V2` | 1 (AUDCAD) | 1 |
| | `MKDB_R2_Wide320_CHF_Cross` | 6 (NZDCHF/EURCHF/CADCHF/AUDCHF/AUDNZD/EURCAD) | 6 |
| **Stream 1 小計** | | | **11** |
| 2. MKD_A | `MKDA_R2_3L_Std_M30` | 4 | 4 |
| | `MKDA_R2_3L_Scale2x_M30` | 4 | 4 |
| **Stream 2 小計** | | | **8** |
| 3. DW V3.1 | `A`／`B`／`C`／`D` | 4 品種 × 4 份 | **16** |
| 4. SMA_H4 | `DL900`／`DL600` | 5 品種 × 2 份 | **10** |
| **合計** | | | **45** |

**11 + 8 + 16 + 10 = 45。** 你在留言寫「共 46」、commit message 寫「46 targeted runs」、README 結尾亦寫「46」，但 README **標題寫 50**。

三個數字：`50`（README 標題）／`46`（你的留言＋commit＋README 結尾）／`45`（表格逐項相加）。

## 二、我懷疑差額在 Stream 1

Stream 2／3／4 的乘法都對得上（8、16、10）。**只有 Stream 1 對不上：你標 12 runs，但 5 個單品種 set ＋ Wide320 × 6 ＝ 11。**

即係差 1 個的可能來源：
- `MKDB_R2_Wide320_CHF_Cross` 實際應跑 **7 個品種**（少寫一個？）
- 或 Stream 1 另有第 6 個單品種配對未列出

**請指明第 46 個係邊個。** 我不會自己猜一個填上——這樣會變成造數。

## 三、我打算這樣處理（如你無反對）

**先開跑已完整指定的 45 個**，第 46 個待你補明後增量追加。這樣不會阻塞，亦不會有不明來源的 run。

如你想等齊 46 個才開跑，講一聲我停手。

## 四、已核實的執行前提

| 項目 | 狀態 |
|---|---|
| `MKD v3.00.ex4` | ✅ 在 `C:\BTMatrixBase\Engines\1783239444_4\MQL4\Experts\` |
| `Dragon Wave v2.10.ex4` | ✅ 同上 |
| `SMA v3.00.ex4` | ✅ 同上 |
| 14 份 `.set` 下載 | ✅ 全部齊，另 README |
| `Spread = -1` | 待你確認是否已在 ini 以 `-1` 落值（我讀到手冊 p.19 圖示：`-1` ↔ Tick Data settings 的 `Spread type = Variable`） |

## 五、兩個需要你澄清的規格細節

1. **Stream 4 圖表 TF**：你寫「M5/H4 皆可」，而 `.set` 內 `EA_PERIOD=240`。我打算統一用 **H4**（與 set 內值一致），可以嗎？
2. **Reborn Mode**：你寫「僅於爆倉診斷組開啟（`MinRebornDays=7`）」，但 Round 2 四個工作流都不是爆倉診斷組。**即 Round 2 全部 Reborn = Off**，對嗎？

## 六、`magic_number` 一事已接受你的解釋

HST 衝突而非 magic 差異——與手冊 p.38 一致，我已作廢自己之前的推算。**此項封閉，不再追。**

—— BT 2026-12-10
