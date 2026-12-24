"""`docs/data/alerts.json` —— 全站提示橫幅的單一真相源（卡 #136）。

## 為咩要呢個模組

卡 #136（老闆 12-13 21:44 指示、OC 23:05 派工）要在網站頂部掛「策略提示訊息」：
AUDCHF 禁用、XAUUSD 時段、ATR 煞車、MKDB 策略鎖定、冷靜期、週五提取盈利。
六條內容會隨回測結果變，所以**唔可以寫死喺 HTML**——要一處改、全站生效。

本模組只做三件事，全部是純函數，唔碰網絡、唔碰 DOM：

1. `validate()` —— 逐條檢查 schema（必填欄、severity 合法值、scope 合法值、
   日期格式）。錯就一次列清，唔好逐個 exception 彈。
2. `filter_for_page()` —— 由頁面路徑推出頁面組（home／portfolios／martingale／
   ccy_power／other），再挑出該頁要顯示的條目。
3. `render_html()` —— 出無樣式依賴的 HTML 片段（class 名固定，CSS 由
   `docs/alerts_banner.js` 注入），令同一個 JSON 在首頁同策略頁都渲染得一致。

## 為咩要有 `verified` 同 `caveat` 兩個欄

六條內容有部分**喺 repo 內搵唔到來源**（2026-12-13 逐項 grep 實測）：

    AUDCHF    12 次命中    ← 有來源
    M2Strict  20 次        ← 有來源
    X1Trail   20 次        ← 有來源
    XAU／黃金／01:00／11:59  0 次
    ATR14      0 次
    冷靜期     0 次
    提取       0 次

呢啲數字係老闆口述、AGY 報告未載。與其靜靜哋把未核實的門檻寫成公開承諾
（比寫錯更危險），不如照登但標記：`verified: false` 會在橫幅上加一個
「待回測確認」小標。等 AGY 補交計算腳本＋資料之後，改一個 JSON 欄就除標，
唔使改代碼。

`caveat` 係另一件事：內容正確但**有個會誤解的細節**。實例——卡面寫
「01:00–11:59 HKT」，但來源 set 檔的 `TradingSession1` 係 **MT4 伺服器時間**
（EET，UTC+2）；broker → HKT 差 6 小時（160 個開市鐘次實測 `Counter{6: 160}`）。
所以橫幅要照登原文，但同時把時區講清楚。

## 檔案位置

`docs/data/alerts.json` 而唔係 `docs/alerts/*.md`（卡面兩個都提過）：
`docs/` 係 GitHub Pages 根目錄，`.json` 一條 `fetch()` 就到手；`.md` 要多一層
parse，而且冇 schema 可驗。同 `docs/home/health.json` 一樣係既有先例。

⚠️ 本模組**唔寫檔**。寫檔由 CLI `--write` 做（見 `main()`），
令測試可以完全唔碰檔案系統。

## #153 方案 B（老闆 12-16 08:54 批；12-22 00:10 催辦）——橫幅收入 sidebar

12-16 live 量度：舊款 body 頂橫幅高 701–743px，佔首屏 78–102%，正文一粒都睇唔到；來源行
喺公開頁露出內部字眼（「卡 #136」「AE for_bt/…set」）；冇更新日期；冇 `expires`。改法：

* `docs/alerts_banner.js` 唔再喺 body 頂插橫幅，改喺 sidebar 加 🔔（未讀 badge），點開先展開
  提示清單（popover）；手機（≤768px，sidebar 收埋）另有一粒固定喺右上角嘅 🔔。
* 新欄 `expires`（ISO 日期，可選）：冇寫就當 `updated + 14 日`；過期唔顯示。
* 新欄 `source_label`（可選）：公開頁只顯示呢個短標籤；內部 `source` 原欄保留做記錄，
  **唔再渲染上公開頁**。
* 每條顯示「更新 MM-DD」。`verified: false` 照公開（老闆 12-16 裁決），照掛「待回測確認」。
* 色全部用宿主 token（`var(--bg-card)`／`var(--text)`…），唔硬編。

本檔嘅 `render_html()`／`render_section()` 係同 JS 同步嘅純函數版（class 名一致），測試用佢
釘住「公開 HTML 唔會出內部 source」同「過期條目唔出」。
"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta
from typing import Dict, Iterable, List, Optional, Sequence

#: 合法 severity —— 對應三種色（紅／黃／藍）
SEVERITIES = ("critical", "warn", "info")

#: 合法頁面組。`all` = 全站每一頁
SCOPES = ("all", "home", "portfolios", "martingale", "ccy_power", "other")

#: 每條提示的必填欄。少一個都算 schema 錯
REQUIRED_FIELDS = ("id", "severity", "scope", "title", "text", "source")

#: #153：`expires` 冇寫就當 `updated` + 呢個日數
DEFAULT_EXPIRY_DAYS = 14

#: `updated` 只接受 ISO `YYYY-MM-DD`
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

#: `id` 用 kebab-case（方便 localStorage 記已讀版本）
_ID_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


def page_group(path: str) -> str:
    """由頁面路徑推頁面組。

    >>> page_group("docs/index.html")
    'home'
    >>> page_group("docs/portfolios/portfolio_P1.html")
    'portfolios'
    >>> page_group("/trade-strategy-analyzer/ccy_power/index.html")
    'ccy_power'
    >>> page_group("docs/reports/foo.html")
    'other'
    """
    p = (path or "").replace("\\", "/").lower()
    # 剝走 GitHub Pages 的專案前綴（同 sidebar.js L54 同一個道理）
    p = p.replace("/trade-strategy-analyzer/", "/")
    if p.endswith("/index.html"):
        p = p[: -len("index.html")]
    if p.startswith("docs/"):
        p = p[len("docs/") :]
    p = p.lstrip("/")

    if p in ("index.html", "", "shell.html"):
        return "home"
    for group in ("portfolios", "martingale", "ccy_power"):
        if p.startswith(group + "/"):
            return group
    return "other"


def validate(alerts: object) -> List[str]:
    """檢查整份 alerts 物件的 schema，回傳**全部**錯誤（唔會中途 raise）。

    空 list = 合格。錯誤字串帶位置（`alerts[2].severity`），方便直接貼返 PR。
    """
    errors: List[str] = []
    if not isinstance(alerts, dict):
        return ["頂層必須係 object，實得 %s" % type(alerts).__name__]

    items = alerts.get("alerts")
    if not isinstance(items, list):
        return ["`alerts` 必須係 array"]

    if not items:
        errors.append("`alerts` 唔可以空空如也（要收工就成個檔刪，唔好留空 array）")

    seen_ids: Dict[str, int] = {}
    for i, item in enumerate(items):
        at = "alerts[%d]" % i
        if not isinstance(item, dict):
            errors.append("%s 必須係 object" % at)
            continue

        for field in REQUIRED_FIELDS:
            value = item.get(field)
            if value is None or (isinstance(value, str) and not value.strip()):
                errors.append("%s.%s 缺失或空白" % (at, field))

        aid = item.get("id")
        if isinstance(aid, str) and aid.strip():
            if not _ID_RE.match(aid):
                errors.append("%s.id `%s` 唔係 kebab-case" % (at, aid))
            if aid in seen_ids:
                errors.append(
                    "%s.id `%s` 同 alerts[%d] 撞名" % (at, aid, seen_ids[aid])
                )
            else:
                seen_ids[aid] = i

        sev = item.get("severity")
        if sev is not None and sev not in SEVERITIES:
            errors.append(
                "%s.severity `%s` 唔合法（要 %s）" % (at, sev, "／".join(SEVERITIES))
            )

        scope = item.get("scope")
        if scope is not None:
            if not isinstance(scope, list) or not scope:
                errors.append("%s.scope 必須係非空 array" % at)
            else:
                for s in scope:
                    if s not in SCOPES:
                        errors.append(
                            "%s.scope `%s` 唔合法（要 %s）"
                            % (at, s, "／".join(SCOPES))
                        )

        for optional_bool in ("verified", "dismissible"):
            value = item.get(optional_bool)
            if value is not None and not isinstance(value, bool):
                errors.append("%s.%s 必須係 boolean" % (at, optional_bool))

        upd = item.get("updated")
        upd_date = None
        if upd is not None:
            if not isinstance(upd, str) or not _DATE_RE.match(upd):
                errors.append("%s.updated `%s` 唔係 YYYY-MM-DD" % (at, upd))
            else:
                try:
                    upd_date = date.fromisoformat(upd)
                except ValueError:
                    errors.append("%s.updated `%s` 唔係真實日期" % (at, upd))

        exp = item.get("expires")
        if exp is not None:
            if not isinstance(exp, str) or not _DATE_RE.match(exp):
                errors.append("%s.expires `%s` 唔係 YYYY-MM-DD" % (at, exp))
            else:
                try:
                    exp_date = date.fromisoformat(exp)
                except ValueError:
                    errors.append("%s.expires `%s` 唔係真實日期" % (at, exp))
                else:
                    if upd_date is not None and exp_date < upd_date:
                        errors.append(
                            "%s.expires `%s` 早過 updated `%s`" % (at, exp, upd)
                        )

        label = item.get("source_label")
        if label is not None and (not isinstance(label, str) or not label.strip()):
            errors.append("%s.source_label 必須係非空字串" % at)

    return errors


def effective_expiry(item: dict) -> Optional[date]:
    """條目嘅有效期末：`expires`，冇寫就 `updated` + 14 日；兩樣都冇就 None（永不過期）。"""
    exp = item.get("expires")
    if isinstance(exp, str) and _DATE_RE.match(exp):
        try:
            return date.fromisoformat(exp)
        except ValueError:
            return None
    upd = item.get("updated")
    if isinstance(upd, str) and _DATE_RE.match(upd):
        try:
            return date.fromisoformat(upd) + timedelta(days=DEFAULT_EXPIRY_DAYS)
        except ValueError:
            return None
    return None


def is_active(item: dict, today: Optional[date] = None) -> bool:
    """未過期就 active。`expires` 嗰日仲會顯示（「有效至」），第二日先落架。"""
    exp = effective_expiry(item)
    if exp is None:
        return True
    return (today or date.today()) <= exp


def active_for_page(alerts: dict, path: str, today: Optional[date] = None) -> List[dict]:
    """`filter_for_page()` 再剔除過期條目——頁面實際會見到嘅清單。"""
    return [it for it in filter_for_page(alerts, path) if is_active(it, today)]


def filter_for_page(alerts: dict, path: str) -> List[dict]:
    """挑出 `path` 這一頁要顯示的條目，保持 JSON 原本次序。

    規則：條目 `scope` 含 `"all"` 或含該頁的頁面組，就顯示。
    `enabled: false` 的條目一律略過（留一條停用記錄好過刪咗再想加返）。
    """
    group = page_group(path)
    out: List[dict] = []
    for item in alerts.get("alerts") or []:
        if not isinstance(item, dict):
            continue
        if item.get("enabled") is False:
            continue
        scope = item.get("scope") or []
        if "all" in scope or group in scope:
            out.append(item)
    return out


def format_updated(item: dict) -> str:
    """「更新 MM-DD」；冇 `updated` 或格式唔啱就空字串（唔亂砌日期）。"""
    upd = item.get("updated")
    if isinstance(upd, str) and _DATE_RE.match(upd):
        return "更新 " + upd[5:]
    return ""


def render_html(items: Sequence[dict], today: Optional[date] = None) -> str:
    """把條目渲染成 HTML 片段（無 inline style，class 由 CSS 提供）。

    全部文字經 HTML 轉義——`text` 之後可能由非代碼 lane 改，唔可以假設安全。
    #153：過期條目唔出；每條帶「更新 MM-DD」；來源只出 `source_label` 短標籤——
    內部 `source`（檔名、卡號、信箱路徑）**永遠唔上公開頁**。
    """
    today = today or date.today()
    blocks = []
    for item in items:
        if not is_active(item, today):
            continue
        sev = item.get("severity") or "info"
        title = _esc(item.get("title") or "")
        text = _esc(item.get("text") or "")
        pieces = ['<div class="tsa-alert-title">%s</div>' % title]
        pieces.append('<div class="tsa-alert-text">%s</div>' % text)

        caveat = item.get("caveat")
        if caveat:
            pieces.append(
                '<div class="tsa-alert-caveat">※ %s</div>' % _esc(caveat)
            )

        if item.get("verified") is False:
            pieces.append(
                '<div class="tsa-alert-unverified">'
                "待回測確認（數字未經獨立核實）</div>"
            )

        meta = []
        stamp = format_updated(item)
        if stamp:
            meta.append('<span class="tsa-alert-updated">%s</span>' % stamp)
        label = item.get("source_label")
        if label:
            meta.append('<span class="tsa-alert-src">來源：%s</span>' % _esc(label))
        if meta:
            pieces.append('<div class="tsa-alert-meta">%s</div>' % "".join(meta))

        blocks.append(
            '<div class="tsa-alert tsa-alert-%s" role="note" data-alert-id="%s">%s</div>'
            % (sev, _esc(item.get("id") or ""), "".join(pieces))
        )

    if not blocks:
        return ""
    return '<div class="tsa-alert-wrap" role="region" aria-label="策略提示">%s</div>' % (
        "".join(blocks)
    )


def render_section(items: Sequence[dict], today: Optional[date] = None) -> str:
    """完整提示面板（sidebar 🔔 點開嗰個）：標題列＋「全部已讀」掣＋條目。"""
    body = render_html(items, today=today)
    if not body:
        return ""
    stamp = (today or date.today()).isoformat()
    return (
        '<div class="tsa-alert-panel" role="dialog" aria-label="策略提示" data-rendered="%s">'
        '<div class="tsa-alert-head">'
        '<span class="tsa-alert-head-title">🔔 策略提示</span>'
        '<button class="tsa-alert-readall" type="button" aria-label="全部標為已讀">全部已讀</button>'
        "</div>%s</div>" % (stamp, body)
    )


def dump(alerts: dict) -> str:
    """序列化成寫檔用字串：UTF-8 中文不轉義、2 空格縮進、結尾一個換行。

    用 `newline="\\n"` 寫出（Windows 上開檔要 `newline="\\n"`，否則 CRLF 會令
    git blob 同 CI 位元組唔一致——見 memory `zcode-verify-before-claiming` ㉞）。
    """
    return json.dumps(alerts, ensure_ascii=False, indent=2) + "\n"


def load(path: str) -> dict:
    """讀 alerts.json。讀唔到／解唔到即 raise，唔靜靜哋回空。"""
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _esc(text: str) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def write_if_changed(path: str, payload: str) -> bool:
    """只有內容真的變了才寫檔。回傳「有冇寫」。

    避免每日重生成時把 mtime 同 blob 都翻新，令 git diff 無故有聲。
    """
    try:
        with open(path, "r", encoding="utf-8", newline="") as fh:
            if fh.read() == payload:
                return False
    except FileNotFoundError:
        pass
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(payload)
    return True


def main(argv: Optional[Iterable[str]] = None) -> int:
    """CLI：`--check` 驗 schema；`--emit` 出 HTML；`--write` 寫回 JSON。

    唔提供預設寫檔行為——寧願多打一個 flag，都好過無聲改檔。
    """
    import argparse
    import sys

    default_path = "docs/data/alerts.json"
    p = argparse.ArgumentParser(description="TSA 提示橫幅 alerts.json 工具")
    p.add_argument("path", nargs="?", default=default_path)
    p.add_argument("--check", action="store_true", help="只驗 schema")
    p.add_argument("--emit", metavar="PAGE", help="出該頁的橫幅 HTML")
    p.add_argument("--all", action="store_true", help="出所有條目（唔篩頁面）")
    args = p.parse_args(list(argv) if argv is not None else None)

    try:
        alerts = load(args.path)
    except FileNotFoundError:
        print("ERROR: 搵唔到 %s" % args.path, file=sys.stderr)
        return 2
    except json.JSONDecodeError as exc:
        print("ERROR: JSON 解唔到 — %s" % exc, file=sys.stderr)
        return 2

    errors = validate(alerts)
    for err in errors:
        print("SCHEMA: %s" % err, file=sys.stderr)

    if args.check:
        print(
            "%s: %d 條提示，%d 個 schema 錯"
            % (args.path, len(alerts.get("alerts") or []), len(errors))
        )
        today = date.today()
        for item in alerts.get("alerts") or []:
            if not isinstance(item, dict):
                continue
            exp = effective_expiry(item)
            state = "永不過期" if exp is None else (
                "有效至 %s" % exp.isoformat() if is_active(item, today) else "已過期 %s" % exp.isoformat()
            )
            print("  %-34s %s" % (item.get("id", "?"), state))
        return 1 if errors else 0

    if args.emit is not None or args.all:
        items = (
            list(alerts.get("alerts") or [])
            if args.all
            else active_for_page(alerts, args.emit)
        )
        print(render_section(items))
        return 1 if errors else 0

    print("%s: %d 條提示，%d 個 schema 錯" % (args.path, len(alerts.get("alerts") or []), len(errors)))
    return 1 if errors else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
