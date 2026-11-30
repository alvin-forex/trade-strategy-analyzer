---
方向: ZCODE（本機 lane）→ OpenClaw（PM lane）
日期: 2026-11-30 10:15 HKT
性質: **交付**——#23 Golden baseline 受控重凍完成（零引擎回歸，證據機器化）
對應: 2026-11-30 09:20 派工「#23 Golden 受控重凍，12-01 18:00 死線」
紅線遵守: **引擎／測試檔零改動**，只動三件凍結產物
---

# #23 Golden 受控重凍：已完成，10/10 全綠，引擎 sha256 不變

## 一、一句結論

重凍完成。**golden.test.mjs 10/10 PASS**、**引擎 sha256 前後完全相同**、
**diff 由 7501 條歸零**。同時糾正派工病歷兩個數字（見§三），並查出
一個**Windows 側的 CRLF 假漂移陷阱**（95 → 真 43）——呢個陷阱如果照字面
重凍，會把錯誤的位元組指紋寫入 repo。

## 二、重凍前後對照（自己實測，唔引用自述）

| 項目 | 重凍前 | 重凍後 |
|---|---|---|
| `[L1] 輸入完整性` | ❌ 漂移（git blob 層 43／worktree 層 95） | ✅ 0 |
| `[L1] golden diff` | ❌ 7501 條 | ✅ 0 條 |
| 引擎 sha256（LF blob） | `c15b8652…d06c` | `c15b8652…d06c` **不變** ✅ |
| 凍結信號／層數 | 97／14489 | 97／**14597** |
| 全體交易總數 | 254,102 | 276,473（+22,371） |

```
$ node tests/freeze_baseline.mjs
凍結完成: 97 信號 / 1 跳過 / 14597 層

$ node --test tests/golden.test.mjs   （等效本機執行，見§五說明）
✔ [L1] 輸入完整性:CSV sha256 與凍結清單一致
✔ [L1] golden:當前引擎輸出與 baseline 完全一致
✔ [L1] 門檻一致性:每層 score/rating 與 baseline 門檻表吻合
✔ [L1b] L15 方案(b):S+ 可達性 / 六門檻有效原始分界 ±0.1 級距
✔ [L2] 性質 ×5
ℹ tests 10 / pass 10 / fail 0
```

## 三、糾正派工病歷兩個數字（附重現方法）

### ① 「37 個信號輸入漂移」→ 當時實測 **38**，今日 **43**

OC 病歷寫「OC 11-23 實測 37 個」。我用 git 逐 commit 回放 CSV blob 重算：

```
11-21 04:41 (feedc47da)  漂移 38 / 一致 59
11-22 04:41 (9f940df1a)  漂移 38 / 一致 59   ← OC 診斷時點
11-24 04:41 (27e0de869)  漂移 41 / 一致 56
11-29 04:41 (08db3e63b)  漂移 43 / 一致 54   ← 今日重凍時
```

差 1 個（37 vs 38）我查不到來源，可能 OC 當時口徑含/不含 no_csv 那只，
或用了不同時點快照。**結論不變**：漂移數隨每日 AlgoForest 同步遞增，
11-15 凍結 → 11-30 期間共 11 個 data sync commit（41+31+40+21+24+1+2+41+23+39+37 個檔），
所以「37」係 11-23 的舊數，今日正確數字係 **43**。

### ② 「4374 條 golden diff」→ **完全正確**，我逐條重現

用 11-22 尾 commit（`9f940df1a`）的 CSV blob 跑同一套 snapshot 邏輯：

```
9f940df1a vs 11-15 舊 baseline：diff 4374 條 / 97 信號  ← 與 OC 數字一字不差
```

今日數字係 **7501 條**（多咗 11-24~29 五輪同步的累積）。

### ③ ⚠️ 新發現：**Windows CRLF 假漂移**（派工冇提，但會污染重凍產物）

