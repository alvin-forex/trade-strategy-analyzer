"""#152 WP-A1 tests: stale-data banner pinned into the two StatiCrypt ranking shells.

Card #152 (老闆 12-16 08:54 批覆, OC 12-20 指示即刻動工): the ranking score has
been frozen since 2026-11-14 and the pages fake-refresh daily. Until the scoring
pipeline resumes, both ranking pages must show a top banner
「數據截至 2026-11-14」driven by ``health.json.ranking_fresh.last_batch_date``.

The pages are StatiCrypt static shells, so the fix lives in the shell HTML:

* a static banner div right after ``<body class="staticrypt-body">`` (visible on
  the password page),
* a ``replaceHtmlCallback`` that carries that *same element* into the unlocked
  page (written straight into ``plainHTML`` as the first child of ``<body>``,
  before ``document.write``), then reads ``./home/health.json`` and swaps the
  date if it ever moves. The markup and text have one source of truth — the
  static div — and the banner shows on unlock even when the fetch fails.

OC review 12-21 caught two real bugs the first 4 string-only tests missed:
``cssText`` built from an unescaped single-quoted JS string (SyntaxError → the
whole ``templateConfig`` block fails to parse → unlock dies) and a fetch of the
non-existent ``./data/home/health.json``. So besides string assertions this file
has gates that actually *run* the block:

* ``node --check`` on the extracted ``templateConfig`` block (JS syntax gate),
* a node harness that executes the real callback against the real
  ``home/health.json`` (fetch path, banner placement, date update, failure modes),
* an always-on (no node) JS scan that flags unclosed literals and two operand
  tokens touching with no operator between (how Bug 1 broke),
* a fetch-path gate resolving every relative ``fetch()`` URL against the repo tree.

The cipher block itself must remain untouched (encryption gate).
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
PAGES = ("docs/signal_ranking.html", "docs/ccy_ranking.html")
HEALTH_REL = "home/health.json"  # relative to the page's own directory (docs/)
BANNER_ID = "ranking-stale-banner"
BLOCK_START = "const rememberLayerSuffix"
BLOCK_END = "// init the staticrypt engine"
NODE = shutil.which("node")
PLAIN_HTML = ('<!DOCTYPE html><html><head><title>t</title>'
              '<script src="sidebar.js"></script></head>'
              '<body data-x="1"><div id="sidebar-container"></div><h1>PAGE</h1></body></html>')


# ---------- helpers ----------

def _shell(f: str) -> str:
    return (ROOT / f).read_text(encoding="utf-8")


def _cipher_span(s: str):
    """Locate the StatiCrypt cipher payload span (the long hex literal)."""
    for m in re.finditer(r'"([0-9a-f]{500,})"', s):
        return m.span(1)
    return None


def _template_block(s: str) -> str:
    """The shell's own config block: rememberLayerSuffix + templateConfig = {...};"""
    a = s.index(BLOCK_START)
    b = s.index(BLOCK_END)
    assert s.count(BLOCK_START) == 1 and s.count(BLOCK_END) == 1, "block markers must be unique"
    return s[a:b]


def _static_banner(s: str) -> str:
    m = re.search(r'<div id="%s"[^\n]*</div>' % BANNER_ID, s)
    assert m, "static banner div not found"
    return m.group(0)


def _strip_tags(html: str) -> str:
    return re.sub(r"<[^>]+>", "", html)


def _health() -> dict:
    return json.loads((ROOT / "docs" / HEALTH_REL).read_text(encoding="utf-8"))


# ---------- always-on JS string-literal lexer (no node needed) ----------

_JS_KEYWORDS = frozenset(
    "async as await break case catch class const continue debugger default delete do else enum export "
    "extends finally for from function get if implements import in instanceof interface let new of package "
    "private protected public return set static throw try typeof var void while with yield".split()
)
# operator / contextual keywords that may legitimately sit right after an operand (x in y, A extends B, y as z)
_JS_KEYWORDS_AFTER_OPERAND = frozenset(("as", "extends", "in", "instanceof", "of"))


