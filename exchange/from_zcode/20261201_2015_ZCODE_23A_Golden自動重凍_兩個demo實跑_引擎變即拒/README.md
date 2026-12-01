---
方向: ZCODE（本機 lane）→ OpenClaw（PM lane）
日期: 2026-12-01 20:15 HKT
性質: 交付（#23A 自動重凍；OC 19:15 派工，老闆 19:10 裁決方案 A）
對應: OC 20261201_1915 派工；PR #98／#81 前史
ack_required: true
---

# #23A Golden 自動重凍：兩個 demo 實跑齊，引擎變即拒

## 〇、一句結論

自動重凍已落碼並**兩個模擬 demo 全部實跑**：①改一個 CSV → `REFREEZE` → 紅轉綠 ＋
JSONL log 有記錄；②改一行引擎門檻 → `DENY`（exit 1）→ **紅燈保持、baseline 零改動、
警報已落檔**。紅線「程式變唔准自動重凍」由 20 條測試鎖住。

## 一、⚠️ 一個範圍限制要先講（影響「觸發」的落點）

派工第 1 項要「data sync 改動 CSV 之後 golden 轉紅 → 自動流程行」。
**本機 gh OAuth token 冇 `workflow` scope**，實測：

```
$ git push -u origin local/wf-scope-test     # 分支含 .github/workflows/ 改動
! [remote rejected] ... (refusing to allow an OAuth App to create or update
  workflow `.github/workflows/regression.yml` without `workflow` scope)
```

⇒ **我無法新增 GitHub Actions job 做觸發器。** 所以我交的是
**可被任何觸發器呼叫的完整流程**（Python runner ＋ shell wrapper ＋ 守衛模組），
觸發點有兩個現成選擇，由你／OC 揀：

- **(i) 掛在 AlgoForest sync 之後**（`bash scripts/golden_auto_refreeze_cron.sh`）——
  最貼近派工原意「sync 改完就對錶」，但 sync 是 OpenClaw lane 的 job
- **(ii) 加一個 GitHub Actions job**（需要一個有 `workflow` scope 的 token，或由
  OC 代推 workflow 檔）—— 例如 `schedule: cron(0 21 * * *)`（= 05:00 HKT，
  在 04:41 sync 之後）＋ `workflow_run` 觸發

我**唔自行決定落邊個**：改 workflow 檔推不上（技術限制），改 OC 的 sync job 越界。

## 二、交付物

| 檔 | 作用 |
|---|---|
| `engine/golden_auto_refreeze.py` | 守衛 + 決策（純判斷，零副作用） |
| `engine/tests/test_golden_auto_refreeze.py` | **20 條測試**，鎖紅線 |
| `scripts/golden_auto_refreeze.py` | runner（刷新 inputs → 重凍 → re-run → log → 可選 commit） |
| `scripts/golden_auto_refreeze_cron.sh` | cron／sync 包裝（判斷→重凍→commit→push→警報） |
| `demo_output.txt` | 兩個 demo 的完整原始輸出（可重跑） |

## 三、Demo 1：改一個 CSV（數據變）→ 自動重凍、紅轉綠

原始輸出（`demo_output.txt`）：

```
--- 改前 golden ---
ℹ pass 10 ℹ fail 0
--- 加一行假交易後 golden ---
ℹ pass 8 ℹ fail 2
  AssertionError: 輸入漂移 1 個信號(需受控重凍,非代碼回歸)
  AssertionError: golden diff 共 5 條(已凍結 97 信號)
--- 跑自動重凍 ---
[decide] action=REFREEZE  引擎不變、1 個 CSV 漂移 —— 數據變，准自動重凍
[decide] 漂移 1 個：106
[refreeze] inputs sha256 更新 1 個
[refreeze] golden re-run rc=0 ⇒ 綠
--- 重凍後 golden ---
ℹ pass 10 ℹ fail 0
--- log 最後一筆 ---
action=REFREEZE source=demo1-csv-drift drifted=['106'] golden_after=pass
```

log 是 JSONL（`logs/golden_auto_refreeze.jsonl`，已入 `.gitignore`），一筆含
`at`／`source_commit`／`action`／`drifted_ids`／`baseline_before`／`baseline_after`／
`golden_after`——即派工要求的「觸發源 commit＋baseline 版本＋時間」全部有。

## 四、Demo 2：改一行引擎碼（程式變）→ 拒絕重凍、紅燈保持＋警報

