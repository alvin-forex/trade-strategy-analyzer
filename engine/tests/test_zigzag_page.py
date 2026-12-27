"""#104 ZigZag 波段日報——固定設計頁 ``docs/zigzag/index.html`` 嘅契約同行為（node 真行頁面腳本）。

點解有呢個檔：PR #172 原本由日報生成器每日重寫 index.html（舊 token 版面），主線 Batch 3（PR #179）
將同一頁重新設計過 ⇒ 整頁衝突；而且生成器日日覆寫會冲走任何設計系統改版。而家改做：
頁面係固定嘅設計系統頁，自己 ``fetch('reports_index.json')`` 指去最新一期 JSON 再畫表；跑批只寫 JSON。

* 常開（唔使 node）：頁面用設計 token、冇硬編色、冇內嵌數據列、相對連結全部真係存在、
  reports_index.json 每一期都係真檔。
* node：用 ``vm`` 真行成份頁面腳本，經 ``window.ZZ_PAGE`` 校純函數（列 HTML／KPI／過期日數／篩選），
  同真實日報 JSON 對拍。DOM 插入位同真瀏覽器量度見 PR #172 留言。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
PAGE = DOCS / "zigzag" / "index.html"
INDEX = DOCS / "zigzag" / "reports_index.json"
NODE = shutil.which("node")
SRC = PAGE.read_text(encoding="utf-8")
SCRIPT = re.search(r"<script>([\s\S]*?)</script>", SRC).group(1)


def _latest_report() -> dict:
    hist = json.loads(INDEX.read_text(encoding="utf-8"))
    latest = next(h for h in hist if not h.get("first_version"))
    return json.loads((INDEX.parent / latest["file"]).read_text(encoding="utf-8"))


HARNESS = r"""
const fs = require("fs"), vm = require("vm");
const [blockPath, reportPath, specPath] = process.argv.slice(2);
const block = fs.readFileSync(blockPath, "utf8");
const report = JSON.parse(fs.readFileSync(reportPath, "utf8"));
const S = JSON.parse(fs.readFileSync(specPath, "utf8"));
const log = { syntax: null, results: [] };
function el(id) {
  return { id, style: {}, innerHTML: "", textContent: "", title: "", href: "", checked: false, value: "",
           tHead: { rows: [{ getBoundingClientRect: () => ({ height: 0 }) }] },
           addEventListener() {}, classList: { toggle() {} } };
}
const ctx = {
  document: { title: "", getElementById: el, querySelectorAll: () => [] },
  window: { addEventListener() {} },
  fetch: () => Promise.resolve({ ok: false, status: 404, json: () => Promise.reject(new Error("no body")) }),
};
ctx.window.document = ctx.document; ctx.window.window = ctx.window;
vm.createContext(ctx);
try { vm.runInContext(block, ctx, { filename: "zigzag-index-script.js" }); }
catch (e) { log.syntax = String((e && e.message) || e); console.log(JSON.stringify(log)); process.exit(2); }
ctx.ZZ_PAGE = ctx.window.ZZ_PAGE;                      // the page exposes its core on window
setImmediate(() => {                                   // let the (failing) bootstrap fetch settle first
  for (const expr of S.exprs) {
    try { log.results.push(JSON.parse(JSON.stringify(vm.runInContext(expr, ctx)))); }
    catch (e) { log.results.push("ERR " + String((e && e.message) || e)); }
  }
  console.log(JSON.stringify(log));
});
"""


def _run(exprs: list, report: dict | None = None) -> list:
    report = report if report is not None else _latest_report()
    with tempfile.TemporaryDirectory() as d:
        paths = {}
        for name, text in (("block.js", SCRIPT), ("harness.js", HARNESS),
                           ("report.json", json.dumps(report, ensure_ascii=False)),
                           ("spec.json", json.dumps({"exprs": exprs}, ensure_ascii=False))):
            paths[name] = str(Path(d) / name)
            Path(paths[name]).write_text(text, encoding="utf-8", newline="\n")
        p = subprocess.run([NODE, paths["harness.js"], paths["block.js"], paths["report.json"], paths["spec.json"]],
                           capture_output=True, text=True, encoding="utf-8", timeout=60)
    if p.returncode != 0:
        raise AssertionError("node harness failed (rc=%d):\n%s\n%s" % (p.returncode, p.stdout, p.stderr))
    out = json.loads(p.stdout.strip())
    if out["syntax"]:
        raise AssertionError("zigzag page script syntax error: " + out["syntax"])
    return out["results"]


def _tds(html: str) -> list:
    return re.findall(r"<td[^>]*>.*?</td>", html)


class TestZigZagPageContract(unittest.TestCase):
    """Always-on checks on the page text and the data folder."""

    def test_design_system_shell_with_sidebar(self):
        for needle in ('href="../sidebar.css"', 'href="../tsa_tokens.css"', 'href="../tsa-theme.css"',
                       '<script src="../sidebar.js"></script>', 'class="page tsa-page"', 'tsa-kpi-strip'):
            self.assertIn(needle, SRC, needle)

    def test_page_loads_data_and_embeds_no_report_rows(self):
        self.assertIn("fetchJson('reports_index.json')", SRC)
        body = re.search(r'<tbody id="zzMainBody">(.*?)</tbody>', SRC, re.S).group(1)
        self.assertNotIn("data-sym=", body, "rows come from the JSON, not baked into the page")
        self.assertNotIn("data-sym=", re.search(r'<tbody id="zzD1Body">(.*?)</tbody>', SRC, re.S).group(1))
        self.assertIn("zigzag_report_", SRC)                      # only as links to real files

    def test_every_relative_link_exists_in_the_repo(self):
        markup = re.sub(r"<script>[\s\S]*?</script>", "", SRC)       # JS builds some hrefs at run time
        refs = set(re.findall(r'(?:href|src)="([^"#]+)"', markup))
        self.assertTrue(refs)
        for ref in refs:
            if re.match(r"^[a-z]+:", ref):
                continue
            self.assertTrue((PAGE.parent / ref).resolve().exists(), ref)

    def test_every_listed_issue_is_a_real_file_and_newest_first(self):
        hist = json.loads(INDEX.read_text(encoding="utf-8"))
        self.assertEqual(hist[0], {"date": "2026-12-04", "first_version": True})
        dates = [h["date"] for h in hist[1:]]
        self.assertEqual(dates, sorted(dates, reverse=True))
        for h in hist[1:]:
            self.assertTrue((INDEX.parent / h["file"]).is_file(), h["file"])

    def test_colours_come_from_design_tokens_only(self):
        self.assertIsNone(re.search(r"[:=]\s*#[0-9a-fA-F]{3,8}\b", SRC), "no hard-coded colours")   # "#104" is an issue number
        defined = set(re.findall(r"(--[a-z0-9-]+)\s*:", (DOCS / "tsa-theme.css").read_text(encoding="utf-8")))
        defined |= set(re.findall(r"(--[a-z0-9-]+)\s*:", (DOCS / "tsa_tokens.css").read_text(encoding="utf-8")))
        for tok in set(re.findall(r"var\((--[a-z0-9-]+)\)", SRC)):
            self.assertIn(tok, defined, "undefined design token " + tok)
        self.assertTrue(all(t.startswith("--tsa-") for t in re.findall(r"var\((--[a-z0-9-]+)\)", SRC)),
                        "the page is on the new --tsa-* token set")

    def test_mobile_breakpoint_matches_sidebar_css(self):
        css = (DOCS / "sidebar.css").read_text(encoding="utf-8")
        m = re.search(r"@media\s*\(\s*max-width\s*:\s*(\d+)px\s*\)", css)
        self.assertIsNotNone(m)
        self.assertIn("@media(max-width:%spx)" % m.group(1), SRC)

    def test_exposed_core_names(self):
        for name in ("esc", "pct", "pips", "dataAgeDays", "tfCells", "mainRow", "d1Row", "kpiValues",
                     "matchRow", "applyZzFilter", "render", "loadReport"):
            self.assertRegex(SCRIPT, r"\b%s:\s*%s\b" % (name, name))


@unittest.skipIf(NODE is None, "node 唔在 PATH")
class TestZigZagPageRunsInNode(unittest.TestCase):
    """Run the real page script in node against the committed report."""

    def test_script_parses_and_bootstrap_failure_is_reported_not_thrown(self):
        self.assertEqual(_run(["1 + 1"]), [2])

    def test_rows_match_the_real_report(self):
        rep = _latest_report()
        syms = rep["symbols"]
        exprs = ["ZZ_PAGE.mainRow(%s, %s)" % (json.dumps(s), json.dumps(syms[s], ensure_ascii=False)) for s in syms]
        rows = _run(exprs, rep)
        self.assertEqual(len(rows), len(syms))
        self.assertEqual([re.search(r'data-sym="([^"]+)"', r).group(1) for r in rows], list(syms))
        for r in rows:
            self.assertEqual(len(_tds(r)), 19, r[:80])                # symbol + 3 TF x 6 cells
            self.assertNotRegex(r, r"undefined|NaN|null")
            self.assertEqual(r.count("<tr"), 1)
        xau = [r for r in rows if 'data-grp="XAU"' in r]
        self.assertEqual(len(xau), sum(1 for s in syms if s.startswith("XAU")))
        d1s = _run(["ZZ_PAGE.d1Row(%s, %s)" % (json.dumps(s), json.dumps(syms[s], ensure_ascii=False)) for s in syms], rep)
        self.assertEqual(len(d1s), len(syms))
        for r in d1s:
            self.assertEqual(len(_tds(r)), 10, r[:80])                # matches the 10-column D1 header exactly
            self.assertNotRegex(r, r"undefined|NaN|null")

    def test_stale_zero_band_and_error_cells_are_labelled_honestly(self):
        got = _run([
            "ZZ_PAGE.mainRow('AAAUSD', {status: 'ERR', reason: 'no <history>'})",
            "ZZ_PAGE.mainRow('AAAUSD', {M1: {bars: 10, bands: 0, stale: true, last: '2026-12-19T22:00'}, H1: {bars: 500, bands: 3, up: 2, down: 1, avg_amp_pct: 0.5, max_amp_pips: 12.34, last_dir: 'down'}, H4: {bars: 700, bands: 5, up: 3, down: 2, avg_amp_pct: 1.5, max_amp_pips: 40, last_dir: 'up', last_confirmed: {bars_ago: 20}}})",
            "ZZ_PAGE.d1Row('AAAUSD', {D1: null})",
        ])
        err, row, d1 = got
        self.assertIn('colspan="18"', err)
        self.assertIn("no &lt;history&gt;", err)                       # never injects raw text
        self.assertIn('data-stale="1" data-h4ok="1"', row)
        self.assertIn("class=\"stale\" title=\"最後 bar 2026-12-19T22:00（未同步到最新，屬舊料）\"", row)
        self.assertIn("0（0/0）", row)
        self.assertIn("12.3", row)                                     # pips printed with one decimal
        self.assertIn('<span class="dir-dn">↓</span>', row)
        self.assertIn(">20</td>", row)                                 # confirmed pivot bars ago
        self.assertEqual(len(_tds(d1)), 10)
        self.assertIn("N/A", d1)

    def test_kpis_agree_with_a_python_recount(self):
        rep = _latest_report()
        syms = rep["symbols"]
        k = _run(["ZZ_PAGE.kpiValues(%s)" % json.dumps(rep, ensure_ascii=False)], rep)[0]
        h4 = sum(1 for r in syms.values() if r.get("H4", {}).get("bands", 0) > 0)
        bands = sum(r.get(tf, {}).get("bands", 0) for r in syms.values() for tf in ("M1", "H1", "H4"))
        s = rep["summary"]
        self.assertEqual(k, {"cut": rep["data_cut"][11:16], "sync": "%d / %d" % (s["cells"] - s["stale_cells"], s["cells"]),
                             "h4": "%d / %d" % (h4, s["symbols"]), "bands": str(bands)})

    def test_data_age_days_and_stale_warning_threshold(self):
        got = _run([
            "ZZ_PAGE.dataAgeDays({data_cut: '2026-12-21T18:00'}, Date.UTC(2026, 11, 23, 12))",   # 1d18h -> 1
            "ZZ_PAGE.dataAgeDays({data_cut: '2026-12-21T18:00'}, Date.UTC(2026, 11, 26, 17))",   # 4d23h -> 4
            "ZZ_PAGE.dataAgeDays({data_cut: '2026-12-21T18:00'}, Date.UTC(2026, 11, 26, 19))",   # 5d1h  -> 5
            "ZZ_PAGE.dataAgeDays({data_cut: 'bad'}, 0)",
            "ZZ_PAGE.STALE_WARN_DAYS",
        ])
        self.assertEqual(got, [1, 4, 5, None, 4])

    def test_filters_group_stale_h4_and_search(self):
        row = "({ getAttribute: function (k) { return ({ 'data-grp': 'XAU', 'data-sym': 'XAUJPY', 'data-stale': '1', 'data-h4ok': '0' })[k]; } })"
        got = _run([
            "(function () { var st = ZZ_PAGE.state, was = JSON.stringify(st), out = [];"
            "  function run() { return ZZ_PAGE.matchRow(%s, st.q.trim().toUpperCase()); }"
            "  st.grp = 'ALL'; st.onlyStale = false; st.onlyH4 = false; st.q = ''; out.push(run());"
            "  st.grp = 'FX'; out.push(run());"
            "  st.grp = 'XAU'; st.q = 'jpy'; out.push(run());"
            "  st.q = 'zzz'; out.push(run());"
            "  st.q = ''; st.onlyH4 = true; out.push(run());"
            "  st.onlyH4 = false; st.onlyStale = true; out.push(run());"
            "  var back = JSON.parse(was); st.grp = back.grp; st.onlyStale = back.onlyStale; st.onlyH4 = back.onlyH4; st.q = back.q;"
            "  return { out: out, restored: JSON.stringify(st) === was }; })()" % row,
        ])[0]
        self.assertEqual(got, {"out": [True, False, True, False, False, True], "restored": True})


if __name__ == "__main__":
    unittest.main()