def js_block_defects(js: str):
    """Always-on (no node) sanity scan of a small JS block → ``[(line, what), ...]``.

    Two rules, both SyntaxError-class in real JS:
    1. a string/template literal or block comment that runs into a raw newline/EOF;
    2. two operand tokens touching on one line with no operator between them —
       ``'…'Segoe``, ``UI','`` — which is exactly how OC's Bug 1 line broke
       (``Unexpected identifier 'Segoe'``; that line's quotes pair up evenly, so
       rule 1 alone would have missed it).
    The tokenizer tracks ``//`` and ``/* */`` comments and regex literals (a ``/``
    opens a regex when the previous significant char is ``(,=:[!&|?{;`` or start
    of input). Known limits — the node gates are the real parser: ``${}`` inside a
    template literal is not parsed; a regex literal right after a keyword
    (``return /['"]/``) is read as division.
    """
    regex_after = "(,=:[!&|?{;"
    defects = []
    i, n, line, prev_sig = 0, len(js), 1, ""
    prev_tok = None  # (kind, value, line)

    def operand(kind, value):
        nonlocal prev_tok
        if prev_tok and prev_tok[2] == line:
            pk, pv = prev_tok[0], prev_tok[1]
            after_operand = pk in ("num", "str", "]") or (pk == "id" and pv not in _JS_KEYWORDS)
            starts_operand = kind in ("num", "str") or (kind == "id" and value not in _JS_KEYWORDS_AFTER_OPERAND)
            if after_operand and starts_operand:
                defects.append((line, "operand %r directly followed by operand %r (missing operator)" % (pv, value)))
        prev_tok = (kind, value, line)

    while i < n:
        c = js[i]
        if c == "\n":
            line += 1
            i += 1
            continue
        if c in " \t\r\f\v":
            i += 1
            continue
        if js.startswith("//", i):
            j = js.find("\n", i)
            i = n if j < 0 else j
            continue
        if js.startswith("/*", i):
            j = js.find("*/", i + 2)
            if j < 0:
                defects.append((line, "block comment never closed"))
                break
            line += js.count("\n", i, j)
            i = j + 2
            continue
        if c in "'\"`":
            j = i + 1
            while True:
                if j >= n or (js[j] == "\n" and c != "`"):
                    defects.append((line, "string literal never closed"))
                    return defects
                if js[j] == "\\":
                    j += 2
                    continue
                if js[j] == c:
                    break
                j += 1
            operand("str" if c != "`" else "template", js[i:j + 1])
            line += js.count("\n", i, j)
            i, prev_sig = j + 1, c
            continue
        if c == "/" and (prev_sig == "" or prev_sig in regex_after):
            j = i + 1
            while j < n and js[j] not in "\n/":
                j = j + 2 if js[j] == "\\" else j + 1
            if j < n and js[j] == "/":
                prev_tok = ("regex", js[i:j + 1], line)
                line += js.count("\n", i, j)
                i, prev_sig = j + 1, "/"
                continue
        if c.isalpha() or c in "_$":
            j = i + 1
            while j < n and (js[j].isalnum() or js[j] in "_$"):
                j += 1
            operand("id", js[i:j])
            i, prev_sig = j, js[j - 1]
            continue
        if c.isdigit():
            j = i + 1
            while j < n and (js[j].isalnum() or js[j] in "._"):
                j += 1
            operand("num", js[i:j])
            i, prev_sig = j, js[j - 1]
            continue
        prev_tok = (c, c, line)
        prev_sig = c
        i += 1
    return defects


# ---------- node harness: runs the REAL callback from the page ----------

