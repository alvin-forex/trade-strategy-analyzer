"""#36 loader CLI: ``python -m engine.tsa_data.load --power-history <dir> --hst <dir>``

One command populates every layer of ``data/tsa.db`` (single source of truth):

    --power-history DIR   PowerHistory_*.dat (50 files, per-file header code order)
    --hst DIR             MT4 history dir: ``*1.hst`` -> m1_bar (M1 single
                          source); ``*60/240/1440.hst`` -> hst_bar reference
    --panel FILE          optional panel truth CSV or timeline.json (repeatable)
    --symbols A,B         seed range subset (default: seed range A, 32 symbols)
    --db PATH             output DB (default: ``data/tsa.db``)

Every source file's sha256/mtime_ns/size is stored in ``source_file``; rerunning
on unchanged inputs skips re-parsing and leaves every row count identical.
Exit code 0 on ``ok``; 1 if any ingest reports ``partial`` (bad/missing files).
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from . import (
    SYMBOLS,
    ingest_hst_dir,
    ingest_hst_reference,
    ingest_panel_csv,
    ingest_panel_timeline,
    ingest_power_history_dir,
    init_db,
    summary,
)

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_DB = os.path.join(_REPO_ROOT, "data", "tsa.db")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m engine.tsa_data.load",
        description="#36 TSA data layer loader (M1 + PowerHistory + panel + hst ref)")
    ap.add_argument("--power-history", default=None,
                    help="directory holding PowerHistory_*.dat")
    ap.add_argument("--hst", default=None,
                    help="MT4 history directory (*1.hst, *60.hst, *240.hst, *1440.hst)")
    ap.add_argument("--panel", action="append", default=[],
                    help="panel truth CSV or timeline.json (repeatable)")
    ap.add_argument("--symbols", default=None,
                    help="comma-separated subset of seed range A (default: all 32)")
    ap.add_argument("--db", default=DEFAULT_DB, help="SQLite path (default data/tsa.db)")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    symbols = None
    if args.symbols:
        symbols = tuple(s.strip().upper() for s in args.symbols.split(",") if s.strip())

    init_db(args.db)
    report = {"db": os.path.abspath(args.db), "parts": {}}
    statuses = []

    if args.power_history:
        r = ingest_power_history_dir(args.power_history, args.db)
        report["parts"]["power_history"] = {
            k: r[k] for k in ("files_seen", "files_ingested", "files_skipped",
                              "value_rows_new", "value_rows_updated", "bad", "status")}
        statuses.append(r["status"])

    if args.hst:
        m1 = ingest_hst_dir(args.hst, args.db, symbols=symbols)
        report["parts"]["m1_hst"] = {
            k: m1[k] for k in ("symbols_requested", "symbols_ingested",
                               "files_skipped", "bars_in", "bars_new",
                               "bars_updated", "missing", "bad", "status")}
        statuses.append(m1["status"])
        ref = None
        if os.path.isdir(args.hst):
            has_ref = any(f.endswith((".hst",)) and not f.endswith("1.hst")
                          for f in os.listdir(args.hst))
            if has_ref:
                ref = ingest_hst_reference(args.hst, args.db, symbols=symbols)
                report["parts"]["hst_ref"] = {
                    k: ref[k] for k in ("files_ingested", "files_skipped",
                                        "bars_in", "bars_new", "bars_updated",
                                        "bad", "status")}
                statuses.append(ref["status"])

    for p in args.panel or []:
        # Two AC batches share basenames (panel_truth_H1_last20.csv exists in
        # both the 11-26 and 12-02 drop), so the source key must be unique
        # across files: use the repo-relative path when inside the repo.
        rel = os.path.relpath(p, _REPO_ROOT).replace(os.sep, "/")
        label = rel if not rel.startswith("..") else os.path.abspath(p)
        if p.lower().endswith(".json"):
            r = ingest_panel_timeline(p, args.db, source_img=label)
        else:
            r = ingest_panel_csv(p, args.db, source_img=label)
        report["parts"].setdefault("panel", []).append({"path": p, **r})

    report["summary"] = summary(args.db)
    report["status"] = "ok" if all(s == "ok" for s in statuses) else "partial"
    if not args.quiet:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0 if report["status"] == "ok" else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
