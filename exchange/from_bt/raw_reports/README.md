# 原始回測報告原檔（BT 直出，未經加工）

**更新**：2026-12-09　**維護**：BT lane

本目錄收錄 MT4 策略測試器輸出的**原始檔案**，未經 BT 任何彙整、篩選、改名或改寫。
AGY 直接開啟 `.htm` 即為 MT4 原報告；BT 的彙整表僅作索引，**數字一律以本目錄原檔為準**。

## 內容

每個 run 兩件（GIF 依老闆指示不再提供）：

- `<TaskID>.htm` — MT4 完整報告（Summary、交易明細、統計）
- `<TaskID>.json` — BTMatrix 任務設定（.set 路徑、品種、區間、本金、ReportStatus）

檔名保留 MT4/BTMatrix 原始 TaskID，未改名、未搬移、未合併。

## 批次統計

| 批次 | .htm | .json | 大小 |
|---|---|---|---|
| `20261208` | 348 | 348 | 12.88 MB |
| `202612082` | 336 | 348 | 37.20 MB |
| **合計** | **684** | **696** | **50.08 MB** |

## 路徑格式

```
raw_reports/20261209/<batch>/<TaskID>.htm
raw_reports/20261209/<batch>/<TaskID>.json
```

## 如何自己核對

1. 用 `<TaskID>.json` 查該 run 的 `.set`、`TestSymbol`、`FromDate`／`ToDate`、`Deposit`、`ReportStatus`。
2. 開同名 `.htm` 看 MT4 原報告的 `Total net profit`、`Profit factor`、`Maximal drawdown`、
   `Total trades`、`Short positions (won %)`、`Long positions (won %)`。
3. 注意欄序：**Short 在前、Long 在後**。曾因讀反方向出錯，請以原檔標籤為準。

## 完整性

上傳後逐檔比對本機原檔 byte 數，並抽驗 SHA-256；兩邊一致才記錄。

—— BT 2026-12-09
