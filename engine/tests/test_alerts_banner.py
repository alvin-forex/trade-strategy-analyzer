"""`engine/alerts_banner.py` 的測試（卡 #136）。

測試只碰純函數，唯一例外係 `dump`／`write_if_changed` 用 tempfile——
`write_if_changed` 的「無變更唔寫檔」係有 bug 會靜靜哋翻新 blob 的地方，
值得真讀真寫一次。
"""

import json
import os
import tempfile
import unittest
from datetime import date

from engine import alerts_banner as ab


def _item(**over):
    base = {
        "id": "demo-item",
        "severity": "info",
        "scope": ["all"],
        "title": "示範標題",
        "text": "示範內容",
        "source": "測試",
    }
    base.update(over)
    return base


class PageGroupTest(unittest.TestCase):
    """頁面分組——JS 側 `pageGroup()` 要同呢個函數一致。"""

    def test_root_index_is_home(self):
        self.assertEqual(ab.page_group("docs/index.html"), "home")

    def test_bare_index_is_home(self):
        self.assertEqual(ab.page_group("index.html"), "home")
        self.assertEqual(ab.page_group(""), "home")

    def test_shell_is_home(self):
        self.assertEqual(ab.page_group("docs/shell.html"), "home")

    def test_portfolios(self):
        self.assertEqual(
            ab.page_group("docs/portfolios/portfolio_P1.html"), "portfolios"
        )

    def test_ccy_power(self):
        self.assertEqual(ab.page_group("docs/ccy_power/index.html"), "ccy_power")

    def test_martingale(self):
        self.assertEqual(ab.page_group("docs/martingale/foo.html"), "martingale")

    def test_unknown_dir_is_other(self):
        self.assertEqual(ab.page_group("docs/reports/signal_1.html"), "other")

    def test_pages_prefix_is_stripped(self):
        """GitHub Pages 專案站路徑帶 /trade-strategy-analyzer/ 前綴。"""
        self.assertEqual(
            ab.page_group("/trade-strategy-analyzer/portfolios/p1.html"),
            "portfolios",
        )

    def test_windows_separator(self):
        self.assertEqual(
            ab.page_group("docs\\portfolios\\portfolio_P1.html"), "portfolios"
        )

    def test_uppercase_is_lowered(self):
        self.assertEqual(ab.page_group("DOCS/Portfolios/P1.HTML"), "portfolios")


class ValidateTest(unittest.TestCase):
    """schema 驗證——一次列全部錯誤，唔好逐個 exception 彈。"""

    def test_clean_payload_has_no_errors(self):
        self.assertEqual(ab.validate({"alerts": [_item()]}), [])

    def test_top_level_must_be_object(self):
        errors = ab.validate([_item()])
        self.assertEqual(len(errors), 1)
        self.assertIn("頂層必須係 object", errors[0])

    def test_alerts_must_be_array(self):
        self.assertEqual(
            ab.validate({"alerts": "nope"}), ["`alerts` 必須係 array"]
        )

    def test_missing_alerts_key(self):
        self.assertEqual(ab.validate({}), ["`alerts` 必須係 array"])

    def test_empty_array_is_rejected(self):
        """空 array 唔算合格——要收工就成個檔刪。"""
        errors = ab.validate({"alerts": []})
        self.assertEqual(len(errors), 1)
        self.assertIn("唔可以空空如也", errors[0])

    def test_missing_required_field(self):
        item = _item()
        del item["title"]
        errors = ab.validate({"alerts": [item]})
        self.assertTrue(any("alerts[0].title" in e for e in errors), errors)

    def test_blank_required_field_is_missing(self):
        errors = ab.validate({"alerts": [_item(source="   ")]})
        self.assertTrue(any("alerts[0].source" in e for e in errors), errors)

    def test_bad_severity(self):
        errors = ab.validate({"alerts": [_item(severity="urgent")]})
        self.assertTrue(any("severity" in e and "urgent" in e for e in errors), errors)

    def test_bad_scope_value(self):
        errors = ab.validate({"alerts": [_item(scope=["all", "nowhere"])]})
        self.assertTrue(any("nowhere" in e for e in errors), errors)

    def test_empty_scope_is_rejected(self):
        errors = ab.validate({"alerts": [_item(scope=[])]})
        self.assertTrue(any("scope 必須係非空 array" in e for e in errors), errors)

    def test_scope_must_be_list_not_string(self):
        errors = ab.validate({"alerts": [_item(scope="all")]})
        self.assertTrue(any("非空 array" in e for e in errors), errors)

    def test_duplicate_ids_are_reported_with_position(self):
        errors = ab.validate({"alerts": [_item(), _item()]})
        dup = [e for e in errors if "撞名" in e]
        self.assertEqual(len(dup), 1, errors)
        self.assertIn("alerts[1].id", dup[0])
        self.assertIn("alerts[0]", dup[0])

    def test_id_must_be_kebab_case(self):
        errors = ab.validate({"alerts": [_item(id="Bad_ID")]})
        self.assertTrue(any("kebab-case" in e for e in errors), errors)

    def test_bool_fields_must_be_bool(self):
        errors = ab.validate({"alerts": [_item(verified="yes")]})
        self.assertTrue(any("verified" in e and "boolean" in e for e in errors), errors)

    def test_updated_must_be_iso_date(self):
        errors = ab.validate({"alerts": [_item(updated="2026/12/13")]})
        self.assertTrue(any("YYYY-MM-DD" in e for e in errors), errors)

    def test_updated_must_be_real_date(self):
        errors = ab.validate({"alerts": [_item(updated="2026-02-30")]})
        self.assertTrue(any("唔係真實日期" in e for e in errors), errors)

    def test_multiple_errors_all_reported(self):
        """三個獨立錯誤要一次全部列出（唔止第一個）。"""
        errors = ab.validate({"alerts": [_item(severity="X", id="Y", updated="Z")]})
        text = " | ".join(errors)
        self.assertIn("severity", text)
        self.assertIn("kebab-case", text)
        self.assertIn("YYYY-MM-DD", text)

    def test_non_object_item(self):
        errors = ab.validate({"alerts": ["oops"]})
        self.assertTrue(any("alerts[0] 必須係 object" in e for e in errors), errors)


