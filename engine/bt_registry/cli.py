"""Command line for the BT registry (#163 WP-BT1).

    python -m engine.bt_registry.cli ingest  --ref origin/feat/bt-125-ack --subtree exchange/from_bt/raw_reports
    python -m engine.bt_registry.cli path    --history-dir "<MT4 data>/history/<server>"
    python -m engine.bt_registry.cli verify
    python -m engine.bt_registry.cli export  --out docs/data/bt_registry

``ingest`` reads reports straight out of a git ref (``git cat-file --batch``,
no checkout) or a folder (``--source-dir``). Nothing under ``data/`` is ever
committed; ``export`` is the only thing that writes into ``docs/`` and it never
writes the local-environment TaskInfo fields (PAGES-GATE).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from collections import Counter, defaultdict
from typing import Dict, List, Optional, Sequence, Tuple

from ..martingale import setfile as _setfile
from . import schema
from .mt4_htm_parser import (
    TESTPERIOD_CODE_TF,
    Basket,
    TradeRow,
    assign_baskets,
    assign_lot_layers,
    bt_pip_size,
    classify_params,
    count_and_pct,
    decompress_report,
    default_digits,
    detect_archetype,
    drawdown_metrics,
    first_start,
    max_consec_losses,
    money_and_pct,
    normalize_set_text,
    num,
    outlier_metrics,
    pair_trades,
    parse_report,
    parse_taskinfo,
    pick_parent,
    reconcile,
    set_sha256,
    unit_value_per_lot,
)
from .path_mfe_mae import (
    UNAVAILABLE,
    HistorySource,
    UsdRates,
    compute_basket_mae,
    compute_run_path,
    unit_value_fallback,
)

DEFAULT_DB = os.path.join("data", "bt_registry.db")
DEFAULT_REF = "origin/feat/bt-125-ack"
DEFAULT_SUBTREE = "exchange/from_bt/raw_reports"
_SLUG_RE = re.compile(r"[^A-Za-z0-9]+")
_REPORT_SUFFIXES = (".htm.gz", ".htm")
#: TaskInfo fields that describe the BT machine, never allowed in docs/ (PAGES-GATE).
PRIVATE_MARKERS = (
    "SetFilePath", "CPUName", "CPUCores", "Intel(R) Core",
    "C:\\Users\\",        # raw text (a .set file)
    "C:\\\\Users\\\\",   # the same path once JSON-escaped
)


def _log(msg: str) -> None:
    print(msg, flush=True)


# --------------------------------------------------------------------------- #
# Sources
# --------------------------------------------------------------------------- #
class GitBlobs:
    """Read blobs from a git ref through one long-lived ``cat-file --batch``."""

    def __init__(self, repo: str, ref: str):
        self.ref = ref
        self._p = subprocess.Popen(
            ["git", "-C", repo, "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def get(self, path: str) -> bytes:
        self._p.stdin.write((self.ref + ":" + path + "\n").encode())
        self._p.stdin.flush()
        header = b""
        while not header.endswith(b"\n"):
            chunk = self._p.stdout.read(1)
            if not chunk:
                raise RuntimeError(f"git cat-file stopped on {path}")
            header += chunk
        parts = header.decode().split()
        if parts[-1] == "missing":
            raise FileNotFoundError(path)
        size = int(parts[2])
        data = b""
        while len(data) < size:
            data += self._p.stdout.read(size - len(data))
        self._p.stdout.read(1)
        return data

    def close(self) -> None:
        try:
            self._p.stdin.close()
            self._p.wait(timeout=5)
        except Exception:
            self._p.kill()


class DirBlobs:
    def __init__(self, root: str):
        self.root = root

    def get(self, path: str) -> bytes:
        with open(path if os.path.isabs(path) else os.path.join(self.root, path), "rb") as fh:
            return fh.read()

    def close(self) -> None:
        return None


def list_git_source(repo: str, ref: str, subtree: str) -> Tuple[List[str], List[str]]:
    out = subprocess.run(
        ["git", "-C", repo, "-c", "core.quotepath=false", "ls-tree", "-r", "-z", "--name-only", ref, "--", subtree],
        capture_output=True, check=True).stdout.decode("utf-8")
    paths = [p for p in out.split("\0") if p]
    return [p for p in paths if p.endswith(".json")], [p for p in paths if p.endswith(_REPORT_SUFFIXES)]


def list_dir_source(root: str) -> Tuple[List[str], List[str]]:
    jsons, reports = [], []
    for base, _dirs, files in os.walk(root):
        for f in files:
            p = os.path.join(base, f)
            if f.endswith(".json"):
                jsons.append(p)
            elif f.endswith(_REPORT_SUFFIXES):
                reports.append(p)
    return jsons, reports


def _stem(path: str) -> str:
    for suf in _REPORT_SUFFIXES:
        if path.endswith(suf):
            return path[: -len(suf)]
    return os.path.splitext(path)[0]


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _j(obj: object) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _slug(text: str) -> str:
    return _SLUG_RE.sub("-", text).strip("-").lower()


def _dump(obj: object) -> bytes:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _assert_public(payload: bytes, name: str) -> None:
    """Refuse to write anything that smells like the BT machine's local environment."""
    text = payload.decode("utf-8", errors="replace")
    for marker in PRIVATE_MARKERS:
        if marker in text:
            raise ValueError(f"{name}: private TaskInfo marker {marker!r} would be exported")


