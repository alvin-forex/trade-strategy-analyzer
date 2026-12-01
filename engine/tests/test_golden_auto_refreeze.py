"""`engine/golden_auto_refreeze.py` 的測試 —— 鎖住「程式變不准自動重凍」紅線。

最重要一條守衛：引擎 sha256 一變就 `DENY`，**無論輸入有冇漂移**。
呢個係老闆 12-01 19:10 揀方案 A 的前提，唔可以靜靜放寬。
"""
import json
import os
import tempfile
import unittest

from engine.golden_auto_refreeze import (
    BASELINE_FILE,
    DENY,
    ENGINE_FILE,
    ENGINE_MIRROR,
    GuardError,
    INPUTS_FILE,
    NOOP,
    REFREEZE,
    append_log,
    decide,
    engine_drift,
    input_drift,
    log_entry,
    sha256_file,
)


def _write(path, content, mode="w"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, mode, **({} if "b" in mode else {"encoding": "utf-8",
                                                     "newline": "\n"})) as fh:
        fh.write(content)
    return path


class _Fixture(unittest.TestCase):
    """造一個最小 repo：1 個 CSV、2 份引擎、inputs、baseline。"""

    CSV_REL = "downloads/forex-forest-signals-page-1.csv"
    CSV_TEXT = "Open Time,Type\n01/01/2024 00:00:00,buy\n"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.csv = _write(os.path.join(self.root, self.CSV_REL), self.CSV_TEXT)
        self.engine = _write(os.path.join(self.root, ENGINE_FILE), "// engine v1\n")
        self.mirror = _write(os.path.join(self.root, ENGINE_MIRROR), "// engine v1\n")
        self.allow_refreeze = True

    def tearDown(self):
        self.tmp.cleanup()

    def freeze(self, extra_signal=None):
        """寫 inputs ＋ baseline，令目前狀態『已凍結』。"""
        signals = [{"id": "1", "csv": self.CSV_REL,
                    "csv_sha256": sha256_file(self.csv)}]
        if extra_signal:
            signals.append(extra_signal)
        _write(os.path.join(self.root, INPUTS_FILE),
               json.dumps({"signals": signals}, indent=2))
        _write(os.path.join(self.root, BASELINE_FILE),
               json.dumps({"engine_sha256": sha256_file(self.engine),
                           "frozen_at": "2026-12-01T00:00:00.000Z",
                           "git_commit": "abc123",
                           "signals_frozen": 1}, indent=2))


class NoopTests(_Fixture):
    def test_nothing_changed_is_noop(self):
        self.freeze()
        got = decide(self.root)
        self.assertEqual(got["action"], NOOP)
        self.assertFalse(got["engine_drift"])
        self.assertEqual(got["input_drift"], [])

    def test_noop_leaves_files_untouched(self):
        self.freeze()
        before = sha256_file(os.path.join(self.root, BASELINE_FILE))
        decide(self.root)
        self.assertEqual(sha256_file(os.path.join(self.root, BASELINE_FILE)), before)


class RefreezeTests(_Fixture):
    def test_csv_change_requests_refreeze(self):
        self.freeze()
        _write(self.csv, self.CSV_TEXT + "01/02/2024 00:00:00,sell\n")
        got = decide(self.root)
        self.assertEqual(got["action"], REFREEZE)
        self.assertEqual(got["input_drift"], ["1"])
        self.assertFalse(got["engine_drift"])

    def test_missing_csv_counts_as_drift(self):
        self.freeze()
        os.remove(self.csv)
        self.assertEqual(decide(self.root)["action"], REFREEZE)

    def test_no_csv_status_is_skipped(self):
        self.freeze(extra_signal={"id": "2", "csv": "downloads/missing.csv",
                                  "status": "no_csv"})
        self.assertEqual(decide(self.root)["action"], NOOP)

    def test_decide_never_writes_baseline(self):
        """`decide()` 只判斷，唔准有副作用。"""
        self.freeze()
        _write(self.csv, self.CSV_TEXT + "x\n")
        before = sha256_file(os.path.join(self.root, BASELINE_FILE))
        decide(self.root)
        self.assertEqual(sha256_file(os.path.join(self.root, BASELINE_FILE)), before)


