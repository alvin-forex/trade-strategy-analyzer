"""BompBibala .set baseline and checker — card #41 PR2 (O3 / A6).

Companion to ``test_bompbibala_contract.py`` (PR1). PR1 pinned the source; this
file pins the parameter side of the card:

* the tester .set that AC's acceptance run saved on 2026.11.26 04:20:44 (kept
  verbatim in ``specs/BompBibala_values_before.md``) has exactly the 33 input
  keys of the current source — no key was lost in the v1.01 abbreviation
  restore or the v1.04 rename — and differs from the source defaults in exactly
  the two identity values the rename map says to back-fill;
* ``baseline()`` keeps 31 lines byte-for-byte, back-fills those two, and the
  result equals the source defaults for all 33 inputs;
* the committed ``ea_skeleton/sets/BompBibala_baseline.set`` is byte-identical
  to what ``baseline()`` produces today, so it cannot drift from the source
  (a version bump or any input change turns this red until it is regenerated);
* ``compare()`` catches the four ways a .set goes stale: missing key, unknown
  key, duplicate key, type error — plus value differences under ``--strict``;
* the CLI exits 0 / 1 / 3 / 2 as documented, and reads UTF-16 (the format the
  terminal itself saves) as well as plain ANSI.

The half of A6 that needs a terminal (Expert properties -> Load -> 33 rows ->
Save -> ``check --strict``) is spelled out in ``ea_skeleton/DEPLOY_CHECKLIST.md``.
"""

from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from engine import bompbibala_set as bs  # noqa: E402

BASELINE_PATH = os.path.join(REPO_ROOT, "ea_skeleton", "sets", "BompBibala_baseline.set")
README_PATH = os.path.join(REPO_ROOT, "ea_skeleton", "README.md")
CHECKLIST_PATH = os.path.join(REPO_ROOT, "ea_skeleton", "DEPLOY_CHECKLIST.md")

EXPECTED_GROUPS = [
    "General",
    "DD Guard — Account",
    "Symbol Guard",
    "News Guard",
    "Diagnostics",
    "Lot Sizing",
    "Backtest",
    "Signal",
    "Exit",
]
BACKFILL_DIFFS = [
    ("InpEaName", '"BompBibala"', "ExtraCCYPower_EA"),
    ("InpLogBaseName", '"BompBibala"', "ExtraCCYPower_EA"),
]


def _param_lines(text: str) -> list[str]:
    return [e["raw"] for e in bs.parse_set(text) if e["kind"] == "param"]


def _cli(argv: list[str]) -> int:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        return bs.main(argv)


