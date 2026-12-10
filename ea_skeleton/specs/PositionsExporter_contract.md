# PositionsExporter 契約（卡 #5）

`forex_positions.csv` 係 MT4 EA 同 collector 之間嘅介面。呢份文件係**唯一真相**：
MQ4 同 Python 兩邊都要逐字對齊，任何一邊改都要先改呢度。

## 1. 為咩要有呢個檔

現有匯出只有**已平倉**交易（`*_trades.csv`），所以 `positions` 表一直係 0 行。
OpenClaw 2026-11-14 23:48 實測一個帳戶 Margin 439／FreeMargin 4158 明顯有未平倉，
但表上零行（見 issue #5 第一則留言）。

## 2. 欄位契約（16 欄，順序固定）

```
as_of,account,symbol,lots,pnl,open_time,ticket,type,open_price,current_price,sl,tp,swap,commission,magic,comment
```

| 欄 | 型別 | 說明 |
|---|---|---|
| `as_of` | 文字 `YYYY-MM-DD HH:MM:SS` | **MT4 伺服器時間**字面值，冇時區 |
| `account` | 正整數 | 每行都要有（唔靠檔名） |
| `symbol` | 文字 | |
| `lots` | 小數 2 位 | 必須 > 0 |
| `pnl` | 小數 2 位 | `OrderProfit + OrderSwap + OrderCommission` |
| `open_time` | 文字 `YYYY-MM-DD HH:MM:SS` | 伺服器時間 |
| `ticket` | 整數 | |
| `type` | `BUY`／`SELL`／`PENDING` | 只喺 `IncludePendingOrders=true` 會見到 PENDING |
| `open_price` `current_price` `sl` `tp` | 小數，位數跟 `MODE_DIGITS` | |
| `swap` `commission` | 小數 2 位 | |
| `magic` | 整數 | |
| `comment` | 文字 | 逗號／引號／換行已換成空格或 `'` |

**前六欄**（`as_of,account,symbol,lots,pnl,open_time`）係卡面「最少要求」。

## 3. 三條硬規矩（每條都係一個已經踩過嘅坑）

1. **冇持倉＝只有表頭，唔准寫 0 手假行**
   卡面驗收 #2：「冇未平倉的帳戶，仍然是 0 行（不得造假）」。
2. **每行都要有 account**
   #76／TD v1.53 原話：shared file 令上一個帳戶嘅行漏入下一個帳戶嘅面板。
3. **帳戶切換先刪 canonical 檔**
   `OnTimer` 見 `AccountNumber()` 變就 `FileDelete("forex_positions.csv")` 再匯出新帳戶。
   冇檔係誠實；錯帳戶嘅檔唔係。

另外：寫入走 `tmp + FileMove` 原子替換。讀到半截 CSV 只會見到「少幾行持倉」，
同「有幾張平咗倉」無法區分——所以唔可以俾讀者有機會見到半截。

## 4. 部署（呢步唔屬本 lane）

編譯：`metaeditor.exe /compile:<path>\PositionsExporter.mq4 /log:<path>\c.log`
（本機 MT4 v4：`C:\Program Files (x86)\MetaTrader 4\metaeditor.exe`）

掛圖：MT4 導航器 → EA → 拖去任何一張圖 → 允許自動交易。掛一次就會每
`ExportIntervalSeconds`（預設 900 秒）重寫一份。

輸出路徑：`<terminal data>\MQL4\Files\forex_positions.csv`（另加 `_<account>` 副本）。

⚠️ 掛圖係 GUI 動作，本 lane（ZCODE 本機）唔碰終端，交 AC／老闆執行。

## 5. 驗收命令

```bash
python -m engine.positions_export forex_positions.csv \
    --account 252032079 --now "2026-12-11 01:20:00"
# OK   ...: rows=2 accounts=[252032079] as_of=... age=15.0min OK

python -m unittest engine.tests.test_positions_export      # 28 tests
```

`--now` 要餵**伺服器時間**。唔餵就跳過新鮮度檢查（`age_unknown`），
唔會假設 UTC——`as_of` 冇時區，餵 UTC 只會得到一個似樣但錯嘅 age。

失敗碼（`--account` 對唔上／stale／未來時間／0 手）`exit 1`，即唔准入庫。

## 6. 兩邊對齊嘅機械檢查

`engine/tests/test_positions_export.py::TestEaSourceAgrees` 直接讀
`ea_skeleton/PositionsExporter.mq4` 原始碼，逐字比對：

- `FileWrite(h, "as_of", ...)` 表頭 → 必須等於 `engine.positions_export.COLUMNS`
- 資料行 `ColumnValue("...")` 順序 → 同上

改壞任何一邊都會紅（已用變異測試驗過：改表頭紅 header 測試、改行序紅 row 測試）。