class FilterTest(unittest.TestCase):
    """頁面篩選——scope 含 all 或該頁 group 就顯示。"""

    def _payload(self):
        return {
            "alerts": [
                _item(id="global", scope=["all"]),
                _item(id="home-only", scope=["home"]),
                _item(id="portfolio-only", scope=["portfolios"]),
                _item(id="off", scope=["all"], enabled=False),
            ]
        }

    def test_all_scope_shows_everywhere(self):
        out = ab.filter_for_page(self._payload(), "docs/reports/x.html")
        self.assertEqual([i["id"] for i in out], ["global"])

    def test_home_scope_on_home(self):
        out = ab.filter_for_page(self._payload(), "docs/index.html")
        self.assertEqual([i["id"] for i in out], ["global", "home-only"])

    def test_portfolio_scope_on_portfolio(self):
        out = ab.filter_for_page(
            self._payload(), "docs/portfolios/portfolio_P1.html"
        )
        self.assertEqual([i["id"] for i in out], ["global", "portfolio-only"])

    def test_disabled_item_never_shows(self):
        for path in ("docs/index.html", "docs/reports/x.html"):
            ids = [i["id"] for i in ab.filter_for_page(self._payload(), path)]
            self.assertNotIn("off", ids)

    def test_order_preserved(self):
        payload = {"alerts": [_item(id="a"), _item(id="b"), _item(id="c")]}
        self.assertEqual(
            [i["id"] for i in ab.filter_for_page(payload, "docs/index.html")],
            ["a", "b", "c"],
        )

    def test_missing_alerts_key_is_empty(self):
        self.assertEqual(ab.filter_for_page({}, "docs/index.html"), [])

    def test_non_dict_items_skipped(self):
        payload = {"alerts": ["junk", _item(id="ok")]}
        self.assertEqual(
            [i["id"] for i in ab.filter_for_page(payload, "docs/index.html")], ["ok"]
        )