# --------------------------------------------------------------------------- #
# ingest
# --------------------------------------------------------------------------- #
def ingest(args: argparse.Namespace) -> int:
    t0 = time.time()
    conn = schema.connect(args.db)
    if args.source_dir:
        jsons, reports = list_dir_source(args.source_dir)
        blobs = DirBlobs(args.source_dir)
    else:
        jsons, reports = list_git_source(args.repo, args.ref, args.subtree)
        blobs = GitBlobs(args.repo, args.ref)
    _log(f"source: {len(jsons)} TaskInfo json, {len(reports)} reports")
    try:
        return _ingest(conn, blobs, jsons, {_stem(p): p for p in reports}, args.limit or 0, t0)
    finally:
        blobs.close()
        conn.close()


def _ingest(conn: sqlite3.Connection, blobs, jsons: List[str], report_by_stem: Dict[str, str], limit: int,
           t0: float) -> int:
    trade_cols = schema.table_columns(conn, "bt_trades")
    basket_cols = schema.table_columns(conn, "bt_baskets")

    # ---- phase A: TaskInfo + distinct .set versions ----
    tasks: Dict[str, Dict[str, object]] = {}
    sets: Dict[str, Dict[str, object]] = {}
    set_names: Dict[str, Counter] = defaultdict(Counter)
    bad_json = 0
    for jp in jsons:
        raw = blobs.get(jp)
        try:
            ti = parse_taskinfo(raw.decode("utf-8-sig", errors="replace"))
        except (ValueError, UnicodeDecodeError) as exc:
            bad_json += 1
            _log(f"  !! TaskInfo unparsable: {os.path.basename(jp)}: {exc}")
            continue
        task_id = str(ti.get("TaskID") or os.path.basename(jp)[:-5])
        family = str(ti.get("Expert") or "").strip() or "UNKNOWN"
        text = normalize_set_text(str(ti.get("SetFileContent") or ""))
        sha = set_sha256(text) if text else ""
        params = _setfile.parse_set_text(text) if text else {}
        tasks[task_id] = {"ti": ti, "json_sha": _sha(raw), "report_path": report_by_stem.get(_stem(jp)),
                          "family": family, "set_sha": sha}
        if sha and sha not in sets:
            groups = classify_params(params)
            sets[sha] = {
                "set_sha256": sha, "set_name": "", "ea_family": family, "ea_name": params.get("EA_NAME", ""),
                "parent_set_sha256": None, "raw_set_text": text,
                "entry_params": _j(groups["entry_params"]), "grid_lot_params": _j(groups["grid_lot_params"]),
                "exit_risk_params": _j(groups["exit_risk_params"]),
                "session_filter_params": _j(groups["session_filter_params"]),
                "other_params": _j(groups["other_params"]), "param_diff_json": None,
                "strategy_archetype": detect_archetype(params, family), "first_start": "", "_params": params,
            }
        if sha:
            set_names[sha][str(ti.get("OriginalSetFileName") or "")] += 1
    for sha, row in sets.items():
        row["set_name"] = set_names[sha].most_common(1)[0][0]
        starts = [first_start(t["ti"]) for t in tasks.values() if t["set_sha"] == sha and first_start(t["ti"])]
        row["first_start"] = min(starts) if starts else ""

    # ---- phase B: cross-batch parents (AGY correction 5) ----
    pools: Dict[str, List[Tuple[str, Dict[str, str], str]]] = defaultdict(list)
    for sha, row in sets.items():
        pools[str(row["ea_family"])].append((sha, row["_params"], str(row["first_start"])))
    for sha, row in sets.items():
        parent, diff = pick_parent(sha, row["_params"], str(row["ea_family"]), str(row["first_start"]),
                                   pools[str(row["ea_family"])])
        row["parent_set_sha256"], row["param_diff_json"] = parent, diff
    schema.upsert(conn, "set_versions", [{k: v for k, v in r.items() if not k.startswith("_")} for r in sets.values()])
    _log(f"sets: {len(sets)} distinct ({sum(1 for r in sets.values() if r['parent_set_sha256'])} with a parent); "
         f"unparsable TaskInfo: {bad_json}")

    # ---- campaigns: one auto draft per EA family + batch ----
    camp: Dict[str, Dict[str, object]] = {}
    for t in tasks.values():
        ti = t["ti"]
        key = f"{_slug(str(t['family']))}:{ti.get('BatchName', '')}"
        c = camp.setdefault(key, {"syms": set(), "n": 0, "names": set(), "arch": Counter(), "first": None})
        c["syms"].add(str(ti.get("TestSymbol", "")))
        c["n"] += 1
        c["names"].add(str(ti.get("OriginalSetFileName", "")))
        s = sets.get(str(t["set_sha"]))
        if s:
            c["arch"][str(s["strategy_archetype"])] += 1
            fs = str(s["first_start"])
            if fs and (c["first"] is None or fs < c["first"][0]):
                c["first"] = (fs, str(t["set_sha"]))
    camp_rows = []
    for key, c in camp.items():
        names = sorted(n for n in c["names"] if n)
        camp_rows.append({
            "campaign_id": key, "ea_family": key.split(":", 1)[0], "strategy_archetype":
            c["arch"].most_common(1)[0][0] if c["arch"] else "single_shot",
            "intent_summary": (f"[草稿·自動預填] {key}：{c['n']} 個回測、{len(names)} 份 .set"
                               f"（{', '.join(names[:3])}{'…' if len(names) > 3 else ''}）。初心／假設待人工補註。"),
            "target_regime": None, "entry_hypothesis": None, "risk_redline_dd_pct": 20.0,
            "target_symbols": _j(sorted(x for x in c["syms"] if x)),
            "baseline_set_sha256": c["first"][1] if c["first"] else None,
        })
    # ea_family from the TaskInfo text (not the slug) so the card reads naturally
    fam_of_slug = {_slug(str(t["family"])): str(t["family"]) for t in tasks.values()}
    for row in camp_rows:
        row["ea_family"] = fam_of_slug.get(row["ea_family"], row["ea_family"])
    schema.upsert(conn, "strategy_campaigns", camp_rows)
    _log(f"campaigns (draft): {len(camp_rows)}")

    # ---- phase C: reports ----
    done = 0
    for task_id in sorted(tasks):
        if limit and done >= limit:
            break
        t = tasks[task_id]
        ti = t["ti"]
        rp = t["report_path"]
        family = str(t["family"])
        run: Dict[str, object] = {
            "run_id": task_id, "batch_id": ti.get("BatchName"), "set_sha256": t["set_sha"] or None,
            "campaign_id": f"{_slug(family)}:{ti.get('BatchName', '')}",
            "ea_name": ti.get("Expert"), "symbol": ti.get("TestSymbol"), "tf": None,
            "from_date": (str(ti.get("FromDate") or ""))[:10] or None,
            "to_date": (str(ti.get("ToDate") or ""))[:10] or None,
            "split_tag": "FULL", "deposit": num(ti.get("Deposit")),
            "spread_mode": f"TaskInfo.Spread={ti.get('Spread')}", "modelling_quality": None,
            "htm_sha256": None, "taskinfo_sha256": t["json_sha"],
            "report_status": int(ti["ReportStatus"]) if str(ti.get("ReportStatus") or "").isdigit() else None,
            "ingest_status": "OK", "ingest_notes": None, "n_trades": 0, "n_baskets": 0,
            "digits": None, "point_size": None, "pip_size": None,
            "verdict": "ITERATE", "retire_reason_tag": None, "verdict_note": None,
            "mfe_mae_source": UNAVAILABLE, "path_precision": UNAVAILABLE, "alignment_ratio": None,
            "first_start": first_start(ti), "summary_json": None, "net_profit": None,
        }
        trade_rows: List[Dict[str, object]] = []
        basket_rows: List[Dict[str, object]] = []
        notes: List[str] = []
        parsed = None
        if not rp:
            run["ingest_status"] = "NO_REPORT"
        else:
            try:
                raw = blobs.get(rp)
                run["htm_sha256"] = _sha(raw)
                parsed = parse_report(decompress_report(raw, rp))
                del raw
            except Exception as exc:  # one corrupt report must not stop the batch
                run["ingest_status"] = "PARSE_FAIL"
                run["ingest_notes"] = f"{type(exc).__name__}: {exc}"[:500]
        if parsed is not None:
            _fill_run(run, parsed, ti, t, sets, family, trade_rows, basket_rows, trade_cols, basket_cols)
        schema.delete_children(conn, [task_id])
        if trade_rows:
            schema.upsert(conn, "bt_trades", trade_rows)
        if basket_rows:
            schema.upsert(conn, "bt_baskets", basket_rows)
        schema.upsert(conn, "bt_runs", [run])
        done += 1
        if done % 200 == 0:
            conn.commit()
            _log(f"  … {done} runs ({time.time() - t0:.0f}s)")
    conn.commit()
    status = dict(conn.execute("SELECT ingest_status, COUNT(*) FROM bt_runs GROUP BY 1").fetchall())
    _log(f"ingested {done} runs in {time.time() - t0:.1f}s | ingest_status: {status}")
    return 0


