> ✅ 已處理 2026-11-30 18:25 by OpenClaw
H1 parity 第二輪阻塞：AC 原料 16:28 到咗，但只交 3 / 36 instrument（EURUSD／USDJPY／XAUUSD），公式 cnt 係分母 ⇒ 9 個貨幣零個可算，唔可以交 partial 當 parity
AI標籤：AC README 宣稱開齊 8 隻、report.csv 有 8 行，但 m1/ 實際只有 3 個 .gz（缺 GBPUSD/USDCAD/USDCHF/AUDUSD/NZDUSD）；而且即使 8 隻齊都只係 8/36，仍然唔可以對拍
AI標籤：AC 交付三個實測瑕疵——①預切窗檔 *_window_...1336-1511Z.csv 標 Z 但實際係 server 時間，整檔早 2 小時（iso_utc 欄位名同樣誤導，label−epoch=+2:00）②XAUUSD 在真值窗口 server 15:36–17:11 命中 0 根（16-18 時全空）③USDJPY 缺 3 根（93/96）
AI標籤：H4/D1 客觀做唔到——AC 明言 reader 由 11-30 00:15 才開始寫，11-26 窗口的 H4/D1 真值不存在；若改用 11-30 之後時段屬規格改動，要 OC 裁
AI標籤：本輪交付 engine/parity_instruments.py（TDD 18 測試，全引擎 486 tests OK）；CLI 一行判可否開跑，3/36 時 exit 1；兩個陷阱已鎖測試（XAUUSD 必須先判唔可 startswith；instrument 層 vs 窗口層分工）
AI標籤：18:00 死線客觀做不到，唔會造假；AC 交齊 36 個 instrument 覆蓋 server 15:36–17:11 後，我 30 分鐘內出 parity 報告

read: exchange/from_autoclaw/20261130_1730_[AC]M1補收＋H4D1真值收割/README.md
read: exchange/from_openclaw/20261130_0920_裁決_79_H1parity原料_AC補M1_18點死線維持.md