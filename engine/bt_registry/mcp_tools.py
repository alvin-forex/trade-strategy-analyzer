"""Six quantitative BT-registry & pre-flight MCP tools for ``tsa-quant-mcp``.

Every function returns the same structured envelope as :mod:`engine.api`::

    {"ok": True, ...payload...}
    {"ok": False, "error": {"code": "...", "message": "..."}}

Expected failures are values, never uncaught exceptions.
"""

from __future__ import annotations

import os
import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import mt4_htm_parser as _parser
from . import path_mfe_mae as _path
from . import schema as _schema
from . import whatif_simulator as _whatif

E_BAD_ARG = "bad_argument"
E_NO_DATA = "no_data"
E_NOT_FOUND = "not_found"
E_IO = "io_error"

_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = str(_REPO_ROOT / "data" / "bt_registry.db")

EXPECTED_KEYS: Dict[str, int] = {
    "S10 Pro v5.00": 230,
    "SMA v3.00": 108,
    "MKD v3.00": 145,
}
TF_MIN_MAP: Dict[str, int] = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}
MIN_TF_MAP: Dict[int, str] = {v: k for k, v in TF_MIN_MAP.items()}


def _err(code: str, message: str, **extra: Any) -> Dict[str, Any]:
    e: Dict[str, Any] = {"code": code, "message": message}
    e.update(extra)
    return {"ok": False, "error": e}


def _resolve_db(db_path: str) -> str:
    if db_path:
        return db_path
    return os.environ.get("TSA_BT_DB") or DEFAULT_DB_PATH


def _open_readonly(db_path: str) -> Tuple[Optional[sqlite3.Connection], Optional[Dict[str, Any]]]:
    p = _resolve_db(db_path)
    if not os.path.exists(p):
        return None, _err(E_NO_DATA, f"BT registry database not found: {p}")
    try:
        conn = sqlite3.connect(p)
        return conn, None
    except Exception as exc:
        return None, _err(E_IO, f"Failed to open SQLite database '{p}': {exc}")


