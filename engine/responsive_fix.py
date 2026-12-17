"""375px 響應式修復注入工具（卡 #39(c)）

背景：`engine/responsive_check.py` 實測全站 719 頁有 **149 頁（20.8%）375px
橫向真溢出**。卡 #39 (c) 技術要求寫「響應式：375px 單欄、無橫向滾動」，
而全站從來冇做過。

本模組把已驗證的 7 條 CSS 規則注入每頁 `<head>` 內，用**單一 `<style>` 標籤**
加 `id="tsa-rt"` 做冪等標記。

## 為何係注入而唔係改 generator

`OC` 11-30 指示「先做注入，再另開單改 generator」。原因：149 頁橫跨 5 個
generator（`rebuild_index_deep_v2.py`、`generate_report_v2.py`、
`w5g_portfolio_nav_20261105.py`、`archive/generate_all_levels_*.py` 等），
改 generator 要逐個改模板字串而且會影響之後所有新頁；注入可以**即時見效**
且零正文改動，generator 側另單處理。

## 7 條規則（每條都對應實測到的一種溢出，唔可以隨意合併）

| 規則 | 修邊個 | 實測 |
|---|---|---|
| `table{display:block;overflow-x:auto}` | 表格寬過視窗（`detailed_comparison` 623–847px、`ccy` min-width:600px、`portfolios` 520px、`reviews` 448px） | 63+35+11+4 頁 |
| `.stats-grid{repeat(auto-fill,minmax(90px,1fr))}` | `Signal_Deep_Analysis` 原本 `repeat(3,1fr)` 令每個 stat-box 113px 逼爆 | 23 頁 |
| `.param-grid{1fr}` | 同上頁族 `minmax(280px,1fr)` 在 360px 寬下爆 | 同上 |
| `.tabs{overflow-x:auto;flex-flow:row nowrap}` | `ccy/<SYM>` 的 tab 列總寬 93px×N 超出 | 35 頁 |
| `.hero .sub,.hero h1{overflow-wrap:anywhere}` | `reports/index_*` 的 hero 塞住一長串 EA 名稱（無空格），`sw=1450` | 3 頁 |

**刻意唔用 `body{overflow-x:hidden}`**：實測 `reports/index_38678.html`
加咗之後 `sw` 由 1450 變 360 但**內容被截斷**——呢個係假綠，唔可以當修好。

## 實測驗證（注入前 vs 後，375px iframe）

```
頁族                                    修前 sw/cw(out)      修後
detailed_comparison_all_levels          648/360 (13)      →  360/360 (0)
reports/Signal_Deep_Analysis            456/360 (27)      →  360/360 (0)
ccy/<SYM>                               412/360 (1)       →  360/360 (0)
portfolios/*                            557/360 (23)      →  360/360 (0)
reviews/monthly                         485/360 (243)     →  360/360 (0)
reports/index（4.0x 最嚴重）           1450/360 (0)      →  360/360 (0)
admin/bt/index                          430/360 (92)      →  360/360 (0)
ff54_report                             506/360 (363)     →  360/360 (0)
```

桌面 1200px 零變化（`table.comparison-table` 兩邊都係 `display:table`、1135px）。
"""
import re
from typing import Dict, List, Tuple

STYLE_ID = "tsa-rt"
#: 規則版本。改規則就要升呢個數——`has_fix()` 只認同版本，舊版會被就地升級。
#: v1 只有 5 條（漏咗 `.report-header` 同 `.grid`），實測仍留 4 頁殘留；
#: v2 補齊後全站 0 溢出。
VERSION = "2"

#: 7 條規則。全部包在 `@media (max-width:768px)` 內，桌面零影響。
RULES = """@media (max-width:768px){
table{display:block;overflow-x:auto;max-width:100%;-webkit-overflow-scrolling:touch}
.stats-grid{grid-template-columns:repeat(auto-fill,minmax(90px,1fr))!important}
.param-grid{grid-template-columns:1fr!important}
.tabs{overflow-x:auto;flex-flow:row nowrap;-webkit-overflow-scrolling:touch}
.hero .sub,.hero h1,.report-header h1,.report-header .sub{overflow-wrap:anywhere;word-break:break-word}
.hero>*,.report-header>*{min-width:0;max-width:100%}
.grid{grid-template-columns:minmax(0,1fr)!important}
}"""

_STYLE_TAG = '<style id="%s" data-v="%s">\n%s\n</style>' % (STYLE_ID, VERSION, RULES)

