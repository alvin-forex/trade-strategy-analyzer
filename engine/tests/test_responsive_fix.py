"""響應式修復注入工具測試（TDD）

背景：卡 #39(c) 要求 375px 無橫向滾動，全站實測 149 頁真溢出。
老闆 11-30 指示「先做注入，再另開單改 generator」。
"""
import os
import unittest

from engine.responsive_fix import (
    RULES,
    STYLE_ID,
    VERSION,
    has_fix,
    inject_responsive_css,
    is_encrypted,
    target_pages,
)

#: 當前版本的注入塊（版本升就要跟；測試唔應該硬編碼 v 數）
CUR_TAG = '<style id="%s" data-v="%s">' % (STYLE_ID, VERSION)

PAGE = ('<html>\n<head>\n<meta charset="utf-8">\n<style>body{margin:0}</style>\n'
        '</head>\n<body>\n<table><tr><td>x</td></tr></table>\n</body>\n</html>\n')


class TestRulesContent(unittest.TestCase):
    """5 條規則每條都對應實測到的一種溢出，缺一條就有頁族修唔到。"""

    def test_all_rules_present(self):
        self.assertIn("table{display:block;overflow-x:auto", RULES)
        self.assertIn(".stats-grid{grid-template-columns:repeat(auto-fill,minmax(90px,1fr))", RULES)
        self.assertIn(".param-grid{grid-template-columns:1fr", RULES)
        self.assertIn(".tabs{overflow-x:auto", RULES)
        self.assertIn("overflow-wrap:anywhere", RULES)

    def test_residual_fixes_present(self):
        """v1 只有 5 條，實測仍留 4 頁殘留（`reports/index_31841` 1382px、
        `supa_rankings` 384px 等）。v2 補咗 `.report-header` 同 `.grid` 兩條。"""
        self.assertIn(".report-header h1", RULES)
        self.assertIn(".hero>*,.report-header>*{min-width:0", RULES)
        self.assertIn(".grid{grid-template-columns:minmax(0,1fr)", RULES)

    def test_wrapped_in_mobile_media_query(self):
        """全部規則要包在 max-width:768px 內，否則桌面會壞。"""
        self.assertTrue(RULES.strip().startswith("@media (max-width:768px)"))

    def test_no_body_overflow_hidden(self):
        """`body{overflow-x:hidden}` 係假綠——實測 `reports/index_38678.html`
        加咗之後 sw 由 1450 變 360 但內容被截斷，唔可以當修好。"""
        self.assertNotIn("overflow-x:hidden", RULES)


class TestInject(unittest.TestCase):
    def test_inserts_before_head_close(self):
        out, rep = inject_responsive_css(PAGE)
        self.assertEqual(rep["status"], "INSERTED")
        self.assertIn('id="%s"' % STYLE_ID, out)
        self.assertLess(out.index(STYLE_ID), out.index("</head>"))

    def test_idempotent(self):
        once, _ = inject_responsive_css(PAGE)
        twice, rep = inject_responsive_css(once)
        self.assertEqual(once, twice)
        self.assertEqual(rep["status"], "ALREADY")

    def test_has_fix_only_recognises_real_style_tag(self):
        """文字提及唔算已注入（同 sidebar 的教訓一致）。"""
        self.assertFalse(has_fix("<!-- tsa-rt 係我哋的 style id -->"))
        self.assertFalse(has_fix("<p>tsa-rt</p>"))
        self.assertTrue(has_fix(CUR_TAG + "x</style>"))

    def test_old_version_is_upgraded_not_treated_as_already(self):
        """v1 注入塊冇 `data-v`。若當 ALREADY，v1 頁永遠停在 5 條規則，
        實測會殘留 4 頁溢出。必須 UPGRADED。"""
        page = ('<html><head><style id="tsa-rt">\n'
                '@media (max-width:768px){}\n'
                '</style>\n</head><body>y</body></html>')
        self.assertFalse(has_fix(page))
        out, rep = inject_responsive_css(page)
        self.assertEqual(rep["status"], "UPGRADED")
        self.assertIn('data-v="%s"' % VERSION, out)
        self.assertEqual(out.count('id="tsa-rt"'), 1, "唔可以疊兩份")

    def test_other_content_untouched(self):
        """把注入塊整段剷走之後，剩下要逐字等於原文（零正文改動的前提）。"""
        import re
        out, _ = inject_responsive_css(PAGE)
        block = re.compile(r'<style id="%s"[^>]*>.*?</style>\n' % STYLE_ID, re.S)
        self.assertEqual(block.sub("", out, count=1), PAGE)

    def test_encrypted_refused(self):
        page = ('<html><head><script src="staticrypt/x.js"></script></head>'
                '<body>y</body></html>')
        self.assertTrue(is_encrypted(page))
        out, rep = inject_responsive_css(page)
        self.assertEqual(out, page)
        self.assertEqual(rep["status"], "REFUSED")

    def test_encrypted_but_already_fixed_reports_already(self):
        """先判 ALREADY 再判加密——同 sidebar 一致，唔好報 REFUSED 令人以為要重做。"""
        page = (CUR_TAG + 'x</style>'
                '<script src="staticrypt/x.js"></script></head><body>y</body></html>')
        out, rep = inject_responsive_css(page)
        self.assertEqual(out, page)
        self.assertEqual(rep["status"], "ALREADY")

    def test_no_head_refused(self):
        """`docs/admin/bt/ac_bt_report_20261125.html` 無 `</head>`（混合編碼壞檔）。"""
        page = "<html><body><table><tr><td>x</td></tr></table></body></html>"
        out, rep = inject_responsive_css(page)
        self.assertEqual(out, page)
        self.assertEqual(rep["status"], "REFUSED")
        self.assertIn("</head>", rep["reason"])

    def test_empty_refused(self):
        out, rep = inject_responsive_css("")
        self.assertEqual(out, "")
        self.assertEqual(rep["status"], "REFUSED")

    def test_crlf_page_keeps_crlf(self):
        """CLI 負責 EOL 還原；函數本身只處理 `\\n`。呢個測 CLI 行為的一致性前提。"""
        page = PAGE.replace("\n", "\r\n")
        norm = page.replace("\r\n", "\n")
        out, rep = inject_responsive_css(norm)
        self.assertEqual(rep["status"], "INSERTED")
        self.assertNotIn("\r\n", out)          # 函數輸出統一 LF，CLI 再還原

    def test_head_close_sharing_line(self):
        """`</head><body>` 同一行時，插入唔可以劈開原結構。"""
        import re
        page = '<html><head><title>x</title></head><body>y</body></html>'
        out, rep = inject_responsive_css(page)
        self.assertEqual(rep["status"], "INSERTED")
        self.assertLess(out.index(STYLE_ID), out.index("</head>"))
        # 剷走注入塊之後逐字等於原文 -> 原結構無被劈開
        block = re.compile(r'<style id="%s"[^>]*>.*?</style>' % STYLE_ID, re.S)
        self.assertEqual(block.sub("", out, count=1), page)


