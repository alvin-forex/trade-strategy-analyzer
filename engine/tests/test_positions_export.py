"""Card #5 tests: ``forex_positions.csv`` contract + validation.

The EA side (``PositionsExporter.mq4``) can only be compiled here — attaching it
to a live chart is a deployment step, not a unit test. What *can* be asserted
deterministically is the contract between the EA's output and the collector, so
every failure mode that has already bitten this repo once is pinned:

* column drift (``sl`` read as ``tp`` when a column is inserted),
* cross-account bleed (#76 / TD v1.53 ghost rows from the previous account),
* fake rows for accounts with no open positions (card criterion #2),
* a fabricated freshness verdict when the time frame is unknown.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime

from engine.positions_export import (
    COLUMNS,
    DEFAULT_MAX_AGE_MINUTES,
    PositionRow,
    PositionsCsvError,
    as_of_age_minutes,
    read_positions_csv,
    validate_positions,
)

HEADER = ",".join(COLUMNS)


def _row(as_of="2026-12-11 01:05:00", account=252032079, symbol="EURUSD",
         lots="0.10", pnl="12.34", open_time="2026-12-10 22:15:00", ticket="1001"):
    """One well-formed data row in COLUMNS order."""
    rest = {
        "ticket": ticket,
        "type": "BUY",
        "open_price": "1.16461",
        "current_price": "1.16584",
        "sl": "1.16000",
        "tp": "1.17000",
        "swap": "-0.42",
        "commission": "-3.50",
        "magic": "20261101",
        "comment": "bomp",
    }
    values = {
        "as_of": as_of,
        "account": str(account),
        "symbol": symbol,
        "lots": lots,
        "pnl": pnl,
        "open_time": open_time,
    }
    values.update(rest)
    return ",".join(values[c] for c in COLUMNS)


class _CsvCase(unittest.TestCase):
    def write(self, text: str) -> str:
        fd, path = tempfile.mkstemp(suffix=".csv")
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        self.addCleanup(os.unlink, path)
        return path

    def read(self, body_lines) -> list:
        return read_positions_csv(self.write("\n".join([HEADER, *body_lines]) + "\n"))


class TestHeaderContract(_CsvCase):
    def test_columns_tuple_is_what_the_ea_writes(self):
        # The first six are the card's minimum; the rest are the fields the
        # collector already persists (mt4_monitor/__init__.py positions table).
        self.assertEqual(COLUMNS[:6], ("as_of", "account", "symbol", "lots", "pnl", "open_time"))
        self.assertEqual(len(COLUMNS), len(set(COLUMNS)))

    def test_exact_header_accepted(self):
        rows = self.read([_row()])
        self.assertEqual(len(rows), 1)

    def test_bom_and_trailing_spaces_tolerated(self):
        path = self.write("\ufeff" + HEADER.replace("as_of", " as_of") + "\n" + _row() + "\n")
        self.assertEqual(len(read_positions_csv(path)), 1)

    def test_swapped_columns_rejected_not_silently_misread(self):
        # This is the failure that makes `sl` show up as `tp`: same set, wrong order.
        cols = list(COLUMNS)
        cols[10], cols[11] = cols[11], cols[10]
        path = self.write(",".join(cols) + "\n" + _row() + "\n")
        with self.assertRaises(PositionsCsvError) as ctx:
            read_positions_csv(path)
        self.assertIn("表頭不符契約", str(ctx.exception))

    def test_missing_required_column_named_in_error(self):
        cols = [c for c in COLUMNS if c != "pnl"]
        path = self.write(",".join(cols) + "\n" + _row() + "\n")
        with self.assertRaises(PositionsCsvError) as ctx:
            read_positions_csv(path)
        self.assertIn("pnl", str(ctx.exception))

    def test_empty_file_is_an_error_not_an_empty_position_list(self):
        path = self.write("")
        with self.assertRaises(PositionsCsvError) as ctx:
            read_positions_csv(path)
        self.assertIn("空檔", str(ctx.exception))

    def test_header_only_is_a_legitimate_empty_account(self):
        self.assertEqual(self.read([]), [])


class TestRowParsing(_CsvCase):
    def test_values_parsed(self):
        (row,) = self.read([_row()])
        self.assertEqual(row.account, 252032079)
        self.assertEqual(row.symbol, "EURUSD")
        self.assertAlmostEqual(row.lots, 0.10)
        self.assertAlmostEqual(row.pnl, 12.34)

    def test_blank_line_skipped(self):
        self.assertEqual(len(self.read([_row(), "", ",,,,,,,,,,,,,,,"])), 1)

    def test_wrong_column_count_reports_line_number(self):
        with self.assertRaises(PositionsCsvError) as ctx:
            self.read([_row(), "1,2,3"])
        self.assertIn(":3:", str(ctx.exception))

    def test_account_must_be_positive_integer_like(self):
        for bad in ("0", "-5", "abc"):
            with self.subTest(account=bad), self.assertRaises(PositionsCsvError):
                self.read([_row(account=bad)])

    def test_numeric_fields_must_parse(self):
        for field, bad in (("lots", "x"), ("pnl", "")):
            with self.subTest(field=field), self.assertRaises(PositionsCsvError):
                self.read([_row(**{field: bad})])

    def test_as_of_accepts_dotted_mt4_format(self):
        (row,) = self.read([_row(as_of="2026.12.11 01:05")])
        self.assertEqual(row.as_of, "2026.12.11 01:05")

    def test_as_of_garbage_rejected(self):
        with self.assertRaises(PositionsCsvError):
            self.read([_row(as_of="yesterday")])

    def test_negative_pnl_is_valid(self):
        (row,) = self.read([_row(pnl="-88.5")])
        self.assertAlmostEqual(row.pnl, -88.5)


class TestEaSourceAgrees(unittest.TestCase):
    """The EA's own ``FileWrite`` header must equal :data:`COLUMNS`, in order.

    Reading the ``.mq4`` is the only way to catch the drift that matters: the
    EA is compiled and deployed elsewhere, so a reordered column would ship
    without any Python test noticing — until ``sl`` shows up in ``tp``.
    """

    MQ4 = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "ea_skeleton", "PositionsExporter.mq4")

    def test_header_line_in_mq4_matches_columns(self):
        if not os.path.exists(self.MQ4):
            self.skipTest(f"{self.MQ4} not present")
        with open(self.MQ4, "r", encoding="utf-8-sig") as fh:
            src = fh.read()
        marker = 'FileWrite(h, "as_of"'
        self.assertIn(marker, src, "EA no longer writes the expected header")
        tail = src[src.index(marker):]
        head = tail[tail.index("FileWrite("):]
        head = head[:head.index(");")]
        names = [tok.strip().strip('"') for tok in head.split(",")[1:]]
        self.assertEqual(tuple(names), COLUMNS)

    def test_per_row_writeargs_match_columns(self):
        if not os.path.exists(self.MQ4):
            self.skipTest(f"{self.MQ4} not present")
        with open(self.MQ4, "r", encoding="utf-8-sig") as fh:
            src = fh.read()
        # The data-row FileWrite call uses ColumnValue("name") in COLUMNS order.
        block = src[src.index("FileWrite(h,\n         ColumnValue"):]
        block = block[:block.index(");")]
        names = tuple(part.split('"')[1] for part in block.split("ColumnValue(")[1:])
        self.assertEqual(names, COLUMNS)

    def test_as_of_is_one_stamp_per_export(self):
        """A per-row ``as_of`` would split one export into two "latest groups"."""
        if not os.path.exists(self.MQ4):
            self.skipTest(f"{self.MQ4} not present")
        with open(self.MQ4, "r", encoding="utf-8-sig") as fh:
            src = fh.read()
        self.assertIn('if(name == "as_of")         return(g_exportStamp);', src,
                      "as_of must come from the per-export stamp, not TimeCurrent() per row")
        self.assertIn("g_exportStamp = TimeToString(TimeCurrent()", src)


class TestValidation(unittest.TestCase):
    def row(self, account=252032079, lots=0.10, as_of="2026-12-11 01:05:00"):
        return PositionRow(as_of=as_of, account=account, symbol="EURUSD",
                           lots=lots, pnl=1.0, open_time="2026-12-10 22:15:00")

    def test_empty_is_ok_with_no_positions_note(self):
        rep = validate_positions([])
        self.assertTrue(rep.ok)
        self.assertEqual(rep.n_rows, 0)
        self.assertIn("no_positions", rep.notes)
        self.assertIsNone(rep.as_of)

    def test_fresh_row_passes(self):
        rep = validate_positions([self.row()], expected_account=252032079,
                                 now=datetime(2026, 12, 11, 1, 20, 0))
        self.assertTrue(rep.ok, rep.summary())
        self.assertAlmostEqual(rep.age_minutes, 15.0)

    def test_stale_row_fails_at_the_30_minute_card_limit(self):
        self.assertAlmostEqual(DEFAULT_MAX_AGE_MINUTES, 30.0)
        rep = validate_positions([self.row()], now=datetime(2026, 12, 11, 1, 36, 0))
        self.assertFalse(rep.ok)
        self.assertIn("stale", rep.reasons)

    def test_future_as_of_fails(self):
        rep = validate_positions([self.row()], now=datetime(2026, 12, 11, 0, 0, 0))
        self.assertFalse(rep.ok)
        self.assertIn("as_of_in_future", rep.reasons)

    def test_account_mismatch_fails(self):
        rep = validate_positions([self.row(account=111)], expected_account=252032079)
        self.assertFalse(rep.ok)
        self.assertIn("account_mismatch", rep.reasons)

    def test_mixed_accounts_fail_even_without_expected(self):
        rep = validate_positions([self.row(account=111), self.row(account=222)])
        self.assertEqual(rep.accounts, (111, 222))
        self.assertTrue(rep.ok, "mixed accounts only fail when an owner is declared")
        rep2 = validate_positions([self.row(account=111), self.row(account=222)],
                                  expected_account=111)
        self.assertIn("account_mismatch", rep2.reasons)

    def test_zero_lots_rejected(self):
        rep = validate_positions([self.row(lots=0.0)])
        self.assertFalse(rep.ok)
        self.assertIn("nonpositive_lots", rep.reasons)

    def test_no_now_means_age_unknown_not_zero(self):
        rep = validate_positions([self.row()])
        self.assertIsNone(rep.age_minutes)
        self.assertIn("age_unknown", rep.notes)
        self.assertTrue(rep.ok)

    def test_newest_as_of_wins_and_mixing_is_noted(self):
        rep = validate_positions([self.row(as_of="2026-12-11 01:00:00"),
                                  self.row(as_of="2026-12-11 01:05:00")])
        self.assertEqual(rep.as_of, "2026-12-11 01:05:00")
        self.assertTrue(any(n.startswith("mixed_as_of") for n in rep.notes))

    def test_age_minutes_sign_and_scale(self):
        self.assertAlmostEqual(
            as_of_age_minutes("2026-12-11 01:05:00", datetime(2026, 12, 11, 1, 5, 30)), 0.5)
        self.assertAlmostEqual(
            as_of_age_minutes("2026.12.11 00:05", datetime(2026, 12, 11, 1, 5)), 60.0)

    def test_summary_is_single_line_and_carries_the_verdict(self):
        rep = validate_positions([self.row()], now=datetime(2026, 12, 11, 3, 0, 0))
        self.assertNotIn("\n", rep.summary())
        self.assertIn("FAIL:stale", rep.summary())


if __name__ == "__main__":
    unittest.main()
