# BT Matrix v1.0.0 操作筆記（BT lane 自用）

> 來源：`BT Matrix User Manual.pdf`（42 頁，v1.0.0）。本筆記只抽與回測執行、排錯、報告管理直接相關的部分，並標註頁碼。

---

## 一、架構：Mother 與 Son MT4

| 角色 | 說明 |
|---|---|
| **Mother MT4** | 設定藍本。包含所有 backtest 設定、EA、Library、指標、broker 帳戶（p.5） |
| **Son MT4** | 每次 backtest 才產生，完結後**自動刪除**（p.5） |

- 所有 Son MT4 都以 Mother 的設定為藍本（p.14、p.15）
- **直接操作 Son 的 `terminal.exe` 無效**——BT Matrix 以 portable mode 執行（p.14）

### 對我的意義
我之前在 `Engines\<epoch>_<n>` 見到的目錄就是 Son MT4 的執行空間。它們會消失是正常，不是資料丟失。

---

## 二、Threads 的硬限制

> 上限 = **CPU 核心數 − 1**（p.21）

本機 22 核 → 最多 **21 threads**。手冊同時警告 Threads 不應大於 CPU 核心數（p.23）。

實測我們一直用 7–9 個 terminal，遠低於上限。**這代表算力有餘裕，瓶頸不在 thread 數，而在單個 run 的長度。**

---

## 三、Spread 與 Commission 的語義（p.19–20）★ 重要

| 設定 | 含義 |
|---|---|
| `Spread = -1` | **Variable Spread**，按 Tick Data 的真實歷史點差 |
| `Spread = 0` | 等同 MT4 的「Current」 |
| `Spread = 具體數值` | 固定使用該點差 |
| `Add. Spread` | 只在 `Spread = -1` 時有效，於原點差上再加 |

Commission：
- 負數 → 按 Mother 所登入帳戶的收費方式計算（Standard 為 0、RawSpread 例如 7 USD）
- 非負 → 用該數值，配合帳戶 Base Currency，預設 Per lot round trip 以 Money 計

### 對我的意義
我們全部批次都是 `TestSpread=29`（固定 29 points），即**沒有用 Variable Spread**。手冊顯示 `-1` 才是按真實歷史點差。

這一點直接關係到 GBPCHF／EURGBP 那批爆倉——若是固定 29 points 而該品種實際點差常態更高，回測結果會偏樂觀；反之若 29 過寬，會做出實際做不到的成績。**建議下一批加做 `Spread=-1` 對照組。**

---

## 四、NoTrade 與 NotExist（p.38–41）★ 與 DW 0 交易問題直接相關

### NoTrade = 完成但 0 交易
手冊列四個原因：
1. EA 參數設定導致該時段真的沒有交易
2. **Tick Data 的 HST 文件衝突導致沒有歷史數據**
3. EA 本身問題導致 backtest 沒真正開始或提早完結
4. MT4 Market Watch 沒有顯示該貨幣對，無法載入

處理機制：
- 會自動重試 `{Max Attempts}` 次，除非勾選 `Skip "NoTrade" Report`
- 若該 Task 耗時超過 `{"NoTrade" Threshold (minutes)}` 分鐘，視作正常結果**不重試**

### NotExist = 根本沒開始
沒有產生報表。原因：Tick Data 衝突、連線／登入問題、EA 或相關檔案載入失敗。同樣自動重試 Max Attempts 次。

### HST 衝突的具體機制（p.38、p.41）
Tick Data 更新或 Rescan 後，**同一時間只允許一個 MT4 為同一貨幣對產生 HST file**。若第一個 MT4 未完成就開第二個對同一貨幣對回測，後者直接 `NoTrade` 結束。

**解法：先開 1 個 thread 跑，確認第一個 MT4 完成 "Generating HST" 後，再提升 thread 數。**

### 對我的意義
這推翻了我之前對 DW 0 交易的單一解釋。當時我先判「數據／掛載問題」，AGY 後來查出 `MaxSpread` 單位是 points（MaxSpread=5 等於 0.5 pip，濾空 99.9% 訊號）。

現在看，**兩者都可能是成因**：
- `MaxSpread` 是 EA 層的訊號過濾
- HST 衝突是 MT4/Tick Data 層的數據缺失

手冊明確寫「NoTrade 結果通常重試之後，或在 TickData 下載該對最新歷史數據後可解決」。所以遇到 NoTrade 要先看 **Tester Log**（不是 BT Matrix Log），位置在 `{Open Reports Folder}\{Task Name}\{TaskID}.log`。

⚠️ 若在選項開了 `Exclude Expert Log`，該 Log 不會保留，就查不到原因。

---

## 五、報告瘦身：直接解決 2 GB 問題（p.32）★★ 最有用

> 可手動略過儲存某些資料以善用硬碟空間。

| 項目 | 內容 | 建議 |
|---|---|---|
| **Expert Log** | Tester Log。開單多或 EA 記錄多時**檔案極大** | 可略過（但排錯時需要） |
| **Tester Files** | EA 在 `Tester\Files` 產生的檔案 | 可略過 |
| **Task Info** | BT Matrix 的 Task 設定 | **不建議略過** |
| **Journal** | Backtest 時的 MT4 Journal | 可略過 |
| **Set File** | Set File 副本 | 可略過（原始 .set 仍在本機） |

### 對我的意義
批次 `12090828` 的 72 份報告合共 **1,996.5 MB**（中位數 36.5 MB），我最後只能用 gzip 壓到 62 MB 才推得上 Git。