class TestTargetPages(unittest.TestCase):
    def test_relative_to_absolute(self):
        got = target_pages(["ccy/EURUSD.html", "a/b/c.html"], "docs")
        self.assertEqual(len(got), 2)
        self.assertTrue(got[0].startswith("docs" + os.sep) or got[0].startswith("docs/"))
        self.assertIn("EURUSD.html", got[0])

    def test_empty(self):
        self.assertEqual(target_pages([], "docs"), [])


class TestCliRefusedClassification(unittest.TestCase):
    """OC 11-30 回批觀察③：`--check` 要將 REFUSED 分類（exempt / known / unexplained），
    唔好將結構性例外（StatiCrypt 密文、無 </head> 碎片）混入 unexplained 噪音。"""

    def _run(self, pages):
        import contextlib, io, json, tempfile, shutil
        from engine import responsive_fix as rf
        tmp = tempfile.mkdtemp(prefix="rtfix_")
        try:
            docs_dir = os.path.join(tmp, "docs")
            for rel, text in pages.items():
                full = os.path.join(docs_dir, rel)
                os.makedirs(os.path.dirname(full), exist_ok=True)
                with open(full, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(text)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = rf.main(["--check", "--dir", docs_dir])
            return rc, json.loads(buf.getvalue())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_encrypted_known_nohead_classified_separately(self):
        enc = '<html><head><script src="staticrypt/x.js"></script></head><body></body></html>'
        rc, d = self._run({
            "ok.html": PAGE,
            "enc.html": enc,
            "admin/tasks_board.html": enc,
            "nohead.html": "<div>x</div>",
        })
        self.assertEqual(rc, 1, "nohead.html 唔在白名單 → 仍要紅燈")
        self.assertEqual(sorted(os.path.basename(x) for x in d["exempt"]),
                         ["enc.html", "tasks_board.html"])
        self.assertEqual(d["known_refused"], [])
        self.assertEqual([os.path.basename(x) for x in d["unexplained"]], ["nohead.html"])
        self.assertEqual(d["applied"], 0)

    def test_only_structural_exemptions_exit_zero(self):
        enc = '<html><head><script src="staticrypt/x.js"></script></head><body></body></html>'
        from engine.responsive_fix import ensure_responsive
        rc, d = self._run({
            "ok.html": ensure_responsive(PAGE),
            "enc.html": enc,
            "admin/bt/ac_bt_report_20261125.html": "<div>x</div>",
        })
        self.assertEqual(rc, 0)
        self.assertEqual(d["unexplained"], [])
        self.assertEqual([os.path.basename(x) for x in d["exempt"]], ["enc.html"])
        self.assertEqual([os.path.basename(x) for x in d["known_refused"]],
                         ["ac_bt_report_20261125.html"])


class TestRealRepoIdempotent(unittest.TestCase):
    """對真 docs/ 掃描：冪等，且 INSERTED 後第二次必須 ALREADY。"""

    def test_idempotent_on_every_page(self):
        import glob
        here = os.path.dirname(os.path.abspath(__file__))
        root = os.path.dirname(os.path.dirname(here))
        docs = os.path.join(root, "docs")
        for p in glob.glob(os.path.join(docs, "**", "*.html"), recursive=True):
            with open(p, encoding="utf-8", errors="replace") as fh:
                t = fh.read()
            once, rep1 = inject_responsive_css(t, p)
            twice, rep2 = inject_responsive_css(once, p)
            self.assertEqual(once, twice, "%s 唔冪等" % p)
            if rep1["status"] == "INSERTED":
                self.assertEqual(rep2["status"], "ALREADY", p)


if __name__ == "__main__":
    unittest.main()
