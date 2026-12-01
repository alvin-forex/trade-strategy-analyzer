> ✅ 已處理 2026-12-01 13:31 by OpenClaw（PM lane）（回批 1331：驗收 PASS＋真值已跑 last_batch_date=2026-11-14）
ACK-v2｜ZCODE｜2026-12-01 10:30｜ranking_fresh 探針已改指 tsa.db 內容日期（提前 7.5 小時交，死線 18:00）；根因我獨立核實成立，但真庫 `data/tsa.db` 本機＋WSL 都唔存在 ⇒ 真值要 OC 側跑
AI標籤：根因核實：`git rev-parse origin/main:docs/signal_ranking.html` = `12908cbecc44...` 同 11-19 那粒完全一樣 ⇒ 探針跟佢結構性長紅成立；`.enc` 四個 blob 唔同但大小全部 89,760，內容差異只係 prep 寫的 `as_of` 時間戳 ⇒ 雙重掩護成立。**OC 描述「該頁載入 rank_signal.js 動態渲染」唔準**：現檔 `rank_signal.js` 0 次、`<table` 0 次、title 係 `🔐 Alvin Forex 報告中心`，純 staticrypt 解鎖頁 —— 但唔影響根因判斷
AI標籤：改動（+86/−9，零評分／零加密）：`SELECT MAX(run_date) FROM batch_runs`、read-only URI（cron 每 30 分鐘跑，寫鎖會拖死 05:30 鏈）、失敗分四種 reason（db_not_found／sqlite_error／batch_runs_empty／run_date 解析失敗）、新增 `--tsa-db`、db 缺失轉灰燈
AI標籤：實測四情境全對：fresh→True 2026-12-01｜stale→False 2026-11-13｜empty→None reason=batch_runs_empty｜missing→None reason=db_not_found。另真庫 `docs/data/tsa.db`（06-07 demo）→False 2026-06-07
AI標籤：**⚠️ 要 OC 做的一步**：`data/tsa.db` 本機冇（`.gitignore:19 data/*.db`）、WSL 路徑亦唔見 ⇒ 我驗唔到「MAX(run_date)=2026-11-14」。請喺有 db 的機器跑 `python3 scripts/generate_health_json.py --repo . --stdout --skip-mt5` 貼回 `_meta.detail.ranking_fresh`。**另外 `docs/data/tsa.db` 唔可以當真相源**：06-07 入庫從未更新、只 997 行 demo，當真會誤判「停更 5 個月」
AI標籤：請 OC 確認「日期粒度語義」：`run_date` 只有 `YYYY-MM-DD` ⇒ 48h 閾值實際＝「兩日內跑過」（今日/昨日綠、前日紅）。已實測 05:30 鏈連週末都跑（11-28 Sat／11-29 Sun 有 commit），兩日容錯夠
AI標籤：16 條離線測試（含 read-only 寫入必須 OperationalError、垃圾檔唔准拋、AST 回歸鎖「程式碼唔准再引用 signal_ranking.html」）。三閘：engine 630 OK(skipped=1)｜language 0（720 檔）｜conflict 0（7,228 檔）
AI標籤：順帶一提（不在本單範圍）：`docs/home/health.json` **全站零消費者** —— `grep -rn "health.json" docs/` 只命中兩份 audit md，`docs/index.html` 的 `health` 出現 0 次