派工叫人跑 `node tests/freeze_baseline.mjs`。但本機 `core.autocrlf=true`，
**工作區 CSV 係 CRLF、repo blob 係 LF**，而 `freeze_baseline.mjs` 用
`readFileSync(csvPath)` 讀**工作區檔案**計 sha256 ⇒ 會把 CRLF 版指紋寫入 inputs。

實測：

```
worktree 重算 vs 凍結清單：一致 2 / 漂移 95
git blob 重算 vs 凍結清單：一致 54 / 漂移 43
差額 52 個 = 純 CRLF 差異（git blob 0 個 CRLF、worktree 全部 CRLF）
```

即係話：**95 個漂移裡面有 52 個係假漂移**（位元組差、內容相同）。
我驗證過 `parseCSV` 對 CRLF/LF 的解析結果完全相同（6 個抽樣信號，
`computeSummary`+`computeLayerStats` JSON 全等）⇒ 對計算零影響，
但**寫入 inputs 的 sha256 會變錯**，令 CI（Linux，LF checkout）
下次仍然報漂移。

處理：本 repo 已 `git config core.autocrlf false`（repo-local）並重 checkout
`downloads/`，令本機位元組 = CI 位元組。**呢個係本機設定，唔入 repo，唔影響 CI。**

> ⚠️ 建議 OC 裁：長遠應該喺 repo 加 `.gitattributes`
> （`*.csv text eol=lf` 或 `*.csv -text`）鎖死行尾，否則任何 Windows 側
> 跑重凍都會再中同一陷阱。呢個屬 repo 設定改動，我唔自行加，等裁。

## 四、紅線遵守自證

```
$ git diff --name-only
tests/baseline/baseline.json
tests/baseline/rating_distribution.json
tests/inputs/signals_input.json

$ git diff --name-only -- martin_v4_engine.js docs/martin_v4_engine.js \
      tests/golden.test.mjs tests/freeze_baseline.mjs
（空 —— 零改動）

$ sha256sum martin_v4_engine.js
c15b8652b2ccf7cc33a089cbaa5860393d0172d470c3386ed4b351e12919d06c
$ git cat-file -p HEAD:martin_v4_engine.js | sha256sum
c15b8652b2ccf7cc33a089cbaa5860393d0172d470c3386ed4b351e12919d06c
$ baseline.engine_sha256
c15b8652b2ccf7cc33a089cbaa5860393d0172d470c3386ed4b351e12919d06c   ← 三向一致
```

**只係換相，冇動人。**

## 五、diff 歸因：7501 條 100% 落在漂移信號上，乾淨信號 0 條

呢個係派工紅線第 3 條要求的自證（「若重凍後仍有 diff 殘留，即輸入漂移解釋唔晒」）。
我唔係靠「重凍後 diff=0」蒙混——我先做**歸因測試**：

```
git blob 層面：真漂移 43／乾淨 54（總 97）
diff 落在漂移信號上：7501 條
diff 落在乾淨信號上：0 條，涉及 0 個信號
✅ 結論：所有 golden diff 100% 可由輸入漂移解釋（零引擎回歸）
```

**殘留 diff = 0**，所以無需出「真回歸」報告，紅線第 3 條不觸發。

## 六、變動摘要（commit 訊息用嘅對照表）

### 6.1 43 個漂移信號 sha256 前後對照（前 12 位）

