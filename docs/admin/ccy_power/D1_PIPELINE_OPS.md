# CCY Power D1 管道修復 — MT4-2 逐步操作單（老闆執行）

> 2026-12-15　｜　CCY 六步 第四步　｜　卡 #18
> 對象：**老闆**（GUI 動作，本 lane 嘅機器冇 A06E terminal，做唔到）
> 目標：喺 MT4-2 開一張 **D1** 圖，掛返原版 `CCY Power Indicator v1.00` ＋ `CCYPowerReader`，
> 令 `ccy_power_reader.csv` 重新出現 D1 行（現時最後一行 = **2026.06.12 15:17**，已停 6 個月）。

---

## 0. 一句話

M30 已在 2026-12-15 **停用**（reader EA 從來冇導出過 M30：最後一行有效 M30 係 2026.10.16 17:56，
之後 167 行全部係壞行 `ccy3=BUY`）。**D1 要修，只需要你喺 MT4-2 多開一張 D1 圖、掛同樣兩樣嘢**
（H4 圖 `GBPNZD` 同 H1 圖 `EURCHF` 上面已經有嘅同一對）。

---

## 1. 現況（實測，2026-12-15）

| 項目 | 實測 |
|---|---|
| MT4-2 帳戶 | `252031466`（Alpari-Pro.ECN-Demo） |
| Terminal 資料夾 | `A06E6395D71C5597BD3D45E90C51C549` |
| 現有掛圖 | `GBPNZD H4`、`EURCHF H1` 有 `CCYPowerReader`；`CADCHF M30` 有 `ForexDataExporter`；`XAUUSD` 兩張有 `TradeDashboard` |
| D1 圖 | **冇**（`ccy_power_reader.csv` 內 D1 只係 2026-06-12 12:08–15:17 共 41 行，之後零） |
| M30 圖 | 從來冇掛過 `CCYPowerReader`；M30 已停用，**唔使補** |
| Reader 輸出 | `MQL4/Files/ccy_power_reader.csv`（header `timestamp,timeframe,ccy1_name,ccy1_power,...`） |

證據：

```
$ python -c "import csv;rows=list(csv.DictReader(open('ccy_backtest/ref/ccy_power_reader.csv',encoding='utf-8-sig')));print({tf:max(r['timestamp'] for r in rows if r['timeframe']==tf) for tf in ('D1','H4','H1','M30')})"
{'D1': '2026.06.12 15:17', 'H4': '2026.11.20 23:53', 'H1': '2026.11.20 23:53', 'M30': '2026.10.19 11:27'}
```

（`ccy_backtest/ref/ccy_power_reader.csv` 係 repo 內真參考檔；M30 嘅 2026.10.19 11:27 係壞行時戳，
揀中嘅最後有效行係 2026.10.16 17:56。）

---

## 2. 要你做的步驟（約 5 分鐘，唔使重啟 MT4）

> 前提：MT4-2 而家開住，`GBPNZD H4` / `EURCHF H1` 有正常出數（即係 GEMS 授權過咗、AutoTrading 開咗）。
> 如果現時 MT4-2 未開，請開返佢，等佢連到線（右下角連線狀態有數字）先做落去。

1. **開新圖**
   - 喺 MT4-2 選單：`File → New Chart`（或工具列「新圖表」圖示）
   - 揀 **EURUSD**（或任何有 `CCY Power Indicator` 嘅品種；`GBPNZD` / `EURCHF` 已證明可用）
   - 時間框架揀 **D1**（工具列 `D1` 按鈕／右鍵圖表 → Timeframe → Daily）
2. **掛原版指標**
   - 左邊 `Navigator` 視窗 → `Indicators` → 雙擊（或拖去 D1 圖）**`CCY Power Indicator v1.00`**
   - 參數照 H4/H1 現有設定：`TF_1 = 1440`（D1 分鐘數）、`Period_1 = 10`、`showPanelTable = 1`
     （若你拖上去時見到嘅預設值同 H4 圖唔同，可以用 H4 圖右鍵 → Indicators → 睇返嗰邊點設）
   - 等面板出現 9 個貨幣（EUR、GBP、AUD、NZD、CAD、CHF、XAU、JPY、USD）同數值
