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
from .cross_ea_indicators import CORETF_MAP, TF_MINUTES, closed_index, indicator_params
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
    iso_minutes,
    max_consec_losses,
    money_and_pct,
    normalize_set_text,
    num,
    outlier_metrics,
    PARAM_GROUP_ORDER,
    PARAM_GROUPS,
    param_group,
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
    Series,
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
             "dd_unrecovered", "modelling_quality")
#: WP-BT3: the defence variants and the filter leaderboard, in the shape the front end reads them
_WHATIF_COLS = ("variant", "rule", "net", "pf", "expectancy", "max_dd_pct", "n_trades", "n_total", "n_stops", "n_skipped",
                "n_triggered", "n_wins", "trigger_rate", "win_rate", "overlay_net", "base_net", "base_max_dd_pct",
                "pct", "pre_order_count", "pre_order_lot", "wait_pips", "tp_pips", "sl_pips", "max_seq", "sl_cap_pips",
                "n_copies", "restart_mode", "restart_name", "n_hedges", "exit", "worst_floating", "bars_cover", "path_precision")
_BOARD_COLS = ("scope", "filter_id", "n_total", "n_kept", "n_no_snapshot", "n_orders_dropped", "poison_total", "poison_kept",
               "poison_intercept_pct", "good_total", "good_kept", "good_keep_pct", "pf_base", "pf_after", "net_base", "net_after",
               "max_dd_after_pct", "max_dd_worst_pct", "is_n", "is_pf", "is_total", "oos_n", "oos_pf", "consistency",
               "landing_path")
_TRADE_COLS = ("order_no", "direction", "lots", "open_time", "close_time", "open_price", "close_price", "sl_final",
               "tp_final", "n_modifies", "close_type", "forced_close", "profit_raw", "balance_residual", "net_profit",
               "net_pips", "mfe_pips", "mae_pips", "mfe_money", "mae_money", "basket_seq", "lot_layer", "add_type",
               "split_tag", "mfe_mae_source", "basket_id",
               "stc_k", "stc_d", "adx", "di_diff", "regime", "macd_diff_inc", "atr_points", "hl_avg_points",
               "vlt_rising", "rsi", "bb_dist_upper_pips", "bb_dist_lower_pips", "bb_pos",
               "crossma_dir", "tunnel_bull", "tunnel_bear", "nbar_hl_pips",
               "ccy_base", "ccy_quote", "ccy_diff", "corr", "maxccy_count")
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


#: headroom kept for the JSON cols header, array brackets and commas of a batch file
_BATCH_HEADROOM = 2048


def _select_detail_runs(runs: Sequence[Dict[str, object]], args: argparse.Namespace) -> List[Dict[str, object]]:
    """Which runs get resident detail: ``--runs``, or a named batch, or the watchlist by default."""
    if args.runs:
        wanted = set(args.runs)
        return [r for r in runs if r["run_id"] in wanted]
    if args.filter:
        # (b) someone named a batch: that batch's full trade detail, whatever its verdict
        return [r for r in runs if r["batch_id"] == args.filter and int(r["n_trades"] or 0) > 0]
    # (a) boss ruling 2026-12-18: Pages carries the watchlist's trade detail only;
    # every other batch stays in the local SQLite until it is asked for with --filter
    return [r for r in runs if str(r["verdict"]).startswith("WATCHLIST") and int(r["n_trades"] or 0) > 0]


def _flat_whatif(rows: Sequence[Dict[str, object]]) -> List[Dict[str, object]]:
    out = []
    for r in rows:
        d = {**json.loads(r["params_json"] or "{}"), **json.loads(r["metrics_json"] or "{}")}
        d["rule"] = json.loads(r["rule"]) if r.get("rule") else []
        if d.get("n_trades") is None and d.get("n_total") is not None:
            d["n_trades"] = d["n_total"]
        out.append(d)
    return out