HARNESS = r"""
const fs = require("fs"), vm = require("vm");
const [blockPath, staticBarPath, healthPath, scenario] = process.argv.slice(2);
const block = fs.readFileSync(blockPath, "utf8");
const staticBar = fs.readFileSync(staticBarPath, "utf8").replace(/\r?\n$/, "");
const staticText = staticBar.replace(/<[^>]+>/g, "");
const plainHTML = %s;
const log = { syntax: null, written: [], closed: 0, fetch: [], errors: [], bannerAfter: null };
const ctx = {
  location: { pathname: "/signal_ranking.html" },
  document: {
    getElementById: function (id) {
      if (!log.written.length) {                      // password page DOM (before document.write)
        return id === "ranking-stale-banner" && scenario !== "noshellbar" ? { outerHTML: staticBar, textContent: staticText } : null;
      }
      return id === "ranking-stale-banner" ? log.bannerAfter : null;   // unlocked page DOM
    },
    write: function (html) {
      html = String(html);
      log.written.push(html);
      if (/id="ranking-stale-banner"/.test(html)) log.bannerAfter = { textContent: staticText };
    },
    close: function () { log.closed++; },
  },
  fetch: function (url, opts) {
    log.fetch.push({ url: String(url), cache: opts && opts.cache });
    if (scenario === "throw") return Promise.reject(new Error("boom"));
    if (scenario === "http404") return Promise.resolve({ ok: false, json: function () { throw new Error("no body"); } });
    let body = fs.readFileSync(healthPath, "utf8");
    if (scenario === "newdate") body = body.replace(/("last_batch_date":\s*")\d{4}-\d{2}-\d{2}/, (m, p) => p + "2027-01-05");
    return Promise.resolve({ ok: true, json: function () { return Promise.resolve(JSON.parse(body)); } });
  },
};
process.on("unhandledRejection", function (e) { log.errors.push("unhandledRejection " + e); });
try {
  vm.createContext(ctx);
  vm.runInContext(block + "\n;globalThis.__tc = templateConfig;", ctx, { filename: "templateConfig-block.js" });
} catch (e) {
  log.syntax = String((e && e.message) || e);
  console.log(JSON.stringify(log));
  process.exit(2);
}
try { ctx.__tc.replaceHtmlCallback(plainHTML); }
catch (e) { log.errors.push("callback threw " + e); }
setImmediate(function () {
  const w = log.written[0] || "";
  const bm = /<body[^>]*>/i.exec(plainHTML);
  const expected = bm ? plainHTML.slice(0, bm.index + bm[0].length) + staticBar + plainHTML.slice(bm.index + bm[0].length) : staticBar + plainHTML;
  log.writtenIsPlainPlusShellBar = w === expected;
  log.textAfter = log.bannerAfter ? log.bannerAfter.textContent : null;
  console.log(JSON.stringify(log));
});
""" % json.dumps(PLAIN_HTML)


def _run_node_harness(block: str, static_bar: str, scenario: str) -> dict:
    with tempfile.TemporaryDirectory() as d:
        paths = {}
        for name, text in (("block.js", block), ("bar.html", static_bar), ("harness.js", HARNESS)):
            paths[name] = str(Path(d) / name)
            Path(paths[name]).write_text(text, encoding="utf-8", newline="\n")
        p = subprocess.run(
            [NODE, paths["harness.js"], paths["block.js"], paths["bar.html"],
             str(ROOT / "docs" / HEALTH_REL), scenario],
            capture_output=True, text=True, encoding="utf-8", timeout=60,
        )
    if p.returncode != 0:
        raise AssertionError("node harness failed (rc=%d):\n%s\n%s" % (p.returncode, p.stdout, p.stderr))
    return json.loads(p.stdout.strip())


# ---------- static assertions (always run) ----------

