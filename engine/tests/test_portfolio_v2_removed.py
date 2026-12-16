"""卡 #158：Portfolio 統一版（portfolio_master_report_v2）下架釘死測試。

老闆 2026-12-16 11:07 裁決：統一版刪除；P1–P10 逐組合頁保留。
呢啲測試防止統一版頁、入口、生成器靜靜回歸。
"""
import os
import re
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
DOCS = os.path.join(REPO_ROOT, "docs")
MASTER = "portfolio_master_report_v2.html"


class TestMasterPageRemoved(unittest.TestCase):
    def test_master_html_is_gone(self):
        self.assertFalse(os.path.exists(
            os.path.join(DOCS, "portfolios", MASTER)),
            "docs/portfolios/portfolio_master_report_v2.html 仍然存在")

    def test_master_generator_is_gone(self):
        self.assertFalse(os.path.exists(
            os.path.join(REPO_ROOT, "scripts", "generate_portfolio_v2_reports.py")),
            "scripts/generate_portfolio_v2_reports.py 仍然存在")


class TestNoLiveReferences(unittest.TestCase):
    """docs 下面嘅 HTML／JS（即站頁＋前端 JS）唔可以再有統一版連結。"""

    def _live_files(self):
        for dirpath, _dirs, files in os.walk(DOCS):
            for f in files:
                if f.endswith((".html", ".js")):
                    yield os.path.join(dirpath, f)

    def test_no_docs_html_js_reference(self):
        hits = []
        for p in self._live_files():
            with open(p, encoding="utf-8", errors="replace") as fh:
                if MASTER in fh.read():
                    hits.append(os.path.relpath(p, REPO_ROOT))
        self.assertEqual(hits, [], "統一版仍有活引用：%s" % hits)

    def test_sidebar_nav_has_no_unified_portfolio_entry(self):
        with open(os.path.join(DOCS, "sidebar.js"), encoding="utf-8") as fh:
            self.assertNotIn("Portfolio 統一版", fh.read())

    def test_shell_has_no_unified_portfolio_card(self):
        with open(os.path.join(DOCS, "shell.html"), encoding="utf-8") as fh:
            src = fh.read()
        self.assertNotIn(MASTER, src)
        self.assertNotIn("Portfolio 統一版", src)


class TestPortfolioPagesKept(unittest.TestCase):
    """P1–P10 逐組合頁＋JSON 唔動。"""

    def test_p1_to_p10_html_and_json_exist(self):
        for i in range(1, 11):
            for ext in (".html", ".json"):
                p = os.path.join(DOCS, "portfolios", "portfolio_P%d%s" % (i, ext))
                self.assertTrue(os.path.exists(p), p)

    def test_p_pages_have_no_master_footer_link(self):
        for i in range(1, 11):
            p = os.path.join(DOCS, "portfolios", "portfolio_P%d.html" % i)
            with open(p, encoding="utf-8", errors="replace") as fh:
                self.assertNotIn(MASTER, fh.read(), p)


if __name__ == "__main__":
    unittest.main()