class _Shared(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = bs.read_source()
        cls.inputs = bs.parse_inputs(cls.src)
        cls.hist = bs.historical_set_text()
        cls.baseline = bs.baseline(cls.src, cls.hist)


class TestSourceInputs(_Shared):
    def test_33_inputs_in_9_groups_in_order(self):
        self.assertEqual(len(self.inputs), 33)
        seen = []
        for i in self.inputs:
            if not seen or seen[-1] != i["group"]:
                seen.append(i["group"])
        self.assertEqual(seen, EXPECTED_GROUPS)

    def test_names_unique_and_defaults_typed(self):
        names = [i["name"] for i in self.inputs]
        self.assertEqual(len(set(names)), 33)
        by = {i["name"]: bs.typed(i["type"], i["default"]) for i in self.inputs}
        self.assertEqual(by["InpEaName"], "BompBibala")
        self.assertIs(by["InpDdGuardEnable"], False)
        self.assertEqual(by["InpMagicNumber"], 241123)
        self.assertEqual(by["InpBaseLot"], 0.01)
        self.assertEqual(by["InpWorkTimeframe"], 0)          # PERIOD_CURRENT
        self.assertEqual(by["InpFastPowerTF"], 16385)        # PERIOD_H1
        self.assertEqual(by["InpSlowPowerTF"], 16388)        # PERIOD_H4
        self.assertEqual(by["InpPowerDir"], "ccy_power")

    def test_source_version_is_105(self):
        self.assertEqual(bs.source_version(self.src), "1.05")


class TestHistoricalTesterSet(_Shared):
    """A6, file half: the 2026.11.26 .set against today's source."""

    def test_33_keys_match_the_source_exactly(self):
        rep = bs.compare(self.inputs, bs.parse_set(self.hist))
        self.assertEqual((rep["n_inputs"], rep["n_params"]), (33, 33))
        for key in ("missing", "unknown", "duplicate", "type_errors"):
            self.assertEqual(rep[key], [], key)

    def test_only_the_two_identity_values_differ(self):
        rep = bs.compare(self.inputs, bs.parse_set(self.hist))
        self.assertEqual(rep["diffs"], BACKFILL_DIFFS)

    def test_timeframe_constants_corroborated_by_the_tester_set(self):
        vals = {e["key"]: e["value"] for e in bs.parse_set(self.hist) if e["kind"] == "param"}
        self.assertEqual(int(vals["InpFastPowerTF"]), bs.TF_CONST["PERIOD_H1"])
        self.assertEqual(int(vals["InpSlowPowerTF"]), bs.TF_CONST["PERIOD_H4"])
        self.assertEqual(int(vals["InpWorkTimeframe"]), bs.TF_CONST["PERIOD_CURRENT"])


class TestBaselineText(_Shared):
    def test_31_param_lines_are_byte_for_byte(self):
        old = _param_lines(self.hist)
        new = _param_lines(self.baseline)
        self.assertEqual(len(new), 33)
        untouched_old = [l for l in old if l.split("=", 1)[0] not in bs.BACKFILL]
        untouched_new = [l for l in new if l.split("=", 1)[0] not in bs.BACKFILL]
        self.assertEqual(len(untouched_old), 31)
        self.assertEqual(untouched_new, untouched_old)

    def test_backfill_is_exactly_the_rename_map_rule(self):
        new = dict(l.split("=", 1) for l in _param_lines(self.baseline))
        self.assertEqual(new["InpEaName"], "BompBibala")
        self.assertEqual(new["InpLogBaseName"], "BompBibala")
        self.assertEqual(bs.BACKFILL, {"InpEaName": "BompBibala", "InpLogBaseName": "BompBibala"})

    def test_baseline_equals_source_defaults_for_all_33(self):
        rep = bs.compare(self.inputs, bs.parse_set(self.baseline))
        self.assertEqual(rep["diffs"], [])
        for key in ("missing", "unknown", "duplicate", "type_errors"):
            self.assertEqual(rep[key], [], key)

    def test_ascii_only_with_version_header(self):
        self.assertEqual(self.baseline.encode("ascii", errors="strict").decode("ascii"),
                         self.baseline)
        first = self.baseline.splitlines()[0]
        self.assertIn(f"BompBibala v{bs.source_version(self.src)} baseline .set", first)

    def test_group_headers_kept_in_source_order(self):
        heads = [l for l in self.baseline.splitlines() if l.startswith("; ")]
        self.assertEqual(len(heads), 4 + 9, "4 條自家 header ＋ 9 個 group header")
        self.assertEqual(heads[4:], ["; " + g.replace("—", "-") for g in EXPECTED_GROUPS])


class TestCommittedBaselineFile(_Shared):
    def test_file_is_byte_identical_to_generated(self):
        with open(BASELINE_PATH, "rb") as fh:
            raw = fh.read()
        self.assertEqual(raw, self.baseline.encode("ascii"))

    def test_cli_strict_check_passes_on_committed_file(self):
        self.assertEqual(_cli(["check", BASELINE_PATH, "--strict"]), 0)


class TestCompareDetectsStaleness(_Shared):
    def _mutated(self, drop=None, add=(), replace=None):
        lines = _param_lines(self.baseline)
        if drop:
            lines = [l for l in lines if l.split("=", 1)[0] != drop]
        for a in add:
            lines.append(a)
        if replace:
            old, new = replace
            lines = [new if l == old else l for l in lines]
        return "\n".join(lines) + "\n"

    def test_missing_key(self):
        rep = bs.compare(self.inputs, bs.parse_set(self._mutated(drop="InpSlR")))
        self.assertEqual(rep["missing"], ["InpSlR"])

    def test_unknown_key(self):
        rep = bs.compare(self.inputs, bs.parse_set(self._mutated(add=["InpFoo=1"])))
        self.assertEqual(rep["unknown"], ["InpFoo"])

    def test_duplicate_key(self):
        rep = bs.compare(self.inputs, bs.parse_set(self._mutated(add=["InpSlR=0.5"])))
        self.assertEqual(rep["duplicate"], ["InpSlR"])

    def test_type_errors(self):
        rep = bs.compare(self.inputs, bs.parse_set(self._mutated(
            replace=("InpBaseLot=0.01||0.01||0.001000||0.100000||N", "InpBaseLot=abc"),
            add=["InpDdGuardEnable=maybe"])))
        self.assertEqual([t[0] for t in rep["type_errors"]], ["InpBaseLot", "InpDdGuardEnable"])

    def test_value_difference(self):
        rep = bs.compare(self.inputs, bs.parse_set(self._mutated(
            replace=("InpSlR=0.5||0.5||0.050000||5.000000||N", "InpSlR=0.6"))))
        self.assertEqual(rep["diffs"], [("InpSlR", "0.5", "0.6")])

    def test_numeric_formatting_is_not_a_difference(self):
        rep = bs.compare(self.inputs, bs.parse_set(self._mutated(
            replace=("InpSlR=0.5||0.5||0.050000||5.000000||N", "InpSlR=0.5000"))))
        self.assertEqual(rep["diffs"], [])


class TestCli(_Shared):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.hist_file = Path(self.tmp.name) / "hist.set"
        self.hist_file.write_text(self.hist, encoding="utf-8", newline="\n")

    def test_exit_0_when_clean_and_1_when_only_values_differ_strict(self):
        self.assertEqual(_cli(["check", str(self.hist_file)]), 0)
        self.assertEqual(_cli(["check", str(self.hist_file), "--strict"]), 1)
        self.assertEqual(_cli(["check", BASELINE_PATH, "--strict"]), 0)

    def test_exit_3_on_structural_problem(self):
        p = Path(self.tmp.name) / "stale.set"
        p.write_text("InpSlR=0.5\nInpFoo=1\n", encoding="utf-8")
        self.assertEqual(_cli(["check", str(p)]), 3)

    def test_exit_2_when_unreadable(self):
        self.assertEqual(_cli(["check", str(Path(self.tmp.name) / "nope.set")]), 2)

    def test_baseline_out_matches_committed_file(self):
        out = Path(self.tmp.name) / "nested" / "BompBibala_baseline.set"
        self.assertEqual(_cli(["baseline", "--out", str(out)]), 0)
        with open(out, "rb") as fh:
            self.assertEqual(fh.read(), self.baseline.encode("ascii"))


class TestReadSetText(_Shared):
    """MT5 saves presets as UTF-16LE with BOM; hand-made ones are ANSI."""

    def _count(self, encoding: str, bom: bytes = b"") -> int:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.set"
            p.write_bytes(bom + self.baseline.encode(encoding))
            return len(_param_lines(bs.read_set_text(p)))

    def test_utf16le_with_bom(self):
        self.assertEqual(self._count("utf-16-le", b"\xff\xfe"), 33)

    def test_utf8_with_bom_and_plain(self):
        self.assertEqual(self._count("utf-8", b"\xef\xbb\xbf"), 33)
        self.assertEqual(self._count("utf-8"), 33)

    def test_cp1252_fallback_keeps_keys(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "ansi.set"
            p.write_bytes(("; caf\xe9\n" + self.baseline).encode("cp1252"))
            self.assertEqual(len(_param_lines(bs.read_set_text(p))), 33)


class TestDocsPointAtTheBaseline(unittest.TestCase):
    """README / checklist must tell the human lane where the .set and the gate are."""

    @classmethod
    def setUpClass(cls):
        with open(README_PATH, encoding="utf-8") as fh:
            cls.readme = fh.read()
        with open(CHECKLIST_PATH, encoding="utf-8") as fh:
            cls.checklist = fh.read()

    def test_readme_names_baseline_and_tool(self):
        self.assertIn("sets/BompBibala_baseline.set", self.readme)
        self.assertIn("engine.bompbibala_set", self.readme)

    def test_readme_no_longer_claims_no_set_exists(self):
        self.assertNotIn("未有對應的真 SET 檔", self.readme)

    def test_checklist_covers_a6_and_human_gates(self):
        self.assertIn("sets/BompBibala_baseline.set", self.checklist)
        self.assertIn("engine.bompbibala_set", self.checklist)
        self.assertIn("A6", self.checklist)
        self.assertIn("B7", self.checklist)
        self.assertIn("B8", self.checklist)


if __name__ == "__main__":
    unittest.main()
