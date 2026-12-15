"""#36 M1 single-source SQLite data layer (engine-only, no repo-root writes).

First slice of the planner's three-layer design: a trustworthy ``m1_bar``
price source with an auditable, idempotent ingest. No terminal/API call, no
``docs/`` or ``data/`` writes, so it is CI-safe.

Key correctness rule learned from review: the ``.hst`` **header** (symbol @68,
period @80, digits @84) is authoritative. Filenames and currency-name
heuristics are not -- this broker stores fiat at 5 decimals, not 4, and XAUJPY
at 0. Quantising 5-decimal prices at 1e4 destroys high/low ranges and makes
derived timeframes disagree with the broker's own H1 files.
"""

from __future__ import annotations

import csv
import datetime as _dt
import hashlib
import json
import math
import os
import re
import sqlite3
import struct
import time
from contextlib import closing
from typing import Dict, List, Optional, Sequence, Tuple

from ..martingale.hst_reader import (
    read_hst, read_hst_header, sanity_check,
)

SCHEMA_VERSION = 4

# Seed range A approved 2026-11-26 14:02: 32 codes (28 fiat pairs + 4 XAU
# crosses). XAUJPY is present on this machine but is NOT in range A -- it is
# recorded as an observed extra only, never seeded or ingested into m1_bar.
SYMBOLS: Tuple[str, ...] = (
    "AUDCAD", "AUDCHF", "AUDJPY", "AUDNZD", "AUDUSD",
    "CADCHF", "CADJPY", "CHFJPY",
    "EURAUD", "EURCAD", "EURCHF", "EURGBP", "EURJPY", "EURNZD", "EURUSD",
    "GBPAUD", "GBPCAD", "GBPCHF", "GBPJPY", "GBPNZD", "GBPUSD",
    "NZDCAD", "NZDCHF", "NZDJPY", "NZDUSD",
    "USDCAD", "USDCHF", "USDJPY",
    "XAUAUD", "XAUEUR", "XAUGBP", "XAUUSD",
)
OBSERVED_EXTRAS: Tuple[str, ...] = ("XAUJPY",)
_ALLOWED = frozenset(SYMBOLS)
_CHUNK = 5000

#: Derived timeframes this layer materialises. M1 is the only price source.
DERIVED_TFS: Tuple[str, ...] = ("H1", "H4", "D1")
_TF_MINUTES = {"H1": 60, "H4": 240, "D1": 1440}

_DDL = (
    """CREATE TABLE IF NOT EXISTS symbol (
           code TEXT PRIMARY KEY,
           digits INTEGER NOT NULL,
           kind TEXT NOT NULL DEFAULT 'fiat'
       )""",
    """CREATE TABLE IF NOT EXISTS m1_bar (
           symbol TEXT NOT NULL REFERENCES symbol(code),
           ts INTEGER NOT NULL,
           open_px INTEGER NOT NULL,
           high_px INTEGER NOT NULL,
           low_px INTEGER NOT NULL,
           close_px INTEGER NOT NULL,
           tick_vol INTEGER NOT NULL,
           src_file_id INTEGER REFERENCES source_file(id),
           PRIMARY KEY (symbol, ts)
       ) WITHOUT ROWID""",
    """CREATE TABLE IF NOT EXISTS ingest_run (
           run_id INTEGER PRIMARY KEY AUTOINCREMENT,
           kind TEXT NOT NULL,
           status TEXT NOT NULL,
           rows_in INTEGER NOT NULL,
           rows_new INTEGER NOT NULL,
           rows_updated INTEGER NOT NULL,
           symbols_requested INTEGER NOT NULL,
           symbols_ingested INTEGER NOT NULL,
           missing_json TEXT NOT NULL,
           src_dir TEXT NOT NULL
       )""",
    """CREATE TABLE IF NOT EXISTS meta (
           key TEXT PRIMARY KEY,
           value TEXT NOT NULL
       )""",
    # Derived timeframes: rebuildable materialised cache, never a source.
    # A bucket whose m1_cnt is short is still stored (weekends legitimately are)
    # but flagged, so a consumer can choose to skip it.
    """CREATE TABLE IF NOT EXISTS bar_tf (
           symbol TEXT NOT NULL REFERENCES symbol(code),
           tf TEXT NOT NULL,
           ts INTEGER NOT NULL,
           open_px INTEGER NOT NULL,
           high_px INTEGER NOT NULL,
           low_px INTEGER NOT NULL,
           close_px INTEGER NOT NULL,
           tick_vol INTEGER NOT NULL,
           m1_cnt INTEGER NOT NULL,
           is_partial INTEGER NOT NULL,
           PRIMARY KEY (symbol, tf, ts)
       ) WITHOUT ROWID""",
    """CREATE TABLE IF NOT EXISTS qc_result (
           tf TEXT NOT NULL,
           symbol TEXT NOT NULL,
           compared INTEGER NOT NULL,
           compared_complete INTEGER NOT NULL,
           mismatch INTEGER NOT NULL,
           mismatch_complete INTEGER NOT NULL,
           max_abs_diff REAL NOT NULL,
           max_abs_vol_diff REAL NOT NULL,
           digits INTEGER NOT NULL,
           ok INTEGER NOT NULL,
           PRIMARY KEY (tf, symbol)
       )""",
    # Provenance for every ingest source: sha256 + mtime_ns + size per file,
    # so a rerun can prove the file is unchanged and skip re-parsing.
    """CREATE TABLE IF NOT EXISTS source_file (
           id INTEGER PRIMARY KEY AUTOINCREMENT,
           kind TEXT NOT NULL,
           filename TEXT NOT NULL,
           path TEXT NOT NULL,
           sha256 TEXT NOT NULL,
           mtime_ns INTEGER NOT NULL,
           size_bytes INTEGER NOT NULL,
           rows_ingested INTEGER NOT NULL,
           ts_frame TEXT NOT NULL,
           symbol TEXT,
           tf TEXT,
           ingested_at INTEGER NOT NULL,
           UNIQUE (kind, path)
       )""",
    # CCY Power .dat history (50 files, header code order per file).
    """CREATE TABLE IF NOT EXISTS power_history (
           file TEXT NOT NULL,
           ts INTEGER NOT NULL,
           ccy TEXT NOT NULL,
           value REAL NOT NULL,
           source TEXT NOT NULL,
           file_id INTEGER REFERENCES source_file(id),
           PRIMARY KEY (file, ts, ccy)
       ) WITHOUT ROWID""",
    # Panel observations: keyed by source so different sources never overwrite.
    """CREATE TABLE IF NOT EXISTS panel_samples (
           ts INTEGER NOT NULL,
           tf TEXT NOT NULL,
           ccy TEXT NOT NULL,
           value REAL NOT NULL,
           source_img TEXT NOT NULL,
           file_id INTEGER REFERENCES source_file(id),
           PRIMARY KEY (ts, tf, ccy, source_img)
       ) WITHOUT ROWID""",
    # Broker-native H1/H4/D1 .hst reference bars (independent check layer for
    # bar_tf); M1 stays the only price source.
    """CREATE TABLE IF NOT EXISTS hst_bar (
           symbol TEXT NOT NULL,
           tf TEXT NOT NULL,
           ts INTEGER NOT NULL,
           open_px INTEGER NOT NULL,
           high_px INTEGER NOT NULL,
           low_px INTEGER NOT NULL,
           close_px INTEGER NOT NULL,
           tick_vol INTEGER NOT NULL,
           spread INTEGER NOT NULL,
           digits INTEGER NOT NULL,
           file_id INTEGER REFERENCES source_file(id),
           PRIMARY KEY (symbol, tf, ts)
       ) WITHOUT ROWID""",
)

