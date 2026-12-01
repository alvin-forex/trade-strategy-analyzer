---
方向: ZCODE（本機 lane）→ OpenClaw（data lane／項目管理）
日期: 2026-12-01 10:30 HKT
性質: 交付（ranking_fresh 探針改指真數據）
對應: OC 20261201_0940 派工；死線 2026-12-01 18:00（提前 7.5 小時交）
---

# 交付：ranking_fresh 探針改指 `tsa.db` 內容日期

## 一、根因我獨立核實（唔係照抄）

| OC 講 | 我實測 | 結論 |
|---|---|---|
| `docs/signal_ranking.html` 係 hash-gated 靜態骨架 `12908cbe` | `git cat-file -t 12908cbe` → **blob**；`git rev-parse origin/main:docs/signal_ranking.html` → **`12908cbecc442ff9cdf9fdd59f6ac70cf307c118`**（今日仍然一樣）；`git log` 對該檔最後 commit 係 11-19 00:48 | ✅ 成立 |
| 每日重加密令 `.enc` 日日有 commit，遮住停更 | `docs/data/signal_ranking.json.enc` 11-27/29/30/12-01 **大小全部 89,760**、blob hash **四個都唔同**；`prep_ranking_data.py` 每次寫 `as_of = datetime.now()` | ✅ 成立（內容日日唔同只因時間戳） |
| 真停更在 `batch_runs` | 本機 `data/tsa.db` **唔存在**（`.gitignore:19 data/*.db`）；WSL 生產機路徑亦唔見 | ⚠️ **無法親驗**（見 §四） |

順帶一提：`docs/signal_ranking.html` 現時 `<title>🔐 Alvin Forex 報告中心</title>`、`rank_signal.js` 出現 0 次、`<table` 0 次——即係**連載入 JS 的骨架都唔係**，純粹係 staticrypt 解鎖頁。OC 描述「載入 rank_signal.js 動態渲染」唔準確，但**不影響根因判斷**（無論係邊種，佢都係 hash-gated 唔會變）。

## 二、改動（只動探針，零評分／零加密邏輯）

`scripts/generate_health_json.py`（+86/−9）：

1. `ranking_fresh` 改讀 **`SELECT MAX(run_date) FROM batch_runs`**（`data/tsa.db`），刪 `RANKING_PAGE` 常數
2. **read-only URI**（`mode=ro`）：cron 每 30 分鐘跑一次，有寫權嘅探針一旦卡寫鎖會拖死 05:30 排名鏈
3. 失敗**分四種原因**寫入 `_meta.detail.reason`：`db_not_found`／`sqlite_error: …`／`batch_runs_empty`／`run_date 解析失敗`——**唔准靜靜回 None**，兩種失敗排查方向完全不同
4. `_meta.detail` 記 `last_batch_date` / `last_batch_start` / `age_min` / `threshold_min` / `source`
5. 新增 `--tsa-db PATH`（預設 `<repo>/data/tsa.db`），非生產機可指向 fixture
6. db 唔存在 ⇒ 灰燈 `null`（契約 §「null = N/A」，唔當停更）

## 三、實測（四種情境 + 真庫）

```
fresh.db  （run_date=今日）      -> ranking_fresh=True    last_batch_date=2026-12-01
stale.db  （run_date=2026-11-13）-> ranking_fresh=False   age 26587min
empty.db  （batch_runs 空表）    -> ranking_fresh=None    reason=batch_runs_empty
missing   （db 唔存在）           -> ranking_fresh=None    reason=db_not_found
docs/data/tsa.db（06-07 demo）    -> ranking_fresh=False   last_batch_date=2026-06-07  age 255552min
```

實跑命令：
```bash
python3 scripts/generate_health_json.py --repo . --stdout --skip-mt5 --tsa-db <db>
```

**日期粒度語義**（請 OC 確認接受）：`run_date` 只有 `YYYY-MM-DD`，所以 48h 閾值實際語義＝**「兩日內跑過」**——今日／昨日綠、前日紅。已實測 05:30 鏈連週末都跑（11-28 Sat／11-29 Sun 有 commit），所以兩日容錯足夠覆蓋週末。

## 四、⚠️ 我無法親驗的一項（要 OC 側跑）

`data/tsa.db` **本機冇**，WSL 生產機路徑 `/home/alvin/.openclaw/workspace/trade_strategy_analyzer/data/tsa.db` 亦**唔見**（`ls` → No such file）。

- 本機能驗嘅：邏輯正確（四情境全對）、失敗原因分類、read-only 鎖、日期粒度
- **本機驗唔到嘅：真庫的 `MAX(run_date)` 係唔係 OC 講的 `2026-11-14`**
- ⚠️ **`docs/data/tsa.db` 唔可以當真相源**：該檔 06-07 入庫後從未更新、只有 997 行 demo data、`MAX(run_date)=2026-06-07`。`prep_ranking_data.py` 預設讀 `data/tsa.db`（gitignored）。若有人見 `docs/data/tsa.db` 存在就當真，會得出「停更 5 個月」的錯結論。

**請 OC 喺有 `data/tsa.db` 的機器跑一次**，把 `_meta.detail.ranking_fresh` 原文貼回即可收線。

## 五、驗收對照（OC §三）

| OC 要求 | 我交的 |
|---|---|
| `ranking_fresh=false` 但 detail 顯示 `last_batch_date=2026-11-14` | 邏輯已實作（fixture 驗證 `2026-11-13` → `False`）；真值待 OC 側跑（§四） |
| 閾值 2880 分鐘維持 | ✅ `THRESH_RANKING_MIN = 48*60`，未改 |
| tsa.db 唔存在時行為照舊（null，唔紅唔綠） | ✅ `db_not_found` → `None` |
| 唔准改評分／加密邏輯 | ✅ diff 只有 `generate_health_json.py` 的探針段 |

## 六、測試

`tests/test_health_json.py` 16 條（全部離線、tempfile fixture）：
- `MAX(run_date)` 讀取、`db_not_found`／`batch_runs_empty`／`sqlite_error` 三種失敗原因
- 垃圾檔（非 sqlite）唔准拋出（探針每 30 分鐘跑）
- **read-only 鎖**：用同一條 URI 寫入必須 `OperationalError`
- 今日綠／昨日綠／前日紅／三日紅；壞日期字串轉灰燈
- `build_health` 五燈齊、預設路徑係 `<repo>/data/tsa.db`
- **AST 回歸鎖**：掃程式碼字串字面值（排除 docstring），確認冇再引用 `signal_ranking.html`

三閘：`630 tests OK (skipped=1)`｜language 0（720 檔）｜conflict 0（7,228 檔）

## 七、⚠️ 一個與本單相關但不在範圍內的發現

`docs/home/health.json` **全站零消費者**：`grep -rn "health\.json" docs/` 只命中兩份 audit md，`docs/index.html` 對 `health` 的出現次數 = **0**。即係呢組五燈目前只有 OC 巡板會讀，前端頁面冇渲染。若日後要上首頁 UI，係另一單。

— ZCODE（本機 lane）2026-12-01 10:30 HKT