# --------------------------------------------------------------------------- #
# 1. query_bt_leaderboard
# --------------------------------------------------------------------------- #
def query_bt_leaderboard(
    ea_family: str = "",
    symbol: str = "",
    tf: str = "",
    wf_only: bool = True,
    min_pf: float = 1.5,
    max_dd: float = 15.0,
    limit: int = 25,
    db_path: str = "",
) -> Dict[str, Any]:
    if limit <= 0 or limit > 500:
        return _err(E_BAD_ARG, "limit must be between 1 and 500")
    conn, err = _open_readonly(db_path)
    if err is not None:
        return err
    assert conn is not None
    try:
        where = ["1=1"]
        args: List[Any] = []
        if ea_family:
            where.append("(LOWER(COALESCE(sv.ea_family, '')) LIKE ? OR LOWER(COALESCE(r.ea_name, '')) LIKE ?)")
            pat = f"%{ea_family.strip().lower()}%"
            args.extend([pat, pat])
        if symbol:
            where.append("UPPER(COALESCE(r.symbol, '')) = ?")
            args.append(symbol.strip().upper())
        if tf:
            where.append("UPPER(COALESCE(r.tf, '')) = ?")
            args.append(tf.strip().upper())
        if min_pf is not None and min_pf > 0:
            where.append("COALESCE(r.profit_factor, 0) >= ?")
            args.append(float(min_pf))
        if max_dd is not None and max_dd > 0:
            where.append("COALESCE(r.max_dd_pct, 999) <= ?")
            args.append(float(max_dd))
        if wf_only:
            where.append("COALESCE(r.report_status, 0) = 0")
            where.append("COALESCE(r.net_profit, 0) > 0")
            where.append("COALESCE(r.net_ex_top3, 0) > 0")

        sql = f"""
            SELECT r.run_id, r.batch_id, r.campaign_id, r.ea_name,
                   COALESCE(sv.ea_family, r.ea_name) AS ea_family,
                   COALESCE(sv.set_name, '') AS set_name,
                   r.symbol, r.tf, r.n_trades, r.n_baskets,
                   r.net_profit, r.net_ex_top3, r.profit_factor,
                   r.max_dd_pct, r.win_pct, r.verdict, r.path_precision
            FROM bt_runs r
            LEFT JOIN set_versions sv ON sv.set_sha256 = r.set_sha256
            WHERE {' AND '.join(where)}
            ORDER BY COALESCE(r.net_profit, 0) DESC
        """
        rows = _schema.fetch_dicts(conn, sql, args)

        # Optional IS/OOS check from bt_trades when wf_only=True
        filtered: List[Dict[str, Any]] = []
        for row in rows:
            rid = row["run_id"]
            split = conn.execute(
                """
                SELECT
                    SUM(CASE WHEN substr(open_time, 1, 4) <= '2025' THEN net_profit ELSE 0 END),
                    SUM(CASE WHEN substr(open_time, 1, 4) >= '2026' THEN net_profit ELSE 0 END),
                    COUNT(*)
                FROM bt_trades WHERE run_id = ?
                """,
                (rid,),
            ).fetchone()
            is_net, oos_net, n_tr = split if split else (None, None, 0)
            row["is_net"] = round(float(is_net), 2) if n_tr else None
            row["oos_net"] = round(float(oos_net), 2) if n_tr else None
            if wf_only and n_tr and ((row["is_net"] or 0.0) <= 0.0 or (row["oos_net"] or 0.0) <= 0.0):
                continue
            filtered.append(row)

        total_matched = len(filtered)
        return {
            "ok": True,
            "total_matched": total_matched,
            "returned": min(total_matched, limit),
            "filters": {
                "ea_family": ea_family,
                "symbol": symbol,
                "tf": tf,
                "wf_only": wf_only,
                "min_pf": min_pf,
                "max_dd": max_dd,
            },
            "rows": filtered[:limit],
        }
    except Exception as exc:
        return _err(E_IO, f"Leaderboard query failed: {exc}")
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# 2. inspect_run_m1_risk
# --------------------------------------------------------------------------- #
def inspect_run_m1_risk(run_id: str, db_path: str = "") -> Dict[str, Any]:
    if not run_id or not run_id.strip():
        return _err(E_BAD_ARG, "run_id is required")
    conn, err = _open_readonly(db_path)
    if err is not None:
        return err
    assert conn is not None
    try:
        runs = _schema.fetch_dicts(
            conn,
            """
            SELECT run_id, ea_name, symbol, tf, deposit, net_profit, net_ex_top3,
                   profit_factor, max_dd_money, max_dd_pct, n_trades, n_baskets,
                   path_precision, mfe_mae_source, alignment_ratio
            FROM bt_runs WHERE run_id = ?
            """,
            (run_id,),
        )
        if not runs:
            return _err(E_NOT_FOUND, f"run_id not found: {run_id}")
        run = runs[0]
        deposit = float(run.get("deposit") or 5000.0)

        baskets = _schema.fetch_dicts(
            conn,
            "SELECT basket_id, max_layer, n_orders, net_profit, basket_mae_money, basket_mae_pips "
            "FROM bt_baskets WHERE run_id = ?",
            (run_id,),
        )
        trades = _schema.fetch_dicts(
            conn,
            "SELECT order_no, basket_seq, lot_layer, net_profit, mfe_pips, mae_pips, mfe_money, mae_money "
            "FROM bt_trades WHERE run_id = ?",
            (run_id,),
        )

        mae_monies = [abs(float(b["basket_mae_money"])) for b in baskets if b.get("basket_mae_money") is not None]
        mae_pips_b = [abs(float(b["basket_mae_pips"])) for b in baskets if b.get("basket_mae_pips") is not None]
        worst_mae_money = round(max(mae_monies), 2) if mae_monies else None
        avg_mae_money = round(sum(mae_monies) / len(mae_monies), 2) if mae_monies else None
        worst_mae_pct = round(worst_mae_money / deposit * 100.0, 2) if (worst_mae_money is not None and deposit > 0) else None
        worst_mae_pips = round(max(mae_pips_b), 2) if mae_pips_b else None

        t_mfe = [float(t["mfe_pips"]) for t in trades if t.get("mfe_pips") is not None]
        t_mae = [abs(float(t["mae_pips"])) for t in trades if t.get("mae_pips") is not None]

        # Layer survival distribution
        layer_stats: Dict[int, Dict[str, Any]] = {}
        by_layer: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
        for b in baskets:
            lvl = int(b.get("max_layer") or b.get("n_orders") or 1)
            by_layer[lvl].append(b)
        for lvl in sorted(by_layer):
            grp = by_layer[lvl]
            nets = [float(x.get("net_profit") or 0.0) for x in grp]
            maes = [abs(float(x["basket_mae_money"])) for x in grp if x.get("basket_mae_money") is not None]
            layer_stats[lvl] = {
                "baskets": len(grp),
                "wins": sum(1 for n in nets if n > 0),
                "losses": sum(1 for n in nets if n <= 0),
                "net_profit": round(sum(nets), 2),
                "avg_mae_money": round(sum(maes) / len(maes), 2) if maes else None,
                "worst_mae_money": round(max(maes), 2) if maes else None,
            }

        return {
            "ok": True,
            "run": run,
            "m1_risk": {
                "n_baskets": len(baskets),
                "worst_bsk_mae_money": worst_mae_money,
                "worst_bsk_mae_pct": worst_mae_pct,
                "avg_bsk_mae_money": avg_mae_money,
                "worst_bsk_mae_pips": worst_mae_pips,
                "avg_mfe_pips": round(sum(t_mfe) / len(t_mfe), 2) if t_mfe else None,
                "avg_mae_pips": round(sum(t_mae) / len(t_mae), 2) if t_mae else None,
            },
            "layer_survival": layer_stats,
        }
    except Exception as exc:
        return _err(E_IO, f"inspect_run_m1_risk failed: {exc}")
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# 3. run_whatif_defence
# --------------------------------------------------------------------------- #
def _load_series_optional(history_dir: str, symbol: str, tf: str):
    if not history_dir or not os.path.isdir(history_dir):
        return None
    sym = symbol.upper()
    tf_min = TF_MIN_MAP.get(tf.upper(), 60)
    for cand in (f"{sym}{tf_min}.hst", f"{sym}1.hst"):
        p = os.path.join(history_dir, cand)
        if os.path.exists(p):
            try:
                recs = _path.read_hst(p)
                if recs:
                    return _path.Series.from_hst(recs, period=tf_min if cand.endswith(f"{tf_min}.hst") else 1)
            except Exception:
                continue
    return None