def _fill_run(run: Dict[str, object], parsed, ti: Dict[str, str], task: Dict[str, object], sets: Dict[str, Dict[str, object]],
              family: str, trade_rows: List[Dict[str, object]], basket_rows: List[Dict[str, object]],
              trade_cols: Sequence[str], basket_cols: Sequence[str]) -> None:
    task_id = str(run["run_id"])
    notes: List[str] = []
    trades, pair_flags = pair_trades(parsed, task_id)
    recon = reconcile(trades, parsed)
    notes.extend(parsed.notes)
    notes.extend(pair_flags)
    tf = parsed.tf or TESTPERIOD_CODE_TF.get(str(ti.get("TestPeriod") or ""))
    code_tf = TESTPERIOD_CODE_TF.get(str(ti.get("TestPeriod") or ""))
    if parsed.tf and code_tf and parsed.tf != code_tf:
        notes.append(f"TF_CONFLICT report={parsed.tf} taskinfo={ti.get('TestPeriod')}->{code_tf}")
    symbol = parsed.symbol or str(ti.get("TestSymbol") or "")
    s = parsed.summary
    digits = parsed.digits if parsed.digits is not None else default_digits(symbol)
    run.update({
        "tf": tf, "symbol": symbol, "ea_name": parsed.ea_name or ti.get("Expert"),
        "from_date": run["from_date"] or parsed.req_from, "to_date": run["to_date"] or parsed.req_to,
        "digits": digits, "point_size": 10.0 ** -digits, "pip_size": bt_pip_size(symbol, digits),
        "server": parsed.server, "build": parsed.build,
        "initial_deposit": num(s.get("Initial deposit")),
        "bars_in_test": num(s.get("Bars in test")), "ticks_modelled": num(s.get("Ticks modelled")),
        "gross_profit": num(s.get("Gross profit")), "gross_loss": num(s.get("Gross loss")),
        "profit_factor": num(s.get("Profit factor")), "expected_payoff": num(s.get("Expected payoff")),
        "abs_dd_money": num(s.get("Absolute drawdown")),
        "modelling_quality": num(str(s.get("Modelling quality") or "").replace("%", "")),
        "summary_json": _j({k: v for k, v in s.items() if k != "Parameters"}),
    })
    if run["deposit"] is None:
        run["deposit"] = run["initial_deposit"]
    report_spread = num(s.get("Spread"))
    if report_spread is not None:
        run["spread_mode"] = f"{run['spread_mode']}; report Spread={report_spread:g} points"
    dd_money, dd_pct = money_and_pct(s.get("Maximal drawdown"))
    _rel_money, rel_pct = money_and_pct(s.get("Relative drawdown"))
    run["max_dd_money"], run["max_dd_pct"], run["rel_dd_pct"] = dd_money, dd_pct if dd_pct is not None else rel_pct, rel_pct
    short_n, _sp = count_and_pct(s.get("Short positions (won %)"))
    long_n, _lp = count_and_pct(s.get("Long positions (won %)"))
    for tr in trades:
        tr.split_tag = "IS" if tr.close_time[:4] <= "2025" else "OOS"
    set_row = sets.get(str(task["set_sha"]))
    archetype = str(set_row["strategy_archetype"]) if set_row else "single_shot"
    assign_lot_layers(trades)
    baskets = assign_baskets(trades, task_id, symbol, archetype)
    run.update(outlier_metrics(trades))
    run.update(drawdown_metrics(trades, run["initial_deposit"]))
    run["max_consec_losses"] = max_consec_losses(baskets)
    n = len(trades)
    nets = [tr.net_profit for tr in trades]
    run["n_trades"], run["n_baskets"] = n, len(baskets)
    run["net_profit"] = round(sum(nets), 2) if n else (num(s.get("Total net profit")) or 0.0)
    run["win_pct"] = round(100.0 * sum(1 for x in nets if x > 0) / n, 2) if n else None
    run["long_trades"] = long_n if long_n is not None else sum(1 for tr in trades if tr.direction == "buy")
    run["short_trades"] = short_n if short_n is not None else sum(1 for tr in trades if tr.direction == "sell")
    if n == 0:
        run["verdict"], run["retire_reason_tag"] = "RETIRED", "NO_TRADE"
    if n:
        run.update(unit_value_per_lot(trades, float(run["pip_size"])))   # needs real trades, never a zero-trade run
    if not recon.trades_ok:
        notes.append(f"RECON trades header={recon.header_trades} parsed={recon.parsed_trades}")
    if not recon.net_ok:
        notes.append(f"RECON net header={recon.header_net} sum={recon.sum_net}")
    if pair_flags:
        notes.append("PAIRING " + "; ".join(pair_flags[:3]))
    if not recon.ok:
        run["ingest_status"] = "RECON_FAIL"
    elif pair_flags:
        run["ingest_status"] = "PAIRING_FAIL"
    elif parsed.tf and code_tf and parsed.tf != code_tf:
        run["ingest_status"] = "TF_CONFLICT"
    elif n == 0:
        run["ingest_status"] = "NO_TRADES"
    run["ingest_notes"] = "; ".join(notes)[:1000] or None
    for tr in trades:
        row = {c: getattr(tr, c) for c in trade_cols if c != "trade_id"}
        row["trade_id"] = f"{tr.run_id}:{tr.order_no}"
        trade_rows.append(row)
    for b in baskets:
        basket_rows.append({c: getattr(b, c, None) for c in basket_cols})