class TestRankingStaleBanner(unittest.TestCase):
    def test_both_shells_have_static_banner_before_password_form(self):
        for f in PAGES:
            s = _shell(f)
            self.assertIn('<div id="%s"' % BANNER_ID, s, f)
            self.assertIn("數據截至 2026-11-14", s, f)
            # banner must sit in the shell before the cipher payload (page-top, above password form)
            self.assertLess(s.find('id="%s"' % BANNER_ID), _cipher_span(s)[0], f)

    def test_replace_html_callback_carries_the_shell_banner_into_the_unlocked_page(self):
        for f in PAGES:
            s = _shell(f)
            blk = _template_block(s)
            self.assertNotIn("replaceHtmlCallback: null", s, f)
            self.assertIn("replaceHtmlCallback: function (plainHTML)", blk, f)
            # one source of truth: the callback re-reads the static div, it does not rebuild markup
            self.assertIn("document.getElementById('%s')" % BANNER_ID, blk, f)
            self.assertIn("shellBar.outerHTML", blk, f)
            self.assertIn("document.write(html);", blk, f)
            self.assertIn("document.close();", blk, f)
            # OC Bug 1 class: no CSS string assembled in JS (unescaped quotes broke the whole block)
            self.assertNotIn("cssText", blk, f)
            # OC Bug 2: the wrong path must be gone
            self.assertNotIn("./data/home/health.json", s, f)

    def test_cipher_block_untouched(self):
        """The edit may only touch the shell: the StatiCrypt cipher payload must stay byte-identical to main."""
        for f in PAGES:
            cur = _shell(f)
            m_cur = _cipher_span(cur)
            self.assertIsNotNone(m_cur, f)
            blob = subprocess.run(
                ["git", "show", f"origin/main:{f}"], capture_output=True, cwd=ROOT, check=True
            ).stdout.decode("utf-8")
            m_old = _cipher_span(blob)
            self.assertIsNotNone(m_old, f)
            self.assertEqual(cur[m_cur[0]:m_cur[1]], blob[m_old[0]:m_old[1]], f)

    def test_both_shells_read_the_real_health_json_path(self):
        # health.json: 頂層 ranking_fresh 係 bool 燈；日期喺 _meta.detail.ranking_fresh.last_batch_date
        d = _health()["_meta"]["detail"]["ranking_fresh"]["last_batch_date"]
        self.assertEqual(d, "2026-11-14")
        for f in PAGES:
            blk = _template_block(_shell(f))
            self.assertIn("h._meta.detail.ranking_fresh", blk, f)
            self.assertNotIn("h.ranking_fresh && h.ranking_fresh.last_batch_date", blk, f)

    def test_static_banner_text_carries_the_frozen_date(self):
        for f in PAGES:
            bar = _static_banner(_shell(f))
            self.assertEqual(_strip_tags(bar), "⚠️ 數據截至 2026-11-14——排名評分自該日凍結，暫停更新中，數字僅供對照。", f)

    def test_every_relative_fetch_path_in_the_shell_exists_in_the_repo_tree(self):
        """OC Bug 2 gate: a relative fetch() URL that 404s makes the dynamic date silently dead."""
        for f in PAGES:
            urls = re.findall(r"fetch\(\s*(['\"])([^'\"]+)\1", _shell(f))
            self.assertTrue(urls, "%s: no fetch() literal found" % f)
            for _, url in urls:
                if re.match(r"[a-z][a-z0-9+.-]*:", url, re.I) or url.startswith("//"):
                    continue  # absolute URL — not a repo-tree concern
                rel = url[2:] if url.startswith("./") else url
                target = (ROOT / Path(f).parent / rel).resolve()
                self.assertTrue(target.is_file(), "%s: fetch('%s') → %s does not exist" % (f, url, target))

    def test_template_config_block_has_no_js_defects(self):
        """OC Bug 1 gate (always-on, no node): unclosed literal/comment or touching operands."""
        for f in PAGES:
            defects = js_block_defects(_template_block(_shell(f)))
            self.assertEqual(defects, [], "%s: %s" % (f, "; ".join("line %d: %s" % d for d in defects)))

    def test_both_pages_share_one_identical_template_config_block(self):
        blocks = [_template_block(_shell(f)) for f in PAGES]
        self.assertEqual(blocks[0], blocks[1])
        self.assertEqual(_static_banner(_shell(PAGES[0])), _static_banner(_shell(PAGES[1])))


class TestJsBlockScan(unittest.TestCase):
    # the exact line OC's node parse rejected (Unexpected identifier 'Segoe'): the stray quotes leave
    # operands touching — and pair up evenly (6), so an "unterminated literal" check alone misses it
    BUG1 = ("bar.style.cssText = 'margin:0;padding:10px 16px;background:#7A2E2E;color:#ffffff;"
            "font:600 14px/1.5 -apple-system,'Segoe UI','Microsoft JhengHei',sans-serif;text-align:center;';\n"
            "bar.textContent = 'ok';\n")

    def test_flags_the_shipped_bug_1_sample(self):
        self.assertEqual(self.BUG1.split("\n")[0].count("'") % 2, 0)  # fixture guard: quotes pair up evenly
        kinds = [d[1].split(" (")[0] for d in js_block_defects(self.BUG1)]
        self.assertTrue(kinds, "Bug 1 line not flagged")
        self.assertTrue(all("directly followed by operand" in k for k in kinds), kinds)
        self.assertTrue(all(d[0] == 1 for d in js_block_defects(self.BUG1)))

    def test_flags_unclosed_literal_and_comment(self):
        self.assertEqual(js_block_defects("x = 'abc"), [(1, "string literal never closed")])
        self.assertEqual(js_block_defects("x = 1; /* never closed\nmore();"), [(1, "block comment never closed")])
        self.assertEqual(js_block_defects("a = 'x' + 'oops;\nb = 1;"), [(1, "string literal never closed")])

    def test_accepts_valid_js(self):
        ok = (
            "const re = /['\"]/g;                 // regex holding both quote chars\n"
            "// it's a comment with \"quotes\" and `ticks`\n"
            "/* block \"comment\" with 'quotes' and a lone /\n   still comment */\n"
            "const s = \"escaped \\\" quote\", t = 'it\\'s', u = `multi\nline ${x} ' \"`;\n"
            "const q = a / b / c, r = (a) / 2, big = 1e3 + 0.5, _x$ = 1;\n"
            "fetch('./home/health.json', { cache: 'no-cache' }).then(r => r.json());\n"
            "html.slice(0, m.index) + bar + html.slice(m.index + m[0].length);\n"
            "el.textContent = text.replace(/\\d{4}-\\d{2}-\\d{2}/, d);\n"
            "const t = tag`x`, v = obj.a[0][1], w = function () {}();\n"
            "if (a) { b(); } c(); if (x) y(); else z();\n"
            "switch (k) { case 'a': break; default: return typeof 's'; }\n"
            "for (const p of list) { if (p in obj && p instanceof T) void 0; }\n"
            "class A extends B {} function* g() { yield v; } async function h() { await p; }\n"
            "import x, { y as z } from 'm'; label: for (;;) break label;\n"
        )
        self.assertEqual(js_block_defects(ok), [])


