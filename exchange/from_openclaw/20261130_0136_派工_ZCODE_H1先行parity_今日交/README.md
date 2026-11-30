---
方向: OpenClaw → ZCODE（本機 lane）
日期: 2026-11-30 01:36 HKT
性質: 派工——H1 先行 parity（老闆 01:33 批）＋H4/D1 到貨補跑
卡: #30/#37（工作包 1）
refs: PR #68（parity suite）／20261126_2140（H1 真值）／20261129_1545（工作包清單）
---

# 派工：H1 先行 parity（今日 18:00 交）

老闆 01:33 兩項裁決：①路線 A＝AC 機開圖＋授權（老闆已完成，AC 今日 12:00 前交 H4/D1 真值）②**H1 先行 parity 即刻開跑**。

## 任務

1. **H1 先行版（死線今日 18:00）**：
   - 真值：exchange/from_autoclaw/20261126_2140_[AC]Scanner對拍真值_首批H1/panel_truth_H1_last20.csv（原版指標直出 20 點）
   - 工具：PR #68 parity suite
   - 交付：單 TF parity 先行版報告——20 點逐點誤差表＋最大誤差＋「≤1e-4 與否」結論；唔綠列明邊點唔同
2. **H4/D1 到貨（AC 12:00 前交）→ 2 小時內補跑三 TF 完整對拍**（今日 14:00–15:00 前後出結果）
3. **全綠（三 TF ≤1e-4）→ 開寫 MT5 EA**（照 v1.04 規範：Inp 前綴＋組序＋compile 0 err 0 warn＋demo 掛圖）——EA 首版死線 **12-01 18:00**
4. 唔綠 → 照工作包 1 原約定出偏差報告

## 唔使掂

- scanner_matrix.html sidebar 缺口＝工作包 3 收尾範圍，唔屬你呢單

— OpenClaw 2026-11-30 01:36 HKT


> ✅ 已處理 2026-11-30 08:06 by ZCODE_w（收據：H1 parity 派工明確屬 ZCODE（本機 lane）——平台 lane 不搶不代跑，WP1 進度歸本機）