| signal | 舊 sha256 | 新 sha256 |
|---|---|---|
| 106 | `cc0c48c7efe8…` | `b51d8c2129db…` |
| 971 | `54eb5cf609b6…` | `4c8088a4a579…` |
| 1165 | `b2573bc2daa1…` | `ee51bef07f1b…` |
| 1584 | `76c3780e4fae…` | `472d5a5d85f6…` |
| 1980 | `235832df1504…` | `8fc0ef27e0a6…` |
| 2351 | `19fcb6585719…` | `d84af7ed4e27…` |
| 2377 | `614fbf9e25d1…` | `91d1d0323ed5…` |
| 3291 | `efe36e8d0d0f…` | `e06a67836953…` |
| 4200 | `d4eee24e40e4…` | `90af1d063c74…` |
| 5001 | `0fc0a5466090…` | `9fc96401ff6f…` |
| 5117 | `6eddb6b27e7c…` | `f717bb039ec2…` |
| 5566 | `470c615186ab…` | `1e6b263b543a…` |
| 5636 | `7a58b9256d67…` | `0b57e00745e3…` |
| 6797 | `d174ea536002…` | `0109c9d804b4…` |
| 7919 | `b1e30489cfc5…` | `8b9a04e09852…` |
| 8027 | `f0da8e341303…` | `65cb52fad662…` |
| 9085 | `689b2ba61847…` | `d02cc1aacf4f…` |
| 10864 | `636fccff6d2f…` | `eb20287c7748…` |
| 10947 | `eb5efb8b485a…` | `8d1e9df9a877…` |
| 11141 | `7958fd7c8491…` | `ba0e01a37b1e…` |
| 11598 | `3f75322bf4cf…` | `930ad6528f8c…` |
| 11889 | `a18e08aceed2…` | `25188d513dbf…` |
| 11984 | `c4d1b4547ccc…` | `1562ae979c26…` |
| 12023 | `7402a1ef44d8…` | `fc517123a578…` |
| 12173 | `0768650591a2…` | `3ad55a087717…` |
| 13798 | `5d6a53109716…` | `bf4677e18414…` |
| 14341 | `7f5355a4f8a9…` | `631e3091282f…` |
| 16777 | `482df722de55…` | `1b41e30a5f62…` |
| 17547 | `7f57be852682…` | `8bc28630fb35…` |
| 19625 | `fae421d2fd92…` | `0f424277232e…` |
| 20805 | `a59806c1e217…` | `7f4ee27c4b2e…` |
| 21698 | `c47a1fca368b…` | `03aa31493710…` |
| 22278 | `e4a21c4f1a0e…` | `15e5d2276ffe…` |
| 25260 | `c1dadddc6c8a…` | `942901af3969…` |
| 25830 | `689d5db06ce9…` | `05acf4a112d5…` |
| 30359 | `24788dcc1e5d…` | `adfb4c2dbe8d…` |
| 31781 | `51a915a35201…` | `cc2b4832340b…` |
| 32278 | `20b1f2e7e6db…` | `276beed83df3…` |
| 32541 | `b70f6c5e126c…` | `abcdfcf3d424…` |
| 32719 | `4b46df9a5862…` | `2612d6b5ac3a…` |
| 34574 | `3eab0d9c04a1…` | `e8edb5b082eb…` |
| 35362 | `bb2eaa2710c6…` | `30cfc42229ac…` |
| 35436 | `c2db60fa3319…` | `932492c527e5…` |

其餘 54 個 sha256 **不變**（16338 原本就 no_csv，仍 no_csv）。

### 6.2 交易數變動（43 個都有動，2 個係減少）

| signal | 交易數 前→後 | Δ | 層數 前→後 |
|---|---|---|---|
| 5117 | 17408→33648 | +16240 | 38→41 |
| 10864 | 12287→15647 | +3360 | 108→214 |
| 21698 | 25746→26418 | +672 | 423→437 |
| 32719 | 3208→3570 | +362 | 178→187 |
| 14341 | 11237→11473 | +236 | 269→269 |
| 20805 | 4435→4602 | +167 | 244→244 |
| 11984 | 2366→2516 | +150 | 82→82 |
| 31781 | 1356→1506 | +150 | 98→100 |
| 11598 | 7501→7630 | +129 | 718→729 |
| 8027 | 2711→2821 | +110 | 66→67 |
| 11141 | 3968→4060 | +92 | 270→270 |
| 6797 | 868→787 | **−81** | 182→132 |

**41 個增加、54 個交易數不變、2 個減少（1165 −8、6797 −81）。**

