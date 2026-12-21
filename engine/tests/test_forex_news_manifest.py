"""#154 — forex_news.html lists reports from ``forex_reports/manifest.json`` (OC generator contract v1).

老闆 12-16 裁決：每日刪舊報告＋新報告持續上，清單要自動跟到。OC 12-22 01:07 將 generator
契約 v1 落 main（``3bb60a042``：``generated_at``／``base_url``／``retention_days``／``reports[]``），
所以頁面改為 manifest 優先（一次請求，唔再逐個 HEAD）；掃 index.html＋HEAD 只係 manifest 讀唔到時嘅後備。
L21 死鏈閘（``tests/link_check.py``）加「manifest 存在＋零死鏈」。

Tests run the page's real ``<script>`` block in node (stub DOM + fetch) when node is available, plus
always-on static and gate checks.  Lesson from PR #171: string assertions alone are not verification.
"""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "docs" / "forex_news.html"
MANIFEST = ROOT / "docs" / "forex_reports" / "manifest.json"
NODE = shutil.which("node")

LEGACY_INDEX = """<!DOCTYPE html><html><body><script>
const reports = [
  "forex_morning_report_2026-12-21.html",
  "forex_evening_report_2026-12-21.html",
  "forex_evening_report_2026-12-18.html",
  "forex_evening_report_2026-12-01_missing.html",
];
</script></body></html>"""