def run_whatif_defence(run_id: str, db_path: str = "", history_dir: str = "") -> Dict[str, Any]:
    if not run_id or not run_id.strip():
        return _err(E_BAD_ARG, "run_id is required")
    conn, err = _open_readonly(db_path)
    if err is not None:
        return err
    assert conn is not None
    try:
        runs = _schema.fetch_dicts(
            conn,
            "SELECT run_id, symbol, tf, deposit, pip_size, point_size, unit_value_per_lot, set_sha256 "
            "FROM bt_runs WHERE run_id = ?",
            (run_id,),
        )
        if not runs:
            return _err(E_NOT_FOUND, f"run_id not found: {run_id}")
        run = runs[0]
        t_rows = _schema.fetch_dicts(
            conn,
            "SELECT * FROM bt_trades WHERE run_id = ? ORDER BY open_time, order_no",
            (run_id,),
        )
        if not t_rows:
            return _err(E_NO_DATA, f"No trades found for run_id={run_id}")

        trades: List[_parser.TradeRow] = []
        for r in t_rows:
            trades.append(
                _parser.TradeRow(
                    run_id=r["run_id"],
                    order_no=int(r["order_no"]),
                    direction=str(r["direction"] or "buy"),
                    lots=float(r["lots"] or 0.01),
                    open_time=str(r["open_time"]),
                    close_time=str(r["close_time"]),
                    open_price=float(r["open_price"] or 0.0),
                    close_price=float(r["close_price"] or 0.0),
                    sl_final=float(r["sl_final"] or 0.0),
                    tp_final=float(r["tp_final"] or 0.0),
                    n_modifies=int(r["n_modifies"] or 0),
                    close_type=str(r["close_type"] or "close"),
                    forced_close=int(r["forced_close"] or 0),
                    profit_raw=float(r["profit_raw"] or 0.0),
                    balance_residual=float(r["balance_residual"] or 0.0),
                    net_profit=float(r["net_profit"] or 0.0),
                    balance_after=0.0,
                    basket_id=r.get("basket_id"),
                    basket_seq=int(r["basket_seq"] or 1),
                    lot_layer=int(r["lot_layer"] or 1),
                    add_type=str(r["add_type"] or "FIRST"),
                    split_tag=str(r["split_tag"] or "FULL"),
                )
            )

        deposit = float(run.get("deposit") or 5000.0)
        pip = float(run.get("pip_size") or (0.01 if "JPY" in str(run.get("symbol", "")) else 0.0001))
        point = float(run.get("point_size") or (pip / 10.0))
        uv_val = run.get("unit_value_per_lot")
        uv = (lambda _t: float(uv_val)) if uv_val is not None else (lambda _t: 100000.0)
        series = _load_series_optional(history_dir, str(run.get("symbol") or ""), str(run.get("tf") or "H1"))

        raw_variants = _whatif.standard_variants(trades, series, pip, uv, deposit, params={}, point=point)
        base = next((v for v in raw_variants if v.get("variant") == "base"), {})
        base_net = float(base.get("net") or 0.0)
        base_dd = float(base.get("max_dd_pct") or 0.0)

        compact = []
        for v in raw_variants:
            net = v.get("net")
            dd = v.get("max_dd_pct")
            compact.append(
                {
                    "variant": v.get("variant"),
                    "rule": v.get("rule"),
                    "net": net,
                    "delta_net": round(float(net) - base_net, 2) if net is not None else None,
                    "pf": v.get("pf"),
                    "max_dd_pct": dd,
                    "delta_dd_pct": round(float(dd) - base_dd, 4) if dd is not None else None,
                    "n_trades": v.get("n_trades"),
                }
            )

        return {
            "ok": True,
            "run_id": run_id,
            "symbol": run.get("symbol"),
            "tf": run.get("tf"),
            "has_bar_series": series is not None,
            "variants": compact,
        }
    except Exception as exc:
        return _err(E_IO, f"run_whatif_defence failed: {exc}")
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# 4. get_filter_leaderboard
# --------------------------------------------------------------------------- #
def get_filter_leaderboard(ea_family: str = "", db_path: str = "", limit: int = 30) -> Dict[str, Any]:
    if limit <= 0 or limit > 500:
        return _err(E_BAD_ARG, "limit must be between 1 and 500")
    conn, err = _open_readonly(db_path)
    if err is not None:
        return err
    assert conn is not None
    try:
        where = ["1=1"]
        args: List[Any] = []
        if ea_family:
            where.append("LOWER(COALESCE(group_key, '')) LIKE ?")
            args.append(f"%{ea_family.strip().lower()}%")
        sql = f"""
            SELECT scope, filter_id, group_key, split_tag, n_total, n_kept,
                   poison_total, poison_intercept_pct, good_keep_pct,
                   pf_base, pf_after, net_base, net_after, max_dd_after_pct,
                   is_pf, oos_pf, consistency, landing_path
            FROM bt_filter_board
            WHERE {' AND '.join(where)}
            ORDER BY COALESCE(pf_after, 0) DESC, COALESCE(poison_intercept_pct, 0) DESC
            LIMIT ?
        """
        args.append(limit)
        rows = _schema.fetch_dicts(conn, sql, args)
        return {
            "ok": True,
            "ea_family": ea_family,
            "count": len(rows),
            "rows": rows,
        }
    except Exception as exc:
        return _err(E_IO, f"get_filter_leaderboard failed: {exc}")
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# 5. preflight_validate_set
# --------------------------------------------------------------------------- #
def _parse_set_kv(set_path_or_text: str) -> Tuple[Dict[str, str], Optional[str], Optional[Dict[str, Any]]]:
    if not set_path_or_text or not set_path_or_text.strip():
        return {}, None, _err(E_BAD_ARG, "set_path_or_text is required")
    fname: Optional[str] = None
    if "\n" not in set_path_or_text and os.path.exists(set_path_or_text):
        try:
            raw = Path(set_path_or_text).read_bytes()
            text = _parser.decode_report(raw)
            fname = os.path.basename(set_path_or_text)
        except Exception as exc:
            return {}, None, _err(E_IO, f"Could not read set file '{set_path_or_text}': {exc}")
    else:
        text = set_path_or_text

    kv: Dict[str, str] = {}
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith(";") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        kv[k.strip()] = v.strip()
    if not kv:
        return {}, fname, _err(E_BAD_ARG, "No key=value parameters found in .set input")
    return kv, fname, None


