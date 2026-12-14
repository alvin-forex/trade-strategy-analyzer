"""`docs/ccy_power/index.html` 摘要／時戳／stale 標記測試（2026-12-15，CCY 六步 第二步）。

背景（卡 #18 發現 3、4）：
  * 舊 `updateSummary(data)` 讀 `data.D1`（2026-06-12 起未更新嘅死數），
    令首頁「Strongest / Weakest / Spread」三格同新鮮 H4 完全反轉。
  * 舊 `updateTimestamps(ts)` 寫入 `d1-ts` / `h4-ts` / `h1-ts` 三個
    **唔存在**嘅 element id ⇒ 每 TF 時戳永遠寫唔到畫面，用戶睇唔到 D1 過期。
  * `_ensureMultiTF` 用 D1 補空 H4/H1 但唔標 stale。

改法：摘要改揀新鮮 TF（H4→H1→D1，跳過 `stale:true`）；加 `summary-source`
+ `tf-status-bar` 顯示每 TF 源時戳同 STALE；HTML 唔落 `stale` 時照揀 H4。

測試分兩層：
  1. 靜態斷言（唔使 node）：HTML 有無新 element、舊 id 清走、函式有冇改。
  2. node 行為測試（有 node 先跑，冇就 skip）：抽 `<script>` 出嚟喺 vm 行，
     驗摘要真係用 H4、chips 有 STALE、fallback 會標 stale。
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PAGE = os.path.join(REPO_ROOT, "docs", "ccy_power", "index.html")


def _html():
    with open(PAGE, "r", encoding="utf-8") as fh:
        return fh.read()


def _js_block():
    html = _html()
    for block in re.findall(r"<script>(.*?)</script>", html, flags=re.DOTALL):
        if "updateSummary" in block:
            return block
    return ""


class StaticPageTests(unittest.TestCase):
    def test_new_marker_elements_exist(self):
        html = _html()
        self.assertIn('id="summary-source"', html)
        self.assertIn('id="tf-status-bar"', html)

    def test_dead_timestamp_ids_are_gone(self):
        """舊 `d1-ts`/`h4-ts`/`h1-ts` 三個 id 根本唔喺 HTML，寫佢係靜默失敗。"""
        js = _js_block()
        for dead in ("'d1-ts'", '"d1-ts"', "'h4-ts'", "'h1-ts'"):
            self.assertNotIn(dead, js)
        # 對照：HTML 本身從來冇呢三個 id
        for dead_id in ('id="d1-ts"', 'id="h4-ts"', 'id="h1-ts"'):
            self.assertNotIn(dead_id, _html())

    def test_summary_no_longer_reads_d1_directly(self):
        js = _js_block()
        m = re.search(r"function updateSummary\(data\)(.*?)\n\s*\}\n", js, flags=re.DOTALL)
        self.assertIsNotNone(m, "搵唔到 updateSummary")
        body = m.group(1)
        self.assertIn("_pickSummaryTF(data)", body)
        self.assertNotIn("data.D1", body)

    def test_stale_marker_class_defined(self):
        html = _html()
        self.assertIn(".tf-status-chip.is-stale", html)
        self.assertIn(".summary-source.is-stale", html)


class NodeBehaviorTests(unittest.TestCase):
    """真行個 page script（無 DOM 庫，用最小 stub）——有 node 先跑。"""

    HARNESS = r"""
const fs = require('fs');
const vm = require('vm');
const pagePath = process.argv[2];
const html = fs.readFileSync(pagePath, 'utf8');
const blocks = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]);
const js = blocks.find(b => b.includes('updateSummary'));
function el(id) { return { id, textContent: '', className: '', innerHTML: '', children: [],
  appendChild(c) { this.children.push(c); }, classList: { toggle(){} }, addEventListener(){} }; }