class DenyTests(_Fixture):
    """🔴 紅線：引擎一變就 DENY。"""

    def test_engine_change_denies_even_with_input_drift(self):
        self.freeze()
        _write(self.engine, "// engine v2 BROKEN\n")
        _write(self.csv, self.CSV_TEXT + "x\n")
        got = decide(self.root)
        self.assertEqual(got["action"], DENY)
        self.assertTrue(got["engine_drift"])
        self.assertEqual(got["input_drift"], ["1"])

    def test_engine_change_denies_without_input_drift(self):
        self.freeze()
        _write(self.engine, "// engine v2\n")
        got = decide(self.root)
        self.assertEqual(got["action"], DENY)

    def test_mirror_only_change_denies(self):
        """只改 docs/ 那份都要攔 —— golden 只 require root，呢個係靜默漏洞。"""
        self.freeze()
        root_sha = sha256_file(self.engine)
        _write(self.mirror, "// docs copy diverged\n")
        got = decide(self.root)
        self.assertEqual(got["action"], DENY)
        # root 那份冇變、mirror 變了 ⇒ 兩個 sha 應該唔同
        self.assertEqual(got["engine_sha"][ENGINE_FILE], root_sha)
        self.assertNotEqual(got["engine_sha"][ENGINE_FILE],
                            got["engine_sha"][ENGINE_MIRROR])

    def test_missing_mirror_denies(self):
        self.freeze()
        os.remove(self.mirror)
        got = decide(self.root)
        self.assertEqual(got["action"], DENY)
        self.assertIsNone(got["engine_sha"][ENGINE_MIRROR])

    def test_engine_drift_helper_reports_both_files(self):
        self.freeze()
        drifted, actual = engine_drift(self.root)
        self.assertFalse(drifted)
        self.assertEqual(set(actual), {ENGINE_FILE, ENGINE_MIRROR})


class GuardTests(_Fixture):
    def test_missing_baseline_raises(self):
        _write(os.path.join(self.root, INPUTS_FILE), json.dumps({"signals": []}))
        with self.assertRaises(GuardError):
            decide(self.root)

    def test_baseline_without_engine_sha_raises(self):
        _write(os.path.join(self.root, INPUTS_FILE), json.dumps({"signals": []}))
        _write(os.path.join(self.root, BASELINE_FILE), json.dumps({}))
        with self.assertRaises(GuardError):
            decide(self.root)

    def test_broken_json_raises(self):
        _write(os.path.join(self.root, BASELINE_FILE), "{not json")
        with self.assertRaises(GuardError):
            decide(self.root)

    def test_missing_inputs_raises(self):
        self.freeze()
        os.remove(os.path.join(self.root, INPUTS_FILE))
        with self.assertRaises(GuardError):
            decide(self.root)


class LogTests(_Fixture):
    def test_log_entry_carries_source_commit_and_baseline(self):
        self.freeze()
        got = decide(self.root)
        with open(os.path.join(self.root, BASELINE_FILE), encoding="utf-8") as fh:
            baseline = json.load(fh)
        entry = log_entry(got, "868fb420", baseline, "2026-12-01T09:00:00Z")
        self.assertEqual(entry["source_commit"], "868fb420")
        self.assertEqual(entry["action"], NOOP)
        self.assertEqual(entry["baseline_before"]["git_commit"], "abc123")
        self.assertEqual(entry["at"], "2026-12-01T09:00:00Z")

    def test_append_log_is_jsonl_appendable(self):
        path = os.path.join(self.root, "logs", "golden_auto.log")
        append_log(path, {"a": 1})
        append_log(path, {"a": 2})
        with open(path, encoding="utf-8") as fh:
            lines = [json.loads(x) for x in fh if x.strip()]
        self.assertEqual([x["a"] for x in lines], [1, 2])

    def test_log_records_drifted_ids(self):
        self.freeze()
        _write(self.csv, self.CSV_TEXT + "x\n")
        got = decide(self.root)
        entry = log_entry(got, "deadbee", {}, "2026-12-01T10:00:00Z")
        self.assertEqual(entry["drifted_ids"], ["1"])


class InputDriftTests(_Fixture):
    def test_returns_ids_not_paths(self):
        self.freeze(extra_signal={"id": "2", "csv": "downloads/missing.csv",
                                  "csv_sha256": "0" * 64})
        self.assertEqual(input_drift(self.root), ["2"])

    def test_empty_when_all_match(self):
        self.freeze()
        self.assertEqual(input_drift(self.root), [])


if __name__ == "__main__":
    unittest.main()
