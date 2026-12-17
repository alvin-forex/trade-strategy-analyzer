"""#36 slice 3：power_history／panel_samples／hst 參照層／checksum-mtime／CLI。

剩 7 項（2026-12-15 OC 轉老闆 13:42 批覆）：
  1. power_history 表（file, ts, ccy, value, source）
  2. panel_samples 表（ts, tf, ccy, value, source_img）
  3. 50 檔 .dat 入庫（header 貨幣順序、兩族 code order、冪等）
  4. hst 全量入庫（M1→m1_bar；H1/H4/D1→hst_bar 經紀商參照層）
  5. 每筆來源記 checksum／mtime（source_file；每行 file_id）
  6. data/tsa.db 單檔＋summary（大小／行數）
  7. loader CLI `python -m engine.tsa_data.load --power-history <dir> --hst <dir>`

時間框架：DB 內 ts 一律保留**來源原始 epoch 框**——
.hst／.dat 本身係 MT4 server 牆上時鐘 epoch；面板 label `YYYY.MM.DD HH:MM`
直接當 UTC parse 成同一 server 框（唔做時區換算，唔會錯 join bar）。
每檔來源框記在 source_file.ts_frame。

Run: python -m unittest engine.tests.test_tsa_data_slice3
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import sqlite3
import struct
import sys
import tempfile
import unittest
from contextlib import closing

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from engine.tests.test_tsa_data import write_hst, BASE
from engine.tsa_data import (
    SCHEMA_VERSION, SYMBOLS, init_db, summary,
)

CODES_A = ("EUR", "GBP", "AUD", "NZD", "CHF", "JPY", "XAU", "CAD", "USD")
CODES_B = ("GBP", "AUD", "NZD", "CAD", "CHF", "JPY", "XAU", "USD", "EUR")

TS0 = 1760000400  # 2025-10-09 09:00:00 UTC-ish, hour aligned
TS0 = TS0 - (TS0 % 3600)


def write_dat(path: str, codes, rows) -> None:
    """Minimal PowerHistory .dat: int32 count + 4B codes + 80B records."""
    blob = struct.pack("<i", len(codes))
    for c in codes:
        blob += c.encode("latin1").ljust(4, b"\x00")
    for stamp, vals in rows:
        blob += struct.pack("<q9d", stamp, *vals)
    with open(path, "wb") as fh:
        fh.write(blob)


def _tables(db: str):
    with closing(sqlite3.connect(db)) as cx:
        return {r[0] for r in cx.execute(
            "select name from sqlite_master where type='table'")}


class SchemaV4Tests(unittest.TestCase):
    def test_init_creates_new_tables_and_version(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "tsa.db")
            init_db(db)
            tables = _tables(db)
            for t in ("power_history", "panel_samples", "hst_bar",
                      "source_file", "m1_bar", "bar_tf"):
                self.assertIn(t, tables)
            self.assertGreaterEqual(SCHEMA_VERSION, 4)

    def test_migrate_from_v3_adds_tables_and_column(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "old.db")
            # 模擬 v3 舊 DB：舊 m1_bar 冇 src_file_id ＋ meta schema_version=3
            with closing(sqlite3.connect(db)) as cx, cx:
                cx.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
                cx.execute("INSERT INTO meta VALUES ('schema_version','3')")
                cx.execute("""CREATE TABLE m1_bar (
                    symbol TEXT NOT NULL, ts INTEGER NOT NULL,
                    open_px INTEGER NOT NULL, high_px INTEGER NOT NULL,
                    low_px INTEGER NOT NULL, close_px INTEGER NOT NULL,
                    tick_vol INTEGER NOT NULL, PRIMARY KEY (symbol, ts)) WITHOUT ROWID""")
                cx.execute("INSERT INTO m1_bar VALUES ('EURUSD', 1, 1, 1, 1, 1, 1)")
            from engine.tsa_data import migrate_db
            res = migrate_db(db)
            self.assertEqual(res["from"], 3)
            self.assertEqual(res["to"], 4)
            tables = _tables(db)
            for t in ("power_history", "panel_samples", "hst_bar", "source_file"):
                self.assertIn(t, tables)
            with closing(sqlite3.connect(db)) as cx:
                cols = {r[1] for r in cx.execute("PRAGMA table_info(m1_bar)")}
                self.assertIn("src_file_id", cols)
                ver = cx.execute(
                    "select value from meta where key='schema_version'").fetchone()[0]
                self.assertEqual(int(ver), 4)
            # idempotent
            res2 = migrate_db(db)
            self.assertEqual(res2["from"], 4)
            self.assertEqual(res2["to"], 4)

    def test_migrate_rejects_unknown_newer_version(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "x.db")
            init_db(db)
            with closing(sqlite3.connect(db)) as cx, cx:
                cx.execute("UPDATE meta SET value='99' WHERE key='schema_version'")
            from engine.tsa_data import migrate_db
            with self.assertRaises(RuntimeError):
                migrate_db(db)


class PowerHistoryTests(unittest.TestCase):
    def _make_dir(self, d):
        ph = os.path.join(d, "ph")
        os.makedirs(ph)
        # Family A order, 3 records
        write_dat(os.path.join(ph, "PowerHistory_H1_10.dat"), CODES_A, [
            (TS0, tuple(1.0 + 0.5 * i for i in range(9))),
            (TS0 + 3600, tuple(1.5 + 0.5 * i for i in range(9))),
            (TS0 + 7200, tuple(2.0 + 0.5 * i for i in range(9))),
        ])
        # Family B order, 2 records
        write_dat(os.path.join(ph, "PowerHistory_D1_2.dat"), CODES_B, [
            (TS0, tuple(0.5 * i for i in range(9))),
            (TS0 + 86400, tuple(0.25 * i for i in range(9))),
        ])
        return ph

    def test_ingest_both_code_families_maps_by_header(self):
        with tempfile.TemporaryDirectory() as d:
            ph = self._make_dir(d)
            db = os.path.join(d, "tsa.db")
            from engine.tsa_data import ingest_power_history_dir
            res = ingest_power_history_dir(ph, db)
            self.assertEqual(res["files_ingested"], 2)
            self.assertEqual(res["status"], "ok")
            self.assertEqual(res["value_rows_new"], (3 + 2) * 9)
            with closing(sqlite3.connect(db)) as cx:
                n = cx.execute("select count(*) from power_history").fetchone()[0]
                self.assertEqual(n, 45)
                # 同一 row index 0：A 檔 EUR=1.0; B 檔 EUR(第9位)=0.5*8=4.0
                a_eur = cx.execute(
                    "select value from power_history where file='PowerHistory_H1_10.dat' "
                    "and ts=? and ccy='EUR'", (TS0,)).fetchone()[0]
                b_eur = cx.execute(
                    "select value from power_history where file='PowerHistory_D1_2.dat' "
                    "and ts=? and ccy='EUR'", (TS0,)).fetchone()[0]
                b_gbp = cx.execute(
                    "select value from power_history where file='PowerHistory_D1_2.dat' "
                    "and ts=? and ccy='GBP'", (TS0,)).fetchone()[0]
                src = cx.execute(
                    "select value from power_history where file='PowerHistory_H1_10.dat' "
                    "and ts=? and ccy='EUR'", (TS0,)).fetchone()[0]
            self.assertEqual(a_eur, 1.0)
            self.assertEqual(b_eur, 4.0)   # CODES_B EUR is index 8 → 0.5*8
            self.assertEqual(b_gbp, 0.0)   # CODES_B GBP is index 0
            self.assertEqual(src, 1.0)

    def test_source_checksum_and_mtime_recorded(self):
        with tempfile.TemporaryDirectory() as d:
            ph = self._make_dir(d)
            db = os.path.join(d, "tsa.db")
            from engine.tsa_data import ingest_power_history_dir
            ingest_power_history_dir(ph, db)
            p = os.path.join(ph, "PowerHistory_H1_10.dat")
            want_sha = hashlib.sha256(open(p, "rb").read()).hexdigest()
            with closing(sqlite3.connect(db)) as cx:
                row = cx.execute(
                    "select path, sha256, mtime_ns, size_bytes, rows_ingested, ts_frame "
                    "from source_file where filename='PowerHistory_H1_10.dat'").fetchone()
            self.assertEqual(row[0], os.path.abspath(p))
            self.assertEqual(row[1], want_sha)
            self.assertEqual(row[2], os.stat(p).st_mtime_ns)
            self.assertEqual(row[3], os.path.getsize(p))
            self.assertEqual(row[4], 3)
            self.assertEqual(row[5], "dat_server")
            # 每行有 file_id 連去 source_file
            with closing(sqlite3.connect(db)) as cx:
                missing = cx.execute(
                    "select count(*) from power_history where file_id is null").fetchone()[0]
                bad = cx.execute(
                    "select count(*) from power_history p left join source_file s "
                    "on s.id=p.file_id where s.id is null").fetchone()[0]
            self.assertEqual((missing, bad), (0, 0))

    def test_rerun_unchanged_is_idempotent_and_skips(self):
        with tempfile.TemporaryDirectory() as d:
            ph = self._make_dir(d)
            db = os.path.join(d, "tsa.db")
            from engine.tsa_data import ingest_power_history_dir
            ingest_power_history_dir(ph, db)
            res2 = ingest_power_history_dir(ph, db)
            self.assertEqual(res2["files_ingested"], 0)
            self.assertEqual(res2["files_skipped"], 2)
            self.assertEqual(res2["value_rows_new"], 0)
            self.assertEqual(res2["value_rows_updated"], 0)
            with closing(sqlite3.connect(db)) as cx:
                n = cx.execute("select count(*) from power_history").fetchone()[0]
            self.assertEqual(n, 45)

    def test_changed_dat_updates_rows(self):
        with tempfile.TemporaryDirectory() as d:
            ph = self._make_dir(d)
            db = os.path.join(d, "tsa.db")
            from engine.tsa_data import ingest_power_history_dir
            ingest_power_history_dir(ph, db)
            p = os.path.join(ph, "PowerHistory_D1_2.dat")
            write_dat(p, CODES_B, [
                (TS0, tuple(1.25 for _ in range(9))),
                (TS0 + 86400, tuple(2.25 for _ in range(9))),
            ])
            res2 = ingest_power_history_dir(ph, db)
            self.assertEqual(res2["files_ingested"], 1)
            self.assertEqual(res2["value_rows_updated"], 18)
            with closing(sqlite3.connect(db)) as cx:
                v = cx.execute(
                    "select value from power_history where file='PowerHistory_D1_2.dat' "
                    "and ts=? and ccy='EUR'", (TS0,)).fetchone()[0]
                n = cx.execute("select count(*) from power_history").fetchone()[0]
            self.assertEqual(v, 1.25)
            self.assertEqual(n, 45)   # replace not append

    def test_corrupt_dat_is_reported_bad_and_not_inserted(self):
        with tempfile.TemporaryDirectory() as d:
            ph = os.path.join(d, "ph")
            os.makedirs(ph)
            with open(os.path.join(ph, "PowerHistory_H1_1.dat"), "wb") as fh:
                fh.write(b"\x09\x00\x00\x00" + b"E" * 10)  # truncated/trailing garbage
            os.makedirs(os.path.join(ph, "PowerHistory_H1_1.dat_dir")) if False else None
            # duplicate stamps file
            write_dat(os.path.join(ph, "PowerHistory_H1_2.dat"), CODES_A, [
                (TS0, tuple(1.0 for _ in range(9))),
                (TS0, tuple(2.0 for _ in range(9))),
            ])
            # NaN value file
            write_dat(os.path.join(ph, "PowerHistory_H1_3.dat"), CODES_A, [
                (TS0, (float("nan"),) + tuple(1.0 for _ in range(8))),
            ])
            db = os.path.join(d, "tsa.db")
            from engine.tsa_data import ingest_power_history_dir
            res = ingest_power_history_dir(ph, db)
            self.assertEqual(res["files_ingested"], 0)
            self.assertEqual(res["status"], "partial")
            self.assertEqual(len(res["bad"]), 3)
            with closing(sqlite3.connect(db)) as cx:
                n = cx.execute("select count(*) from power_history").fetchone()[0]
            self.assertEqual(n, 0)


class PanelSampleTests(unittest.TestCase):
    def _write(self, d, name, text):
        p = os.path.join(d, name)
        with open(p, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        return p

    def test_wide_csv_with_numeric_time_and_tf_column(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._write(d, "t.csv",
                "time,tf,AUD,CAD,CHF,EUR,GBP,JPY,NZD,USD,XAU\n"
                "1760000400,H1,1,2,3,4,5,6,7,8,9\n")
            db = os.path.join(d, "tsa.db")
            from engine.tsa_data import ingest_panel_csv
            res = ingest_panel_csv(p, db)
            self.assertEqual(res["rows"], 1)
            self.assertEqual(res["sample_rows"], 9)
            with closing(sqlite3.connect(db)) as cx:
                row = cx.execute(
                    "select ts, tf, value, source_img from panel_samples "
                    "where ccy='EUR'").fetchone()
            self.assertEqual(row[0], 1760000400)
            self.assertEqual(row[1], "H1")
            self.assertEqual(row[2], 4.0)
            self.assertEqual(row[3], "t.csv")

    def test_server_label_parsed_as_server_epoch_frame(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._write(d, "t.csv",
                "server_time,tf,USD,EUR,GBP,JPY,CHF,CAD,AUD,NZD,XAU\n"
                "2026.11.26 15:36,H1,1,2,3,4,5,6,7,8,9\n")
            db = os.path.join(d, "tsa.db")
            from engine.tsa_data import ingest_panel_csv
            ingest_panel_csv(p, db)
            import datetime as dt
            want = int(dt.datetime(2026, 11, 26, 15, 36, tzinfo=dt.timezone.utc).timestamp())
            with closing(sqlite3.connect(db)) as cx:
                ts, frame = cx.execute(
                    "select p.ts, s.ts_frame from panel_samples p join source_file s "
                    "on s.id=p.file_id where p.ccy='EUR'").fetchone()
            self.assertEqual(ts, want)
            self.assertEqual(frame, "label_server")

    def test_missing_tf_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._write(d, "t.csv",
                "time,AUD,CAD,CHF,EUR,GBP,JPY,NZD,USD,XAU\n"
                "1760000400,1,2,3,4,5,6,7,8,9\n")
            db = os.path.join(d, "tsa.db")
            from engine.tsa_data import ingest_panel_csv
            with self.assertRaises(ValueError):
                ingest_panel_csv(p, db)

    def test_cross_source_same_key_never_overwrites(self):
        with tempfile.TemporaryDirectory() as d:
            a = self._write(d, "a.csv",
                "time,tf,AUD,CAD,CHF,EUR,GBP,JPY,NZD,USD,XAU\n"
                "1760000400,H1,1,1,1,1,1,1,1,1,1\n")
            b = self._write(d, "b.csv",
                "time,tf,AUD,CAD,CHF,EUR,GBP,JPY,NZD,USD,XAU\n"
                "1760000400,H1,2,2,2,2,2,2,2,2,2\n")
            db = os.path.join(d, "tsa.db")
            from engine.tsa_data import ingest_panel_csv
            ingest_panel_csv(a, db)
            ingest_panel_csv(b, db)
            with closing(sqlite3.connect(db)) as cx:
                rows = cx.execute(
                    "select source_img, value from panel_samples "
                    "where ccy='EUR' order by source_img").fetchall()
            self.assertEqual(rows, [("a.csv", 1.0), ("b.csv", 2.0)])

    def test_duplicate_key_within_file_keeps_last_and_counts(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._write(d, "t.csv",
                "time,tf,AUD,CAD,CHF,EUR,GBP,JPY,NZD,USD,XAU\n"
                "1760000400,H1,1,1,1,1,1,1,1,1,1\n"
                "1760000400,H1,5,5,5,5,5,5,5,5,5\n")
            db = os.path.join(d, "tsa.db")
            from engine.tsa_data import ingest_panel_csv
            res = ingest_panel_csv(p, db)
            self.assertEqual(res["duplicates"], 1)
            with closing(sqlite3.connect(db)) as cx:
                vals = [r[0] for r in cx.execute(
                    "select value from panel_samples where ccy='EUR'")]
            self.assertEqual(vals, [5.0])

    def test_pair_layout_drops_garbage_rows(self):
        with tempfile.TemporaryDirectory() as d:
            pair_cols = []
            for i in range(1, 10):
                pair_cols += [f"ccy{i}_name", f"ccy{i}_power"]
            bad = "2026.11.26 15:36,H1,BUY,1,EUR,2,USD,3,GBP,4,JPY,5,CHF,6,CAD,7,AUD,8,NZD,9,XAU"
            bad = "2026.11.26 15:36,H1," + ",".join(
                ["BUY", "1"] + sum([[c, "1.0"] for c in (
                    "EUR", "USD", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD")], []))
            good = "2026.11.26 15:40,H1," + ",".join(
                sum([[c, "2.5"] for c in (
                    "GBP", "EUR", "USD", "JPY", "XAU", "CHF", "NZD", "AUD", "CAD")], []))
            p = self._write(d, "r.csv",
                ",".join(["timestamp", "timeframe"] + pair_cols) + "\n" + bad + "\n" + good + "\n")
            db = os.path.join(d, "tsa.db")
            from engine.tsa_data import ingest_panel_csv
            res = ingest_panel_csv(p, db)
            self.assertEqual(res["rows"], 1)
            self.assertGreaterEqual(res["invalid"], 1)
            with closing(sqlite3.connect(db)) as cx:
                n = cx.execute("select count(*) from panel_samples").fetchone()[0]
                v = cx.execute("select value from panel_samples where ccy='XAU'").fetchone()[0]
            self.assertEqual(n, 9)
            self.assertEqual(v, 2.5)

    def test_timeline_json_ingest(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "timeline.json")
            ccys = {c: 1.5 for c in ("AUD", "CAD", "CHF", "EUR", "GBP", "JPY", "NZD", "USD", "XAU")}
            blob = {"success": True, "hours": 720, "timeline": {
                "H1": [{"timestamp": "2026.11.16 01:56", "currencies": ccys}],
                "H4": [{"timestamp": "2026.11.16 01:56", "currencies": ccys}],
            }}
            with open(p, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(blob, fh)
            db = os.path.join(d, "tsa.db")
            from engine.tsa_data import ingest_panel_timeline
            res = ingest_panel_timeline(p, db)
            self.assertEqual(res["rows"], 2)
            self.assertEqual(res["sample_rows"], 18)
            with closing(sqlite3.connect(db)) as cx:
                tfs = dict(cx.execute(
                    "select tf, count(*) from panel_samples group by tf").fetchall())
            self.assertEqual(tfs, {"H1": 9, "H4": 9})

    def test_panel_rerun_idempotent(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._write(d, "t.csv",
                "time,tf,AUD,CAD,CHF,EUR,GBP,JPY,NZD,USD,XAU\n"
                "1760000400,H1,1,2,3,4,5,6,7,8,9\n")
            db = os.path.join(d, "tsa.db")
            from engine.tsa_data import ingest_panel_csv
            ingest_panel_csv(p, db)
            res2 = ingest_panel_csv(p, db)
            self.assertTrue(res2["skipped"])
            with closing(sqlite3.connect(db)) as cx:
                n = cx.execute("select count(*) from panel_samples").fetchone()[0]
            self.assertEqual(n, 9)


class HstRefTests(unittest.TestCase):
    def _make_dir(self, d, digits=5):
        h = os.path.join(d, "hst")
        os.makedirs(h)
        rows_h1 = [(TS0, 1.10000, 1.10100, 1.09900, 1.10050, 100)]
        rows_h4 = [(TS0 - TS0 % 14400, 1.10000, 1.10200, 1.09800, 1.10100, 200)]
        rows_d1 = [(TS0 - TS0 % 86400, 1.10000, 1.10500, 1.09500, 1.10300, 300)]
        write_hst(os.path.join(h, "EURUSD60.hst"), rows_h1, digits=digits,
                  period=60, symbol="EURUSD")
        write_hst(os.path.join(h, "EURUSD240.hst"), rows_h4, digits=digits,
                  period=240, symbol="EURUSD")
        write_hst(os.path.join(h, "EURUSD1440.hst"), rows_d1, digits=digits,
                  period=1440, symbol="EURUSD")
        return h

    def test_ingest_h1_h4_d1_reference_bars(self):
        with tempfile.TemporaryDirectory() as d:
            h = self._make_dir(d)
            db = os.path.join(d, "tsa.db")
            from engine.tsa_data import ingest_hst_reference
            res = ingest_hst_reference(h, db, symbols=("EURUSD",))
            self.assertEqual(res["files_ingested"], 3)
            self.assertEqual(res["bars_in"], 3)
            self.assertEqual(res["status"], "ok")
            with closing(sqlite3.connect(db)) as cx:
                got = {r[0]: r[1:] for r in cx.execute(
                    "select tf, open_px, high_px, low_px, close_px, tick_vol, spread "
                    "from hst_bar where symbol='EURUSD'")}
                src = cx.execute(
                    "select count(*) from source_file where kind='hst_ref'").fetchone()[0]
            self.assertEqual(got["H1"], (110000, 110100, 109900, 110050, 100, 0))
            self.assertEqual(got["H4"][0], 110000)
            self.assertEqual(got["D1"][3], 110300)
            self.assertEqual(src, 3)

    def test_header_digits_authoritative(self):
        """5 位小數 fiat 唔可以用 heuristic 4 位（會截爛高底）。"""
        with tempfile.TemporaryDirectory() as d:
            h = self._make_dir(d, digits=5)
            db = os.path.join(d, "tsa.db")
            from engine.tsa_data import ingest_hst_reference
            ingest_hst_reference(h, db, symbols=("EURUSD",))
            with closing(sqlite3.connect(db)) as cx:
                o = cx.execute(
                    "select open_px from hst_bar where tf='H1'").fetchone()[0]
                digits = cx.execute(
                    "select digits from symbol where code='EURUSD'").fetchone()[0]
            self.assertEqual(o, 110000)
            self.assertEqual(digits, 5)

    def test_rerun_idempotent_and_changed_updates(self):
        with tempfile.TemporaryDirectory() as d:
            h = self._make_dir(d)
            db = os.path.join(d, "tsa.db")
            from engine.tsa_data import ingest_hst_reference
            ingest_hst_reference(h, db, symbols=("EURUSD",))
            res2 = ingest_hst_reference(h, db, symbols=("EURUSD",))
            self.assertEqual(res2["files_ingested"], 0)
            self.assertEqual(res2["files_skipped"], 3)
            self.assertEqual(res2["bars_new"], 0)
            # 改 H1 檔
            write_hst(os.path.join(h, "EURUSD60.hst"),
                      [(TS0, 1.20000, 1.20100, 1.19900, 1.20050, 150)],
                      digits=5, period=60, symbol="EURUSD")
            res3 = ingest_hst_reference(h, db, symbols=("EURUSD",))
            self.assertEqual(res3["files_ingested"], 1)
            self.assertEqual(res3["bars_updated"], 1)
            with closing(sqlite3.connect(db)) as cx:
                o = cx.execute(
                    "select open_px, tick_vol from hst_bar where tf='H1'").fetchone()
                n = cx.execute(
                    "select count(*) from hst_bar where symbol='EURUSD'").fetchone()[0]
            self.assertEqual(o, (120000, 150))
            self.assertEqual(n, 3)

    def test_period_mismatch_and_missing_reported(self):
        with tempfile.TemporaryDirectory() as d:
            h = os.path.join(d, "hst")
            os.makedirs(h)
            # 檔名 60 但 header period=240 → 要拒
            write_hst(os.path.join(h, "EURUSD60.hst"),
                      [(TS0, 1.1, 1.2, 1.0, 1.15, 1)], digits=5, period=240,
                      symbol="EURUSD")
            db = os.path.join(d, "tsa.db")
            from engine.tsa_data import ingest_hst_reference
            res = ingest_hst_reference(h, db, symbols=("EURUSD",), tfs=("H1",))
            self.assertEqual(res["files_ingested"], 0)
            self.assertEqual(res["status"], "partial")
            self.assertEqual(len(res["bad"]), 1)
            res2 = ingest_hst_reference(h, db, symbols=("EURUSD", "AUDCAD"),
                                        tfs=("H1",))
            self.assertTrue(any(m[0] == "AUDCAD" for m in res2["missing"]))

    def test_source_checksum_mtime_recorded_for_hst_ref(self):
        with tempfile.TemporaryDirectory() as d:
            h = self._make_dir(d)
            db = os.path.join(d, "tsa.db")
            from engine.tsa_data import ingest_hst_reference
            ingest_hst_reference(h, db, symbols=("EURUSD",), tfs=("H1",))
            p = os.path.join(h, "EURUSD60.hst")
            with closing(sqlite3.connect(db)) as cx:
                row = cx.execute(
                    "select sha256, mtime_ns, symbol, tf from source_file "
                    "where kind='hst_ref'").fetchone()
                orphan = cx.execute(
                    "select count(*) from hst_bar b left join source_file s "
                    "on s.id=b.file_id where s.id is null").fetchone()[0]
            self.assertEqual(row[0], hashlib.sha256(open(p, "rb").read()).hexdigest())
            self.assertEqual(row[1], os.stat(p).st_mtime_ns)
            self.assertEqual((row[2], row[3]), ("EURUSD", "H1"))
            self.assertEqual(orphan, 0)


class CliAndSummaryTests(unittest.TestCase):
    def test_cli_populates_db_and_rerun_identical(self):
        with tempfile.TemporaryDirectory() as d:
            ph = os.path.join(d, "ph")
            hst = os.path.join(d, "hst")
            os.makedirs(ph)
            os.makedirs(hst)
            write_dat(os.path.join(ph, "PowerHistory_H1_10.dat"), CODES_A,
                      [(TS0, tuple(1.0 for _ in range(9)))])
            write_hst(os.path.join(hst, "EURUSD1.hst"),
                      [(TS0, 1.1, 1.2, 1.0, 1.15, 5)], digits=5, symbol="EURUSD")
            write_hst(os.path.join(hst, "EURUSD60.hst"),
                      [(TS0, 1.1, 1.2, 1.0, 1.15, 50)], digits=5, period=60,
                      symbol="EURUSD")
            write_hst(os.path.join(hst, "EURUSD240.hst"),
                      [(TS0 - TS0 % 14400, 1.1, 1.2, 1.0, 1.15, 50)], digits=5,
                      period=240, symbol="EURUSD")
            write_hst(os.path.join(hst, "EURUSD1440.hst"),
                      [(TS0 - TS0 % 86400, 1.1, 1.2, 1.0, 1.15, 50)], digits=5,
                      period=1440, symbol="EURUSD")
            db = os.path.join(d, "tsa.db")
            from engine.tsa_data import load
            rc = load.main(["--power-history", ph, "--hst", hst, "--db", db,
                            "--symbols", "EURUSD", "--quiet"])
            self.assertEqual(rc, 0)
            with closing(sqlite3.connect(db)) as cx:
                counts1 = {t: cx.execute(f"select count(*) from {t}").fetchone()[0]
                           for t in ("power_history", "m1_bar", "hst_bar",
                                     "source_file", "panel_samples")}
            rc2 = load.main(["--power-history", ph, "--hst", hst, "--db", db,
                             "--symbols", "EURUSD", "--quiet"])
            self.assertEqual(rc2, 0)
            with closing(sqlite3.connect(db)) as cx:
                counts2 = {t: cx.execute(f"select count(*) from {t}").fetchone()[0]
                           for t in ("power_history", "m1_bar", "hst_bar",
                                     "source_file", "panel_samples")}
            self.assertEqual(counts1, counts2)
            self.assertEqual(counts1["power_history"], 9)
            self.assertEqual(counts1["m1_bar"], 1)
            self.assertEqual(counts1["hst_bar"], 3)

    def test_cli_reports_partial_when_requested_files_missing(self):
        with tempfile.TemporaryDirectory() as d:
            ph = os.path.join(d, "ph")
            hst = os.path.join(d, "hst")
            os.makedirs(ph)
            os.makedirs(hst)
            write_hst(os.path.join(hst, "EURUSD1.hst"),
                      [(TS0, 1.1, 1.2, 1.0, 1.15, 5)], digits=5, symbol="EURUSD")
            write_hst(os.path.join(hst, "EURUSD60.hst"),
                      [(TS0, 1.1, 1.2, 1.0, 1.15, 50)], digits=5, period=60,
                      symbol="EURUSD")
            db = os.path.join(d, "tsa.db")
            from engine.tsa_data import load
            rc = load.main(["--power-history", ph, "--hst", hst, "--db", db,
                            "--symbols", "EURUSD", "--quiet"])
            self.assertEqual(rc, 1)   # H4/D1 refs missing -> honest partial

    def test_cli_module_invocable_help(self):
        import subprocess
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        out = subprocess.run(
            [sys.executable, "-m", "engine.tsa_data.load", "--help"],
            cwd=root, capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("--power-history", out.stdout)
        self.assertIn("--hst", out.stdout)

    def test_summary_includes_new_counts_and_db_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "tsa.db")
            init_db(db)
            s = summary(db)
            for k in ("power_history_rows", "panel_samples_rows", "hst_bar_rows",
                      "source_file_rows", "db_bytes"):
                self.assertIn(k, s)
            self.assertEqual(s["power_history_rows"], 0)
            self.assertGreater(s["db_bytes"], 0)


if __name__ == "__main__":
    unittest.main()
