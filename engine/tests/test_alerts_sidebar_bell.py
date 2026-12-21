"""#153 方案 B——策略提示收入 sidebar 🔔：`docs/alerts_banner.js` 真行測試（node）＋常開契約。

老闆 12-16 08:54 批方案 B（橫幅收入 sidebar，點開展開）；12-22 00:10 催辦。舊版係 body 頂一個
700 幾像素高嘅橫幅，佔首屏 78–102%。新版：桌面 sidebar 導覽列最頂一粒 🔔＋未讀 badge，手機右上角
一粒固定 🔔，點開先展開 fixed 面板（唔入 normal flow ⇒ 正文零遮擋）。

* 常開（唔使 node）：腳本唔再砌 body 頂橫幅、CSS 只用 token（冇硬編色）、`expires`／`source_label`
  契約同 Python 側一致、密碼頁／iframe 仍然跳過。
* node：用 `vm` 真行成份 `alerts_banner.js`，經 `window.TSA_ALERTS_CORE` 校純函數，同
  `engine/alerts_banner.py` 逐個案對拍（page_group／有效期／pick）。
* DOM 層嘅「首屏零遮擋、鈴鐺 ≤48px」用真瀏覽器量度，見 PR 留言嘅 IAB 實測表。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from datetime import date
from pathlib import Path

from engine import alerts_banner as ab

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "docs" / "alerts_banner.js"
NODE = shutil.which("node")
SRC = JS.read_text(encoding="utf-8")

HARNESS = r"""
const fs = require("fs"), vm = require("vm");
const [file, specPath] = process.argv.slice(2);
const src = fs.readFileSync(file, "utf8");
const S = JSON.parse(fs.readFileSync(specPath, "utf8"));
const ctx = {
  location: { pathname: S.pathname },
  localStorage: { _d: S.ls || {}, getItem(k) { return k in this._d ? this._d[k] : null; }, setItem(k, v) { this._d[k] = String(v); } },
  fetch: undefined,                      // CORE assigned, then the IIFE returns before any DOM work
  document: { body: { classList: { contains: () => false } } },
};
ctx.window = ctx; ctx.top = ctx;
vm.createContext(ctx);
const log = { syntax: null, results: [] };
try { vm.runInContext(src, ctx, { filename: "alerts_banner.js" }); }
catch (e) { log.syntax = String((e && e.message) || e); console.log(JSON.stringify(log)); process.exit(2); }
for (const expr of S.exprs) {
  try { log.results.push(JSON.parse(JSON.stringify(vm.runInContext(expr, ctx)))); }
  catch (e) { log.results.push("ERR " + String(e && e.message || e)); }
}
console.log(JSON.stringify(log));
"""


def _run(spec: dict) -> list:
    with tempfile.TemporaryDirectory() as d:
        sp = str(Path(d) / "spec.json")
        Path(sp).write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8", newline="\n")
        hp = str(Path(d) / "harness.js")
        Path(hp).write_text(HARNESS, encoding="utf-8", newline="\n")
        p = subprocess.run([NODE, hp, str(JS), sp], capture_output=True, text=True, encoding="utf-8", timeout=60)
    if p.returncode != 0:
        raise AssertionError("node harness failed (rc=%d):\n%s\n%s" % (p.returncode, p.stdout, p.stderr))
    out = json.loads(p.stdout.strip())
    if out["syntax"]:
        raise AssertionError("alerts_banner.js syntax error: " + out["syntax"])
    return out["results"]


def _payload(*items):
    return {"schema_version": 1, "updated": "2026-12-13", "alerts": list(items)}


def _item(**over):
    base = {"id": "demo-item", "severity": "info", "scope": ["all"], "title": "示範標題",
            "text": "示範內容", "source": "內部記錄", "updated": "2026-12-13"}
    base.update(over)
    return base


class TestAlertsSidebarBellContract(unittest.TestCase):
    """Always-on contract checks on the script text and the data file."""

    def test_no_body_top_banner_any_more(self):
        self.assertNotIn("tsa-alert-banner", SRC)
        self.assertNotIn("document.body.insertBefore(wrap, document.body.firstChild)", SRC)
        self.assertIn("function mount(items, payload)", SRC)
        self.assertIn("links.insertBefore(bell, links.firstChild)", SRC)        # inside the sidebar nav list
        self.assertIn("'tsa-alert-bell tsa-alert-bell-mobile'", SRC)           # mobile: fixed top-right bell
        self.assertIn("panel.hidden = !open", SRC)                             # closed until the bell is clicked

    TOKENS_BLOCK = re.compile(r"var TOKENS = \{.*?\};", re.S)

    @staticmethod
    def _dark_tokens() -> dict:
        css = (ROOT / "docs" / "tsa_tokens.css").read_text(encoding="utf-8")
        root = re.search(r":root[^{]*\{([^}]*)\}", css).group(1)      # ":root, [data-theme=\"dark\"] { … }"
        return {k: v.strip() for k, v in re.findall(r"(--[a-z0-9-]+)\s*:\s*([^;]+);", root)}

    def test_colours_come_from_host_tokens_only(self):
        body = self.TOKENS_BLOCK.sub("", SRC)          # the fallback table is the one place hex is allowed
        self.assertTrue(re.search(r"[:=]\s*#[0-9a-fA-F]{3,8}\b", body) is None, "no hard-coded hex colours outside the fallback table")
        self.assertTrue("host ? 'var(--' + name + ')' : TOKENS[name]" in SRC, "no var(--x) at all when the page defines no tokens")
        for name in ("bg-card", "text", "text2", "border", "primary", "red", "yellow", "accent", "bg-hover", "bg"):
            self.assertTrue("v('%s')" % name in SRC, "token --%s must be used through v()" % name)
        for tok in ("--sidebar-text", "--sidebar-hover-bg", "--sidebar-bg", "--sidebar-border", "--sidebar-logo-text"):
            self.assertTrue(("var(%s)" % tok) in SRC, "sidebar token %s must be used" % tok)

    def test_fallback_table_equals_the_dark_token_values(self):
        """144 頁冇載 tsa_tokens.css ⇒ 面板用後備色；後備值要同 token 深色值逐個相同，唔可以自己一套。"""
        table = self.TOKENS_BLOCK.search(SRC).group(0)
        pairs = dict(re.findall(r"'?([a-z0-9-]+)'?\s*:\s*'(#[0-9A-Fa-f]{6})'", table))
        self.assertEqual(len(pairs), 10, sorted(pairs))
        dark = self._dark_tokens()
        for name, value in pairs.items():
            self.assertEqual(value.upper(), dark["--" + name].upper(), name)

    def test_public_items_show_update_date_and_short_label_only(self):
        self.assertIn("'<span class=\"tsa-alert-updated\">更新 '", SRC)
        self.assertIn("esc(sourceLabel(it))", SRC)
        self.assertNotIn("esc(it.source)", SRC)                                # internal source never rendered
        self.assertIn("待回測確認（數字未經獨立核實）", SRC)                      # verified:false stays public

    def test_password_page_and_iframe_still_skipped(self):
        self.assertIn("classList.contains('staticrypt-body')) return;", SRC)
        self.assertIn("window !== window.top || window.TSA_SHELL_HOST) return;", SRC)

    def test_mobile_breakpoint_matches_sidebar_css(self):
        css = (ROOT / "docs" / "sidebar.css").read_text(encoding="utf-8")
        m = re.search(r"@media\s*\(\s*max-width\s*:\s*(\d+)px\s*\)", css)
        self.assertIsNotNone(m, "sidebar.css mobile breakpoint not found")
        self.assertIn("var MOBILE_MAX = %s;" % m.group(1), SRC)
        self.assertIn("@media (max-width:%spx){.tsa-alert-bell-mobile{display:flex}}" % m.group(1), SRC)

    def test_exposed_core_names(self):
        for name in ("pageGroup", "pick", "isActive", "effectiveExpiry", "addDays", "todayIso", "sourceLabel"):
            self.assertRegex(SRC, r"%s:\s*%s" % (name, name))


@unittest.skipIf(NODE is None, "node 唔在 PATH")
class TestAlertsSidebarBellCore(unittest.TestCase):
    """Run the real script in node and compare with the Python side."""

    def _exprs(self, exprs, pathname="/trade-strategy-analyzer/forex_news.html", ls=None):
        return _run({"pathname": pathname, "ls": ls or {}, "exprs": exprs})

    def test_script_parses(self):
        self.assertEqual(self._exprs(["1 + 1"]), [2])

    def test_effective_expiry_and_inclusive_expiry_day(self):
        got = self._exprs([
            "TSA_ALERTS_CORE.effectiveExpiry({updated: '2026-12-13'})",
            "TSA_ALERTS_CORE.effectiveExpiry({updated: '2026-12-13', expires: '2027-01-31'})",
            "TSA_ALERTS_CORE.effectiveExpiry({})",
            "TSA_ALERTS_CORE.isActive({updated: '2026-12-13'}, '2026-12-27')",
            "TSA_ALERTS_CORE.isActive({updated: '2026-12-13'}, '2026-12-28')",
            "TSA_ALERTS_CORE.addDays('2026-01-20', 14)",
            "TSA_ALERTS_CORE.addDays('2024-02-20', 14)",       # leap-year rollover
            "TSA_ALERTS_CORE.addDays('bad', 14)",
        ])
        self.assertEqual(got, ["2026-12-27", "2027-01-31", "", True, False, "2026-02-03", "2024-03-05", ""])

    def test_expiry_agrees_with_python(self):
        for item in (_item(), _item(expires="2027-01-31"), _item(updated=""), _item(updated="2026-12-31")):
            py = ab.effective_expiry(item)
            py = py.isoformat() if py else ""
            js = self._exprs(["TSA_ALERTS_CORE.effectiveExpiry(%s)" % json.dumps(item)])[0]
            self.assertEqual(js, py, item)

    def test_pick_filters_scope_enabled_dismissed_expired(self):
        payload = _payload(
            _item(id="live"),
            _item(id="off", enabled=False),
            _item(id="dismissed"),                     # dismissed via localStorage stamp below
            _item(id="expired", updated="2026-01-01"),
            _item(id="scoped", scope=["martingale"]),
            _item(id="kept-explicit", updated="2026-01-01", expires="2099-01-01"),
        )
        ls = {"tsa_alert_dismissed_dismissed": "2026-12-13"}      # same stamp as the item's `updated`
        got = self._exprs(["TSA_ALERTS_CORE.pick(%s, '2026-12-20').map(function (x) { return x.id; })" % json.dumps(payload, ensure_ascii=False)], ls=ls)
        self.assertEqual(got, [["live", "kept-explicit"]])
        # stale dismissal stamp (content updated since) does not hide
        got2 = self._exprs(["TSA_ALERTS_CORE.pick(%s, '2026-12-20').map(function (x) { return x.id; })" % json.dumps(_payload(_item(id="dismissed", updated="2026-12-20")), ensure_ascii=False)], ls=ls)
        self.assertEqual(got2, [["dismissed"]])

    def test_pick_agrees_with_python_active_for_page(self):
        alerts = json.loads((ROOT / "docs" / "data" / "alerts.json").read_text(encoding="utf-8"))
        for today in ("2026-12-20", "2026-12-27", "2026-12-28"):
            for path in ("docs/index.html", "docs/portfolios/p.html", "docs/forex_news.html"):
                py = [a["id"] for a in ab.active_for_page(alerts, path, date.fromisoformat(today))]
                pathname = "/trade-strategy-analyzer/" + path[len("docs/"):]
                js = self._exprs(["TSA_ALERTS_CORE.pick(%s, '%s').map(function (x) { return x.id; })" % (json.dumps(alerts, ensure_ascii=False), today)], pathname=pathname)[0]
                self.assertEqual(js, py, (path, today))

    def test_page_group_parity_with_python(self):
        paths = ["index.html", "shell.html", "portfolios/p.html", "martingale/x.html", "ccy_power/index.html",
                 "signal_ranking.html", "forex_news.html", "zigzag/index.html", "bt/index.html", "admin/reports/x.html"]
        exprs = ["TSA_ALERTS_CORE.pageGroup()"] * len(paths)
        js = [_run({"pathname": "/trade-strategy-analyzer/" + p, "ls": {}, "exprs": exprs[:1]})[0] for p in paths]
        py = [ab.page_group("docs/" + p) for p in paths]
        self.assertEqual(js, py)

    def test_source_label_and_today(self):
        got = self._exprs([
            "TSA_ALERTS_CORE.sourceLabel({source_label: '  BT 參數檔 '})",
            "TSA_ALERTS_CORE.sourceLabel({source: 'AE for_bt/x.set'})",
            "TSA_ALERTS_CORE.todayIso(new Date(2026, 11, 22, 9, 5))",
        ])
        self.assertEqual(got, ["BT 參數檔", "", "2026-12-22"])


if __name__ == "__main__":
    unittest.main()
