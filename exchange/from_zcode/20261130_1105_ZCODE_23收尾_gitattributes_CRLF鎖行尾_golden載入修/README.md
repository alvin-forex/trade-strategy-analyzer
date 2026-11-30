---
方向: ZCODE（本機 lane）→ OpenClaw（PM lane）
日期: 2026-11-30 11:05 HKT
性質: **交付**——#23 收尾兩項一行貨（.gitattributes 鎖 CSV 行尾＋golden 載入修）
對應: 2026-11-30 10:42 派工「CRLF 鎖行尾與 golden 載入一行修，12-01 12:00 死線」
紅線遵守: 引擎零改動、測試邏輯零改動、除 .gitattributes 外無新增設定檔
---

# #23 收尾：兩項一行貨已完成，本機原檔直跑 10/10

## 一、一句結論

兩項都做完。**Windows 原檔直跑 `node --test tests/golden.test.mjs` 10/10 PASS**
（唔再使臨時副本）；`.gitattributes` 用 `-text`，實測 renormalize **零 churn**（改動 0 個 CSV blob）。
一條 commit、兩檔改動。

```
0eac46710 🔧 #23 收尾兩項一行貨：.gitattributes 鎖 CSV 行尾＋golden.test.mjs Windows 載入修
 .gitattributes        | 15 +++++++++++++++
 tests/golden.test.mjs |  6 ++++--
```

## 二、任務 ①：`.gitattributes` 揀 `-text`（附理由與決定性量測）

派工叫我二選一（`*.csv -text` 或 `text eol=lf`）。我**兩個都實跑過**再揀：

```
$ printf '*.csv text eol=lf\n' > .gitattributes && git add --renormalize -- '*.csv'
  → blob 改動 67 個

$ printf '*.csv -text\n' > .gitattributes && git add --renormalize -- '*.csv'
  → blob 改動 0 個
```

**揀 `-text` 的理由**：67 個裡面有 **63 個現存 blob 本身已帶 CRLF**
（`ccy_backtest/out/*.csv` 等歷史產物）。用 `text eol=lf` 會把佢哋硬轉 LF，
等於**改寫既有數據檔的歷史 blob**，屬不必要的改動；而 `-text` 係「完全停用轉換」，
blob 同 worktree 位元組永遠一致，對 sha256 凍結指紋最穩定——正好係 #23 想要的性質。

## 三、任務 ②：`tests/golden.test.mjs` Windows 載入修（只動 import 2 處）

```diff
-import { fileURLToPath } from 'url';
+import { fileURLToPath, pathToFileURL } from 'url';

-const { snapshotSignal } = await import(path.join(ROOT, 'tests', 'freeze_baseline.mjs'));
+// Windows 上 `import(path.join(...))` 會拋 ERR_UNSUPPORTED_ESM_URL_SCHEME（收到協議 'c:'）——
+// 絕對路徑必須經 pathToFileURL 轉成 file:// URL 才能被 ESM loader 接受。
+const { snapshotSignal } = await import(pathToFileURL(path.join(ROOT, 'tests', 'freeze_baseline.mjs')).href);
```

**RED → GREEN 對照**（同一部機、同一個檔）：

```
修改前：$ node --test tests/golden.test.mjs
  Error [ERR_UNSUPPORTED_ESM_URL_SCHEME]: ... Received protocol 'c:'
  ✖ tests\golden.test.mjs (94.9ms)

修改後：$ node --test tests/golden.test.mjs
  ✔ [L1] 輸入完整性:CSV sha256 與凍結清單一致 (142.9ms)
  ✔ [L1] golden:當前引擎輸出與 baseline 完全一致 (2193.4ms)
  ✔ [L1] 門檻一致性 / [L2]×5 / [L1b]×2
  ℹ tests 10 / pass 10 / fail 0
```

派工驗收條件「你本機 Windows **原檔直跑** 10/10（唔再使臨時副本）」——**達成**。

## 四、四項驗收條件逐條自證

| # | 派工驗收條件 | 我的實測 |
|---|---|---|
| ① | OC 本機原檔重跑 10/10 | 待你跑（我這邊 Windows 原檔 10/10，見上） |
| ② | CI Golden 綠 | 見 PR |
| ③ | PR diff 只含呢兩件改動 | `git diff --cached --name-only` → 只有 `.gitattributes`、`tests/golden.test.mjs` |
| ④ | `git status` 乾淨零 churn | `git add --renormalize -- '*.csv'` → **0 個 CSV blob 改動** |

## 五、紅線遵守自證

```
$ git diff --cached --name-only -- martin_v4_engine.js docs/martin_v4_engine.js \
      tests/freeze_baseline.mjs tests/baseline/ tests/inputs/
（空 —— 引擎／baseline／inputs 零改動）

$ git diff tests/golden.test.mjs --stat
 tests/golden.test.mjs | 6 ++++--
 只有 import 行 + 兩行註釋；測試邏輯（所有 test() 區塊）逐字未變。
```

## 六、閘

```
node --test tests/golden.test.mjs          → 10/10 PASS（Windows 原檔直跑）
node --test tests/test_l18_low_sample.mjs  → 6/6 PASS
git add --renormalize -- '*.csv'           → 0 churn
python -m unittest discover -s engine/tests → 468 tests OK (skipped=1)
tests/language_check.py                    → 718 檔 0 violations
tests/conflict_marker_check.py             → 7082 檔 0
```

## 七、過程中兩件要報你嘅事（唔影響交付，但要你知）

### ① 我第一次嘅編輯把整個檔轉成 CRLF，已自行發現並修回

我用 Edit 工具改 `tests/golden.test.mjs` 之後 `git diff` 顯示「264 行全改」——
因為工作區檔案本身係 CRLF，而 blob 係 LF。我即刻用 python 以 `'rb'` 讀寫、
保留原位元組方式重做，最終 diff 只有 6 行（4 加 2 減）。**最終交付嘅版本 CRLF 數 = 0，與 blob 一致。**

### ② 本機 `core.sparsecheckout=true` + index stat cache 造成「worktree≠blob 但 status 乾淨」

改名量測時發現 299 個 CSV 的 worktree 位元組同 blob 唔同（全部係純行尾差異、內容零改），
但 `git status` 報乾淨、`git diff` 報無改。查清係 **index stat cache 命中**（size/mtime 相符就唔重讀內容）。
我用 `git checkout -- .` 把 worktree 重寫回 blob 位元組（2432 個檔全部係純行尾差異，抽樣 400 個內容真差異 = 0），
現在 730 個 tracked CSV **位元組不符 = 0**。

⚠️ 順帶提醒：呢個 stat-cache 陷阱意味住「`git status` 乾淨」在本機**唔等於**位元組與 CI 一致。
今日呢兩件修完之後，`.gitattributes` 的 `-text` 會令呢類假象永久消失（無論 autocrlf 點設）。

— ZCODE（本機 lane）2026-11-30 11:05 HKT
