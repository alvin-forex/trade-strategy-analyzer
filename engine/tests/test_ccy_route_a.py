"""`engine.ccy_route_a` 嘅測試——用合成資料，唔依賴 repo 內嘅 M1 dump。"""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from engine import ccy_route_a as ra  # noqa: E402


def _row(clone: dict, truth: dict) -> dict:
    return {"time": "t", "clone": clone, "truth": truth, "gap": {}}


class TestResiduals(unittest.TestCase):
    def test_signed_not_absolute(self):
        rows = [_row({"CAD": 1.0}, {"CAD": 2.43}),
                _row({"CAD": 3.0}, {"CAD": 2.43})]
        g = ra.residuals(rows, "CAD")
        self.assertEqual(g, [-1.43, 0.57])
        # 平均值必須係 signed（唔可以係 mean absolute）
        self.assertAlmostEqual(sum(g) / len(g), (-1.43 + 0.57) / 2, places=4)

    def test_skips_when_either_side_missing(self):
        rows = [_row({"CAD": 1.0}, {"CAD": None}),
                _row({"CAD": None}, {"CAD": 2.0}),
                _row({"CAD": 2.0}, {"CAD": 2.0})]
        self.assertEqual(ra.residuals(rows, "CAD"), [0.0])

    def test_missing_ccy_key_skipped(self):
        rows = [_row({}, {"CAD": 1.0})]
        self.assertEqual(ra.residuals(rows, "CAD"), [])

    def test_rounds_to_4dp(self):
        rows = [_row({"CAD": 1.0}, {"CAD": 2.43211})]
        self.assertEqual(ra.residuals(rows, "CAD"), [-1.4321])


class TestJumpRatio(unittest.TestCase):
    def test_clone_jumping_twice_as_much(self):
        rows = [_row({"X": 0.0}, {"X": 0.0}),
                _row({"X": 2.0}, {"X": 1.0})]
        self.assertAlmostEqual(ra.jump_ratio(rows, "X"), 2.0, places=6)

    def test_returns_none_when_truth_flat(self):
        rows = [_row({"X": 1.0}, {"X": 1.0}),
                _row({"X": 5.0}, {"X": 1.0})]
        self.assertIsNone(ra.jump_ratio(rows, "X"))

    def test_returns_none_when_single_target(self):
        rows = [_row({"X": 1.0}, {"X": 1.0})]
        self.assertIsNone(ra.jump_ratio(rows, "X"))

    def test_skips_pairs_with_missing_values(self):
        # 前兩對都因缺值被跳過；只剩 (row3,row4) 一對計入
        rows = [_row({"X": 0.0}, {"X": 0.0}),
                _row({"X": None}, {"X": 1.0}),
                _row({"X": 4.0}, {"X": 2.0}),
                _row({"X": 8.0}, {"X": 4.0})]
        self.assertAlmostEqual(ra.jump_ratio(rows, "X"), 2.0, places=6)

    def test_returns_none_when_every_pair_has_missing_value(self):
        rows = [_row({"X": 0.0}, {"X": 0.0}),
                _row({"X": None}, {"X": 1.0}),
                _row({"X": 4.0}, {"X": 2.0})]
        self.assertIsNone(ra.jump_ratio(rows, "X"))


class TestBuildReport(unittest.TestCase):
    def _result(self, per_target):
        return {"hits": 1, "total": 2, "mean_gap": 0.5, "corr": 0.9,
                "slope": 1.1, "per_target": per_target}

    def test_report_has_all_nine_ccy(self):
        rows = [_row({"CAD": 1.0, "XAU": 2.0}, {"CAD": 1.0, "XAU": 2.0}),
                _row({"CAD": 2.0, "XAU": 3.0}, {"CAD": 1.5, "XAU": 2.5})]
        rep = ra.build_report(self._result(rows))
        self.assertEqual(set(rep["per_ccy"]), set(ra.CURRENCIES_9))

    def test_empty_per_target_raises(self):
        with self.assertRaises(ra.RouteAError):
            ra.build_report(self._result([]))

    def test_scale_is_labelled(self):
        rows = [_row({"CAD": 1.0}, {"CAD": 1.0})]
        rep = ra.build_report(self._result(rows))
        self.assertEqual(rep["scale"], "0-9")


class TestFormat(unittest.TestCase):
    def test_report_labels_scale_explicitly(self):
        rows = [_row({"CAD": 1.0}, {"CAD": 1.0}),
                _row({"CAD": 2.0}, {"CAD": 1.5})]
        rep = ra.build_report({"hits": 0, "total": 2, "mean_gap": 0.5,
                               "corr": 1.0, "slope": 1.0, "per_target": rows})
        text = ra.format_report(rep)
        self.assertIn("0..9", text)
        self.assertIn("signed_mean", text)
        self.assertIn("CAD", text)

    def test_missing_value_renders_dash(self):
        rows = [_row({"CAD": None}, {"CAD": 1.0})]
        rep = ra.build_report({"hits": 0, "total": 0, "mean_gap": 0.0,
                               "corr": 0.0, "slope": 0.0, "per_target": rows})
        self.assertIn("—", ra.format_report(rep))


if __name__ == "__main__":
    unittest.main()