const els = {};
const ctx = {
  console,
  window: { location: { hostname: 'example.com', href: 'https://x/ccy_power/index.html' }, __CCY_POWER_DATA__: null },
  document: {
    getElementById: id => els[id] || (els[id] = el(id)),
    createElement: tag => el(tag),
    querySelectorAll: () => [],
    addEventListener: () => {},
    readyState: 'loading',
  },
  localStorage: { getItem: () => 'dark', setItem: () => {} },
  fetch: () => Promise.reject(new Error('no fetch')),
  WebSocket: function(){ this.readyState = 0; },
  URL, Date, Object, Array, Math, JSON, parseInt, Number, String, Boolean, isNaN,
};
ctx.document.documentElement = { setAttribute(){} };
vm.createContext(ctx);
vm.runInContext(js, ctx);
const data = JSON.parse(process.argv[3]);
ctx.updateSummary(data);
ctx.updateTimestamps(data.ts, data);
const out = {
  strongest: els['strongest-currency'].textContent,
  weakest: els['weakest-currency'].textContent,
  spread: els['spread-value'].textContent,
  source: els['summary-source'].textContent,
  chips: els['tf-status-bar'].children.map(c => c.textContent + ' [' + c.className + ']'),
  pick: ctx._pickSummaryTF({ D1: data.D1, H4: {}, H1: data.H1, stale: { D1: true, H1: false } }),
  fallbackStale: ctx._ensureMultiTF({ D1: data.D1, H4: {}, H1: data.H1, stale: { D1: true } }).stale,
};
console.log(JSON.stringify(out));
"""

    DATA = {
        "ts": "2026.12.15 04:00",
        "stale": {"D1": True, "H4": False, "H1": False, "M30": True},
        "data_timestamps": {"D1": "2026.06.12 15:17", "H4": "2026.12.14 21:58",
                            "H1": "2026.12.14 21:55", "M30": "2026.10.16 17:56"},
        "D1": {"GBP": 6.43, "USD": 5.88, "EUR": 5.75, "JPY": 4.88, "XAU": 4.25,
               "CAD": 3.29, "NZD": 3.29, "AUD": 3.25, "CHF": 3.14},
        "H4": {"USD": 7.5, "CAD": 6.14, "JPY": 5.63, "EUR": 4.63, "XAU": 3.8,
               "NZD": 3.57, "GBP": 3.5, "CHF": 3.14, "AUD": 2.25},
        "H1": {"USD": 7.0, "CAD": 6.0, "JPY": 5.5, "EUR": 4.5, "XAU": 3.8,
               "NZD": 3.5, "GBP": 3.4, "CHF": 3.1, "AUD": 2.2},
        "M30": {"XAU": 6.75, "CAD": 6.43, "CHF": 5.43, "GBP": 5.43, "AUD": 5.13,
                "JPY": 3.75, "NZD": 3.29, "EUR": 3.0, "USD": 2.75},
    }

    def _run(self, payload):
        node = shutil.which("node")
        if not node:
            self.skipTest("node 唔在 PATH")
        with tempfile.TemporaryDirectory() as d:
            hp = os.path.join(d, "harness.js")
            with open(hp, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(self.HARNESS)
            p = subprocess.run([node, hp, PAGE, json.dumps(payload)],
                               capture_output=True, text=True, timeout=60)
        if p.returncode != 0:
            self.fail("node harness failed:\n%s\n%s" % (p.stdout, p.stderr))
        return json.loads(p.stdout.strip())

    def test_summary_reads_fresh_h4_not_stale_d1(self):
        out = self._run(self.DATA)
        # H4: top USD 7.5, bottom AUD 2.25, spread 5.25 （D1 會係 GBP / CHF / 3.29）
        self.assertEqual(out["strongest"], "USD")
        self.assertEqual(out["weakest"], "AUD")
        self.assertEqual(out["spread"], "5.25")
        self.assertIn("Summary: H4", out["source"])
        self.assertIn("2026.12.14 21:58", out["source"])
        self.assertNotIn("STALE", out["source"])

    def test_chips_show_source_timestamps_and_stale_flags(self):
        out = self._run(self.DATA)
        # M30 retired 2026-12-15 → three chips only (D1/H4/H1)
        self.assertEqual(len(out["chips"]), 3)
        d1 = [c for c in out["chips"] if c.startswith("D1")][0]
        h4 = [c for c in out["chips"] if c.startswith("H4")][0]
        self.assertIn("2026.06.12 15:17", d1)
        self.assertIn("STALE", d1)
        self.assertIn("is-stale", d1)
        self.assertIn("2026.12.14 21:58", h4)
        self.assertNotIn("is-stale", h4)
        self.assertFalse(any(c.startswith("M30") for c in out["chips"]), out["chips"])

    def test_summary_skips_stale_and_fallback_marks_stale(self):
        out = self._run(self.DATA)
        # H4 空、H1 新鮮 → 揀 H1
        self.assertEqual(out["pick"], "H1")
        # 空 H4 用 D1 補 → 自動標 stale
        self.assertEqual(out["fallbackStale"].get("H4"), True)


if __name__ == "__main__":
    unittest.main()