def _load_link_check():
    spec = importlib.util.spec_from_file_location("link_check", ROOT / "tests" / "link_check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _script_block() -> str:
    s = PAGE.read_text(encoding="utf-8")
    blocks = [b for b in re.findall(r"<script>([\s\S]*?)</script>", s) if "function loadRegistry" in b]
    assert len(blocks) == 1, "exactly one script block must define loadRegistry"
    return blocks[0]


HARNESS = r"""
const fs = require("fs"), vm = require("vm");
const [blockPath, scenario, manifestPath, indexPath] = process.argv.slice(2);
const block = fs.readFileSync(blockPath, "utf8");
const real = { "./forex_reports/manifest.json": fs.readFileSync(manifestPath, "utf8"),
               "./forex_reports/index.html": fs.readFileSync(indexPath, "utf8") };
const log = { fetches: [], syntax: null, errors: [] };
const els = {};
function el(id) {
  return els[id] || (els[id] = { id, style: {}, textContent: "", innerHTML: "", title: "", src: "", dataset: {},
                                 classList: { toggle() {}, add() {}, remove() {} } });
}
const notFound = () => ({ ok: false, status: 404, text: () => Promise.reject(new Error("no body")), json: () => Promise.reject(new Error("no body")) });
const ctx = {
  document: { getElementById: el, querySelectorAll: () => [], addEventListener: (ev) => { log.domReadyHooked = ev; } },
  window: { open() {} },
  fetch: function (url, opts) {
    const u = String(url), method = (opts && opts.method) || "GET";
    log.fetches.push({ url: u, method });
    if (scenario === "bothFail") return Promise.resolve(notFound());
    if (method === "HEAD") return Promise.resolve({ ok: !u.includes("missing") });      // legacy per-file probe
    if (scenario === "manifest404" && u.endsWith("manifest.json")) return Promise.resolve(notFound());
    const body = real[u];
    if (body === undefined) return Promise.resolve(notFound());
    return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(body), json: () => Promise.resolve(JSON.parse(body)) });
  },
};
process.on("unhandledRejection", e => log.errors.push("unhandledRejection " + e));
try { vm.createContext(ctx); vm.runInContext(block, ctx, { filename: "forex_news-script.js" }); }
catch (e) { log.syntax = String((e && e.message) || e); console.log(JSON.stringify(log)); process.exit(2); }
try { ctx.loadRegistry(); } catch (e) { log.errors.push("loadRegistry threw " + e); }
setImmediate(() => {
  log.reports = JSON.parse(vm.runInContext("JSON.stringify(REPORTS.map(r => r.file))", ctx));
  log.count = el("reportCount").textContent;
  log.countTitle = el("reportCount").title;
  log.frameSrc = el("viewerFrame").src;
  log.firstItem = (el("reportItems").innerHTML.match(/data-file="([^"]+)"/) || [])[1] || null;
  log.listError = /載入失敗/.test(el("reportItems").innerHTML) ? el("reportItems").innerHTML.replace(/<[^>]+>/g, "").trim().slice(0, 80) : null;
  console.log(JSON.stringify(log));
});
"""


def _run(scenario: str, manifest_text: str | None = None) -> dict:
    with tempfile.TemporaryDirectory() as d:
        paths = {}
        for name, text in (("block.js", _script_block()), ("harness.js", HARNESS), ("index.html", LEGACY_INDEX),
                           ("manifest.json", MANIFEST.read_text(encoding="utf-8") if manifest_text is None else manifest_text)):
            paths[name] = str(Path(d) / name)
            Path(paths[name]).write_text(text, encoding="utf-8", newline="\n")
        p = subprocess.run([NODE, paths["harness.js"], paths["block.js"], scenario, paths["manifest.json"], paths["index.html"]],
                           capture_output=True, text=True, encoding="utf-8", timeout=60)
    if p.returncode != 0:
        raise AssertionError("node harness failed (rc=%d):\n%s\n%s" % (p.returncode, p.stdout, p.stderr))
    return json.loads(p.stdout.strip())


FRESH_RANK = {"evening": 1, "morning": 2, "morning_b": 3, "4h": 4, "daily": 5}   # the page's TYPE_META freshRank


def _expected_order(manifest: dict) -> list:
    """What the page should list: newest date first, same date evening before morning (freshRank)."""
    by_date = {}
    for r in manifest["reports"]:
        if re.fullmatch(r"[A-Za-z0-9._-]+\.html", r["file"]):
            by_date.setdefault(r["date"], []).append(r)
    out = []
    for date in sorted(by_date, reverse=True):
        out += [r["file"] for r in sorted(by_date[date], key=lambda r: FRESH_RANK.get(r["kind"], 9))]
    return out


class TestForexNewsPage(unittest.TestCase):
    """Always-on checks (no node)."""

    def test_page_reads_the_manifest_first_and_keeps_the_legacy_fallback(self):
        s = PAGE.read_text(encoding="utf-8")
        self.assertIn("REPORTS_DIR + 'manifest.json'", s)
        self.assertIn("function loadManifest()", s)
        self.assertIn(".catch(() => loadLegacyRegistry())", s)
        self.assertIn("function loadLegacyRegistry()", s)
        self.assertTrue(MANIFEST.is_file(), "generator contract v1: docs/forex_reports/manifest.json must exist")

    def test_l21_gate_real_manifest_is_clean(self):
        lc = _load_link_check()
        self.assertEqual(lc.check_forex_manifest(), [])

    def test_l21_gate_manifest_cases(self):
        lc = _load_link_check()
        with tempfile.TemporaryDirectory() as d:
            docs = Path(d)
            fr = docs / "forex_reports"
            fr.mkdir()
            self.assertIn("MISSING", lc.check_forex_manifest(docs)[0])
            mp = fr / "manifest.json"
            mp.write_text("{not json", encoding="utf-8")
            self.assertIn("INVALID", lc.check_forex_manifest(docs)[0])
            mp.write_text(json.dumps({"reports": []}), encoding="utf-8")
            self.assertIn("EMPTY", lc.check_forex_manifest(docs)[0])
            mp.write_text(json.dumps({"reports": [{"file": "a.html"}, {"file": "../x.html"}, {"file": "b.txt"}]}), encoding="utf-8")
            bad = lc.check_forex_manifest(docs)
            self.assertEqual(len(bad), 3, bad)
            self.assertTrue(any("DEAD LINK: a.html" in b for b in bad), bad)
            self.assertTrue(sum("BAD ENTRY" in b for b in bad) == 2, bad)
            (fr / "a.html").write_text("<html></html>", encoding="utf-8")
            mp.write_text(json.dumps({"reports": [{"file": "a.html"}], "base_url": "https://example.invalid/x"}), encoding="utf-8")
            self.assertEqual(lc.check_forex_manifest(docs), [])


@unittest.skipIf(NODE is None, "node 唔在 PATH")
class TestForexNewsPageRunsInNode(unittest.TestCase):
    def test_script_block_parses(self):
        with tempfile.TemporaryDirectory() as d:
            p = str(Path(d) / "block.js")
            Path(p).write_text(_script_block(), encoding="utf-8", newline="\n")
            r = subprocess.run([NODE, "--check", p], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_manifest_path_one_request_no_head_and_newest_first(self):
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        out = _run("ok")
        self.assertIsNone(out["syntax"], out)
        self.assertEqual(out["errors"], [], out)
        self.assertEqual(out["fetches"], [{"url": "./forex_reports/manifest.json", "method": "GET"}], out)
        expected = _expected_order(manifest)
        self.assertEqual(out["reports"], expected)
        # rendered list keeps the page's own within-day order (morning, then evening) — first date group = newest
        self.assertIn(max(r["date"] for r in manifest["reports"]), out["firstItem"])
        # the auto-loaded viewer takes REPORTS[0] = newest report overall
        self.assertEqual(out["frameSrc"], "./forex_reports/" + expected[0])
        self.assertEqual(out["count"], "%d 份報告" % len(expected))
        self.assertIn(manifest["generated_at"], out["countTitle"])

    def test_first_item_is_the_latest_evening_report(self):
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        out = _run("ok")
        self.assertTrue(out["reports"][0].startswith("forex_evening_report_"), out["reports"][:3])
        newest = max(r["date"] for r in manifest["reports"])
        self.assertIn(newest, out["reports"][0])

    def test_manifest_with_junk_entries_is_filtered(self):
        m = {"generated_at": "2026-12-22T01:07:38+08:00", "reports": [
            {"file": "sub/dir/forex_evening_report_2026-12-21.html", "date": "2026-12-21", "kind": "evening"},
            {"file": "forex_evening_report_2026-12-21.html", "date": "2026-12-21", "kind": "evening"},
            {"file": "../etc/passwd", "date": "2026-12-21", "kind": "evening"},
            {"file": "README.md", "date": "2026-12-21", "kind": "evening"},
            {"file": "forex_morning_report_2026-12-21.html", "date": "2026-12-21", "kind": "morning"},
            {"file": "unknown_format.html", "date": "2026-12-21", "kind": "morning"},
        ]}
        out = _run("ok", json.dumps(m))
        self.assertEqual(out["reports"], ["forex_evening_report_2026-12-21.html", "forex_morning_report_2026-12-21.html"], out)

    def test_falls_back_to_index_scrape_when_manifest_is_missing(self):
        out = _run("manifest404")
        urls = [(f["url"], f["method"]) for f in out["fetches"]]
        self.assertIn(("./forex_reports/index.html", "GET"), urls)
        self.assertIn(("./forex_reports/forex_evening_report_2026-12-21.html", "HEAD"), urls)
        self.assertEqual(out["reports"], ["forex_evening_report_2026-12-21.html", "forex_morning_report_2026-12-21.html",
                                          "forex_evening_report_2026-12-18.html"], out)
        self.assertEqual(out["frameSrc"], "./forex_reports/forex_evening_report_2026-12-21.html")
        self.assertEqual(out["countTitle"], "")
        self.assertEqual(out["errors"], [], out)

    def test_shows_a_clear_error_when_both_sources_fail(self):
        out = _run("bothFail")
        self.assertIsNotNone(out["listError"], out)
        self.assertIn("載入失敗", out["listError"])
        self.assertEqual(out["errors"], [], out)


if __name__ == "__main__":
    unittest.main()