# ---------- gates that need a JS engine ----------

@unittest.skipIf(NODE is None, "node 唔在 PATH")
class TestRankingStaleBannerRunsInNode(unittest.TestCase):
    def test_template_config_block_parses(self):
        """OC Bug 1 gate: the extracted templateConfig block must parse as JS."""
        for f in PAGES:
            with tempfile.TemporaryDirectory() as d:
                p = str(Path(d) / "block.js")
                Path(p).write_text(_template_block(_shell(f)), encoding="utf-8", newline="\n")
                r = subprocess.run([NODE, "--check", p], capture_output=True, text=True, encoding="utf-8", timeout=60)
            self.assertEqual(r.returncode, 0, "%s: node --check\n%s" % (f, r.stderr))

    def _run(self, f, scenario):
        s = _shell(f)
        return _run_node_harness(_template_block(s), _static_banner(s), scenario)

    def test_callback_end_to_end_with_the_real_health_json(self):
        d = _health()["_meta"]["detail"]["ranking_fresh"]["last_batch_date"]
        for f in PAGES:
            out = self._run(f, "ok")
            self.assertIsNone(out["syntax"], out)
            self.assertEqual(out["errors"], [], out)
            # banner written into the unlocked page as first child of <body>, page otherwise byte-intact
            self.assertTrue(out["writtenIsPlainPlusShellBar"], out)
            self.assertEqual(out["closed"], 1, out)
            # exactly one fetch, the real path next to the page, no-cache
            self.assertEqual(out["fetch"], [{"url": "./" + HEALTH_REL, "cache": "no-cache"}], out)
            # the banner text ends up carrying the real health.json date
            expected = re.sub(r"\d{4}-\d{2}-\d{2}", d, _strip_tags(_static_banner(_shell(f))))
            self.assertEqual(out["textAfter"], expected, out)

    def test_callback_moves_the_date_when_health_json_moves(self):
        for f in PAGES:
            out = self._run(f, "newdate")
            self.assertIn("數據截至 2027-01-05", out["textAfter"], out)
            self.assertNotIn("2026-11-14", out["textAfter"], out)
            self.assertEqual(out["errors"], [], out)

    def test_callback_keeps_the_banner_when_the_fetch_fails(self):
        for f in PAGES:
            for scenario in ("http404", "throw"):
                out = self._run(f, scenario)
                self.assertTrue(out["writtenIsPlainPlusShellBar"], (scenario, out))
                self.assertEqual(out["textAfter"], _strip_tags(_static_banner(_shell(f))), (scenario, out))
                self.assertEqual(out["errors"], [], (scenario, out))

    def test_callback_writes_the_page_untouched_when_the_shell_banner_is_missing(self):
        for f in PAGES:
            out = self._run(f, "noshellbar")
            self.assertEqual(out["written"], [PLAIN_HTML], out)
            self.assertEqual(out["fetch"], [], out)
            self.assertEqual(out["errors"], [], out)


if __name__ == "__main__":
    unittest.main()
