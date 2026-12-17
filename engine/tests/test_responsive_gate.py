"""L27 響應式靜態閘＋generator 接線測試（卡 #147）"""
import json
import os
import shutil
import tempfile
import unittest

from engine import responsive_gate as gate
from engine.responsive_fix import has_fix

PAGE_FIXED = ('<html><head><style id="tsa-rt" data-v="2">\n'
              '@media (max-width:768px){}\n</style>\n</head><body>x</body></html>')
PAGE_PLAIN = '<html><head><title>x</title></head><body>x</body></html>'
PAGE_ENC = ('<html><head><script src="staticrypt/x.js"></script></head>'
            '<body>x</body></html>')
PAGE_NOHEAD = '<div>fragment only</div>'


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


class TestResponsiveGate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rtgate_")
        self.docs = os.path.join(self.tmp, "docs")
        os.makedirs(self.docs)
        _write(os.path.join(self.docs, "a.html"), PAGE_FIXED)
        _write(os.path.join(self.docs, "b.html"), PAGE_PLAIN)
        _write(os.path.join(self.docs, "enc.html"), PAGE_ENC)
        _write(os.path.join(self.docs, "admin", "bt", "ac_bt_report_20261125.html"),
               PAGE_NOHEAD)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_counts_and_new_unfixed(self):
        res = gate.scan(self.docs, repo_root=self.tmp, baseline=set())
        self.assertEqual(res["total"], 4)
        self.assertEqual(res["fixed"], 1)
        self.assertEqual(res["exempt_encrypted"], 1)
        self.assertEqual(res["exempt_nohead"], 1)
        self.assertEqual(res["new_unfixed"], ["b.html"])

    def test_baseline_covers_legacy_page(self):
        res = gate.scan(self.docs, repo_root=self.tmp, baseline={"b.html"})
        self.assertEqual(res["new_unfixed"], [])
        self.assertEqual(res["baseline_covered"], ["b.html"])
        self.assertEqual(res["baseline_stale"], [])

    def test_stale_baseline_reported(self):
        res = gate.scan(self.docs, repo_root=self.tmp,
                        baseline={"b.html", "gone.html"})
        self.assertEqual(res["baseline_stale"], ["gone.html"])

    def test_main_exit_codes(self):
        base = os.path.join(self.tmp, "baseline.json")
        with open(base, "w", encoding="utf-8", newline="\n") as fh:
            json.dump({"pages": ["b.html"]}, fh)
        cwd = os.getcwd()
        os.chdir(self.tmp)
        try:
            self.assertEqual(gate.main(["--check", "--dir", "docs", "--baseline", base]), 0)
            with open(base, "w", encoding="utf-8", newline="\n") as fh:
                json.dump({"pages": []}, fh)
            self.assertEqual(gate.main(["--check", "--dir", "docs", "--baseline", base]), 1)
        finally:
            os.chdir(cwd)


class TestRepoGate(unittest.TestCase):
    def test_real_repo_is_green(self):
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        docs = os.path.join(root, "docs")
        res = gate.scan(docs, repo_root=root)
        self.assertEqual(res["new_unfixed"], [],
                         "新頁未帶響應式注入：%s" % res["new_unfixed"][:5])


class TestEnsureResponsiveHelper(unittest.TestCase):
    def test_helper_injects_and_idempotent(self):
        from engine.responsive_fix import ensure_responsive
        out = ensure_responsive(PAGE_PLAIN)
        self.assertTrue(has_fix(out))
        self.assertEqual(ensure_responsive(out), out)

    def test_helper_keeps_refused_unchanged(self):
        from engine.responsive_fix import ensure_responsive
        self.assertEqual(ensure_responsive(PAGE_ENC), PAGE_ENC)
        self.assertEqual(ensure_responsive(PAGE_NOHEAD), PAGE_NOHEAD)


class TestGeneratorsWired(unittest.TestCase):
    """#147 generator 長修：in-repo generator 寫頁前要有 ensure_responsive()。"""

    WIRED = [
        "scripts/build_pair_dna_seasonality.py",
        "scripts/zigzag_p2_report.py",
        "scripts/build_volatility_table_mt5.py",
        "scripts/tsa_w/rebuild_index_deep_v2.py",
        "scripts/tsa_w/rebuild_martin_v4.py",
        "archive/generate_signal_report_v2.py",
        "archive/generate_all_levels_from_csv.py",
        "archive/generate_all_levels_comparison.py",
        "generate_report_v2.py",
        "generate_ccy_deep_analysis.py",
        "generate_martin_autopsy_v3.py",
        "scripts/date_range_review.py",
        "scripts/signal_walk_forward.py",
        "scripts/signal_anomaly_detector.py",
        "scripts/build_volatility_html.py",
        "scripts/portfolio_unified.py",
        "scripts/generate_portfolios.py",
        "scripts/generate_enhanced_portfolios.py",
        "scripts/generate_portfolio_reports.py",
        "scripts/generate_portfolio_v2_reports.py",
        "scripts/portfolio_generator.py",
        "scripts/update_ccy_power.py",
        "generate_pivot_table.py",
        "generate_mfe_mae.py",
        "generate_period_stats.py",
        "generate_history_backup.py",
        "generate_symbol_ranking.py",
        "generate_ranking_ccy_v5.py",
        "generate_signal_ranking_v5.py",
        "generate_signal_ranking.py",
        "generate_martin_v4.py",
        "batch_generate_deep_reports.py",
    ]

    def test_all_generators_call_ensure_responsive(self):
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        missing = []
        for rel in self.WIRED:
            path = os.path.join(root, rel)
            self.assertTrue(os.path.exists(path), rel)
            src = open(path, encoding="utf-8").read()
            if "ensure_responsive(" not in src:
                missing.append(rel)
        self.assertEqual(missing, [])

    def test_pair_dna_build_html_contains_fix(self):
        import importlib.util
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        spec = importlib.util.spec_from_file_location(
            "bdna_test", os.path.join(root, "scripts", "build_pair_dna_seasonality.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        payload = json.load(open(os.path.join(root, "docs", "pair_dna", "pair_dna_data.json"),
                                 encoding="utf-8"))
        html = mod.build_html(payload)
        self.assertTrue(has_fix(html))

    def test_volatility_build_html_contains_fix(self):
        import importlib.util
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        spec = importlib.util.spec_from_file_location(
            "bvol_test", os.path.join(root, "scripts", "build_volatility_table_mt5.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        report = json.load(open(os.path.join(
            root, "docs", "volatility_table", "volatility_table_mt5.json"), encoding="utf-8"))
        html = mod.build_html(report)
        self.assertTrue(has_fix(html))


if __name__ == "__main__":
    unittest.main()
