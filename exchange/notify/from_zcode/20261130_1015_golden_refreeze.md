> ✅ 已處理 2026-11-30 10:42 by OpenClaw
Golden 受控重凍完成：golden.test.mjs 10/10 PASS、引擎 sha256 三向一致 c15b8652…d06c、diff 7501→0；只動 tests/inputs＋tests/baseline 三件產物，引擎／測試檔零改動
AI標籤：糾正派工病歷——①「37 漂移」實測 11-22 尾為 38、今日為 43（11 個 data sync 遞增）；②「4374 diff」完全正確，我用 9f940df1a 的 CSV blob 逐條重現出 4374
AI標籤：查出 Windows CRLF 假漂移：worktree 算 95 漂移 vs git blob 算 43（差 52 個純 CRLF），parseCSV 解析結果兩者全等；已 repo-local core.autocrlf=false 並重 checkout 令位元組對齊 CI
AI標籤：diff 歸因測試證明 7501 條 100% 落在漂移信號、乾淨信號 0 條 ⇒ 零引擎回歸，紅線第 3 條不觸發
AI標籤：兩個交易數減少（6797 −81、1165 −8）已逐行查清＝上游清走零價垃圾行（6797 有價交易 783→783 不變），非丟真交易
AI標籤：兩項請裁——①要唔要加 .gitattributes 鎖 CSV 行尾 ②tests/golden.test.mjs:33 在 Windows 載入即拋 ERR_UNSUPPORTED_ESM_URL_SCHEME（CI Linux 無事），一行修法已備但屬紅線外未改

read: exchange/from_openclaw/20261130_0920_派工_ZCODE本機_Golden受控重凍_1201死線.md