# --------------------------------------------------------------------------- #
# path
# --------------------------------------------------------------------------- #
_TRADE_FIELDS = ("run_id", "order_no", "direction", "lots", "open_time", "close_time", "open_price", "close_price",
                 "sl_final", "tp_final", "n_modifies", "close_type", "forced_close", "profit_raw",
                 "balance_residual", "net_profit", "basket_id", "basket_seq", "lot_layer", "add_type", "split_tag")
_BASKET_FIELDS = ("basket_id", "run_id", "symbol", "direction", "basket_algo", "open_time", "close_time", "n_orders",
                  "max_layer", "total_lots", "net_profit", "break_even_price", "forced_close")


def load_trade_rows(conn: sqlite3.Connection, run_id: str) -> List[TradeRow]:
    rows = schema.fetch_dicts(conn, "SELECT * FROM bt_trades WHERE run_id=? ORDER BY order_no", (run_id,))
    return [TradeRow(**{k: r[k] for k in _TRADE_FIELDS}, balance_after=None) for r in rows]


def load_baskets(conn: sqlite3.Connection, run_id: str) -> List[Basket]:
    rows = schema.fetch_dicts(
        conn,
        "SELECT * FROM bt_baskets WHERE run_id=? ORDER BY open_time, LENGTH(basket_id), basket_id",
        (run_id,))
    out = []
    for r in rows:
        b = Basket(**{c: r[c] for c in _BASKET_FIELDS})
        b.basket_mae_money, b.basket_mae_pips = r.get("basket_mae_money"), r.get("basket_mae_pips")
        b.mfe_mae_source = r.get("mfe_mae_source") or UNAVAILABLE
        out.append(b)
    return out