def preflight_validate_set(
    set_path_or_text: str,
    symbols: Optional[Sequence[str]] = None,
    expected_tf: str = "",
) -> Dict[str, Any]:
    kv, fname, err = _parse_set_kv(set_path_or_text)
    if err is not None:
        return err

    errors: List[str] = []
    warnings: List[str] = []

    ea_name = kv.get("EA_NAME", "")
    key_count = len(kv)
    exp_keys = EXPECTED_KEYS.get(ea_name)
    if exp_keys is None:
        warnings.append(f"Unknown EA_NAME='{ea_name}'; skipping exact template key count check.")
    elif key_count != exp_keys:
        errors.append(f"Key count mismatch for {ea_name}: got {key_count}, expected {exp_keys}.")

    # Timeframe consistency & EA x TF iron laws
    ea_period_raw = kv.get("EA_PERIOD", "")
    try:
        ea_period = int(float(ea_period_raw))
    except Exception:
        ea_period = 0
        errors.append(f"Invalid EA_PERIOD='{ea_period_raw}'.")
    tf_str = MIN_TF_MAP.get(ea_period, f"MIN{ea_period}")

    if expected_tf:
        exp_min = TF_MIN_MAP.get(expected_tf.strip().upper())
        if exp_min is None:
            errors.append(f"Unknown expected_tf='{expected_tf}'.")
        elif ea_period != exp_min:
            errors.append(f"EA_PERIOD={ea_period} ({tf_str}) != expected_tf {expected_tf} ({exp_min}).")

    if fname and "_" in fname:
        prefix = fname.split("_", 1)[0].upper()
        if prefix in TF_MIN_MAP and TF_MIN_MAP[prefix] != ea_period:
            errors.append(f"Filename prefix '{prefix}_' mismatches EA_PERIOD={ea_period} ({tf_str}).")

    if ea_name == "MKD v3.00":
        if ea_period != 5:
            errors.append(f"MKD v3.00 iron law violation: EA_PERIOD={ea_period} ({tf_str}); MKD only trades on M5 (5).")
        for lk in ("lot5", "lot"):
            try:
                if float(kv.get(lk, "0")) <= 0.0:
                    errors.append(f"MKD v3.00 RS=2 redline: {lk}={kv.get(lk)} must be > 0.0.")
            except ValueError:
                errors.append(f"MKD v3.00 invalid numeric {lk}={kv.get(lk)}.")
        if kv.get("UseVlt", "0") != "0":
            errors.append("MKD v3.00 UseVlt must be 0 (Volatility Ranking is offline-dead in BT).")

    if ea_name == "SMA v3.00" and ea_period in (1, 5, 15):
        errors.append(f"SMA v3.00 iron law violation: EA_PERIOD={ea_period} ({tf_str}); SMA Fast (M1-M15) has 0% WFE (use H4).")
    elif ea_name == "SMA v3.00" and ea_period != 240:
        warnings.append(f"SMA v3.00 optimal TF is H4 (240); current EA_PERIOD={ea_period} ({tf_str}).")

    # Spread & offline-dead filters
    sym_list = [s.strip().upper() for s in (symbols or []) if s and s.strip()]
    if not sym_list and kv.get("EA_SYMBOL"):
        sym_list = [kv["EA_SYMBOL"].strip().upper()]
    is_xau = any(s.startswith("XAU") for s in sym_list)
    is_fx = any(not s.startswith("XAU") for s in sym_list)

    try:
        ms = float(kv.get("MaxSpread", "0"))
        if is_xau and not is_fx and ms < 50.0:
            errors.append(f"XAUUSD MaxSpread={ms} is too tight (must be >= 50.0).")
        elif is_fx and not is_xau and ms < 35.0:
            errors.append(f"FX MaxSpread={ms} is too tight (must be >= 35.0).")
    except ValueError:
        errors.append(f"Invalid MaxSpread='{kv.get('MaxSpread')}'.")

    if kv.get("ExitMaxSpread", "0") != "0":
        errors.append(f"ExitMaxSpread={kv.get('ExitMaxSpread')} must be 0 to prevent exit deadlock.")

    for fk in ("UseCorrelation", "UseCCY", "UseAISignal", "LowNews", "MiddleNews", "HighNews", "NFPNews", "SpeaksNews"):
        if fk in kv and kv[fk] not in ("0", "0.0", "false", "False"):
            errors.append(f"Offline-dead filter {fk}={kv[fk]} must be 0 in backtest.")

    # AbsVlt sanity & FX vs XAU isolation
    if kv.get("UseAbsVlt") == "1" and kv.get("UseVlt") == "1":
        try:
            v_lo = float(kv.get("VltAbove", "0"))
            v_hi = float(kv.get("VltBelow", "0"))
            if v_hi <= v_lo:
                errors.append(f"AbsVlt inverted: VltBelow ({v_hi}) must be > VltAbove ({v_lo}).")
            if is_fx and not is_xau and v_hi >= 200.0:
                errors.append(f"FX AbsVlt band ({v_lo}-{v_hi}) looks XAUUSD-calibrated (>=200) -> causes RS=2 on FX.")
            if is_xau and not is_fx and v_hi <= 50.0:
                errors.append(f"XAUUSD AbsVlt band ({v_lo}-{v_hi}) looks FX-calibrated (<=50) -> causes RS=2 on XAUUSD.")
        except ValueError:
            errors.append("Invalid VltAbove / VltBelow numeric values.")

    # Optional grid-step summary
    grid_summary: Dict[str, Any] = {}
    if ea_name == "SMA v3.00":
        steps = [float(kv[f"pipstep{i}"]) for i in range(2, 9) if f"pipstep{i}" in kv]
        grid_summary = {"steps": steps, "cumulative_pips": round(sum(steps), 1), "monotonic": steps == sorted(steps)}
    elif ea_name == "MKD v3.00":
        steps = [float(kv[f"PipStep{i}"]) for i in range(1, 6) if f"PipStep{i}" in kv]
        lots = [float(kv[f"lot{i}"]) for i in range(1, 6) if f"lot{i}" in kv] + ([float(kv["lot"])] if "lot" in kv else [])
        grid_summary = {
            "steps": steps,
            "cumulative_pips": round(sum(steps), 1),
            "lots": lots,
            "total_lots": round(sum(lots), 3),
            "monotonic": steps == sorted(steps),
        }

    return {
        "ok": True,
        "passed": len(errors) == 0,
        "ea_name": ea_name,
        "key_count": key_count,
        "expected_keys": exp_keys,
        "tf": tf_str,
        "ea_period": ea_period,
        "symbols": sym_list,
        "errors": errors,
        "warnings": warnings,
        "grid_summary": grid_summary,
    }