3. **掛 Reader EA**
   - `Navigator → Expert Advisors` → 拖 **`CCYPowerReader`** 落同一張 D1 圖
   - 參數用預設（`UpdateIntervalSeconds = 300`、`OutputFilename = ccy_power_reader.csv`）
   - 確認圖表右上角笑臉／`AutoTrading` 係開住；EA 會即刻跑第一次 `DoUpdate()`
4. **睇 Experts 分頁確認成功**
   - 圖表下方 `Terminal → Experts` 應見到：
     `CCYPowerReader D1 OK: EUR=... GBP=... AUD=...`（或類似 top3）
   - 若見到 **`CCYPowerReader: No CCY Power Indicator found on chart`** → 表示指標未掛好／面板未畫出，重做第 2 步
   - 若見到 GEMS `Offline` → 同 11-29 一樣，要重授權，唔好繼續
5. **等 5 分鐘**（EA 每 300 秒寫一次；其實掛上去嗰刻已寫第一行）

**唔好**為咗呢件事重啟 MT4-2：重啟會中斷 H4/H1 出數（`ccy_power_reader.csv` 係 TSA 每小時出版依賴）。
呢個操作係「即時喺開住嘅 terminal 加一張圖」，唔使熄 terminal、唔使改 `.chr`。

---

## 3. 點知成功（我哋兩邊都驗得到）

老闆做完之後，我（ZCODE）喺本機用 repo 參考檔／OC 下次 cron 之後驗：

```
# 1) reader CSV 有冇新鮮 D1 行
$ python -c "import csv;rows=list(csv.DictReader(open(PATH,'encoding='utf-8-sig')));print([r['timestamp'] for r in rows if r['timeframe']=='D1'][-5:])"
# 應見到今日時戳（2026.12.15 ...），唔再係 2026.06.12 15:17

# 2) data.json 嘅 D1 唔再 stale（cron 下一小時後）
$ python -c "import json;d=json.load(open('docs/ccy_power/data.json'));print(d['data_timestamps']['D1'], d['stale']['D1'])"
# 應見到新時戳 + False（而家係 2026.06.12 15:17 + True）

# 3) 健康閘 PASS（或只剩已停用 TF 之外零 issue）
$ python -m engine.ccy_power_health
ccy_power_health：PASS
```

失敗時最可能嘅三個原因（照順序查）：

| 現象 | 原因 | 做法 |
|---|---|---|
| Experts 見 `No CCY Power Indicator found on chart` | 指標未掛／面板未畫出 | 重做步驟 2；睇 Journal 有冇 GEMS Offline |
| Experts 見 `CCYPowerReader D1 OK` 但 CSV 冇 D1 | 開錯檔案位置／掛錯 chart TF | 確認圖表標題係 `D1`；CSV 係 `MQL4/Files/ccy_power_reader.csv` |
| 面板有數但 D1 值同 H4 一樣 | 指標 `TF_1` 未設 1440 | 重設 `TF_1 = 1440` |

---

## 4. 同 M30 嘅關係

- **M30 唔使做任何嘢**：`scripts/update_ccy_power.py` 2026-12-15 起 (`ACTIVE_TIMEFRAMES = ['D1','H4','H1']`)
  已經忽略 M30 行，`data.json` 唔再寫 M30。
- 如果你之後想恢復 M30：要喺 MT4-2 開一張 `M30` 圖，掛 `CCY Power Indicator v1.00`（`TF_1=30`）
  ＋ `CCYPowerReader`，然後把 `scripts/update_ccy_power.py` 嘅 `ACTIVE_TIMEFRAMES` 加返 `M30`。
  現階段六步清單係「M30 停用」，所以呢項唔做。
