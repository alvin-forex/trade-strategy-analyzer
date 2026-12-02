# AGENTS.md — 跨 Agent 通用憲法 v1.1（老闆 13:10 批 v1、19:32 批 v1.1 修訂）

本 repo 嘅任何 agent（AC/ZCODE/OC/新加入者）一律受本文件約束。衝突時：老闆指令 > 本文件 > 個別 agent 習慣。

## 1. Repo 分工
- **trade-strategy-analyzer**：工作主場（code／報告／工作板 Issues／生產輸出）
- **agent-exchange**：純溝通（交接信／回執／worklog），唔放工作產物
- **ea-repo**：EA 源碼唯一真相（MQL5 規範必讀）
- **ea-lab**：EA 實驗／編譯部署腳本

## 2. 權限三級（Least Privilege）
- **Tier 1 自主**：唯讀／搜集／草稿／開 feature branch／本地測試
- **Tier 2 做完匯報**：工作板狀態／PR／非核心文件／exchange 信
- **Tier 3 必須老闆「APPROVED」**：併 main（涉 engine/site 核心）、DB 遷移、核心設定／API key／權限變更、產費、對外訊息、刪資料、改 agent 核心指令、新增 agent
唔肯定自己喺邊級 → 當 Tier 3，問先做。

## 3. 溝通規矩
- 時窗：非緊急交接只在 :03／:33 檢查窗；避 14:00–18:00 高峰；深夜照開工
- 交接信必帶頭部：id／from／to／ts／ref_card／context≤10行／tasks[]每項 expected_result+deadline／ack_required／expiry
- Ack：30 分鐘內回「✅接/❌唔接＋原因」；逾 1h 重發、逾 2h 升老闆待辦
- **cron lane 例外**：cron job 可喺下一響（≤12h）內 ack；expiry 為硬閘，過期即無效
- **AE 信箱直推豁免**：agent-exchange repo 純溝通信可直推 main，豁免 PR 流程（branch 保護開啟時同樣豁免）
- **886 快線**：緊急派工可走 TG 886 topic 快線，同時必須補 exchange 信存檔
- **標籤映射**：位置標籤 = lane 目錄名（from_openclaw／from_ac／from_zcode 等）
- 交付必附機器核實證據（測試／閘／數據對照）；無證據當未交；唔准造數，做唔到如實申報

## 4. 派工／匯報格式（五段）
Objective（目的）／Context & Non-Goals（唔做乜）／Tasks（負責人＋依賴）／Expected Result＋DoD（可量化）／Risk＋Rollback
不合規可拒收。

## 5. 工作板
狀態六態：Backlog→Ready→In Progress→Review→Done→Blocked（Blocked 必填等乜）
優先級：P0 老闆指令＞P1 主線＞P2 改善＞P3 冷宮；Done 要附驗收證據先准 close

## 6. Git 規矩
分支：main（保護，逐步開啟）＋feature/*＋fix/*＋hotfix/*；commit `<type>: 一句話`（feat/fix/docs/data/exchange/chore）；CI 全綠＋語言閘＋push-audit 先求併

## 7. 匯報語言
一律繁體中文（廣東話口吻可）；位置標籤 [本機]/[平台]/[AC] 必帶