def export(args: argparse.Namespace) -> int:
    """Static layer under ``docs/data/bt_registry/`` for the BT front end (WP-BT3).

    ``index.json`` (summary, set index, batch list, leaderboard and what-if
    indexes), ``batches/`` (every run, compact, split when a batch outgrows the
    gate), ``sets/`` (the untouched ``.set`` plus its five parameter groups),
    ``whatif/`` and ``board/`` (defence variants and the filter leaderboard),
    ``runs/`` (trade detail for the resident runs only). Every file is under
    ``MAX_FILE_BYTES`` and scanned for local-environment leaks before it is
    written.
    """
    conn = schema.connect(args.db)
    out = args.out
    runs = schema.fetch_dicts(conn, "SELECT * FROM bt_runs ORDER BY batch_id, run_id")
    sets = schema.fetch_dicts(conn, "SELECT * FROM set_versions ORDER BY ea_family, first_start, set_sha256")
    camps = schema.fetch_dicts(conn, "SELECT * FROM strategy_campaigns ORDER BY campaign_id")
    total = 0
    n_files = 0

    def put(name: str, obj: object) -> bytes:
        """Serialise, scan, size-check and write one file; returns the payload."""
        nonlocal total, n_files
        data = _dump(obj)
        _assert_public(data, name)
        if len(data) > MAX_FILE_BYTES:
            _log(f"  !! {name}: {len(data)} bytes exceeds the 500 KB gate, skipped")
            return data
        total += _write(os.path.join(out, name), data)
        n_files += 1
        return data

    # ---- sets: the untouched .set plus its five parameter groups (one truth for the diff table) ----
    os.makedirs(os.path.join(out, "sets"), exist_ok=True)
    set_index = []
    for s in sets:
        sha12 = str(s["set_sha256"])[:12]
        text = str(s["raw_set_text"])
        _assert_public(text.encode("utf-8"), f"sets/{sha12}.set")
        with open(os.path.join(out, "sets", f"{sha12}.set"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        total += len(text.encode("utf-8"))
        n_files += 1
        groups = {g: json.loads(s[g] or "{}") for g in
                  ("entry_params", "grid_lot_params", "exit_risk_params", "session_filter_params", "other_params")}
        diff = json.loads(s["param_diff_json"]) if s["param_diff_json"] else None
        if diff:
            for item in diff:
                item["group"] = param_group(item["key"])
        put(f"sets/{sha12}.json", {"sha12": sha12, "name": s["set_name"], "ea_family": s["ea_family"],
                                    "ea_name": s["ea_name"], "groups": groups, "diff": diff})
        set_index.append({
            "sha12": sha12, "name": s["set_name"], "ea_family": s["ea_family"], "ea_name": s["ea_name"],
            "parent": str(s["parent_set_sha256"])[:12] if s["parent_set_sha256"] else None,
            "archetype": s["strategy_archetype"], "first_start": s["first_start"], "groups_file": f"sets/{sha12}.json",
        })

    # ---- batches: every run, compact; a batch that outgrows the gate is split into parts ----
    batches: Dict[str, List[Dict[str, object]]] = defaultdict(list)
    for r in runs:
        batches[str(r["batch_id"])].append(r)
    batch_rows = []
    for bid, rows in sorted(batches.items()):
        slug = _slug(bid)
        blocks = _split_rows(_RUN_COLS, rows, MAX_FILE_BYTES - _BATCH_HEADROOM)
        names = []
        for i, block in enumerate(blocks, 1):
            name = f"batches/{slug}.json" if i == 1 else f"batches/{slug}.p{i}.json"
            put(name, block)
            names.append(name)
        batch_rows.append({"batch_id": bid, "file": names[0], "files": names, "n_runs": len(rows),
                          "n_trades": sum(int(x["n_trades"] or 0) for x in rows)})

    # ---- what-if variants for the resident runs, and the filter leaderboard per group ----
    selected = [] if args.no_runs else _select_detail_runs(runs, args)
    whatif_files = []
    for r in selected:
        rid = str(r["run_id"])
        rows = schema.fetch_dicts(conn, "SELECT * FROM bt_whatif_runs WHERE run_id=? ORDER BY variant, rule", (rid,))
        if rows:
            put(f"whatif/{rid}.json", _compact(_WHATIF_COLS, _flat_whatif(rows)))
            whatif_files.append(rid)
    if args.no_runs:
        whatif_dir = os.path.join(out, "whatif")
        if os.path.isdir(whatif_dir):
            whatif_files = sorted(
                fn[:-5] for fn in os.listdir(whatif_dir)
                if fn.endswith(".json") and os.path.isfile(os.path.join(whatif_dir, fn))
            )
    board_files = []
    for (gk,) in conn.execute("SELECT DISTINCT group_key FROM bt_filter_board ORDER BY group_key"):
        rows = schema.fetch_dicts(conn, "SELECT * FROM bt_filter_board WHERE group_key=? ORDER BY scope, filter_id", (gk,))
        name = f"board/{_slug(str(gk))}.json"
        put(name, _compact(_BOARD_COLS, rows))
        board_files.append({"group_key": gk, "file": name, "n_rows": len(rows)})

    # ---- chart_runs: discover which runs have a slices manifest.json (zero blind 404 probes) ----
    charts_dir = getattr(args, "charts_dir", os.path.join("docs", "data", "bt_charts"))
    chart_runs: List[str] = []
    if charts_dir and os.path.isdir(charts_dir):
        for entry in sorted(os.listdir(charts_dir)):
            if os.path.isfile(os.path.join(charts_dir, entry, "manifest.json")):
                chart_runs.append(entry)

    # ---- index ----
    index = {
        "meta": {
            "system": "TSA BT Registry", "schema_version": schema.SCHEMA_VERSION, "sec_schema": 1,
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "source": "local-dir" if args.source_dir else args.ref,   # a local path is never published
            "n_runs": len(runs), "n_sets": len(sets), "n_campaigns": len(camps),
            "pip_rule": "EA Pip Adjust: FX 28 pairs 0.0001 (JPY 0.01); XAUUSD always 0.01 (2 or 3 digits); "
                           "Others/Indices/XAG 10^-digits",
            "net_rule": "net_profit = Balance delta (profit + swap + commission); balance_residual = rounding leftover",
            # the parameter four-group table, so the front end never keeps a second copy of it
            "param_groups": {g: list(PARAM_GROUPS[g]) for g in PARAM_GROUP_ORDER},
        },
        "campaigns": _compact(("campaign_id", "ea_family", "strategy_archetype", "intent_summary", "target_regime",
                               "entry_hypothesis", "risk_redline_dd_pct", "target_symbols", "baseline_set_sha256"), camps),
        "sets": set_index,
        "batches": batch_rows,
        "whatif_runs": whatif_files,
        "board_files": board_files,
        "chart_runs": chart_runs,
    }
    put("index.json", index)

    # ---- trade detail for the resident runs (chunked, parts listed in the head) ----
    payloads = []
    projected = 0
    n_parts = 0
    for r in selected:
        rid = str(r["run_id"])
        trades = schema.fetch_dicts(
            conn,
            "SELECT t.*, i.stc_k, i.stc_d, i.adx, i.di_diff, i.regime, i.macd_diff_inc, i.atr_points, "
            "       i.hl_avg_points, i.vlt_rising, i.rsi, i.bb_dist_upper_pips, "
            "       i.bb_dist_lower_pips, i.bb_pos, i.crossma_dir, i.tunnel_bull, i.tunnel_bear, "
            "       i.nbar_hl_pips, i.ccy_base, i.ccy_quote, i.ccy_diff, i.corr, i.maxccy_count "
            "FROM bt_trades t LEFT JOIN bt_trade_indicators i ON i.trade_id = t.trade_id "
            "WHERE t.run_id=? ORDER BY t.order_no",
            (rid,))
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
    _log(f"resident runs: {len(selected)} ({n_parts} trade parts), projected {mb:.2f} MB")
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
    _log(f"export -> {out}: index.json + {len(batch_rows)} batches + {len(set_index)} sets + {len(whatif_files)} what-if "
         f"+ {len(board_files)} boards + run details for {len(selected)} runs, {total / 1e6:.2f} MB")
    conn.close()
    return 0


def _write(path: str, data: bytes) -> int:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)
    return len(data)


# --------------------------------------------------------------------------- #
# WP-BT2: indicator snapshots, what-if variants, filter board, chart slices
# --------------------------------------------------------------------------- #
def _select_runs(conn: sqlite3.Connection, args: argparse.Namespace, need_trades: bool = True) -> List[Dict[str, object]]:
    where, params = [], []
    if getattr(args, "run", ""):
        where.append("run_id=?")
        params.append(args.run)
    if getattr(args, "filter", ""):
        where.append("batch_id=?")
        params.append(args.filter)
    if getattr(args, "family", ""):
        where.append("ea_name LIKE ?")
        params.append(f"{args.family}%")
    if need_trades:
        where.append("n_trades > 0")
    if not args.run and not args.filter and not args.family and not getattr(args, "all", False):
        where.append("verdict LIKE 'WATCHLIST%'")      # the resident layer, same rule as export
    sql = "SELECT * FROM bt_runs" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY run_id"
    return schema.fetch_dicts(conn, sql, params)


def _run_params(conn: sqlite3.Connection, run: Dict[str, object]) -> Tuple[Dict[str, str], str]:
    row = schema.fetch_dicts(conn, "SELECT * FROM set_versions WHERE set_sha256=?", (run.get("set_sha256") or "",))
    if not row:
        return {}, str(run.get("ea_name") or "")
    r = row[0]
    params: Dict[str, str] = {}
    for col in ("entry_params", "grid_lot_params", "exit_risk_params", "session_filter_params", "other_params"):
        params.update(json.loads(r[col] or "{}"))
    return params, str(r.get("ea_family") or run.get("ea_name") or "")


_VALID_TF_MIN = frozenset((1, 5, 15, 30, 60, 240, 1440, 10080, 43200))


def _bars_for(source: HistorySource, symbol: str, chart_tf: str, params: Dict[str, str],
              ip=None) -> Dict[int, Series]:
    """Series for the chart timeframe plus every timeframe the indicators ask for.

    Reads from ``IndicatorParams`` directly (catching ``VltTf`` / ``CorrTf`` /
    ``AtrTf`` / ``CheckTF`` that the older suffix check missed) and also scans
    any ``*tf`` parameter and ``coreTF*`` code so nothing is silently skipped.
    """
    wanted = {TF_MINUTES.get(chart_tf)}
    if ip is None:
        ip = indicator_params(params)
    blocks = [ip.stc, ip.stc_entry, ip.bb, ip.adx, ip.macd, ip.vlt, ip.vegas, ip.vegas.get("enter") or {},
              ip.rsi, ip.ccy, ip.brk, ip.crossma.get("fast") or {}, ip.crossma.get("slow") or {}]
    for b in blocks:
        tf = b.get("tf") if isinstance(b, dict) else None
        if tf in _VALID_TF_MIN:
            wanted.add(int(tf))
    for key, raw in params.items():
        kl = key.lower()
        if kl.endswith("tf") or kl.endswith("timeframes"):
            try:
                v = int(float(raw))
            except (TypeError, ValueError):
                continue
            if v in _VALID_TF_MIN:
                wanted.add(v)
        elif kl.startswith("coretf"):
            try:
                code = int(float(raw))
            except (TypeError, ValueError):
                continue
            nm = CORETF_MAP.get(code)
            if nm and nm in TF_MINUTES:
                wanted.add(TF_MINUTES[nm])
    out: Dict[int, Series] = {}
    for tf in wanted:
        if tf is None:
            continue
        s = source.series(symbol, tf)
        if s is not None:
            out[tf] = s
    return out


class CrossBook:
    """Cross-symbol figures on the same closed-bar clock."""

    def __init__(self, source: HistorySource, symbols: Sequence[str], tf: int, period: int = 14, shift: int = 0):
        from engine.count_power import power_at

        self._power_at = power_at
        self.tf, self.period, self.shift = tf, period, shift
        self.series: Dict[str, Series] = {}
        for s in symbols:
            ser = source.series(s, tf)
            if ser is not None:
                self.series[s] = ser

    def at(self, symbol: str, t_open: int, exposure: Dict[str, int]) -> Dict[str, object]:
        idx: Dict[str, int] = {}
        closes: Dict[str, Sequence[float]] = {}
        for s, ser in self.series.items():
            i = closed_index(ser, t_open, self.tf)
            if i is not None:
                idx[s] = i
                closes[s] = ser.close
        powers = self._power_at(closes, idx, list(idx)) if idx else {}
        base, quote = symbol[:3], symbol[3:6]
        corr = None
        me = self.series.get(symbol)
        i_me = idx.get(symbol)
        if me is not None and i_me is not None and i_me + 1 > self.period + self.shift:
            partner = next((s for s in sorted(self.series) if s[:3] == base and s != symbol), None)
            i_p = idx.get(partner) if partner else None
            if i_p is not None and i_p + 1 > self.period + self.shift:
                a = me.close[i_me - self.shift - self.period + 1: i_me - self.shift + 1]
                b = self.series[partner].close[i_p - self.period + 1: i_p + 1]
                corr = _pearson(a, b)
        top = max(exposure.items(), key=lambda kv: kv[1]) if exposure else None
        return {"ccy_base": powers.get(base), "ccy_quote": powers.get(quote),
                "ccy_diff": (round(powers[base] - powers[quote], 4)
                             if powers.get(base) is not None and powers.get(quote) is not None else None),
                "corr": corr, "maxccy_count": top[1] if top else 0, "maxccy_currency": top[0] if top else None}


def _pearson(a: Sequence[float], b: Sequence[float]) -> Optional[float]:
    n = len(a)
    if n < 3 or n != len(b):
        return None
    ma, mb = sum(a) / n, sum(b) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((y - mb) ** 2 for y in b)
    return round(cov / (va ** 0.5 * vb ** 0.5), 4) if va > 0 and vb > 0 else None


class ExposureBook:
    """How many orders on each currency were open at a given minute, across the runs of one batch."""

    def __init__(self, conn: sqlite3.Connection, batch_id: str):
        self.by_day: Dict[int, List[Tuple[int, int, str, str]]] = defaultdict(list)
        for o, c, sym, d in conn.execute(
                "SELECT t.open_time, t.close_time, r.symbol, t.direction FROM bt_trades t JOIN bt_runs r ON r.run_id=t.run_id "
                "WHERE r.batch_id=?", (batch_id,)):
            om, cm = iso_minutes(o), iso_minutes(c)
            for day in range(om // 1440, cm // 1440 + 1):          # a basket can stay open across midnight
                self.by_day[day].append((om, cm, sym[:3], sym[3:6]))

    def at(self, minute: int) -> Dict[str, int]:
        count: Dict[str, int] = {}
        for om, cm, b, q in self.by_day.get(minute // 1440, []):
            if om <= minute < cm:
                count[b] = count.get(b, 0) + 1
                count[q] = count.get(q, 0) + 1
        return count


_IND_COLS = (
    "trade_id", "run_id", "basket_id", "basket_seq", "add_type", "snap_min", "chart_tf", "avail_json", "raw_json",
    "stc_k", "stc_d", "stc_hist", "stc_k_hi", "stc_k_lo", "stc_add_k", "stc_add_d",
    "stc_high", "stc_low", "stc_reset_high", "stc_reset_low",
    "bb_basis", "bb_upper", "bb_lower", "bb_dist_upper_pips", "bb_dist_lower_pips", "bb_pos", "dw_above", "dw_below",
    "adx", "plus_di", "minus_di", "di_diff", "regime", "adx_buy_ok", "adx_sell_ok",
    "macd", "macd_signal", "macd_hist", "macd_diff_inc",
    "macd_cross_up", "macd_cross_down", "atr_points", "atr_points_prev", "hl_avg_points", "hl_avg_points_prev",
    "vlt_rising", "vlt_ok", "crossma_fast", "crossma_slow", "crossma_dir", "sma12", "sma34", "sma144", "sma169",
    "tunnel_bull", "tunnel_bear", "rsi", "nbar_hl_pips", "breakout_up_dist_pips", "breakout_dn_dist_pips",
    "news_high", "news_mid", "news_low", "ccy_base", "ccy_quote", "ccy_diff", "corr", "maxccy_count", "maxccy_currency",
)


def indicators(args: argparse.Namespace) -> int:
    from . import cross_ea_indicators as X

    conn = schema.connect(args.db)
    source = HistorySource(args.history_dir)
    runs = _select_runs(conn, args)
    news = X.load_news_events(os.path.join(args.news_file) if getattr(args, "news_file", "") else X.NEWS_FILE) \
        if not getattr(args, "no_news", False) else []
    symbols = sorted({r[0] for r in conn.execute("SELECT DISTINCT symbol FROM bt_runs") if r[0]})
    exposures: Dict[str, ExposureBook] = {}
    books: Dict[int, CrossBook] = {}
    tally: Counter = Counter()
    n_rows = 0
    t0 = time.time()
    for n, r in enumerate(runs, 1):
        rid, symbol, tf = str(r["run_id"]), str(r["symbol"]), str(r["tf"] or "")
        chart_tf = TF_MINUTES.get(tf)
        if not chart_tf:
            continue
        params_text, family = _run_params(conn, r)
        ip = X.indicator_params(params_text, family)
        bars = _bars_for(source, symbol, tf, params_text, ip)
        trades = load_trade_rows(conn, rid)
        cross_tf = ip.ccy["tf"] or chart_tf
        book_key = (cross_tf, ip.ccy["period"], ip.ccy["corr_shift"])
        if book_key not in books:
            books[book_key] = CrossBook(source, symbols, cross_tf, ip.ccy["period"], ip.ccy["corr_shift"])
        book = books[book_key]
        batch = str(r["batch_id"])
        if batch not in exposures:
            exposures[batch] = ExposureBook(conn, batch)
        exposure = exposures[batch]

        def cross_fn(m: int, _r=r, _book=book, _exp=exposure) -> Dict[str, object]:
            return _book.at(str(_r["symbol"]), X.chart_bar_open(m, chart_tf), _exp.at(m))

        rows = X.compute_run(trades, bars, ip, symbol=symbol, chart_tf=chart_tf, pip=float(r["pip_size"]),
                             point=float(r["point_size"]), cross_fn=cross_fn, news_events=news)
        payload = []
        for s in rows:
            row = {c: s.get(c) for c in _IND_COLS}
            row["avail_json"] = _j(s.get("avail_json", {}))
            row["raw_json"] = _j({k: v for k, v in s.items() if k not in ("avail_json",)})
            payload.append(row)
            tally.update(f"{k}={v}" for k, v in s["avail_json"].items())
        n_rows += schema.upsert(conn, "bt_trade_indicators", payload)
        if n % 50 == 0:
            conn.commit()
            _log(f"  … {n}/{len(runs)} runs ({time.time() - t0:.0f}s)")
    conn.commit()
    conn.close()
    _log(f"indicators: {len(runs)} runs, {n_rows} snapshots in {time.time() - t0:.1f}s | availability: {dict(tally)}")
    return 0


def whatif(args: argparse.Namespace) -> int:
    from . import whatif_simulator as W

    conn = schema.connect(args.db)
    source = HistorySource(args.history_dir)
    runs = _select_runs(conn, args)
    n_rows = 0
    t0 = time.time()
    for r in runs:
        rid, tf = str(r["run_id"]), str(r["tf"] or "")
        chart_tf = TF_MINUTES.get(tf)
        trades = load_trade_rows(conn, rid)
        series = source.series(str(r["symbol"]), chart_tf) if chart_tf else None
        if series is not None and len(series):
            cover = "full" if (series.epochs[0] // 60 <= min(iso_minutes(t.open_time) for t in trades)
                               and series.epochs[-1] // 60 + series.period >= max(iso_minutes(t.close_time) for t in trades)) else "partial"
        else:
            cover = "none"
        params_text, _fam = _run_params(conn, r)
        uv = float(r["unit_value_per_lot"]) if r.get("unit_value_per_lot") is not None else None
        unit_value = (lambda t, _v=uv: _v) if uv is not None else (lambda t: None)
        rows = W.standard_variants(trades, series, float(r["pip_size"]), unit_value, float(r["deposit"] or 5000.0), params_text,
                                   point=float(r["point_size"] or 0.0))
        payload = []
        for m in rows:
            rule = m.get("rule") or [m.get(k) for k in ("pct", "restart_mode", "pre_order_count", "wait_pips", "max_seq", "sl_cap_pips") if k in m]
            m["bars_cover"] = cover
            payload.append({"run_id": rid, "variant": str(m["variant"]), "rule": _j(rule),
                            "params_json": _j({k: v for k, v in m.items() if k not in ("net", "pf", "expectancy", "max_dd_pct", "n_trades")}),
                            "metrics_json": _j({k: m.get(k) for k in ("net", "pf", "expectancy", "max_dd_pct", "n_trades")})})
        n_rows += schema.upsert(conn, "bt_whatif_runs", payload)
    conn.commit()
    conn.close()
    _log(f"whatif: {len(runs)} runs, {n_rows} variant rows in {time.time() - t0:.1f}s")
    return 0


def board(args: argparse.Namespace) -> int:
    from . import whatif_simulator as W

    conn = schema.connect(args.db)
    where, params = [], []
    if args.family:
        where.append("ea_name LIKE ?")
        params.append(f"{args.family}%")
    if args.filter:
        where.append("batch_id=?")
        params.append(args.filter)
    sql = "SELECT * FROM bt_runs WHERE run_id IN (SELECT DISTINCT run_id FROM bt_trade_indicators)" + \
          (" AND " + " AND ".join(where) if where else "")
    runs = schema.fetch_dicts(conn, sql, params)
    groups: Dict[str, List[Dict[str, object]]] = defaultdict(list)
    for r in runs:
        groups[str(r["batch_id"] if args.filter else (r["ea_name"] or ""))].append(r)
    n_rows = 0
    for key, grp in sorted(groups.items()):
        trades: List[TradeRow] = []
        baskets: List[Basket] = []
        snaps: Dict[str, Dict[str, object]] = {}
        for r in grp:
            rid = str(r["run_id"])
            for t in load_trade_rows(conn, rid):
                trades.append(t)
            baskets.extend(load_baskets(conn, rid))
            for s in schema.fetch_dicts(conn, "SELECT * FROM bt_trade_indicators WHERE run_id=?", (rid,)):
                snaps[str(s["trade_id"])] = {k: v for k, v in s.items() if k not in ("raw_json", "avail_json")}
        filters = {k: v for k, v in W.FILTERS.items() if not args.scope or v["scope"] == args.scope}
        if not args.scope:
            filters["cooldown_60m"] = {"scope": "COOLDOWN", "minutes": 60, "landing": "[3.0 .set 直改]"}
        rows = W.filter_board(baskets, trades, snaps, filters, group_key=key,
                              deposit=float(grp[0]["deposit"] or 5000.0))
        for row in rows:
            row["split_tag"] = "FULL"
        n_rows += schema.upsert(conn, "bt_filter_board", rows)
    conn.commit()
    conn.close()
    _log(f"board: {len(groups)} group(s), {n_rows} rows")
    for row in rows[:12]:
        _log(f"  {row['scope']:8} {row['filter_id']:20} kept {row['n_kept']}/{row['n_total']} "
             f"dropped-orders {row['n_orders_dropped']} poison-kept {row['poison_kept']}/{row['poison_total']} "
             f"good-keep {row['good_keep_pct']}% PF {row['pf_base']}->{row['pf_after']} "
             f"net {row['net_base']}->{row['net_after']} DD {row['max_dd_after_pct']}% {row['consistency']}")
    return 0


def slices(args: argparse.Namespace) -> int:
    from . import chart_slicer as C
    from . import cross_ea_indicators as X

    conn = schema.connect(args.db)
    source = HistorySource(args.history_dir)
    runs = _select_runs(conn, args)
    n_rows = 0
    total = 0
    for r in runs:
        rid, tf = str(r["run_id"]), str(r["tf"] or "")
        chart_tf = TF_MINUTES.get(tf)
        series = source.series(str(r["symbol"]), chart_tf) if chart_tf else None
        if series is None or not len(series):
            _log(f"  !! {rid}: no {tf} bars, skipped")
            continue
        params_text, family = _run_params(conn, r)
        ip = X.indicator_params(params_text, family)
        run_out = os.path.join(args.out, rid)
        if os.path.isdir(run_out):
            for old_f in os.listdir(run_out):
                if old_f.startswith("baskets_") and old_f.endswith(".json"):
                    os.remove(os.path.join(run_out, old_f))
        manifest, written = C.slice_run(r, load_trade_rows(conn, rid), load_baskets(conn, rid), series, ip,
                                        run_out, pre=args.pre, post=args.post,
                                        max_baskets=getattr(args, "max_baskets", 0))
        total += written
        for m in manifest:
            m["chunk"] = m.get("chunk")
        n_rows += schema.upsert(conn, "bt_chart_manifest", manifest)
        _log(f"  {rid}: {len(manifest)} baskets, {written / 1024:.0f} KB -> {os.path.join(args.out, rid)}")
    conn.commit()
    conn.close()
    _log(f"slices: {len(runs)} runs, {n_rows} manifest rows, {total / 1e6:.2f} MB -> {args.out}")
    return 0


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

    p = sub.add_parser("indicators", help="WP-BT2: cross-EA indicator snapshots per order (closed bars only)")
    p.add_argument("--db", default=DEFAULT_DB)
    p.add_argument("--history-dir", required=True)
    p.add_argument("--run", default="")
    p.add_argument("--filter", default="")
    p.add_argument("--family", default="")
    p.add_argument("--all", action="store_true")
    p.add_argument("--news-file", default="")
    p.add_argument("--no-news", action="store_true")
    p.set_defaults(fn=indicators)

    p = sub.add_parser("whatif", help="WP-BT2: defence what-if variants per run")
    p.add_argument("--db", default=DEFAULT_DB)
    p.add_argument("--history-dir", required=True)
    p.add_argument("--run", default="")
    p.add_argument("--filter", default="")
    p.add_argument("--family", default="")
    p.add_argument("--all", action="store_true")
    p.set_defaults(fn=whatif)

    p = sub.add_parser("slices", help="WP-BT2: K-line chart slices for the inspector (WP-BT4)")
    p.add_argument("--db", default=DEFAULT_DB)
    p.add_argument("--history-dir", required=True)
    p.add_argument("--run", default="")
    p.add_argument("--filter", default="")
    p.add_argument("--all", action="store_true")
    p.add_argument("--out", default=os.path.join("docs", "data", "bt_charts"))
    p.add_argument("--pre", type=int, default=60)
    p.add_argument("--post", type=int, default=20)
    p.add_argument("--max-baskets", type=int, default=0, help="0=all baskets; >0 picks representative poison/best/deep baskets")
    p.set_defaults(fn=slices)

    p = sub.add_parser("board", help="WP-BT2: filter effect leaderboard")
    p.add_argument("--db", default=DEFAULT_DB)
    p.add_argument("--family", default="")
    p.add_argument("--filter", default="")
    p.add_argument("--scope", default="", choices=["", "L1", "L2"])
    p.set_defaults(fn=board)
    p = sub.add_parser("export", help="static JSON for docs/data/bt_registry")
    p.add_argument("--db", default=DEFAULT_DB)
    p.add_argument("--out", default=os.path.join("docs", "data", "bt_registry"))
    p.add_argument("--ref", default=DEFAULT_REF)
    p.add_argument("--source-dir", default="")
    p.add_argument("--filter", default="", help="batch_id: export that batch's full trade detail")
    p.add_argument("--runs", nargs="*", default=[])
    p.add_argument("--no-runs", action="store_true", help="index + batches + sets only")
    p.add_argument("--max-total-mb", type=float, default=25.0, help="0 disables the size guard")
    p.add_argument("--charts-dir", default=os.path.join("docs", "data", "bt_charts"))
    p.set_defaults(fn=export)
    return ap


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.fn(args))


if __name__ == "__main__":
    sys.exit(main())