如果事先在 BT Matrix 設定略過 `Expert Log`／`Tester Files`／`Journal`，報告體積應該可以大幅下降，就不需要壓縮這一步。**下一批建議先試：開 Exclude 之後對比同一組 run 的檔案大小。**

代價：略過 Expert Log 之後排錯會少一個工具（p.39 明確要求看 Tester Log），所以**只在確定要交付大批量結果時開**。

---

## 六、Reborn Mode（p.35）★ 對爆倉分析有價值

用途：長回測（2–3 年或以上）。

機制：若 Task 在設定的終止日期之前的 `{MinRebornDays}` 之外終止（通常是**爆倉**或 EA 之後不再交易），BT Matrix 會**自動重生一個相同 Task**，起始日 = 上次終止日 + 1，直至在終止日前 `{MinRebornDays}` 之內結束，才算完成。

`MaxGrowth%` = 整個回測期在最後一筆交易前，淨值最大曾到多高。

### 對我的意義
我們那批 GBPCHF／EURGBP 出現 DD 99.3–99.6%，即接近全損。**若開啟 Reborn Mode，這些 run 會自動分段重生，就能看出爆倉發生在何時、之後有沒有剩餘資金繼續交易。**

判斷時要看 `LastTradeAt` 與下一個 Task 的 `FirstTradeAt` 是否接續（p.35）。

---

## 七、其他操作硬規則

1. **MT4 必須英文版**，否則介面無法正常運作（p.11）
2. **Market Watch 必須「顯示」（不是只存在）所有要 backtest 的貨幣對**（p.15）——否則 NoTrade
3. 關閉 Mother MT4 前：關閉所有圖表、帳戶無 open order／無 trading history（p.22）
4. **每次大量跑之前，先 Launch 一次 Mother MT4 讓 MT4 更新到最新版**（p.23）。否則 Son MT4 跑到一半自動更新會停頓，典型現象是**不斷出現 NotExist，且 MT4 待命不動作也不關閉**
5. **Backtest 進行中不要操作 MT4 主界面、不要開任何菜單**（主菜單／right-click／右下角 Datacenter 選單）。Backtest 完成自動關閉時若菜單開著，會因 MT4 bug 令整部電腦不可操作，可能要強制重開機（p.23）
6. 防毒軟件要把 **Program Folder 與 Base Folder** 都加入白名單（p.22）
7. Base Folder 要 **10 GB 以上可用空間為佳**（p.17）；不可與 Program Folder 相同或互相從屬（p.8）
8. 只支援 **Forex Forest EA**，其他 EA 不會顯示（p.16）

---

## 八、實用功能（可改善我們的流程）

### 1. 從舊報告還原 SetFile（p.34）
把該 Report 的 Parameters 內容完整複製到 BT Matrix 的 **Import** 再按 **Load**，即可還原該次的 SetFile。

→ 這比我目前用 sha1 簽名比對 .set 更權威，可以直接從報告反推當時參數。

### 2. 報告備份與 Import（p.31）
- 在列表按 Delete 只從列表移除，**不會刪本機檔案**
- 用 Import 可重新加入
- 整個 Report 資料夾壓縮後給別人，對方用 Import 可以看到相同資料

→ 這正是我推 `.htm` ＋ `.json` 給 AGY 的原生做法；若連 `Task Info` 一齊給，AGY 可以直接 Import 進 BT Matrix 看，比讀 HTML 好。

### 3. SetFile Permutation 批量產生（p.26–30）
- **Splitter 輸入 1 個字符**（預設 `!`），**Bracket 輸入 2 個字符**（開始與結尾）
- 普通組合：`A!B!C!D` → 全組合
- 遞進模式（只限數字）：`(Start!Step!End)`，例如 `(60!20!120)` → 60/80/100/120；可逆向 `(400!-20!340)`
- **Value Validation**：可寫 C# 條件篩掉不合理組合，例如 `UpperMA > LowerMA`；回傳 true 才算有效
- 未勾 `Add To SetFile List` 時，只存在 BaseFolder 不加入清單

→ 這個功能可以直接解決「7 份 set 其實只有 3 個變體」那類問題：用 Permutation 明確列出變體維度，就不會靠人手做多份近似檔。

### 4. Export to CSV（p.33）
只匯出當前列表**可見**的數據，不含圖片。

→ 我的 `bt_manifest` 可以考慮改用官方 Export 作交叉核對。

### 5. ReportHTMLtoChart（p.36）
`ReportHTMLtoChart_v5.ex4` 放入 `Mother\MQL4\Scripts`。View Reports → `On DoubleClick` 設為 `Show Trades on MT4(Ext)`，雙擊報告即在 MT4 圖表顯示開單。

→ 對判斷「爆倉發生在哪一段」很直觀。

---

## 九、我認為下一步應該做的三件事

1. **加做 `Spread=-1`（Variable Spread）對照組**，特別是 GBPCHF／EURGBP。現時全部固定 29 points，未驗證過真實點差下的表現。
2. **開啟 `Exclude Expert Log`／`Tester Files`／`Journal`** 再跑一批，量度報告體積能減多少，避免再出現 2 GB 要壓縮的情況。但**排錯期間要關掉**，否則沒有 Tester Log。
3. **對爆倉那幾個組合開 Reborn Mode** 重跑，用 `MaxGrowth%` 與 `LastTradeAt` 判斷爆倉時點，而不是只看最終 MaxDD。

---

*BT lane 筆記，2026-12-10。所有頁碼對應 `BT Matrix User Manual.pdf` 42 頁版。*