#: 任何版本的既有注入塊（用嚟就地升級）
_ANY_BLOCK = re.compile(r'<style\b[^>]*\bid\s*=\s*["\']%s["\'][^>]*>.*?</style>'
                        % re.escape(STYLE_ID), re.I | re.S)
_CURRENT_BLOCK = re.compile(r'<style\b[^>]*\bid\s*=\s*["\']%s["\'][^>]*\bdata-v\s*=\s*["\']%s["\']'
                            % (re.escape(STYLE_ID), re.escape(VERSION)), re.I)

_HEAD_CLOSE = re.compile(r"</head\s*>", re.I)
#: 判斷 `<style>` 標籤是否「獨立一行」用——同 sidebar 一致，保持 1 行 diff。
_ENCRYPTED = ("staticrypt", "stati-crypt")

#: 已確認唔應該改嘅頁（沿用 sidebar 的同一份白名單）
KNOWN_REFUSED = {
    "docs/admin/tasks_board.html",
    # 2026-11-25 AC 手寫報告碎片：無 <html>/<head>，本身係 `<div>` 片段。
    # 唔係本卡範圍（改 AC 內容），分類為 no-head 並列為已知例外。
    "docs/admin/bt/ac_bt_report_20261125.html",
}
#: 結構性唔可能／唔應該注入的拒絕類別（StatiCrypt 密文殼）；
#: 其餘 REFUSED 仍會令 `--check` 紅燈，除非在 KNOWN_REFUSED 白名單。
EXEMPT_CATEGORIES = {"encrypted"}


def is_encrypted(html: str) -> bool:
    """StatiCrypt 密文殼唔可以插 style（同 sidebar 一致，掃全文）。"""
    return any(tok in html.lower() for tok in _ENCRYPTED)


def has_fix(html: str) -> bool:
    """冪等判斷：只認**當前版本**的 `<style id="tsa-rt" data-v=N>`。

    舊版本（無 `data-v` 或 `data-v` 唔同）會被 `inject_responsive_css`
    就地替換升級——否則 v1 注入過嘅頁永遠停在 5 條規則，實測會殘留 4 頁溢出。
    """
    return bool(_CURRENT_BLOCK.search(html))


def _existing_blocks(html: str) -> List[str]:
    return _ANY_BLOCK.findall(html)


def inject_responsive_css(html: str, page_path: str = "") -> Tuple[str, Dict]:
    """把 7 條響應式規則注入 `</head>` 前。

    report 鍵：status / changed / reason
    status: ALREADY | INSERTED | UPGRADED | REFUSED

    三條拒改理由：
      1. 空檔
      2. StatiCrypt 加密頁（密文殼，插 style 會令解密流程失效）
      3. 無 `</head>`（插唔到 head，插落 body 會變成無效／位置錯）
    """
    report: Dict = {"status": "ALREADY", "changed": False, "reason": "", "category": ""}

    if not html.strip():
        report.update(status="REFUSED", category="empty", reason="空檔")
        return html, report

    if has_fix(html):
        report["reason"] = "已有 tsa-rt v%s 響應式規則" % VERSION
        return html, report

    # 舊版注入塊 → 就地替換（唔會疊兩份）
    old = _ANY_BLOCK.search(html)
    if old:
        out = html[:old.start()] + _STYLE_TAG + html[old.end():]
        report.update(status="UPGRADED", changed=True,
                      reason="舊版 tsa-rt 已升級至 v%s" % VERSION)
        return out, report

    if is_encrypted(html):
        report.update(status="REFUSED", category="encrypted",
                      reason="StatiCrypt 加密頁，唔可以插 style")
        return html, report

    m = _HEAD_CLOSE.search(html)
    if m is None:
        report.update(status="REFUSED", category="no-head",
                      reason="頁面無 </head>，拒絕插入")
        return html, report

    line_start = html.rfind("\n", 0, m.start()) + 1
    prefix = html[line_start:m.start()]
    if prefix.strip() == "":
        # `</head>` 獨立一行 → 前面插，跟同一縮排
        block = "".join("{0}{1}\n".format(prefix, ln) if ln else "\n"
                        for ln in _STYLE_TAG.split("\n"))
        out = html[:line_start] + block + html[line_start:]
    else:
        # `...內容</head>` 同一行 → 直接插，唔加換行（維持 1 行 diff）
        out = html[:m.start()] + _STYLE_TAG + html[m.start():]

    report.update(status="INSERTED", changed=True, reason="已插入 7 條響應式規則")
    return out, report