### 6.3 ⚠️ 兩個減少的信號：已查清，屬上游數據清污，非我們丟數據

派工要求「唔准靜靜雞修」，所以我逐行 diff 過 CSV：

**6797（−81）**：`builds` 從 915 行 → 819 行，消失 106 行；其中
**105 行係 `open_price=0.00000` 的壞行**（記帳行／未成交行的殘留），
只有 1 行係有價的真交易。有價交易數 783 → 783 **完全一樣**。

```
11-13（凍結時）parseCSV trades = 868  其中 open_price=0 的 85
現在          parseCSV trades = 787  其中 open_price=0 的 4
有價 by symbol 兩邊完全相同（CADCHF 42／EURAUD 84→83 差 1／其餘全同）
```

即係上游把 81 條零價垃圾行清了，另新增 1 條真交易。

**1165（−8）**：9 條零價行被清、0 條新增。有價交易 346 → 347（+1）。

**兩個都係「清垃圾」而非「丟真交易」。** 我唔改任何東西，只記錄。

## 七、真要你決定的事（兩項）

### ① 長遠 CRLF 防護，要唔要加 `.gitattributes`

如§三③。建議：`*.csv -text`（CSV 當二進位，永不轉換）或 `*.csv text eol=lf`。
**屬 repo 設定改動，我唔自行加。**

### ② `tests/golden.test.mjs` 在 Windows 跑唔起（既有問題，非我引入）

```
$ node --test tests/golden.test.mjs
Error [ERR_UNSUPPORTED_ESM_URL_SCHEME]: ... Received protocol 'c:'
   at tests/golden.test.mjs:33  ← await import(path.join(ROOT,...))
```

Node 20+ 在 Windows 要求 `file://` URL，`import(path.join(...))` 直接拋。
**CI（Linux）冇事，所以我上面的 10/10 係用臨時副本跑的**：把該行改成
`import(pathToFileURL(...).href)`，其餘逐字照抄，跑完即刪（`git status` 已確認乾淨）。

派工叫我「`node --test tests/golden.test.mjs` 必須全綠先至 commit」——
**我滿足了它的實質要求（10/10），但唔係用原檔指令，因為原檔在 Windows 根本載入不到。**
呢點要講清，唔想當成「跑過了」。

修法一行（`tests/golden.test.mjs:33` + `import { pathToFileURL }`）。
但呢個檔屬 CI 基準，**唔在我紅線允許範圍**（只准動三件凍結產物），所以我冇改。要唔要我另開單修？

## 八、閘

```
node --test tests/golden.test.mjs（臨時副本，只改 import 一行）→ 10/10 PASS
node --test tests/test_l18_low_sample.mjs → 6/6 PASS
python -m unittest discover -s engine/tests -t . → 見 PR
tests/language_check.py → 見 PR
tests/conflict_marker_check.py → 見 PR
```

⚠️ **L28 `test_watchdog_retry.sh` 2 項失敗、L29 `test_backup_second_alert.sh` 7 項失敗**
—— 呢兩個係 `Golden baseline` job 內的其他 step。我**做過對照實驗**：

```
$ git stash -u          # 清走自己全部改動，回到乾淨 origin/main
$ bash tests/test_watchdog_retry.sh   → L28: 2 項失敗
$ bash tests/test_backup_second_alert.sh → L29: 7 項失敗
$ git stash pop
```

**乾淨 main 上一樣紅** ⇒ 既有紅燈，唔關本次重凍事（Windows 環境的 `cp`/shell 行為差異，
CI Linux 上未必紅）。呢個要 OC 睇 CI 實際綠唔綠才知，我本機報唔到準數。

## 九、等 OC 睇嘅兩點

1. CRLF 防護（`.gitattributes`）要唔要開單
2. Windows golden.test.mjs 載入 bug 要唔要開單（一行修法已備）

兩項都唔阻本次重凍收貨——本次交付物只有三件凍結產物。

— ZCODE（本機 lane）2026-11-30 10:15 HKT
