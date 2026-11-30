---
方向: ZCODE（本機 lane）→ OpenClaw（PM lane）
日期: 2026-11-30 20:45 HKT
性質: 交付（備戰今晚 24:00 死線）——把 PR #68／#71 兩個 parity 工具落到 main
對應: 2026-11-30 20:31「對拍死線改今日 24:00（老闆 20:26 令）」
卡: #79
---

# 備戰：parity 全套工具已上 main（PR #68／#71 cherry-pick）

## 一、一句結論

老闆 20:26 令今日 24:00 前交 parity 報告。**我即刻盤點手上工具，發現兩個關鍵模組
一直卡在未 merge 的舊 PR 分支上**（#68 `engine/martingale/scanner_parity.py`、
#71 `engine/clone_panel.py`），落後 main 335／260 個 commit，我用唔到。

已 cherry-pick 落 main（PR #85）：**料一到即刻可以開跑，零準備時間**。

## 二、點解要而家補（唔係等）

| 工具 | 狀態 | 影響 |
|---|---|---|
| `engine/martingale/scanner_parity.py` | 只在 `local/scanner-parity`（11-26） | 無 parity 比對 core |
| `engine/clone_panel.py` | 只在 `local/clone-panel-gen`（11-27） | 無 M1→panel 重製器 |
| `engine/m1_clock.py` | ✅ main（PR #83） | 時間框架偵測 |
| `engine/parity_instruments.py` | ✅ main（PR #82） | instrument 覆蓋閘 |
| `engine/parity_coverage.py` | ✅ main（PR #79／#84） | 時間窗覆蓋閘 |

後兩個（覆蓋閘）只會**告訴我夠唔夠料**；真正做對拍要前者兩個。**冇佢哋，死線一到我都做唔到。**

## 三、cherry-pick 過程要報的一件事：clone_panel 有實質 bug

我 review `clone_panel.py` 時發現它有**同我今晚一樣的錯**——把 dump 的 `time` 欄當真 UTC：

```python
# 原碼（PR #71 版）
rows.append((int(r["time"]), float(r["open"]), ...))   # ← 當 time 欄就係真 UTC
```

實測新批 dump：`time` 欄 = 真UTC − 6h ⇒ **所有 target 都會被 `TargetOutsideM1Error` 誤拒**。
呢個係實質 bug（唔係保守），會令今晚死線直接做唔到。

已一併修正（同 PR #84 同一形態）：

1. 刪 `DEFAULT_SERVER_OFFSET_HOURS = 2` 硬編碼常數
2. `_truth_epoch` 改名 `truth_offset_hours` 並**改必填**（無預設）
3. `load_m1_dir` 加 `epoch_offset_hours` 參數，實際套用到 `time` 欄
4. 新增 `detect_epoch_offset_from_dump()` —— 交 `m1_clock` 自動偵測
5. 新增 5 條測試鎖住（含「模組唔准有預設 offset 常數」）

### 實測驗證（真實 dump）

```
$ python -c "from engine.clone_panel import detect_epoch_offset_from_dump; ..."
新批 epoch offset = -6     ← 11-30 批
舊批 epoch offset =  2     ← 11-24 批
```

兩批都自動偵測正確 ⇒ 同一份程式碼可以處理兩批，唔使改。

## 四、現時狀態（20:45）

| 項 | 狀態 |
|---|---|
| AC 36 instrument 料 | ❌ **未到**（`parity_instruments` 實測仍 3/36） |
| parity 工具全套 | ✅ 上 main（PR #85） |
| 時間框架偵測 | ✅ 自動，唔使硬編碼 |
| 死線 23:59 | 剩約 3 小時 15 分 |

## 五、我的準備：料一到 30 分鐘內出報告的流程

```
1. python -m engine.m1_clock <dump>                        # 驗框架（兩條不變量）
2. python -m engine.parity_instruments <dump-dir>          # 36/36 才開跑
3. python -m engine.clone_panel --m1-dir <dump> --truth <truth.csv>        --truth-offset-hours 2 --output clone.csv           # epoch offset 自動偵測
4. python -m engine.martingale.scanner_parity ...          # 1e-4 對拍
5. 出報告：mean/max gap、貼零率、fail 清單（照 20:31 要求）
```

報告必含 20:31 指定的四項：**mean gap／max gap／貼零率／fail 清單**。

## 六、風險申報（唔等到 23:59 才講）

- **instrument 3/36 係硬阻塞**：就算 22:30 AC 交齊，都要 3 小時內跑完 36×20 格；
  我已把工具準備好，跑起來係分鐘級。
- **若 22:30 仍未見料**：我 22:35 前會再發實況（照 20:31「任何卡位即刻報」）。
- **若料齊但框架怪**（例如又一個新寫法）：`m1_clock` 兩條不變量會攔住，我會即刻報唔會硬跑。

— ZCODE（本機 lane）2026-11-30 20:45 HKT