def ensure_responsive(html: str, page_path: str = "") -> str:
    """Generator 用 helper：注入（或升級）響應式規則後原樣返回 HTML。

    對已含當前版本／密文頁／無 `</head>` 的輸入，行為同 `inject_responsive_css`
    一致（ALREADY 原樣；REFUSED 原樣），所以 generator 可安心在 return/write 前呼叫。
    """
    out, _report = inject_responsive_css(html, page_path)
    return out


def target_pages(overflow_pages: List[str], docs_root: str = "docs") -> List[str]:
    """把 responsive_check 報告的相對路徑（`ccy/EURUSD.html`）換成檔案路徑。

    `responsive_check` 報嘅係相對 `--dir` 嘅路徑；本工具需要可以 open 的路徑。
    """
    import os
    return [os.path.join(docs_root, p.replace("/", os.sep)) for p in overflow_pages]


def main(argv=None) -> int:                       # pragma: no cover — CLI
    """把響應式規則注入全站（或指定清單）。

        python -m engine.responsive_fix --check --dir docs
        python -m engine.responsive_fix --apply --dir docs
        python -m engine.responsive_fix --apply --dir docs --pages-file overflow.json
    """
    import argparse
    import glob
    import json
    import os
    import sys

    ap = argparse.ArgumentParser(description="375px 響應式修復注入（卡 #39(c)）")
    ap.add_argument("--dir", default="docs")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--pages-file",
                    help="JSON 陣列，內含相對 --dir 的路徑（來自 responsive_check --json 的 real_pages）")
    args = ap.parse_args(argv)

    if not args.apply and not args.check:
        ap.error("要指定 --check 或 --apply")

    if args.pages_file:
        with open(args.pages_file, encoding="utf-8") as fh:
            raw = json.load(fh)
        pages = raw["summary"]["real_pages"] if isinstance(raw, dict) else raw
        paths = target_pages(pages, args.dir)
    else:
        paths = sorted(glob.glob(os.path.join(args.dir, "**", "*.html"), recursive=True))

    rows = []
    inserted = refused = 0
    for path in paths:
        if not os.path.exists(path):
            rows.append({"page": path, "status": "MISSING", "reason": ""})
            continue
        with open(path, encoding="utf-8", newline="") as fh:
            raw = fh.read()
        eol = "\r\n" if "\r\n" in raw else "\n"
        html = raw.replace("\r\n", "\n")
        out, rep = inject_responsive_css(html, path)
        if rep["changed"] and args.apply:
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write(out.replace("\n", eol))
            inserted += 1
            _, rep = inject_responsive_css(out, path)     # 離開碼反映動作後狀態
        if rep["status"] == "REFUSED":
            refused += 1
        if rep["status"] != "ALREADY":
            rows.append({"page": path.replace("\\", "/"), "status": rep["status"],
                         "category": rep.get("category", ""), "reason": rep["reason"]})

    # REFUSED 分類輸出（OC 11-30 回批觀察③：唔好將結構性例外混入 unexplained）：
    #   exempt        = 密文殼等結構上唔應該注入（category 在 EXEMPT_CATEGORIES）
    #   known_refused = 白名單頁（KNOWN_REFUSED）
    #   其餘 REFUSED  = unexplained → 紅燈
    exempt = [r["page"] for r in rows
              if r["status"] == "REFUSED" and r.get("category") in EXEMPT_CATEGORIES]
    known_refused = [r["page"] for r in rows
                     if r["status"] == "REFUSED"
                     and r["page"] not in exempt
                     and any(r["page"].endswith(k) for k in KNOWN_REFUSED)]
    unexplained = [r["page"] for r in rows
                   if r["status"] == "REFUSED"
                   and r["page"] not in exempt and r["page"] not in known_refused]
    payload = {"dir": args.dir, "applied": inserted, "refused": refused,
               "rows": rows, "exempt": exempt, "known_refused": known_refused,
               "unexplained": unexplained}
    text = json.dumps(payload, ensure_ascii=False, indent=1)
    sys.stdout.write(text.encode("utf-8", "replace").decode("utf-8", "replace") + "\n")
    return 0 if not unexplained else 1


if __name__ == "__main__":                        # pragma: no cover
    raise SystemExit(main())