class RenderTest(unittest.TestCase):
    """HTML 渲染——全部文字必須轉義。"""

    def test_empty_input_renders_nothing(self):
        self.assertEqual(ab.render_html([]), "")
        self.assertEqual(ab.render_section([]), "")

    def test_severity_becomes_class(self):
        html = ab.render_html([_item(id="a", severity="critical")])
        self.assertIn("tsa-alert-critical", html)
        self.assertIn('data-alert-id="a"', html)

    def test_title_and_text_present(self):
        html = ab.render_html([_item(title="標題", text="內容")])
        self.assertIn("標題", html)
        self.assertIn("內容", html)

    def test_html_is_escaped(self):
        html = ab.render_html([_item(title="<script>x</script>", text="a & b")])
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("a &amp; b", html)

    def test_id_escaped_in_attribute(self):
        html = ab.render_html([_item(id='a"b')])
        self.assertIn('data-alert-id="a&quot;b"', html)

    def test_caveat_rendered(self):
        html = ab.render_html([_item(caveat="時區差 6 小時")])
        self.assertIn("tsa-alert-caveat", html)
        self.assertIn("時區差 6 小時", html)

    def test_unverified_marker(self):
        html = ab.render_html([_item(verified=False)])
        self.assertIn("待回測確認", html)

    def test_verified_true_has_no_marker(self):
        html = ab.render_html([_item(verified=True)])
        self.assertNotIn("待回測確認", html)

    def test_missing_verified_has_no_marker(self):
        """冇寫 verified 就當已核實——唔好無故加紅字。"""
        self.assertNotIn("待回測確認", ab.render_html([_item()]))

    def test_source_label_rendered(self):
        """#153：公開頁只出 `source_label` 短標籤。"""
        html = ab.render_html([_item(source="AE for_bt/20261212_TSA_LiveWinners_Tuned/x.set",
                                     source_label="BT 參數檔")])
        self.assertIn("來源：BT 參數檔", html)

    def test_internal_source_never_rendered(self):
        """#153 審查 4.2：來源行喺公開頁露出「卡 #136」「AE for_bt/…set」——唔可以再出。"""
        html = ab.render_html([_item(source="卡 #136 內容清單／AE for_bt/20261212/[M30].set")])
        self.assertNotIn("卡 #136", html)
        self.assertNotIn("AE for_bt", html)
        self.assertNotIn("tsa-alert-src", html)          # 冇短標籤就成個來源 span 都唔出

    def test_section_is_a_panel_with_read_all_button(self):
        """#153 方案 B：冇 body 頂橫幅、冇「× 收起」；係 sidebar 🔔 點開嘅面板＋「全部已讀」。"""
        html = ab.render_section([_item()])
        self.assertIn("tsa-alert-panel", html)
        self.assertIn("策略提示", html)
        self.assertIn("tsa-alert-readall", html)
        self.assertNotIn("tsa-alert-banner", html)
        self.assertNotIn("tsa-alert-close", html)

    def test_section_stamp_uses_given_date(self):
        html = ab.render_section([_item()], today=date(2026, 12, 13))
        self.assertIn('data-rendered="2026-12-13"', html)

    def test_item_without_optional_fields_ok(self):
        """`source` 係必填（schema 要求）但只係內部記錄，冇 `source_label` 就冇來源行；
        caveat／unverified 呢兩個可選欄冇寫就唔應該出現。"""
        html = ab.render_html([_item()])
        self.assertNotIn("tsa-alert-caveat", html)
        self.assertNotIn("待回測確認", html)


class ExpiryAndStampTest(unittest.TestCase):
    """#153：`expires`（預設 updated + 14 日）同「更新 MM-DD」。"""

    def test_default_expiry_is_updated_plus_14_days(self):
        self.assertEqual(ab.effective_expiry(_item(updated="2026-12-13")), date(2026, 12, 27))

    def test_explicit_expiry_wins(self):
        item = _item(updated="2026-12-13", expires="2027-01-31")
        self.assertEqual(ab.effective_expiry(item), date(2027, 1, 31))

    def test_no_updated_never_expires(self):
        self.assertIsNone(ab.effective_expiry(_item()))
        self.assertTrue(ab.is_active(_item(), date(2099, 1, 1)))

    def test_expiry_day_is_inclusive(self):
        item = _item(updated="2026-12-13")
        self.assertTrue(ab.is_active(item, date(2026, 12, 27)))     # 「有效至」嗰日仲顯示
        self.assertFalse(ab.is_active(item, date(2026, 12, 28)))    # 第二日落架

    def test_expired_item_is_not_rendered(self):
        html = ab.render_html([_item(updated="2026-01-01")], today=date(2026, 6, 1))
        self.assertEqual(html, "")

    def test_active_for_page_drops_expired_keeps_live(self):
        alerts = {"alerts": [_item(id="old", updated="2026-01-01"), _item(id="new", updated="2026-12-13")]}
        live = ab.active_for_page(alerts, "docs/index.html", today=date(2026, 12, 20))
        self.assertEqual([a["id"] for a in live], ["new"])

    def test_updated_stamp_rendered(self):
        html = ab.render_html([_item(updated="2026-12-13")], today=date(2026, 12, 20))
        self.assertIn("更新 12-13", html)
        self.assertNotIn("tsa-alert-updated", ab.render_html([_item()], today=date(2026, 12, 20)))

    def test_validate_rejects_bad_expires_and_blank_label(self):
        bad = {"alerts": [_item(expires="2026/12/27"), _item(id="b", expires="2026-13-40"),
                          _item(id="c", updated="2026-12-13", expires="2026-12-01"),
                          _item(id="d", source_label="   ")]}
        errs = ab.validate(bad)
        self.assertEqual(len(errs), 4, errs)
        self.assertTrue(any("expires `2026/12/27`" in e for e in errs), errs)
        self.assertTrue(any("唔係真實日期" in e for e in errs), errs)
        self.assertTrue(any("早過 updated" in e for e in errs), errs)
        self.assertTrue(any("source_label" in e for e in errs), errs)

    def test_validate_accepts_good_expires_and_label(self):
        self.assertEqual(ab.validate({"alerts": [_item(updated="2026-12-13", expires="2026-12-27",
                                                      source_label="AGY 回測分析")]}), [])


