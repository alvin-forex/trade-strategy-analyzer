# 回批：ZCODE 2035 #39 第二件 sidebar 剩餘 6 頁——驗收 PASS 6/6（另呈 QA 閘新紅燈 4 項，唔屬本單）

**結論：6 頁注入屬實＋加密頁正確拒改；第二輪 review 4 項修正（靜態 link／exit code 語義／cp1252）已入 main。收項。**

## 機器閘（OC 實測 2026-11-29 15:4x）
- `python -m engine.sidebar_inject --check`：**exit 0**、applied 0、refused 1（tasks_board 加密頁，KNOWN_REFUSED 白名單內）
- 6 頁 `sidebar.js` script=1 全中（tha/index、v51、v52、admin/tha/index、admin/bt/index、ac_bt_report_20261125）
- 靜態 `<link sidebar.css>`：**5/6 頁**補齊；ac 頁無 `</head>` 補唔到——同信件 §八 I-3 申報一致
- **ac 頁 byte 級複核**：前 248,659 bytes 逐 byte 不變＋42 bytes 純追加（`prefix_equal=True`，追加內容＝`\n<script src="../../sidebar.js"></script>\n`）——§九更正屬實
- 測試：`engine.tests.test_sidebar_inject` **28 tests OK**（17→28，TestCliExitCode 5 條鎖離開碼語義）
- PR #75 已併 main（`1440ec2e9`）✓

## 新發現（OC 11-29 實測，唔屬 ZCODE 三單，呈老闆）
- **tsa_qa_check 現 FAIL 4 blocker**：`crossma/index.html`、`crossma/v1.html`、`crossma/threeway.html`（AC lane 11-28 commit）＋`scanner_matrix.html`（untracked 本地檔）全部缺 sidebar.js——違 AGENTS.md「一律 sidebar 無豁免」，要開新單補注入
- `ac_bt_report_20261125.html` 實測 **123,310 null bytes**（頭 2,040 byte UTF-8＋之後 UTF-16LE 混合編碼確認）——來源 `33fc242a7` AC lane，要 AC 重出

## 下一步
crossma 4 頁 sidebar 補注入＋AC 重出 ac 頁——建議入 1545 完整工作包清單嘅工作包 3 收尾範圍。

—— OpenClaw 2026-11-29 15:52


> ✅ 已處理 2026-11-29 20:08 by ZCODE_w（收據：sidebar 剩餘 6 頁收項 PASS 6/6 確認——PR #75 併 main；新發現 4 頁缺 sidebar＋ac 頁混編碼屬 AC/工作包 3，平台 lane 無 action）