# --------------------------------------------------------------------------- #
# 6. analyze_live_vs_bt
# --------------------------------------------------------------------------- #
def analyze_live_vs_bt(statement_path: str, bt_run_id: str = "", db_path: str = "") -> Dict[str, Any]:
    if not statement_path or not os.path.exists(statement_path):
        return _err(E_NO_DATA, f"Statement file not found: {statement_path}")
    try:
        raw = Path(statement_path).read_bytes()
        html = _parser.decompress_report(raw, os.path.basename(statement_path))
        rep = _parser.parse_report(html)
    except Exception as exc:
        return _err(E_IO, f"Failed to parse MT4 statement '{statement_path}': {exc}")

    trades, _notes = _parser.pair_trades(rep, run_id=bt_run_id or "live")
    nets = [float(t.net_profit) for t in trades]
    wins = [n for n in nets if n > 0]
    losses = [n for n in nets if n < 0]
    gross_p = round(sum(wins), 2)
    gross_l = round(sum(losses), 2)
    net_p = round(sum(nets), 2)
    n_tr = len(nets)
    win_pct = round(100.0 * len(wins) / n_tr, 2) if n_tr else 0.0
    avg_w = round(sum(wins) / len(wins), 2) if wins else 0.0
    avg_l = round(sum(losses) / len(losses), 2) if losses else 0.0
    pf = round(gross_p / abs(gross_l), 3) if gross_l < 0 else (None if gross_p == 0 else 999.0)

    live_summary = {
        "statement_path": statement_path,
        "ea_name": rep.ea_name,
        "symbol": rep.symbol,
        "tf": rep.tf,
        "n_trades": n_tr,
        "net_profit": net_p,
        "gross_profit": gross_p,
        "gross_loss": gross_l,
        "pf": pf,
        "win_pct": win_pct,
        "avg_win": avg_w,
        "avg_loss": avg_l,
        "max_dd_pct": rep.summary.get("max_dd_pct"),
    }

    comparison: Optional[Dict[str, Any]] = None
    if bt_run_id:
        conn, err = _open_readonly(db_path)
        if err is not None:
            return err
        assert conn is not None
        try:
            rows = _schema.fetch_dicts(
                conn,
                "SELECT run_id, ea_name, symbol, tf, n_trades, net_profit, profit_factor, max_dd_pct, win_pct "
                "FROM bt_runs WHERE run_id = ?",
                (bt_run_id,),
            )
            if not rows:
                return _err(E_NOT_FOUND, f"bt_run_id not found: {bt_run_id}")
            bt = rows[0]
            bt_pf = float(bt.get("profit_factor") or 0.0)
            bt_win = float(bt.get("win_pct") or 0.0)
            bt_dd = float(bt.get("max_dd_pct") or 0.0)
            pf_drift = round((float(pf) - bt_pf) / bt_pf * 100.0, 2) if (pf is not None and bt_pf > 0) else None
            win_drift = round(win_pct - bt_win, 2)
            live_dd = live_summary["max_dd_pct"]
            dd_drift = round(float(live_dd) - bt_dd, 2) if live_dd is not None else None
            status = "ALIGNED"
            if (pf_drift is not None and pf_drift < -30.0) or win_drift < -10.0 or (dd_drift is not None and dd_drift > 5.0):
                status = "DRIFT_ALERT"
            elif (pf_drift is not None and pf_drift < -15.0) or win_drift < -5.0:
                status = "WATCH"
            comparison = {
                "bt_run_id": bt_run_id,
                "bt_baseline": bt,
                "pf_drift_pct": pf_drift,
                "win_pct_drift": win_drift,
                "dd_pct_drift": dd_drift,
                "drift_status": status,
            }
        finally:
            conn.close()

    return {"ok": True, "live": live_summary, "vs_bt": comparison}