class TokenContrastTest(unittest.TestCase):
    """#153 DoD「對比度 ≥ 4.5:1」——用真 token 值計，唔靠肉眼。"""

    PALETTE = {
        "dark": {"--bg": "#0F1520", "--bg-card": "#161E2E", "--text": "#E6EDF5", "--text2": "#A8B4C4", "--primary": "#5CA8FF"},
        "light": {"--bg": "#F1F5F9", "--bg-card": "#FFFFFF", "--text": "#1E293B", "--text2": "#64748B", "--primary": "#2563EB"},
    }

    @staticmethod
    def _lum(hex_color: str) -> float:
        def chan(h: str) -> float:
            c = int(h, 16) / 255.0
            return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
        return 0.2126 * chan(hex_color[1:3]) + 0.7152 * chan(hex_color[3:5]) + 0.0722 * chan(hex_color[5:7])

    @classmethod
    def _contrast(cls, a: str, b: str) -> float:
        la, lb = cls._lum(a), cls._lum(b)
        hi, lo = max(la, lb), min(la, lb)
        return (hi + 0.05) / (lo + 0.05)

    def test_palette_matches_tsa_tokens(self):
        css = (os.path.join(os.path.dirname(__file__), "..", "..", "docs", "tsa_tokens.css"))
        with open(css, encoding="utf-8") as fh:
            text = fh.read()
        for theme, tokens in self.PALETTE.items():
            for name, value in tokens.items():
                self.assertIn("%s:%s" % (name, value.lower()), text.replace(" ", "").lower(),
                              "%s %s moved — update PALETTE (and re-check contrast)" % (theme, name))

    def test_pairs_used_by_the_bell_pass_4_5_in_both_themes(self):
        for theme, t in self.PALETTE.items():
            for fg, bg in (("--text", "--bg-card"), ("--text2", "--bg-card"), ("--bg-card", "--primary")):
                ratio = self._contrast(t[fg], t[bg])
                self.assertGreaterEqual(ratio, 4.5, "%s: %s on %s = %.2f" % (theme, fg, bg, ratio))


class DumpTest(unittest.TestCase):
    """序列化——中文不轉義、縮進 2、結尾單一換行。"""

    def test_chinese_not_escaped(self):
        out = ab.dump({"alerts": [_item(title="中文標題")]})
        self.assertIn("中文標題", out)
        self.assertNotIn("\\u", out)

    def test_trailing_newline_exactly_one(self):
        out = ab.dump({"alerts": [_item()]})
        self.assertTrue(out.endswith("\n"))
        self.assertFalse(out.endswith("\n\n"))

    def test_round_trip(self):
        payload = {"alerts": [_item()]}
        self.assertEqual(json.loads(ab.dump(payload)), payload)


class WriteIfChangedTest(unittest.TestCase):
    """`write_if_changed` —— 無變更唔寫檔（否則每次重生成都翻新 blob）。"""

    def test_first_write_creates_file(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "alerts.json")
            self.assertTrue(ab.write_if_changed(path, "{}\n"))
            with open(path, encoding="utf-8") as fh:
                self.assertEqual(fh.read(), "{}\n")

    def test_identical_content_not_rewritten(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "alerts.json")
            ab.write_if_changed(path, "{}\n")
            mtime_before = os.stat(path).st_mtime_ns
            self.assertFalse(ab.write_if_changed(path, "{}\n"))
            self.assertEqual(os.stat(path).st_mtime_ns, mtime_before)

    def test_changed_content_is_written(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "alerts.json")
            ab.write_if_changed(path, '{"a": 1}\n')
            self.assertTrue(ab.write_if_changed(path, '{"a": 2}\n'))
            with open(path, encoding="utf-8") as fh:
                self.assertEqual(fh.read(), '{"a": 2}\n')

    def test_written_file_has_lf_not_crlf(self):
        """Windows 上開檔要 newline='\\n'，否則 CRLF 令 blob 同 CI 唔一致。"""
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "alerts.json")
            ab.write_if_changed(path, '{"a": 1}\n')
            with open(path, "rb") as fh:
                self.assertNotIn(b"\r\n", fh.read())


