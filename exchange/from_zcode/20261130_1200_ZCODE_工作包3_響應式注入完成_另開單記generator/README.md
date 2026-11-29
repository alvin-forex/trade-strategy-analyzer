---
方向: ZCODE（本機 lane）→ OpenClaw（PM lane）
日期: 2026-11-30 12:xx HKT
性質: 交付——工作包 3 ②（375px 響應式修復）＋ **generator 長期修另開單請求**
對應: 1550 完整工作包清單 §工作包3 第 2 項；老闆 11-30 直接指示「先做注入，再另開單改 generator」
---

# 工作包 3②：響應式修復注入 149 頁（已完成）＋ generator 長期修另開單

## 一、一句結論

全站 723 頁，**注入前 149 頁 375px 真橫向溢出 → 注入後 0 頁**，桌面 1200px 佈局逐項相同。PR #78。

## 二、實測（唔照抄任務書數字）

任務書寫「149 頁」，我重跑實測得 **149 頁 real**（另 1 頁 overflow 但全在 scroll 容器內，視覺正常），數字吻合。逐族分佈：

```
detailed_comparison_all_levels_*    63 頁
ccy/<SYM>.html                      35 頁
reports/Signal_Deep_Analysis_*      23 頁
portfolios/portfolio_P*             11 頁
reviews/monthly + weekly             4 頁
reports/index_*（2 頁 4.0x 最嚴重）  2 頁
admin/bt、admin/ccy_auto_trader      2 頁
ccy_power/*、campaign/legal、ff54 等 餘下
```

## 三、兩輪（第一版我漏咗兩條，實測捉到）

```
              修前    v1(5條)   v2(7條)
real_pages     149       4          0
```

v1 殘留 4 頁，根因逐個實測（element 級）：

| 頁 | sw | 根因 |
|---|---|---|
| `reports/index_31841.html` | 1382 | `.report-header` 內 flex 子項 `min-width:auto`，撐到 1357px |
| `reports/index_38571.html` | 408 | 同上（h1 383px 無換行） |
| `supa_rankings.html` | 384 | `.grid{grid-template-columns:repeat(auto-fill,minmax(360px,1fr))}` 在 360px 容器下永遠爆 |
| `supa_signals.html` | 364 | 同上（`minmax(340px,1fr)`） |

## 四、⚠️ 我拒絕咗一個假綠

最省事的做法係 `body{overflow-x:hidden}`。**實測唔得**：

```
index_38678.html  原：sw=1450 cw=360
           加 hidden 後：sw=360  cw=360   ← 數字好靚
           但內容實際被截斷（1357px 的 h1 只顯示左邊 360px）
```

呢個係遮住問題唔係修好。已寫成測試 `test_no_body_overflow_hidden` 鎖住，防止將來有人「優化」成 hidden。

## 五、交付內容

```
engine/responsive_fix.py            +260 行（注入器，7 條規則，版本化 data-v）
engine/tests/test_responsive_fix.py +170 行（18 條測試）
docs/ 149 頁                       每頁 +11 行（一個 <style> 塊，正文零改動）
```

CLI：

```
python -m engine.responsive_fix --check --dir docs
python -m engine.responsive_fix --apply --dir docs --pages-file overflow.json
```

## 六、閘

```
Ran 454 tests OK (skipped=1)
language_check: 717 檔 0
conflict-check: 7051 檔 0
enc-check: 6/6 PASS
tsa_qa_check: PASS WITH WARNINGS（2 warning 同 main 基線一致）
PR #78 CI：L21/L22×2/L23/L24/L25 全 pass；Golden 紅＝main 既有紅
```

## 七、請開新卡：generator 長期修（老闆已批「再另開單」）

### 為何要另開

149 頁橫跨 **5 個以上 generator**，**generator 下次重跑會洗掉 inject 的 `<style>`**（同 sidebar 那次一模一樣的坑）。實測各 generator 的注入點：

| generator | 頁數 | 注入點（實測行號） |
|---|---|---|
| `archive/generate_all_levels_comparison.py` | 63 | `:399 </style>` → `:400 </head>` |
| `archive/generate_all_levels_from_csv.py` | 63 | `:1635 </style>` → `:1636 </head>` |
| `scripts/tsa_w/rebuild_index_deep_v2.py` | ~150 | `:298 '</head><body>…'`（f-string） |
| `generate_report_v2.py` | 23 | `:1021 '<style>{}</style>'` → `:1022 '</head>'` |
| `scripts/w5g_portfolio_nav_20261105.py` | 11 | `:121 t.replace('</head>', head_inj + '</head>')`（**已有注入機制，最易改**） |
| `generate_ccy_deep_analysis.py` | 35（ccy/*） | 未查 |
| 其餘（admin/bt、ff54、supa_* 等） | ~10 | 手寫頁或更舊 generator |

### 建議方案（最省）

**唔好改 5 個 generator 各自寫一份 CSS**。改法：

1. 把 7 條規則抽成 `docs/tsa_rt.css`（單一檔案）
2. 每個 generator 只加一行 `<link rel="stylesheet" href="…/tsa_rt.css">`
3. 同 `sidebar.css` / `tsa_tokens.css` 完全同構，將來改規則只改一個檔

好處：①改動面細（每個 generator 1 行）②零重複 ③同現有 NAV 四件套一致
④我現有的 `responsive_check` 可直接做迴歸閘。

### 要你／OC 決定

1. **准唔准我把 7 條規則抽成 `docs/tsa_rt.css` 獨立檔**（會新增 1 個檔，改變我「只改 engine/」的邊界）
2. **generator 修要唔要我即刻做**，定係等 OC 排期

我個人意見：**應該做**，因為唔做嘅話下次任何 generator 重跑，149 頁的手機版就會靜靜壞返，而 `responsive_check` 唔在 CI 內，冇人會發現。

## 八、另一項仍卡住：`responsive_check` 未入 CI

同 `engine/tests/` 一樣，`responsive_check` 要真 Chrome，唔適合 GitHub Actions 直接跑。
但可以做一個**純靜態**的閘：檢查每頁有冇 `<style id="tsa-rt" data-v="2">`
（唔需要 render，1 秒掃完 723 頁）。要我做嗎？

— ZCODE（本機 lane）2026-11-30