def path(args: argparse.Namespace) -> int:
    conn = schema.connect(args.db)
    source = HistorySource(args.history_dir)
    rates = UsdRates(source)
    where, params = "n_trades > 0", []
    if args.run:
        where += " AND run_id=?"
        params.append(args.run)
    if args.filter:
        where += " AND batch_id=?"
        params.append(args.filter)
    runs = schema.fetch_dicts(conn, f"SELECT run_id, symbol, tf, digits, pip_size FROM bt_runs WHERE {where} ORDER BY run_id", params)
    tally: Counter = Counter()
    t0 = time.time()
    for i, r in enumerate(runs, 1):
        rid, symbol, tf = str(r["run_id"]), str(r["symbol"]), str(r["tf"] or "")
        trades = load_trade_rows(conn, rid)
        baskets = load_baskets(conn, rid)
        med = unit_value_per_lot(trades, float(r["pip_size"]))
        if med["unit_value_per_lot"] is not None:
            v = float(med["unit_value_per_lot"])
            unit_value = lambda t, _v=v: _v  # noqa: E731
            tag, uv_run, uv_n = "MEDIAN", v, int(med["unit_value_n"])
        else:
            hit = [x for x in (unit_value_fallback(symbol, t.open_time, rates) for t in trades) if x is not None]
            if hit:
                unit_value = lambda t, _s=symbol, _r=rates: unit_value_fallback(_s, t.open_time, _r)  # noqa: E731
                tag, uv_run, uv_n = "FALLBACK", sorted(hit)[len(hit) // 2], len(hit)
            else:
                unit_value = lambda t: None  # noqa: E731
                tag, uv_run, uv_n = "UNAVAILABLE", None, 0
        res = compute_run_path(trades, source, symbol=symbol, tf=tf, digits=int(r["digits"]),
                               unit_value=unit_value, server_offset_min=args.server_offset_min)
        compute_basket_mae(baskets, trades, source, symbol=symbol, tf=tf, unit_value=unit_value,
                           server_offset_min=args.server_offset_min)
        conn.executemany(
            "UPDATE bt_trades SET net_pips=?, mfe_pips=?, mae_pips=?, mfe_money=?, mae_money=?, mfe_mae_source=? "
            "WHERE trade_id=?",
            [(t.net_pips, t.mfe_pips, t.mae_pips, t.mfe_money, t.mae_money, t.mfe_mae_source, f"{rid}:{t.order_no}")
             for t in trades])
        conn.executemany(
            "UPDATE bt_baskets SET basket_mae_money=?, basket_mae_pips=?, mfe_mae_source=? WHERE basket_id=?",
            [(b.basket_mae_money, b.basket_mae_pips, b.mfe_mae_source, b.basket_id) for b in baskets])
        conn.execute(
            "UPDATE bt_runs SET mfe_mae_source=?, path_precision=?, path_mix=?, alignment_ratio=?, "
            "unit_value_per_lot=?, unit_val_source=?, unit_value_n=? WHERE run_id=?",
            (res.path_precision, res.path_precision, _j(res.sources), res.alignment_ratio, uv_run, tag, uv_n, rid))
        tally[res.path_precision] += 1
        if i % 100 == 0:
            conn.commit()
            _log(f"  … {i}/{len(runs)} ({time.time() - t0:.0f}s) {dict(tally)}")
    conn.commit()
    conn.close()
    _log(f"path: {len(runs)} runs in {time.time() - t0:.1f}s | precision: {dict(tally)}")
    return 0


# --------------------------------------------------------------------------- #
# verify
# --------------------------------------------------------------------------- #
def verify(args: argparse.Namespace) -> int:
    conn = schema.connect(args.db)
    runs = schema.fetch_dicts(conn, "SELECT * FROM bt_runs ORDER BY run_id")
    status = dict(conn.execute("SELECT ingest_status, COUNT(*) FROM bt_runs GROUP BY 1 ORDER BY 1").fetchall())
    sums = {str(a): (int(b), float(c or 0)) for a, b, c in
            conn.execute("SELECT run_id, COUNT(*), ROUND(SUM(net_profit),2) FROM bt_trades GROUP BY run_id")}
    by_run = {str(r["run_id"]): r for r in runs}
    n_reports = trades_ok = net_ok = 0
    bad: List[str] = []
    for r in runs:
        if r["ingest_status"] == "NO_REPORT":
            continue
        n_reports += 1
        try:
            summary = json.loads(r["summary_json"] or "{}")
        except ValueError:
            summary = {}
        header_n = num(summary.get("Total trades"))
        header_net = num(summary.get("Total net profit"))
        cnt, total = sums.get(str(r["run_id"]), (0, 0.0))
        ok_n = header_n is None or int(header_n) == cnt
        ok_net = header_net is None or abs(float(header_net) - total) <= 0.01 + 1e-9
        trades_ok += 1 if ok_n else 0
        net_ok += 1 if ok_net else 0
        if not (ok_n and ok_net):
            bad.append(f"{r['run_id']}: header trades={header_n} parsed={cnt} | header net={header_net} sum={total}")
    print("== BT registry verify (gate #1 parse precision) ==")
    print(f"runs: {len(runs)} | ingest_status: {status}")
    print(f"gate#1 reports checked: {n_reports}")
    print(f"gate#1 trade count == header 'Total trades' (100% required): {trades_ok}/{n_reports}")
    print(f"gate#1 sum(net_profit) vs header 'Total net profit' (<=0.01): {net_ok}/{n_reports}")
    for line in bad[:20]:
        print("  MISMATCH", line)
    sets = schema.fetch_dicts(conn, "SELECT * FROM set_versions")
    set_ok = 0
    set_bad: List[str] = []
    other_keys: Counter = Counter()
    for s in sets:
        params = _setfile.parse_set_text(s["raw_set_text"])
        merged: Dict[str, str] = {}
        for col in ("entry_params", "grid_lot_params", "exit_risk_params", "session_filter_params", "other_params"):
            part = json.loads(s[col] or "{}")
            merged.update(part)
            if col == "other_params":
                other_keys.update(part.keys())
        if merged == params and set_sha256(normalize_set_text(s["raw_set_text"])) == s["set_sha256"]:
            set_ok += 1
        else:
            set_bad.append(str(s["set_sha256"])[:12])
    print(f"gate#1 .set round trip (TaskInfo -> registry -> parse, 100% params): {set_ok}/{len(sets)}")
    for line in set_bad[:10]:
        print("  SET MISMATCH", line)
    print(f"lineage: {sum(1 for s in sets if s['parent_set_sha256'])}/{len(sets)} sets have a parent")
    print(f"archetype (sets): {dict(Counter(str(s['strategy_archetype']) for s in sets).most_common())}")
    print(f"ea_family (sets): {dict(Counter(str(s['ea_family']) for s in sets).most_common())}")
    print(f"params in other_params (not matched by the 4-group table, kept): {len(other_keys)} distinct")
    print("  top unclassified:", other_keys.most_common(30))
    print(f"trades: {conn.execute('SELECT COUNT(*) FROM bt_trades').fetchone()[0]} | "
          f"baskets: {conn.execute('SELECT COUNT(*) FROM bt_baskets').fetchone()[0]}")
    print(f"mfe_mae_source (trades): {dict(conn.execute('SELECT mfe_mae_source, COUNT(*) FROM bt_trades GROUP BY 1 ORDER BY 2 DESC').fetchall())}")
    print(f"unit_val_source (runs): {dict(conn.execute('SELECT unit_val_source, COUNT(*) FROM bt_runs GROUP BY 1 ORDER BY 2 DESC').fetchall())}")
    if args.samples:
        for rid in args.samples:
            r = by_run.get(rid)
            if not r:
                print(f"  sample {rid}: not found")
                continue
            cnt, total = sums.get(rid, (0, 0.0))
            summary = json.loads(r["summary_json"] or "{}")
            print(f"  sample {rid}: {r['ea_name']} {r['symbol']} {r['tf']} status={r['ingest_status']} | trades "
                  f"header={summary.get('Total trades')} parsed={cnt} | net header={summary.get('Total net profit')} "
                  f"sum={total} | path={r['path_precision']} align={r['alignment_ratio']} unit={r['unit_val_source']}")
    conn.close()
    return 0 if (not bad and not set_bad) else 1


# --------------------------------------------------------------------------- #
# export
# --------------------------------------------------------------------------- #
_RUN_COLS = ("run_id", "batch_id", "set_sha256", "ea_name", "symbol", "tf", "from_date", "to_date", "deposit",
             "ingest_status", "n_trades", "n_baskets", "net_profit", "profit_factor", "expected_payoff", "max_dd_pct",
             "win_pct", "long_trades", "short_trades", "net_ex_top3", "pf_ex_top3", "expectancy_ex_top3",
             "net_ex_best_month", "pf_ex_best_month", "top3_flag", "max_dd_duration_days", "max_consec_losses",
             "verdict", "retire_reason_tag", "unit_val_source", "mfe_mae_source", "path_precision", "path_mix", "alignment_ratio",
             "modelling_quality")
_TRADE_COLS = ("order_no", "direction", "lots", "open_time", "close_time", "open_price", "close_price", "sl_final",
               "tp_final", "n_modifies", "close_type", "forced_close", "profit_raw", "balance_residual", "net_profit",
               "net_pips", "mfe_pips", "mae_pips", "mfe_money", "mae_money", "basket_seq", "lot_layer", "add_type",
               "split_tag", "mfe_mae_source", "basket_id")
_BASKET_COLS = ("basket_id", "direction", "basket_algo", "open_time", "close_time", "n_orders", "max_layer",
                "total_lots", "net_profit", "break_even_price", "basket_mae_money", "basket_mae_pips", "forced_close",
                "mfe_mae_source")
MAX_FILE_BYTES = 500 * 1024


def _compact(cols: Sequence[str], rows: Sequence[Dict[str, object]]) -> Dict[str, object]:
    return {"cols": list(cols), "rows": _split_rows(cols, rows, 1 << 62)[0]["rows"]}


def _split_rows(cols: Sequence[str], rows: Sequence[Dict[str, object]], budget: int) -> List[Dict[str, object]]:
    """Compact ``{"cols", "rows"}`` blocks, each serialising to about ``budget`` bytes at most.

    A block always holds at least one row, so a budget below one row still makes
    progress instead of looping.
    """
    blocks: List[Dict[str, object]] = []
    cur: List[List[object]] = []
    size = 0
    for r in rows:
        vals = []
        for c in cols:
            v = r.get(c)
            vals.append(round(v, 5) if isinstance(v, float) else v)
        s = len(_dump(vals)) + 1
        if cur and size + s > budget:
            blocks.append({"cols": list(cols), "rows": cur})
            cur, size = [], 0
        cur.append(vals)
        size += s
    blocks.append({"cols": list(cols), "rows": cur})
    return blocks


def export(args: argparse.Namespace) -> int:
    conn = schema.connect(args.db)
    out = args.out
    runs = schema.fetch_dicts(conn, "SELECT * FROM bt_runs ORDER BY batch_id, run_id")
    sets = schema.fetch_dicts(conn, "SELECT * FROM set_versions ORDER BY ea_family, first_start, set_sha256")
    camps = schema.fetch_dicts(conn, "SELECT * FROM strategy_campaigns ORDER BY campaign_id")
    total = 0
    os.makedirs(os.path.join(out, "sets"), exist_ok=True)
    set_index = []
    for s in sets:
        sha12 = str(s["set_sha256"])[:12]
        text = str(s["raw_set_text"])
        _assert_public(text.encode("utf-8"), f"sets/{sha12}.set")
        with open(os.path.join(out, "sets", f"{sha12}.set"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        total += len(text.encode("utf-8"))
        set_index.append({
            "sha12": sha12, "name": s["set_name"], "ea_family": s["ea_family"], "ea_name": s["ea_name"],
            "parent": str(s["parent_set_sha256"])[:12] if s["parent_set_sha256"] else None,
            "archetype": s["strategy_archetype"], "first_start": s["first_start"],
            "diff": json.loads(s["param_diff_json"]) if s["param_diff_json"] else None,
        })
    batches: Dict[str, List[Dict[str, object]]] = defaultdict(list)
    for r in runs:
        batches[str(r["batch_id"])].append(r)
    batch_rows = []
    for bid, rows in sorted(batches.items()):
        fname = f"batches/{_slug(bid)}.json"
        payload = _dump(_compact(_RUN_COLS, rows))
        _assert_public(payload, fname)
        total += _write(os.path.join(out, fname), payload)
        batch_rows.append({"batch_id": bid, "file": fname, "n_runs": len(rows),
                           "n_trades": sum(int(x["n_trades"] or 0) for x in rows)})
    index = {
        "meta": {
            "system": "TSA BT Registry", "schema_version": schema.SCHEMA_VERSION,
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "source": "local-dir" if args.source_dir else args.ref,   # a local path is never published
            "n_runs": len(runs), "n_sets": len(sets), "n_campaigns": len(camps),
            "pip_rule": "1 pip = 10 points (FX 5-digit 0.0001, JPY 3-digit 0.01, XAU 2-digit 0.1)",
            "net_rule": "net_profit = Balance delta (profit + swap + commission); balance_residual = rounding leftover",
        },
        "campaigns": _compact(("campaign_id", "ea_family", "strategy_archetype", "intent_summary", "target_regime",
                               "entry_hypothesis", "risk_redline_dd_pct", "target_symbols", "baseline_set_sha256"), camps),
        "sets": set_index,
        "batches": batch_rows,
    }
    payload = _dump(index)
    _assert_public(payload, "index.json")
    total += _write(os.path.join(out, "index.json"), payload)
    n_files = 0
    if not args.no_runs:
        if args.runs:
            wanted = set(args.runs)
            selected = [r for r in runs if r["run_id"] in wanted]
        elif args.filter:
            # (b) someone named a batch: that batch's full trade detail, whatever its verdict
            selected = [r for r in runs if r["batch_id"] == args.filter and int(r["n_trades"] or 0) > 0]
        else:
            # (a) boss ruling 2026-12-18: Pages carries the watchlist's trade detail only;
            # every other batch stays in the local SQLite until it is asked for with --filter
            selected = [r for r in runs if str(r["verdict"]).startswith("WATCHLIST")
                        and int(r["n_trades"] or 0) > 0]
        payloads = []
        projected = 0
        n_parts = 0
        for r in selected:
            rid = str(r["run_id"])
            trades = schema.fetch_dicts(conn, "SELECT * FROM bt_trades WHERE run_id=? ORDER BY order_no", (rid,))
            baskets = schema.fetch_dicts(
                conn,
                "SELECT * FROM bt_baskets WHERE run_id=? ORDER BY open_time, LENGTH(basket_id), basket_id",
                (rid,))
            head = {"run": {c: r.get(c) for c in _RUN_COLS}, "baskets": _compact(_BASKET_COLS, baskets)}
            blocks = _split_rows(_TRADE_COLS, trades, MAX_FILE_BYTES - len(_dump(head)) - 400)
            files = []
            if len(blocks) == 1:
                # everything fits under the 500 KB gate: one self-contained file
                files.append((f"runs/{rid}.json", {**head, "trades": blocks[0]}))
            else:
                # a 3,000-trade run cannot fit: the head lists the parts, each part stays under the gate
                files.append((f"runs/{rid}.json", {**head, "trades_cols": blocks[0]["cols"],
                                                   "trades_parts": [f"runs/{rid}.t{i}.json" for i in range(1, len(blocks) + 1)]}))
                for i, block in enumerate(blocks, 1):
                    files.append((f"runs/{rid}.t{i}.json", block))
                    n_parts += 1
            for name, obj in files:
                data = _dump(obj)
                payloads.append((name, data))
                projected += len(data)
        mb = projected / 1e6
        _log(f"run details selected: {len(selected)} runs ({n_parts} trade parts), projected {mb:.2f} MB")
        if args.max_total_mb and projected > args.max_total_mb * 1e6:
            _log(f"ABORT: projected {mb:.2f} MB exceeds --max-total-mb {args.max_total_mb}; narrow with "
                 "--filter / --runs, raise the budget, or pass --no-runs")
            conn.close()
            return 2
        for name, data in payloads:
            if len(data) > MAX_FILE_BYTES:
                _log(f"  !! {name}: {len(data)} bytes exceeds the 500 KB gate, skipped")
                continue
            _assert_public(data, name)
            total += _write(os.path.join(out, name), data)
            n_files += 1
    _log(f"export -> {out}: index.json + {len(batch_rows)} batches + {len(set_index)} sets + {n_files} run details, "
         f"{total / 1e6:.2f} MB")
    conn.close()
    return 0


def _write(path: str, data: bytes) -> int:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)
    return len(data)


# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="engine.bt_registry.cli", description="TSA BT registry (#163 WP-BT1)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("ingest", help="parse reports + TaskInfo into SQLite")
    p.add_argument("--db", default=DEFAULT_DB)
    p.add_argument("--repo", default=".", help="git repo holding the source ref")
    p.add_argument("--ref", default=DEFAULT_REF)
    p.add_argument("--subtree", default=DEFAULT_SUBTREE)
    p.add_argument("--source-dir", default="", help="read from a folder instead of a git ref")
    p.add_argument("--limit", type=int, default=0, help="stop after N runs (smoke tests)")
    p.set_defaults(fn=ingest)

    p = sub.add_parser("path", help="rebuild MFE/MAE from .hst bars")
    p.add_argument("--db", default=DEFAULT_DB)
    p.add_argument("--history-dir", required=True)
    p.add_argument("--run", default="")
    p.add_argument("--filter", default="", help="batch_id")
    p.add_argument("--server-offset-min", type=int, default=0)
    p.set_defaults(fn=path)

    p = sub.add_parser("verify", help="gate #1 output (parse precision)")
    p.add_argument("--db", default=DEFAULT_DB)
    p.add_argument("--samples", nargs="*", default=[])
    p.set_defaults(fn=verify)

    p = sub.add_parser("export", help="static JSON for docs/data/bt_registry")
    p.add_argument("--db", default=DEFAULT_DB)
    p.add_argument("--out", default=os.path.join("docs", "data", "bt_registry"))
    p.add_argument("--ref", default=DEFAULT_REF)
    p.add_argument("--source-dir", default="")
    p.add_argument("--filter", default="", help="batch_id: export that batch's full trade detail")
    p.add_argument("--runs", nargs="*", default=[])
    p.add_argument("--no-runs", action="store_true", help="index + batches + sets only")
    p.add_argument("--max-total-mb", type=float, default=25.0, help="0 disables the size guard")
    p.set_defaults(fn=export)
    return ap


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.fn(args))


if __name__ == "__main__":
    sys.exit(main())