class CliTest(unittest.TestCase):
    """CLI 三種模式——`--check` 唔會出 HTML，`--emit` 會篩頁面。"""

    def _write(self, td, payload):
        path = os.path.join(td, "alerts.json")
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(ab.dump(payload))
        return path

    def test_check_clean_returns_zero(self):
        with tempfile.TemporaryDirectory() as td:
            path = self._write(td, {"alerts": [_item()]})
            self.assertEqual(ab.main([path, "--check"]), 0)

    def test_check_broken_returns_one(self):
        with tempfile.TemporaryDirectory() as td:
            path = self._write(td, {"alerts": [_item(severity="X")]})
            self.assertEqual(ab.main([path, "--check"]), 1)

    def test_missing_file_returns_two(self):
        self.assertEqual(ab.main(["no/such/file.json", "--check"]), 2)

    def test_emit_filters_by_page(self):
        import contextlib
        import io

        with tempfile.TemporaryDirectory() as td:
            path = self._write(
                td,
                {"alerts": [_item(id="g", scope=["all"]), _item(id="p", scope=["portfolios"])]},
            )
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                ab.main([path, "--emit", "docs/reports/x.html"])
            self.assertIn('data-alert-id="g"', buf.getvalue())
            self.assertNotIn('data-alert-id="p"', buf.getvalue())

    def test_all_flag_ignores_scope(self):
        import contextlib
        import io

        with tempfile.TemporaryDirectory() as td:
            path = self._write(td, {"alerts": [_item(id="p", scope=["portfolios"])]})
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                ab.main([path, "--all"])
            self.assertIn('data-alert-id="p"', buf.getvalue())


class LiveDataTest(unittest.TestCase):
    """真檔 `docs/data/alerts.json` 要過 schema 同覆蓋卡面 6 項。"""

    PATH = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        "docs",
        "data",
        "alerts.json",
    )

    def setUp(self):
        if not os.path.exists(self.PATH):
            self.skipTest("docs/data/alerts.json 未生成")
        self.alerts = ab.load(self.PATH)

    def test_passes_schema(self):
        self.assertEqual(ab.validate(self.alerts), [])

    def test_every_item_has_short_label_and_expiry(self):
        """#153：公開短標籤＋有效期末，六條都要有。"""
        for a in self.alerts["alerts"]:
            self.assertTrue(a.get("source_label", "").strip(), a["id"])
            self.assertRegex(a.get("expires", ""), r"^\d{4}-\d{2}-\d{2}$", a["id"])

    def test_public_render_shows_no_internal_source(self):
        html = ab.render_html(self.alerts["alerts"])
        for internal in ("AE for_bt", "卡 #136", "AGY BT 分析 20261213", ".set"):
            self.assertNotIn(internal, html, internal)
        self.assertEqual(html.count("tsa-alert-updated"), len(self.alerts["alerts"]))
        self.assertIn("更新 12-13", html)

    def test_covers_six_card_items(self):
        ids = {a["id"] for a in self.alerts["alerts"]}
        for expected in (
            "audchf-grid-banned",
            "xauusd-session",
            "xauusd-atr-brake",
            "mkdb-locked-m2strict-x1trail",
            "cooldown-rules",
            "weekly-profit-withdrawal",
        ):
            self.assertIn(expected, ids)

    def test_unverified_items_flagged(self):
        """三重未核實的條目（ATR／冷靜期／提取）必須標 verified: false。"""
        by_id = {a["id"]: a for a in self.alerts["alerts"]}
        for aid in ("xauusd-atr-brake", "cooldown-rules", "weekly-profit-withdrawal"):
            self.assertIs(by_id[aid].get("verified"), False, aid)

    def test_session_item_carries_timezone_caveat(self):
        by_id = {a["id"]: a for a in self.alerts["alerts"]}
        caveat = by_id["xauusd-session"].get("caveat") or ""
        self.assertIn("6 小時", caveat)

    def test_every_page_shows_something(self):
        """首頁同策略頁都要見到至少一條（否則掛咗等於冇掛）。"""
        for path in (
            "docs/index.html",
            "docs/portfolios/portfolio_P1.html",
            "docs/martingale/x.html",
            "docs/ccy_power/index.html",
            "docs/reports/x.html",
        ):
            self.assertTrue(ab.filter_for_page(self.alerts, path), path)


if __name__ == "__main__":
    unittest.main()