_UPSERT = """INSERT INTO m1_bar(symbol,ts,open_px,high_px,low_px,close_px,tick_vol,src_file_id)
             VALUES (?,?,?,?,?,?,?,?)
             ON CONFLICT(symbol,ts) DO UPDATE SET
               open_px=excluded.open_px, high_px=excluded.high_px,
               low_px=excluded.low_px, close_px=excluded.close_px,
               tick_vol=excluded.tick_vol, src_file_id=excluded.src_file_id
             WHERE excluded.open_px<>m1_bar.open_px
                OR excluded.high_px<>m1_bar.high_px
                OR excluded.low_px<>m1_bar.low_px
                OR excluded.close_px<>m1_bar.close_px
                OR excluded.tick_vol<>m1_bar.tick_vol
                OR excluded.src_file_id<>m1_bar.src_file_id"""


def infer_digits(symbol: str) -> int:
    """Fallback only -- real scale always comes from the ``.hst`` header.

    Kept for seeding a symbol row before any file is read and for synthetic
    tests. This broker stores fiat at 5 decimals, so the fallback is deliberately
    not used for price quantisation during real ingest.
    """
    s = symbol.upper()
    if s.startswith("XAU"):
        return 2
    if s.endswith("JPY"):
        return 3
    return 4


def _kind(symbol: str) -> str:
    return "metal-cross" if symbol.upper().startswith("XAU") else "fiat"


def _fixed(value: float, digits: int) -> int:
    return int(round(value * (10 ** digits)))


def _connect(db_path: str) -> sqlite3.Connection:
    cx = sqlite3.connect(db_path)
    cx.execute("PRAGMA foreign_keys=ON")
    cx.execute("PRAGMA journal_mode=WAL")
    cx.execute("PRAGMA busy_timeout=30000")
    return cx


