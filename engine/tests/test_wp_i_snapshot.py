"""#159 WP-I：數據截至 stamp 契約測試。

鎖住：
- 波幅表 generator build_html 出 zwork live 版面（secnav／h1-tail／「資料生成」meta）＋「數據截至」stamp（逐格 last_date max）
- Pair DNA generator build_html 出「數據截至」stamp（as_of_date）
- 兩個 generator 產物 == 已 commit 嘅 docs 頁（防 generator 再漂移）
- 冇時間戳時拒出頁
- set_fit 並列兩個源「數據截至」、THA 標 N/A 無獨立源
"""
import importlib.util
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load(rel):
    p = ROOT / rel
    spec = importlib.util.spec_from_file_location(p.stem, p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _max_last_date(report):
    best = ""
    for srec in report["data"].values():
        for cell in srec.get("cells", {}).values():
            ld = cell.get("last_date") or ""
            if ld > best:
                best = ld
    return best


class TestVolatilityGenerator(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _load("scripts/build_volatility_table_mt5.py")
        cls.report = json.loads(
            (ROOT / "docs/volatility_table/volatility_table_mt5.json").read_text(encoding="utf-8")
        )
        cls.html = cls.mod.build_html(cls.report)
        cls.live = (ROOT / "docs/volatility_table/index.html").read_text(encoding="utf-8")

    def test_stamp_uses_max_cell_last_date(self):
        # deliberately not pinned to a calendar date: the weekly refresh moves it
        asof = _max_last_date(self.report)
        self.assertRegex(asof, r"^\d{4}-\d{2}-\d{2}$")
        self.assertLessEqual(asof, (self.report.get("generated_at") or "")[:10])   # data is never newer than its run
        self.assertIn('id="data-as-of">數據截至：' + asof + '<', self.html)

    def test_stamp_ignores_generated_at_when_cells_have_last_date(self):
        rep = json.loads(json.dumps(self.report))
        rep["generated_at"] = "2099-01-01 00:00 UTC"
        out = self.mod.build_html(rep)
        self.assertIn('id="data-as-of">數據截至：' + _max_last_date(rep) + '<', out)
        self.assertNotIn("數據截至：2099-01-01<", out)

    def test_generator_keeps_zwork_live_layout(self):
        for marker in ('class="secnav"', 'class="h1-tail"', '資料生成 ', 'class="kpis"'):
            self.assertIn(marker, self.html, marker)

    def test_committed_page_equals_generator_output(self):
        self.assertEqual(self.html, self.live)

    def test_refuses_without_any_timestamp(self):
        rep = json.loads(json.dumps(self.report))
        rep["generated_at"] = ""
        for srec in rep["data"].values():
            for cell in srec["cells"].values():
                cell.pop("last_date", None)
        with self.assertRaises(ValueError):
            self.mod.build_html(rep)

    def test_falls_back_to_generated_at_when_no_last_date(self):
        rep = json.loads(json.dumps(self.report))
        rep["generated_at"] = "2026-12-05 04:47 UTC"
        for srec in rep["data"].values():
            for cell in srec["cells"].values():
                cell.pop("last_date", None)
        out = self.mod.build_html(rep)
        self.assertIn('id="data-as-of">數據截至：2026-12-05<', out)


class TestPairDnaGenerator(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _load("scripts/build_pair_dna_seasonality.py")
        cls.payload = json.loads(
            (ROOT / "docs/pair_dna/pair_dna_data.json").read_text(encoding="utf-8")
        )
        cls.html = cls.mod.build_html(cls.payload)
        cls.live = (ROOT / "docs/pair_dna/index.html").read_text(encoding="utf-8")

    def test_stamp_uses_as_of_date(self):
        # deliberately not pinned to a calendar date: the weekly refresh moves it
        asof = self.payload["as_of_date"]
        self.assertRegex(asof, r"^\d{4}-\d{2}-\d{2}$")
        self.assertLessEqual(asof, (self.payload.get("generated_at") or "")[:10])
        self.assertIn('id="data-as-of">數據截至：' + asof + '<', self.html)

    def test_committed_page_equals_generator_output(self):
        self.assertEqual(self.html, self.live)

    def test_refuses_without_as_of_date(self):
        p = dict(self.payload)
        p["as_of_date"] = ""
        with self.assertRaises(ValueError):
            self.mod.build_html(p)


class TestSetFitAndTha(unittest.TestCase):
    def test_set_fit_shows_both_sources_as_of(self):
        s = (ROOT / "docs/set_fit/index.html").read_text(encoding="utf-8")
        self.assertIn('id="data-as-of"', s)
        self.assertIn("數據截至", s)
        self.assertIn('id="stamp-vol"', s)
        self.assertIn('id="stamp-dna"', s)
        self.assertIn("volatility_table_mt5.json", s)
        self.assertIn("pair_dna_data.json", s)
        # 波幅表＝逐格 last_date max；Pair DNA＝as_of_date；generated_at 只入 tooltip
        self.assertIn("last_date", s)
        self.assertIn("as_of_date", s)
        self.assertIn("generated_at: ", s)

    def test_tha_marked_na_no_source(self):
        for f in ("index.html", "v51.html", "v52.html"):
            s = (ROOT / "docs/tha" / f).read_text(encoding="utf-8")
            self.assertIn('id="data-as-of"', s, f)
            self.assertRegex(s, r"數據截至：N/A（無獨立源", f)
            self.assertEqual(s.count("fetch("), 0, f)

    def test_vol_json_has_max_last_date_matching_page(self):
        report = json.loads(
            (ROOT / "docs/volatility_table/volatility_table_mt5.json").read_text(encoding="utf-8")
        )
        page = (ROOT / "docs/volatility_table/index.html").read_text(encoding="utf-8")
        m = re.search(r'id="data-as-of">數據截至：(\d{4}-\d{2}-\d{2})<', page)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), _max_last_date(report))


if __name__ == "__main__":
    unittest.main()