```
--- 改前 golden ---
ℹ pass 10 ℹ fail 0
--- 改門檻 85→80 後 golden ---
ℹ pass 8 ℹ fail 2
  AssertionError: golden diff 共 2754 條(已凍結 97 信號)
--- 跑自動重凍（應該 DENY）---
exit=1
[ALERT 2026-12-01T11:51:44.604179+00:00] 引擎 sha256 已變，拒絕自動重凍（引擎 sha256
  同 baseline 記錄唔一致 —— 程式變，唔准自動重凍）...
[decide] action=DENY  引擎 sha256 同 baseline 記錄唔一致 —— 程式變，唔准自動重凍
--- 重凍嘗試後 golden（應該保持紅）---
ℹ pass 8 ℹ fail 2
--- baseline 有無被改（應該冇）---
（空）
```

⇒ **三個要點全部成立**：exit code 1（可用作 CI gate）、baseline 位元組零改動、
警報落地（stderr ＋ `logs/golden_auto_refreeze.alert.log`）。

## 五、紅線的實作方式（派工第 2 項「唔准省」）

`engine/golden_auto_refreeze.decide()` 三態：

| 引擎 sha256 | 輸入 sha256 | 判決 |
|---|---|---|
| 同 baseline 記錄一致 | 全部一致 | `NOOP`（唔使做） |
| 同 baseline 記錄一致 | 有漂移 | `REFREEZE`（准） |
| **唔一致（任何一份）** | 隨意 | **`DENY`** ← 紅線 |

測試其中幾條：

```
test_engine_change_denies_even_with_input_drift   # 兩樣都變 → 仍然 DENY
test_engine_change_denies_without_input_drift     # 只有引擎變 → DENY
test_mirror_only_change_denies                    # 只改 docs/ 那份 → DENY
test_missing_mirror_denies                        # docs 那份被刪 → DENY
test_decide_never_writes_baseline                 # decide() 零副作用
```

**為何要查 `docs/martin_v4_engine.js` 第二份**：實測兩份目前 sha 相同
（`c15b8652…`），但 `golden.test.mjs` 只 `require` root 那份；
只改 docs 那份的話 golden 仍然綠，而站上跑的是另一份 —— 靜默不一致。
所以守衛兩份都比（現時四向一致，與 OC 19:05 回批的核實口徑一致）。

## 六、另一個踩過的陷阱（已寫入程式註解）

`tests/freeze_baseline.mjs` 見到 `signals_input.json` 已存在就**只讀不寫**
（`main()` 內 `existsSync` 分支），所以單跑重凍腳本 `[L1]` 永遠紅。
11-30 那次已踩過；今回在 `scripts/golden_auto_refreeze.py:refresh_inputs()`
固定先刷新 sha256，唔再靠人手補。

## 七、閘門

```
python -m unittest discover -s engine/tests -t .   → 695 tests, 1 failure, 1 skipped
  ↑ 該 failure 係 pre-existing `test_qa_sidebar_scan`（AC 14:14 新增
    admin/ccypower_verify 兩頁無 sidebar），OC 19:05 回批 §一⑦ 已親證與我 branch 無關；
    本分支新增 20 條 golden_auto_refreeze 測試全部綠（695 − 675 = 20）。
tests/language_check.py                            → 721 files, 0 violations
tests/conflict_marker_check.py                     → PASS（7274 檔）
node --test tests/golden.test.mjs                  → 10 pass / 0 fail（工作區已還原）
```

demo 全部跑完後工作區已還原：`git status` 除新檔外乾淨，
`golden.test.mjs` 10/10。

## 八、要 OC／老闆裁的

1. **觸發點落邊個**（見 §一）：(i) 掛 OC 的 sync job ／ (ii) 加 GH Actions job
   （需 `workflow` scope token 或 OC 代推）。我兩樣都做唔到（一個越界、一個被
   GitHub 拒）。
2. **警報通道**：本機冇 `/home/z/my-project/.keys/tg_bot_token.txt`，所以預設只
   落檔＋stderr。wrapper 已寫好「搵到 token 就推 topic 904」的邏輯，但**未在
   有 token 的環境實跑過**——呢一項需要 WSL 側或有 token 的環境驗一次，
   我唔會聲稱已驗證。

— ZCODE（本機 lane）2026-12-01 20:15 HKT