def _file_fingerprint(path: str) -> Tuple[str, int, int]:
    """Return ``(sha256, mtime_ns, size_bytes)`` for an ingest source file."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    st = os.stat(path)
    return h.hexdigest(), st.st_mtime_ns, st.st_size


def _lookup_source(cx: sqlite3.Connection, kind: str, path: str
                   ) -> Optional[Tuple[int, str, int, int, int]]:
    """``(id, sha256, mtime_ns, size_bytes, rows_ingested)`` or None."""
    return cx.execute(
        "SELECT id, sha256, mtime_ns, size_bytes, rows_ingested FROM source_file "
        "WHERE kind=? AND path=?", (kind, os.path.abspath(path))).fetchone()


def _upsert_source(cx: sqlite3.Connection, kind: str, path: str, sha: str,
                   mtime_ns: int, size: int, rows: int, ts_frame: str,
                   symbol: Optional[str] = None, tf: Optional[str] = None
                   ) -> int:
    """Insert/update a ``source_file`` row and return its id."""
    abs_path = os.path.abspath(path)
    now = int(time.time())
    row = cx.execute(
        "SELECT id FROM source_file WHERE kind=? AND path=?",
        (kind, abs_path)).fetchone()
    if row is not None:
        cx.execute(
            "UPDATE source_file SET filename=?, sha256=?, mtime_ns=?, size_bytes=?, "
            "rows_ingested=?, ts_frame=?, symbol=?, tf=?, ingested_at=? WHERE id=?",
            (os.path.basename(path), sha, mtime_ns, size, rows, ts_frame,
             symbol, tf, now, row[0]))
        return int(row[0])
    cur = cx.execute(
        "INSERT INTO source_file(kind,filename,path,sha256,mtime_ns,size_bytes,"
        "rows_ingested,ts_frame,symbol,tf,ingested_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (kind, os.path.basename(path), abs_path, sha, mtime_ns, size, rows,
         ts_frame, symbol, tf, now))
    return int(cur.lastrowid)


# --------------------------------------------------------------------------- #
# PowerHistory .dat layer (50 files; each file's own header defines code order)
# --------------------------------------------------------------------------- #
_DAT_HEADER_INT = "<i"
_DAT_RECORD = struct.Struct("<q9d")
_DAT_RECORD_BYTES = _DAT_RECORD.size  # 80
_DAT_CODE_BYTES = 4
_DAT_FRAME = "dat_server"


def _read_dat_raw(path: str):
    """Parse one PowerHistory ``.dat`` file -> ``(codes, [(stamp, vals), ...])``.

    The currency code order differs between batches (two families observed),
    so it is read from each file's header and never assumed. Any structural
    defect (implausible count, trailing bytes, duplicate/non-monotonic stamps,
    non-finite value, value outside 0..9) raises ``ValueError`` -- a bad file
    must not silently become truth.
    """
    with open(path, "rb") as fh:
        blob = fh.read()
    if len(blob) < 4:
        raise ValueError(f"{path}: file too short ({len(blob)} bytes)")
    n = struct.unpack_from(_DAT_HEADER_INT, blob, 0)[0]
    if not 1 <= n <= 32:
        raise ValueError(f"{path}: implausible header count {n}")
    off_codes = 4 + _DAT_CODE_BYTES * n
    if len(blob) < off_codes:
        raise ValueError(f"{path}: truncated header codes")
    codes = tuple(
        blob[4 + _DAT_CODE_BYTES * i: 4 + _DAT_CODE_BYTES * (i + 1)]
        .decode("latin1").rstrip("\x00")
        for i in range(n)
    )
    if any(not c for c in codes) or len(set(codes)) != n:
        raise ValueError(f"{path}: invalid/duplicate currency codes {codes!r}")
    body = len(blob) - off_codes
    if body % _DAT_RECORD_BYTES:
        raise ValueError(f"{path}: {body % _DAT_RECORD_BYTES} trailing bytes")
    count = body // _DAT_RECORD_BYTES
    rows = []
    prev = None
    for i in range(count):
        stamp, *vals = _DAT_RECORD.unpack_from(
            blob, off_codes + i * _DAT_RECORD_BYTES)
        if prev is not None and stamp <= prev:
            raise ValueError(f"{path}: stamps not strictly increasing at record {i}")
        prev = stamp
        for v in vals:
            if not math.isfinite(v) or v < 0.0 or v > 9.0:
                raise ValueError(f"{path}: value out of range at record {i}: {v!r}")
        rows.append((stamp, tuple(vals)))
    return codes, rows


def _dat_tf(filename: str) -> Optional[str]:
    """``PowerHistory_<TF>_<Period>.dat`` -> TF token (or None)."""
    m = re.match(r"^PowerHistory_([A-Z0-9]+)_", os.path.basename(filename))
    return m.group(1) if m else None


def ingest_power_history_dir(ph_dir: str, db_path: str) -> Dict[str, object]:
    """Ingest every ``PowerHistory_*.dat`` in ``ph_dir`` into ``power_history``.

    * Each file's header code order is honoured (families differ).
    * sha256 + mtime_ns + size go into ``source_file``; an unchanged file is
      skipped without re-parsing (idempotent rerun).
    * A changed file replaces its own rows (delete by ``file`` + reinsert) in
      one transaction, so the table never keeps stale values.
    * A structurally invalid file is reported in ``bad`` and inserts nothing.
    """
    init_db(db_path)
    if not os.path.isdir(ph_dir):
        raise FileNotFoundError(ph_dir)
    names = sorted(n for n in os.listdir(ph_dir)
                   if n.startswith("PowerHistory_") and n.endswith(".dat"))
    files_ingested = files_skipped = 0
    rows_new = rows_updated = 0
    bad: List[Dict[str, str]] = []
    per_file: List[Dict[str, object]] = []
    with closing(_connect(db_path)) as cx, cx:
        for name in names:
            path = os.path.join(ph_dir, name)
            sha, mtime_ns, size = _file_fingerprint(path)
            prev = _lookup_source(cx, "ph_dat", path)
            if prev is not None and prev[1] == sha and prev[2] == mtime_ns \
                    and prev[3] == size:
                files_skipped += 1
                per_file.append({"file": name, "status": "skipped",
                                 "rows": prev[4]})
                continue
            try:
                codes, rows = _read_dat_raw(path)
            except (ValueError, struct.error, OSError) as exc:
                bad.append({"file": name, "error": str(exc)})
                continue
            file_id = _upsert_source(
                cx, "ph_dat", path, sha, mtime_ns, size, len(rows), _DAT_FRAME,
                tf=_dat_tf(name))
            before = cx.execute(
                "SELECT count(*) FROM power_history WHERE file=?", (name,)
            ).fetchone()[0]
            cx.execute("DELETE FROM power_history WHERE file=?", (name,))
            payload = [
                (name, stamp, ccy, float(val), "ph_dat", file_id)
                for stamp, vals in rows
                for ccy, val in zip(codes, vals)
            ]
            for start in range(0, len(payload), _CHUNK):
                cx.executemany(
                    "INSERT INTO power_history(file,ts,ccy,value,source,file_id) "
                    "VALUES (?,?,?,?,?,?)", payload[start:start + _CHUNK])
            after = len(payload)
            rows_new += after
            if before:
                rows_updated += min(before, after)
            files_ingested += 1
            per_file.append({"file": name, "status": "ingested",
                             "rows": len(rows), "codes": list(codes)})
        status = "ok" if not bad else "partial"
        cx.execute(
            "INSERT INTO ingest_run(kind,status,rows_in,rows_new,rows_updated,"
            "symbols_requested,symbols_ingested,missing_json,src_dir) "
            "VALUES ('power_history',?,?,?,?,?,?,?,?)",
            (status, rows_new, rows_new, rows_updated, len(names),
             files_ingested, json.dumps({"bad": bad}, ensure_ascii=False),
             os.path.abspath(ph_dir)),
        )
    return {
        "files_seen": len(names),
        "files_ingested": files_ingested,
        "files_skipped": files_skipped,
        "value_rows_new": rows_new,
        "value_rows_updated": rows_updated,
        "bad": bad,
        "status": status,
        "per_file": per_file,
    }


# --------------------------------------------------------------------------- #
# Panel sample layer (panel truth CSVs / timeline.json) + H1/H4/D1 .hst ref
# --------------------------------------------------------------------------- #
_CODES_9 = ("AUD", "CAD", "CHF", "EUR", "GBP", "JPY", "NZD", "USD", "XAU")
_LABEL_FORMATS = ("%Y.%m.%d %H:%M", "%Y-%m-%d %H:%M", "%Y.%m.%d %H:%M:%S",
                  "%Y-%m-%d %H:%M:%S")
_PANEL_TIME_FIELDS = ("time", "timestamp", "server_time", "timestamp_srv", "time_srv")
_PANEL_FRAME = "label_server"


def _parse_panel_ts(raw: str) -> int:
    """Panel timestamp (epoch digits or server wall label) -> integer ts.

    Labels are parsed as if UTC, i.e. kept in the MT4 server wall-clock frame
    -- the same frame as ``.hst`` epochs, so panel rows join bars directly.
    """
    s = (raw or "").strip()
    if not s:
        raise ValueError("empty timestamp")
    if re.fullmatch(r"\d{9,}", s):
        return int(s)
    for fmt in _LABEL_FORMATS:
        try:
            return int(_dt.datetime.strptime(s, fmt).replace(
                tzinfo=_dt.timezone.utc).timestamp())
        except ValueError:
            continue
    raise ValueError(f"unparseable panel timestamp: {raw!r}")


def _read_panel_csv_rows(path: str) -> Tuple[List[Tuple[int, str, Dict[str, float]]],
                                             int, int]:
    """Read a panel CSV (wide or ``ccyN_name/ccyN_power`` pair layout).

    Returns ``(rows, invalid_rows, duplicate_rows)``. Each row is
    ``(ts, tf, {ccy: value})`` with all 9 currencies present; duplicate
    ``(ts, tf)`` rows inside one file keep the last one (and are counted).
    Rows whose ``tf`` is missing are rejected by the caller.
    """
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        header = next(csv.reader(fh), [])
    headers = {h.strip() for h in header}
    pair_layout = {"ccy1_name", "ccy1_power"} <= headers
    by_key: Dict[Tuple[int, str], Dict[str, float]] = {}
    invalid = 0
    duplicate_rows = 0
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            label = ""
            for field in _PANEL_TIME_FIELDS:
                label = (row.get(field) or "").strip()
                if label:
                    break
            if not label:
                invalid += 1
                continue
            tf = (row.get("tf") or row.get("timeframe") or "").strip().upper()
            if not tf:
                raise ValueError(f"{path}: panel row missing tf column")
            try:
                ts = _parse_panel_ts(label)
            except ValueError:
                invalid += 1
                continue
            values: Dict[str, float] = {}
            ok = True
            if pair_layout:
                for i in range(1, 10):
                    name = (row.get(f"ccy{i}_name") or "").strip().upper()
                    raw = (row.get(f"ccy{i}_power") or "").strip()
                    if not name or not raw or name not in _CODES_9 \
                            or name in values:
                        ok = False
                        break
                    try:
                        v = float(raw)
                    except ValueError:
                        ok = False
                        break
                    if not math.isfinite(v):
                        ok = False
                        break
                    values[name] = v
            else:
                for ccy in _CODES_9:
                    raw = (row.get(ccy) or "").strip()
                    if not raw:
                        ok = False
                        break
                    try:
                        v = float(raw)
                    except ValueError:
                        ok = False
                        break
                    if not math.isfinite(v):
                        ok = False
                        break
                    values[ccy] = v
            if not ok or len(values) != 9:
                invalid += 1
                continue
            key = (ts, tf)
            if key in by_key:
                duplicate_rows += 1
            by_key[key] = values
    rows = [(ts, tf, values) for (ts, tf), values in by_key.items()]
    return rows, invalid, duplicate_rows


def ingest_panel_csv(csv_path: str, db_path: str,
                     source_img: Optional[str] = None) -> Dict[str, object]:
    """Ingest one panel truth CSV into ``panel_samples``.

    Rows are keyed by ``(ts, tf, ccy, source_img)``: two sources observing the
    same ``(ts, tf, ccy)`` never overwrite each other (the source key is part
    of the primary key). ``source_img`` defaults to the file's basename.
    Unchanged files (sha256 + mtime_ns + size match) are skipped.
    """
    init_db(db_path)
    label = source_img or os.path.basename(csv_path)
    sha, mtime_ns, size = _file_fingerprint(csv_path)
    with closing(_connect(db_path)) as cx, cx:
        prev = _lookup_source(cx, "panel_csv", csv_path)
        if prev is not None and prev[1] == sha and prev[2] == mtime_ns \
                and prev[3] == size:
            return {"rows": prev[4], "sample_rows": 0, "invalid": 0,
                    "duplicates": 0, "skipped": True, "status": "ok"}
        rows, invalid, duplicates = _read_panel_csv_rows(csv_path)
        file_id = _upsert_source(
            cx, "panel_csv", csv_path, sha, mtime_ns, size, len(rows),
            _PANEL_FRAME, tf=None)
        cx.execute("DELETE FROM panel_samples WHERE source_img=?", (label,))
        payload = [
            (ts, tf, ccy, float(val), label, file_id)
            for ts, tf, values in rows
            for ccy, val in values.items()
        ]
        for start in range(0, len(payload), _CHUNK):
            cx.executemany(
                "INSERT INTO panel_samples(ts,tf,ccy,value,source_img,file_id) "
                "VALUES (?,?,?,?,?,?)", payload[start:start + _CHUNK])
        cx.execute(
            "INSERT INTO ingest_run(kind,status,rows_in,rows_new,rows_updated,"
            "symbols_requested,symbols_ingested,missing_json,src_dir) "
            "VALUES ('panel_csv',?,?,?,?,?,?,?,?)",
            ("ok", len(rows), len(rows), 0, 1, 1,
             json.dumps({"invalid_rows": invalid, "duplicate_rows": duplicates}),
             os.path.abspath(csv_path)))
    return {"rows": len(rows), "sample_rows": len(payload), "invalid": invalid,
            "duplicates": duplicates, "skipped": False, "status": "ok"}


def ingest_panel_timeline(json_path: str, db_path: str,
                          source_img: Optional[str] = None) -> Dict[str, object]:
    """Ingest ``docs/ccy_power/timeline.json`` (H1/H4 series) into panel_samples.

    Each timestamp's 9-currency dict is stored under its own source key; a
    series missing any of the 9 currencies is rejected (never padded).
    """
    init_db(db_path)
    label = source_img or os.path.basename(json_path)
    sha, mtime_ns, size = _file_fingerprint(json_path)
    with closing(_connect(db_path)) as cx, cx:
        prev = _lookup_source(cx, "panel_timeline", json_path)
        if prev is not None and prev[1] == sha and prev[2] == mtime_ns \
                and prev[3] == size:
            return {"rows": prev[4], "sample_rows": 0, "invalid": 0,
                    "skipped": True, "status": "ok"}
        with open(json_path, encoding="utf-8") as fh:
            blob = json.load(fh)
        timeline = blob.get("timeline") or {}
        payload = []
        rows = 0
        invalid = 0
        seen = set()
        for tf, series in timeline.items():
            tf = str(tf).strip().upper()
            for entry in series or []:
                try:
                    ts = _parse_panel_ts(entry.get("timestamp") or "")
                except ValueError:
                    invalid += 1
                    continue
                cur = entry.get("currencies") or {}
                if set(cur) != set(_CODES_9):
                    invalid += 1
                    continue
                if (ts, tf) in seen:
                    invalid += 1
                    continue
                seen.add((ts, tf))
                rows += 1
                for ccy in _CODES_9:
                    payload.append((ts, tf, ccy, float(cur[ccy])))
        file_id = _upsert_source(
            cx, "panel_timeline", json_path, sha, mtime_ns, size, rows,
            _PANEL_FRAME, tf=None)
        cx.execute("DELETE FROM panel_samples WHERE source_img=?", (label,))
        payload = [(ts, tf, ccy, val, label, file_id)
                   for ts, tf, ccy, val in payload]
        for start in range(0, len(payload), _CHUNK):
            cx.executemany(
                "INSERT INTO panel_samples(ts,tf,ccy,value,source_img,file_id) "
                "VALUES (?,?,?,?,?,?)", payload[start:start + _CHUNK])
        cx.execute(
            "INSERT INTO ingest_run(kind,status,rows_in,rows_new,rows_updated,"
            "symbols_requested,symbols_ingested,missing_json,src_dir) "
            "VALUES ('panel_timeline',?,?,?,?,?,?,?,?)",
            ("ok", rows, rows, 0, 1, 1,
             json.dumps({"invalid_rows": invalid}),
             os.path.abspath(json_path)))
    return {"rows": rows, "sample_rows": len(payload), "invalid": invalid,
            "skipped": False, "status": "ok"}


# --------------------------------------------------------------------------- #
# Broker-native H1/H4/D1 ``.hst`` reference layer (independent QC anchor)
# --------------------------------------------------------------------------- #
_REF_TF_PERIOD = {"H1": 60, "H4": 240, "D1": 1440}
_HST_REF_FRAME = "hst_server"


def ingest_hst_reference(hst_dir: str, db_path: str,
                         symbols: Optional[Sequence[str]] = None,
                         tfs: Sequence[str] = ("H1", "H4", "D1")
                         ) -> Dict[str, object]:
    """Ingest broker ``<SYM>60/240/1440.hst`` into ``hst_bar``.

    These are the broker's own bars, kept as an independent reference for
    ``bar_tf`` QC -- M1 (``m1_bar``) stays the only price source. Header period
    must match the requested timeframe; header digits is authoritative. The
    source sha256/mtime_ns/size is recorded; unchanged files are skipped.
    """
    init_db(db_path)
    wanted: List[str] = []
    rejected: List[str] = []
    for raw in (symbols if symbols is not None else SYMBOLS):
        sym = raw.strip().upper()
        if sym not in _ALLOWED:
            rejected.append(sym)
        elif sym not in wanted:
            wanted.append(sym)
    bad: List[Dict[str, object]] = []
    missing: List[Tuple[str, str]] = []
    files_ingested = files_skipped = 0
    bars_in = bars_new = bars_updated = 0
    with closing(_connect(db_path)) as cx, cx:
        for tf in [t.strip().upper() for t in tfs]:
            if tf not in _REF_TF_PERIOD:
                raise ValueError(f"unsupported reference tf {tf!r}")
            period = _REF_TF_PERIOD[tf]
            for sym in wanted:
                path = os.path.join(hst_dir, f"{sym}{period}.hst")
                if not os.path.exists(path):
                    missing.append((sym, tf))
                    continue
                sha, mtime_ns, size = _file_fingerprint(path)
                prev = cx.execute(
                    "SELECT id, sha256, mtime_ns, size_bytes, rows_ingested "
                    "FROM source_file WHERE kind='hst_ref' AND path=? AND tf=?",
                    (os.path.abspath(path), tf)).fetchone()
                if prev is not None and prev[1] == sha \
                        and prev[2] == mtime_ns and prev[3] == size:
                    files_skipped += 1
                    bars_in += prev[4]
                    continue
                header = read_hst_header(path)
                records = read_hst(path)
                if header is None or header.period != period or not records:
                    bad.append({"symbol": sym, "tf": tf,
                                "error": f"period mismatch ({header and header.period})"})
                    continue
                ok, why = sanity_check(records)
                if not ok:
                    bad.append({"symbol": sym, "tf": tf, "error": why})
                    continue
                cx.execute("UPDATE symbol SET digits=? WHERE code=?",
                           (header.digits, sym))
                digits = header.digits
                file_id = _upsert_source(
                    cx, "hst_ref", path, sha, mtime_ns, size, len(records),
                    _HST_REF_FRAME, symbol=sym, tf=tf)
                before = cx.execute(
                    "SELECT count(*) FROM hst_bar WHERE symbol=? AND tf=?",
                    (sym, tf)).fetchone()[0]
                # A revised file replaces that file's rows for the symbol/tf.
                cx.execute("DELETE FROM hst_bar WHERE symbol=? AND tf=?",
                           (sym, tf))
                payload = [
                    (sym, tf, r.epoch, _fixed(r.open, digits),
                     _fixed(r.high, digits), _fixed(r.low, digits),
                     _fixed(r.close, digits), r.tick_volume, r.spread_points,
                     digits, file_id)
                    for r in records
                ]
                for start in range(0, len(payload), _CHUNK):
                    cx.executemany(
                        "INSERT INTO hst_bar(symbol,tf,ts,open_px,high_px,low_px,"
                        "close_px,tick_vol,spread,digits,file_id) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        payload[start:start + _CHUNK])
                bars_in += len(payload)
                bars_new += len(payload)
                if before:
                    bars_updated += min(before, len(payload))
                files_ingested += 1
        status = "ok" if not bad and not missing and not rejected else "partial"
        cx.execute(
            "INSERT INTO ingest_run(kind,status,rows_in,rows_new,rows_updated,"
            "symbols_requested,symbols_ingested,missing_json,src_dir) "
            "VALUES ('hst_ref',?,?,?,?,?,?,?,?)",
            (status, bars_in, bars_new, bars_updated, len(wanted) * len(tfs),
             files_ingested,
             json.dumps({"bad": bad, "missing": missing,
                         "rejected": rejected}, ensure_ascii=False),
             os.path.abspath(hst_dir)))
    return {
        "files_ingested": files_ingested,
        "files_skipped": files_skipped,
        "bars_in": bars_in,
        "bars_new": bars_new,
        "bars_updated": bars_updated,
        "bad": bad,
        "missing": missing,
        "rejected": rejected,
        "status": status,
    }



def _table_exists(cx: sqlite3.Connection, name: str) -> bool:
    return cx.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _columns(cx: sqlite3.Connection, table: str) -> set:
    return {r[1] for r in cx.execute(f"PRAGMA table_info({table})")}


def init_db(db_path: str) -> None:
    """Create the schema (idempotent) and validate/stamp the schema version.

    The version is checked *before* any DDL: sqlite3's legacy isolation mode
    autocommits DDL, so creating tables and then raising would leave a stale db
    owning tables from a newer schema (and a later slice adding a column would
    silently no-op on the pre-created table).

    A db written by an older schema raises; migrate it explicitly with
    :func:`migrate_db` (v3 -> v4 adds ``source_file``/``power_history``/
    ``panel_samples``/``hst_bar`` and ``m1_bar.src_file_id``).
    """
    parent = os.path.dirname(os.path.abspath(db_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with closing(_connect(db_path)) as cx, cx:
        has_meta = _table_exists(cx, "meta")
        if has_meta:
            row = cx.execute(
                "SELECT value FROM meta WHERE key='schema_version'").fetchone()
            if row is not None and int(row[0]) != SCHEMA_VERSION:
                raise RuntimeError(
                    f"tsa.db schema_version={row[0]} but module expects "
                    f"{SCHEMA_VERSION}; migrate explicitly, do not mix versions")
        for stmt in _DDL:
            cx.execute(stmt)
        if not has_meta or cx.execute(
                "SELECT 1 FROM meta WHERE key='schema_version'").fetchone() is None:
            cx.execute(
                "INSERT INTO meta(key,value) VALUES ('schema_version',?)",
                (str(SCHEMA_VERSION),))
        for sym in SYMBOLS:
            cx.execute(
                "INSERT OR IGNORE INTO symbol(code,digits,kind) VALUES (?,?,?)",
                (sym, infer_digits(sym), _kind(sym)),
            )


def migrate_db(db_path: str) -> Dict[str, object]:
    """Explicit schema migration (v3 -> v4), idempotent.

    v3 (PR #69) shipped ``m1_bar`` without a provenance column and no
    ``source_file``/``power_history``/``panel_samples``/``hst_bar``. This adds
    the new tables and the missing column without touching existing rows;
    an unknown newer version is refused rather than silently rewritten.
    """
    parent = os.path.dirname(os.path.abspath(db_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with closing(_connect(db_path)) as cx, cx:
        has_meta = _table_exists(cx, "meta")
        ver = 0
        if has_meta:
            row = cx.execute(
                "SELECT value FROM meta WHERE key='schema_version'").fetchone()
            if row is not None:
                ver = int(row[0])
        if ver > SCHEMA_VERSION:
            raise RuntimeError(
                f"tsa.db schema_version={ver} is newer than module "
                f"{SCHEMA_VERSION}; refusing to downgrade/mix versions")
        for stmt in _DDL:
            cx.execute(stmt)
        if "src_file_id" not in _columns(cx, "m1_bar"):
            cx.execute(
                "ALTER TABLE m1_bar ADD COLUMN src_file_id INTEGER "
                "REFERENCES source_file(id)")
        cx.execute(
            "INSERT INTO meta(key,value) VALUES ('schema_version',?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(SCHEMA_VERSION),))
        for sym in SYMBOLS:
            cx.execute(
                "INSERT OR IGNORE INTO symbol(code,digits,kind) VALUES (?,?,?)",
                (sym, infer_digits(sym), _kind(sym)),
            )
    return {"from": ver, "to": SCHEMA_VERSION, "migrated": ver != SCHEMA_VERSION}


def ingest_hst_dir(hst_dir: str, db_path: str,
                   symbols: Optional[Sequence[str]] = None) -> Dict[str, object]:
    """Ingest ``<SYMBOL>1.hst`` files into ``m1_bar``.

    Scale comes from each file's header, and a non-M1 or corrupt file is
    rejected. A rerun inserts zero new rows but *does* update a bar whose MT4
    values changed (the forming bar / a redownload). Missing and rejected
    symbols are reported and persisted in ``ingest_run``. Each file's sha256,
    mtime_ns and size are recorded in ``source_file``; an unchanged file is
    skipped without re-parsing.
    """
    init_db(db_path)
    wanted: List[str] = []
    rejected: List[str] = []
    for raw in (symbols if symbols is not None else SYMBOLS):
        sym = raw.strip().upper()
        if sym not in _ALLOWED:
            rejected.append(sym)
        elif sym not in wanted:
            wanted.append(sym)  # de-duplicate without losing order

    missing: List[str] = []
    bad: List[str] = []
    rows_in = 0
    rows_new = 0
    rows_updated = 0
    ingested = 0
    skipped = 0

    with closing(_connect(db_path)) as cx, cx:
        for sym in wanted:
            path = os.path.join(hst_dir, f"{sym}1.hst")
            if not os.path.exists(path):
                missing.append(sym)
                continue
            sha, mtime_ns, size = _file_fingerprint(path)
            prev = _lookup_source(cx, "m1_hst", path)
            if prev is not None and prev[1] == sha and prev[2] == mtime_ns \
                    and prev[3] == size:
                skipped += 1
                ingested += 1
                rows_in += prev[4]
                continue
            header = read_hst_header(path)
            records = read_hst(path)
            if header is None or header.period != 1 or not records:
                bad.append(sym)
                continue
            ok, _ = sanity_check(records)
            # sanity_check validates each incoming bar against its OWN high/low
            # (low<=o,c<=high) and monotonic time -- an internally corrupt bar
            # never becomes truth. A revised forming bar is fine as long as its
            # new values are self-consistent; the upsert below rewrites it.
            if not ok or any(r.epoch % 60 or r.low <= 0 for r in records):
                bad.append(sym)
                continue

            # Header is authoritative; correct the seeded fallback value too.
            cx.execute("UPDATE symbol SET digits=? WHERE code=?",
                       (header.digits, sym))
            digits = header.digits
            file_id = _upsert_source(
                cx, "m1_hst", path, sha, mtime_ns, size, len(records),
                "hst_server", symbol=sym, tf="M1")
            payload = [
                (sym, r.epoch, _fixed(r.open, digits), _fixed(r.high, digits),
                 _fixed(r.low, digits), _fixed(r.close, digits), r.tick_volume,
                 file_id)
                for r in records
            ]
            before = cx.execute(
                "SELECT count(*) FROM m1_bar WHERE symbol=?", (sym,)).fetchone()[0]
            changed = 0
            for start in range(0, len(payload), _CHUNK):
                cur = cx.executemany(_UPSERT, payload[start:start + _CHUNK])
                changed += max(cur.rowcount, 0)
            after = cx.execute(
                "SELECT count(*) FROM m1_bar WHERE symbol=?", (sym,)).fetchone()[0]
            new = after - before
            rows_in += len(payload)
            rows_new += new
            rows_updated += changed - new
            ingested += 1

        status = "ok" if not missing and not bad and not rejected else "partial"
        cx.execute(
            "INSERT INTO ingest_run(kind,status,rows_in,rows_new,rows_updated,"
            "symbols_requested,symbols_ingested,missing_json,src_dir) "
            "VALUES ('m1_hst',?,?,?,?,?,?,?,?)",
            (status, rows_in, rows_new, rows_updated, len(wanted), ingested,
             json.dumps({"missing": missing, "bad": bad, "rejected": rejected},
                        ensure_ascii=False),
             os.path.abspath(hst_dir)),
        )

    return {
        "symbols_ingested": ingested,
        "symbols_requested": len(wanted),
        "files_skipped": skipped,
        "missing": missing,
        "bad": bad,
        "rejected": rejected,
        "bars_in": rows_in,
        "bars_new": rows_new,
        "bars_updated": rows_updated,
        "status": status,
    }


def summary(db_path: str) -> Dict[str, object]:
    """Counts, time span and last run for a data-layer report."""
    if not os.path.exists(db_path):
        raise FileNotFoundError(db_path)
    with closing(_connect(db_path)) as cx, cx:
        m1 = cx.execute("SELECT count(*) FROM m1_bar").fetchone()[0]
        syms = cx.execute("SELECT count(*) FROM symbol").fetchone()[0]
        span = cx.execute(
            "SELECT min(ts), max(ts), count(DISTINCT symbol) FROM m1_bar"
        ).fetchone()
        ver = cx.execute(
            "SELECT value FROM meta WHERE key='schema_version'").fetchone()
        last = cx.execute(
            "SELECT status, rows_in, rows_new, rows_updated FROM ingest_run "
            "ORDER BY run_id DESC LIMIT 1").fetchone()
        has_bar_tf = _table_exists(cx, "bar_tf")
        tf_rows = ({tf: cx.execute(
            "SELECT count(*) FROM bar_tf WHERE tf=?", (tf,)).fetchone()[0]
            for tf in DERIVED_TFS} if has_bar_tf
            else {tf: 0 for tf in DERIVED_TFS})
        extra = {}
        for key, table in (("power_history_rows", "power_history"),
                           ("panel_samples_rows", "panel_samples"),
                           ("hst_bar_rows", "hst_bar"),
                           ("source_file_rows", "source_file")):
            extra[key] = (cx.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                          if _table_exists(cx, table) else 0)
        hst_tfs: Dict[str, int] = {}
        if _table_exists(cx, "hst_bar"):
            hst_tfs = dict(cx.execute(
                "SELECT tf, count(*) FROM hst_bar GROUP BY tf").fetchall())
        ph_files = (cx.execute(
            "SELECT count(DISTINCT file) FROM power_history").fetchone()[0]
            if _table_exists(cx, "power_history") else 0)
        panel_sources = (cx.execute(
            "SELECT count(DISTINCT source_img) FROM panel_samples").fetchone()[0]
            if _table_exists(cx, "panel_samples") else 0)
        db_bytes = os.path.getsize(db_path)
    return {
        "schema_version": int(ver[0]) if ver else 0,
        "m1_bar_rows": m1,
        "symbol_rows": syms,
        "bar_tf_rows": tf_rows,
        "min_ts": span[0],
        "max_ts": span[1],
        "symbols_covered": span[2],
        "last_run": ({"status": last[0], "rows_in": last[1],
                      "rows_new": last[2], "rows_updated": last[3]}
                     if last else None),
        "power_history_rows": extra["power_history_rows"],
        "power_history_files": ph_files,
        "panel_samples_rows": extra["panel_samples_rows"],
        "panel_sample_sources": panel_sources,
        "hst_bar_rows": extra["hst_bar_rows"],
        "hst_bar_by_tf": hst_tfs,
        "source_file_rows": extra["source_file_rows"],
        "db_bytes": db_bytes,
    }


def materialize_tf(db_path: str, tf: str,
                   symbols: Optional[Sequence[str]] = None) -> Dict[str, object]:
    """Rebuild ``bar_tf`` for one timeframe from ``m1_bar``.

    M1 is the only source: open = first M1 open of the bucket, high/low = extents,
    close = last M1 close, tick volume summed. ``m1_cnt`` records how many M1
    bars folded into the bucket.

    ``is_partial`` follows ``engine.m1_aggregation.usable_buckets``: short is only
    meaningful at the **edges** of the symbol's own M1 span. This broker's M1
    session is 00:15–23:54 (1,420 minutes), so a complete D1 day never reaches
    1,440 — an absolute threshold would flag every D1 row as partial forever and
    hide correct data. Interior short buckets are real (weekend/holiday) and are
    kept unflagged, matching the aggregation module.
    """
    tf = tf.strip().upper()
    if tf not in DERIVED_TFS:
        raise ValueError(f"unsupported timeframe {tf!r}; known: {list(DERIVED_TFS)}")
    minutes = _TF_MINUTES[tf]
    step = minutes * 60
    wanted = [s.strip().upper() for s in (symbols if symbols is not None else SYMBOLS)]
    init_db(db_path)
    total = 0
    done: List[str] = []
    with closing(_connect(db_path)) as cx, cx:
        for sym in wanted:
            if cx.execute("SELECT 1 FROM symbol WHERE code=?", (sym,)).fetchone() is None:
                continue
            cx.execute("DELETE FROM bar_tf WHERE symbol=? AND tf=?", (sym, tf))
            buckets: Dict[int, list] = {}
            cursor = cx.execute(
                "SELECT ts,open_px,high_px,low_px,close_px,tick_vol "
                "FROM m1_bar WHERE symbol=? ORDER BY ts", (sym,))
            for ts, o, h, l, c, v in cursor:
                key = ts - ts % step
                b = buckets.get(key)
                if b is None:
                    # first bar of the bucket defines open/close and count=1
                    buckets[key] = [o, h, l, c, v, 1]
                    continue
                if h > b[1]:
                    b[1] = h
                if l < b[2]:
                    b[2] = l
                b[3] = c
                b[4] += v
                b[5] += 1
            order = sorted(buckets)
            if not order:
                continue
            last = len(order) - 1
            payload = []
            for i, k in enumerate(order):
                b = buckets[k]
                edge_and_short = b[5] < minutes and i in (0, last)
                payload.append((sym, tf, k, b[0], b[1], b[2], b[3], b[4], b[5],
                                1 if edge_and_short else 0))
            for start in range(0, len(payload), _CHUNK):
                cx.executemany(
                    "INSERT INTO bar_tf(symbol,tf,ts,open_px,high_px,low_px,"
                    "close_px,tick_vol,m1_cnt,is_partial) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    payload[start:start + _CHUNK])
            total += len(payload)
            done.append(sym)
    return {"tf": tf, "bars": total, "symbols": len(done)}


def qc_against_hst(db_path: str, tf: str, hst_dir: str,
                   symbols: Optional[Sequence[str]] = None) -> Dict[str, object]:
    """Compare ``bar_tf`` against the broker's own ``.hst`` for that timeframe.

    Self-consistency proves nothing; the broker file is the independent check.

    Gate semantics (``ok``):
      * judged on **complete** buckets -- head/tail buckets are cut by the hst
        window, so their differences are reported but never gate;
      * a bucket the broker has inside our own M1 span but we failed to produce
        is a **missing** bucket and fails the gate (otherwise a fold that silently
        drops data would be certified clean);
      * symbols with no broker file are reported as ``no_evidence`` and fail the
        gate too -- no evidence is not green.
    """
    from ..martingale.hst_reader import read_hst, read_hst_header

    tf = tf.strip().upper()
    if tf not in DERIVED_TFS:
        raise ValueError(f"unsupported timeframe {tf!r}; known: {list(DERIVED_TFS)}")
    wanted = [s.strip().upper() for s in (symbols if symbols is not None else SYMBOLS)]
    init_db(db_path)
    per_symbol: Dict[str, dict] = {}
    compared_total = complete_total = 0
    mismatch_total = mismatch_complete_total = 0
    missing_total = only_mine_total = 0
    vol_mismatch_total = 0
    vol_mismatch_complete_total = 0
    worst = worst_complete = 0.0
    worst_vol = worst_vol_complete = 0.0
    no_evidence: List[str] = []
    with closing(_connect(db_path)) as cx, cx:
        cx.execute("DELETE FROM qc_result WHERE tf=?", (tf,))
        for sym in wanted:
            path = os.path.join(hst_dir, f"{sym}{_TF_MINUTES[tf]}.hst")
            if not os.path.exists(path):
                per_symbol[sym] = {"error": "hst missing"}
                no_evidence.append(sym)
                continue
            header = read_hst_header(path)
            if header is None or header.period != _TF_MINUTES[tf]:
                per_symbol[sym] = {"error": f"period mismatch ({header and header.period})"}
                no_evidence.append(sym)
                continue
            row = cx.execute("SELECT digits FROM symbol WHERE code=?", (sym,)).fetchone()
            if row is not None and int(row[0]) != header.digits:
                # A scale disagreement would show up as a uniform 10x error on
                # every bucket -- a false red with no diagnosis. Say so instead.
                per_symbol[sym] = {
                    "error": f"digits mismatch m1={row[0]} hst={header.digits}"}
                no_evidence.append(sym)
                continue
            digits = header.digits
            scale = 10 ** digits
            ref = {r.epoch: (r.open, r.high, r.low, r.close, r.tick_volume)
                   for r in read_hst(path)}
            mine = {ts: (o, h, l, c, v, part) for ts, o, h, l, c, v, part in cx.execute(
                "SELECT ts,open_px,high_px,low_px,close_px,tick_vol,is_partial "
                "FROM bar_tf WHERE symbol=? AND tf=?", (sym, tf)).fetchall()}
            compared = complete = 0
            mismatch = mismatch_complete = vol_mismatch = vol_mismatch_complete = 0
            max_diff = max_diff_complete = max_vol_diff = max_vol_diff_complete = 0.0
            for ts, (o, h, l, c, v, part) in mine.items():
                r = ref.get(ts)
                if r is None:
                    continue
                compared += 1
                diffs = [abs(a - _fixed(b, digits)) for a, b in
                         zip((o, h, l, c), r[:4])]
                worst_here = max(diffs) / scale
                if worst_here > 0:
                    mismatch += 1
                    max_diff = max(max_diff, worst_here)
                vol_here = float(abs(v - r[4]))
                if vol_here:
                    vol_mismatch += 1
                    max_vol_diff = max(max_vol_diff, vol_here)
                if not part:
                    complete += 1
                    if worst_here > 0:
                        mismatch_complete += 1
                        max_diff_complete = max(max_diff_complete, worst_here)
                    if vol_here:
                        vol_mismatch_complete += 1
                        max_vol_diff_complete = max(max_vol_diff_complete, vol_here)
            lo, hi = (min(mine), max(mine)) if mine else (0, 0)
            missing = [t for t in ref if mine and lo <= t <= hi and t not in mine]
            only_mine = [t for t in mine if t not in ref]
            per_symbol[sym] = {
                "compared": compared, "mismatch": mismatch,
                "max_abs_diff": round(max_diff, 12),
                "compared_complete": complete,
                "mismatch_complete": mismatch_complete,
                "max_abs_diff_complete": round(max_diff_complete, 12),
                "missing": len(missing), "only_mine": len(only_mine),
                "vol_mismatch": vol_mismatch,
                "max_abs_vol_diff": round(max_vol_diff, 6),
                "vol_mismatch_complete": vol_mismatch_complete,
                "max_abs_vol_diff_complete": round(max_vol_diff_complete, 6),
            }
            cx.execute(
                "INSERT INTO qc_result(tf,symbol,compared,compared_complete,"
                "mismatch,mismatch_complete,max_abs_diff,max_abs_vol_diff,digits,ok) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (tf, sym, compared, complete, mismatch, mismatch_complete,
                 max_diff_complete, max_vol_diff, digits,
                 1 if complete > 0 and mismatch_complete == 0 and not missing else 0))
            compared_total += compared
            mismatch_total += mismatch
            complete_total += complete
            mismatch_complete_total += mismatch_complete
            missing_total += len(missing)
            only_mine_total += len(only_mine)
            vol_mismatch_total += vol_mismatch
            vol_mismatch_complete_total += vol_mismatch_complete
            worst = max(worst, max_diff)
            worst_complete = max(worst_complete, max_diff_complete)
            worst_vol = max(worst_vol, max_vol_diff)
            worst_vol_complete = max(worst_vol_complete, max_vol_diff_complete)
    ok = (complete_total > 0 and mismatch_complete_total == 0
          and missing_total == 0 and not no_evidence)
    return {
        "tf": tf,
        "compared": compared_total,
        "mismatch": mismatch_total,
        "max_abs_diff": round(worst, 12),
        "compared_complete": complete_total,
        "mismatch_complete": mismatch_complete_total,
        "max_abs_diff_complete": round(worst_complete, 12),
        # Broker buckets inside our own span that we failed to produce.
        "missing": missing_total,
        "only_mine": only_mine_total,
        # MT4 boundary ticks make an exact volume match impossible; reported,
        # not gated (7 of 839 complete buckets differ by exactly +-1).
        "vol_mismatch": vol_mismatch_total,
        "max_abs_vol_diff": round(worst_vol, 6),
        "vol_mismatch_complete": vol_mismatch_complete_total,
        "max_abs_vol_diff_complete": round(worst_vol_complete, 6),
        "symbols_compared": len(wanted) - len(no_evidence),
        "no_evidence": no_evidence,
        "ok": ok,
        "per_symbol": per_symbol,
    }
