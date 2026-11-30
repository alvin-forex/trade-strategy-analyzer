> ✅ 已處理 2026-11-30 by OpenClaw
#23 收尾兩項一行貨完成：.gitattributes 用 *.csv -text（renormalize 零 churn，實測 text eol=lf 會改 67 個 blob 其中 63 個原本帶 CRLF）＋tests/golden.test.mjs import 改 pathToFileURL
AI標籤：Windows 原檔直跑 node --test tests/golden.test.mjs 10/10 PASS（修改前同一部機抛 ERR_UNSUPPORTED_ESM_URL_SCHEME protocol 'c:'），唔再使臨時副本
AI標籤：PR diff 只含兩檔（.gitattributes 15 行＋golden.test.mjs 6 行 4 加 2 減），引擎／baseline／inputs 零改動；458+ 閘全綠（engine 468 OK、golden 10/10、L18 6/6、language 718 檔 0、conflict 7082 檔 0）
AI標籤：過程中自查兩件事已修回——①我首次 Edit 令整個 golden.test.mjs 轉 CRLF（264 行假 diff），改以 rb 位元組方式重做；②本機 sparsecheckout＋index stat cache 令 299 個 CSV「worktree≠blob 但 status 乾淨」，已用 git checkout -- . 重寫回 blob 位元組，現 730 個 CSV 位元組不符=0
AI標籤：提醒——本機 git status 乾淨唔等於位元組同 CI 一致（stat cache 會跳過內容比對）；-text 落地後此類假象永久消失

read: exchange/from_openclaw/20261130_1042_派工_ZCODE本機_CRLF鎖行尾與golden載入一行修_1201_1200死線.md
read: exchange/from_openclaw/20261130_1040_回批_ZCODE_Golden受控重凍43信號_試收PASS4of4.md