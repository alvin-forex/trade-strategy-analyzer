"""SQLite schema for the BT registry (#163 WP-BT1).

Five tables, as signed off on #163 (design issuecomment-7808924017 + AGY
corrections 1, 4, 6):

``strategy_campaigns``  the "why this set exists" card (drafted per EA family + batch)
``set_versions``        every distinct ``.set`` (sha256 of newline-normalised text)
``bt_runs``             one backtest = one TaskInfo + one report
``bt_baskets``          overlapping orders grouped into a basket
``bt_trades``           one row per closed order

The database is local only (``data/*.db`` is gitignored); everything that goes
public is produced by ``cli export``.
"""

from __future__ import annotations

import os
import re
import sqlite3
from typing import Dict, Iterable, List, Sequence

SCHEMA_VERSION = 2

DDL = (
    "CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)",
    """CREATE TABLE IF NOT EXISTS strategy_campaigns(
        campaign_id TEXT PRIMARY KEY,
        ea_family TEXT NOT NULL,
        strategy_archetype TEXT NOT NULL,
        intent_summary TEXT,
        target_regime TEXT,
        entry_hypothesis TEXT,
        risk_redline_dd_pct REAL NOT NULL DEFAULT 20.0,
        target_symbols TEXT,
        baseline_set_sha256 TEXT)""",
    """CREATE TABLE IF NOT EXISTS set_versions(
        set_sha256 TEXT PRIMARY KEY,
        set_name TEXT,
        ea_family TEXT,
        ea_name TEXT,
        parent_set_sha256 TEXT,
        raw_set_text TEXT NOT NULL,
        entry_params TEXT,
        grid_lot_params TEXT,
        exit_risk_params TEXT,
        session_filter_params TEXT,
        other_params TEXT,
        param_diff_json TEXT,
        strategy_archetype TEXT,
        first_start TEXT)""",
    """CREATE TABLE IF NOT EXISTS bt_runs(
        run_id TEXT PRIMARY KEY,
        batch_id TEXT,
        campaign_id TEXT,
        set_sha256 TEXT,
        ea_name TEXT,
        symbol TEXT,
        tf TEXT,
        from_date TEXT,
        to_date TEXT,
        split_tag TEXT NOT NULL DEFAULT 'FULL',
        deposit REAL,
        spread_mode TEXT,
        modelling_quality REAL,
        htm_sha256 TEXT,
        taskinfo_sha256 TEXT,
        report_status INTEGER,
        ingest_status TEXT,
        ingest_notes TEXT,
        n_trades INTEGER NOT NULL DEFAULT 0,
        n_baskets INTEGER NOT NULL DEFAULT 0,
        digits INTEGER,
        point_size REAL,
        pip_size REAL,
        net_profit REAL,
        gross_profit REAL,
        gross_loss REAL,
        profit_factor REAL,
        expected_payoff REAL,
        max_dd_money REAL,
        max_dd_pct REAL,
        abs_dd_money REAL,
        rel_dd_pct REAL,
        win_pct REAL,
        long_trades INTEGER,
        short_trades INTEGER,
        bars_in_test INTEGER,
        ticks_modelled INTEGER,
        server TEXT,
        build TEXT,
        initial_deposit REAL,
        net_ex_top3 REAL,
        pf_ex_top3 REAL,
        expectancy_ex_top3 REAL,
        net_ex_best_month REAL,
        pf_ex_best_month REAL,
        top3_flag INTEGER,
        max_dd_duration_days REAL,
        dd_unrecovered INTEGER,
        max_consec_losses INTEGER,
        verdict TEXT NOT NULL DEFAULT 'ITERATE',
        retire_reason_tag TEXT,
        verdict_note TEXT,
        unit_value_per_lot REAL,
        unit_val_source TEXT,
        unit_value_n INTEGER,
        mfe_mae_source TEXT,
        path_precision TEXT,
        path_mix TEXT,
        alignment_ratio REAL,
        first_start TEXT,
        summary_json TEXT)""",
    """CREATE TABLE IF NOT EXISTS bt_baskets(
        basket_id TEXT PRIMARY KEY,
        run_id TEXT,
        symbol TEXT,
        direction TEXT,
        basket_algo TEXT,
        open_time TEXT,
        close_time TEXT,
        n_orders INTEGER,
        max_layer INTEGER,
        total_lots REAL,
        net_profit REAL,
        break_even_price REAL,
        basket_mae_money REAL,
        basket_mae_pips REAL,
        forced_close INTEGER,
        mfe_mae_source TEXT)""",
    """CREATE TABLE IF NOT EXISTS bt_trades(
        trade_id TEXT PRIMARY KEY,
        run_id TEXT,
        basket_id TEXT,
        order_no INTEGER,
        direction TEXT,
        lots REAL,
        open_time TEXT,
        close_time TEXT,
        open_price REAL,
        close_price REAL,
        sl_final REAL,
        tp_final REAL,
        n_modifies INTEGER,
        close_type TEXT,
        forced_close INTEGER,
        profit_raw REAL,
        balance_residual REAL,
        net_profit REAL,
        net_pips REAL,
        mfe_pips REAL,
        mae_pips REAL,
        mfe_money REAL,
        mae_money REAL,
        basket_seq INTEGER,
        lot_layer INTEGER,
        add_type TEXT,
        split_tag TEXT,
        mfe_mae_source TEXT)""",
    # ---- WP-BT2 (schema v2): additive only ----
    """CREATE TABLE IF NOT EXISTS bt_trade_indicators(
        trade_id TEXT PRIMARY KEY,
        run_id TEXT,
        basket_id TEXT,
        basket_seq INTEGER,
        add_type TEXT,
        snap_min INTEGER,
        chart_tf INTEGER,
        avail_json TEXT,
        raw_json TEXT,
        stc_k REAL, stc_d REAL, stc_hist REAL, stc_k_hi REAL, stc_k_lo REAL, stc_add_k REAL, stc_add_d REAL,
        stc_high REAL, stc_low REAL, stc_reset_high REAL, stc_reset_low REAL,
        bb_basis REAL, bb_upper REAL, bb_lower REAL, bb_dist_upper_pips REAL, bb_dist_lower_pips REAL, bb_pos REAL,
        dw_above INTEGER, dw_below INTEGER,
        adx REAL, plus_di REAL, minus_di REAL, di_diff REAL, regime TEXT, adx_buy_ok INTEGER, adx_sell_ok INTEGER,
        macd REAL, macd_signal REAL, macd_hist REAL, macd_diff_inc INTEGER, macd_cross_up INTEGER, macd_cross_down INTEGER,
        atr_points REAL, atr_points_prev REAL, hl_avg_points REAL, hl_avg_points_prev REAL, vlt_rising INTEGER, vlt_ok INTEGER,
        crossma_fast REAL, crossma_slow REAL, crossma_dir TEXT,
        sma12 REAL, sma34 REAL, sma144 REAL, sma169 REAL, tunnel_bull INTEGER, tunnel_bear INTEGER,
        rsi REAL, nbar_hl_pips REAL, breakout_up_dist_pips REAL, breakout_dn_dist_pips REAL,
        news_high INTEGER, news_mid INTEGER, news_low INTEGER,
        ccy_base REAL, ccy_quote REAL, ccy_diff REAL, corr REAL, maxccy_count INTEGER, maxccy_currency TEXT)""",
    """CREATE TABLE IF NOT EXISTS bt_whatif_runs(
        run_id TEXT NOT NULL,
        variant TEXT NOT NULL,
        rule TEXT NOT NULL DEFAULT '',
        params_json TEXT,
        metrics_json TEXT,
        PRIMARY KEY(run_id, variant, rule))""",
    """CREATE TABLE IF NOT EXISTS bt_filter_board(
        scope TEXT NOT NULL,
        filter_id TEXT NOT NULL,
        group_key TEXT NOT NULL,
        split_tag TEXT NOT NULL DEFAULT 'FULL',
        n_total INTEGER, n_kept INTEGER, n_no_snapshot INTEGER,
        poison_total INTEGER, poison_kept INTEGER, poison_intercept_pct REAL,
        good_total INTEGER, good_kept INTEGER, good_keep_pct REAL,
        pf_after REAL, net_after REAL, max_dd_after_pct REAL, pf_base REAL, net_base REAL, n_orders_dropped INTEGER,
        is_n INTEGER, is_pf REAL, oos_n INTEGER, oos_pf REAL, is_total INTEGER, max_dd_worst_pct REAL, n_runs INTEGER,
        consistency TEXT, landing_path TEXT,
        PRIMARY KEY(scope, filter_id, group_key))""",
    """CREATE TABLE IF NOT EXISTS bt_chart_manifest(
        run_id TEXT NOT NULL,
        basket_id TEXT NOT NULL,
        chunk INTEGER, offset INTEGER, n_bars INTEGER, bytes INTEGER,
        source_tf INTEGER, status TEXT,
        PRIMARY KEY(run_id, basket_id))""",
    "CREATE INDEX IF NOT EXISTS ix_bt_trades_run ON bt_trades(run_id)",
    "CREATE INDEX IF NOT EXISTS ix_bt_baskets_run ON bt_baskets(run_id)",
    "CREATE INDEX IF NOT EXISTS ix_bt_runs_batch ON bt_runs(batch_id)",
    "CREATE INDEX IF NOT EXISTS ix_bt_runs_set ON bt_runs(set_sha256)",
    "CREATE INDEX IF NOT EXISTS ix_bt_runs_verdict ON bt_runs(verdict)",
    "CREATE INDEX IF NOT EXISTS ix_bt_ind_run ON bt_trade_indicators(run_id)",
)

TABLE_COLUMNS: Dict[str, List[str]] = {}
# several columns may share a line; NOT NULL is dropped on an additive ALTER
_COLDEF_RE = re.compile(r"(?m)(?:^\s{8}|,\s)([a-z_]+)\s+(REAL|INTEGER|TEXT)")


def _add_missing_columns(conn: sqlite3.Connection) -> List[str]:
    """Bring an older database up to the current layout.

    Only additive: a column that the DDL has and the table lacks is appended
    with its declared type. Nothing is ever dropped or renamed.
    """
    added: List[str] = []
    for stmt in DDL:
        m = re.match(r"CREATE TABLE IF NOT EXISTS ([a-z_]+)", stmt)
        if not m:
            continue
        table = m.group(1)
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for name, decl in _COLDEF_RE.findall(stmt):
            if name not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
                added.append(f"{table}.{name}")
        TABLE_COLUMNS.pop(table, None)
    return added


def connect(path: str) -> sqlite3.Connection:
    """Open (creating if needed) the registry database and apply the DDL."""
    if path != ":memory:":
        d = os.path.dirname(os.path.abspath(path))
        if d:
            os.makedirs(d, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    for stmt in DDL:
        conn.execute(stmt)
    _add_missing_columns(conn)
    conn.execute(
        "INSERT INTO meta(key, value) VALUES('schema_version', ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (str(SCHEMA_VERSION),),
    )
    conn.commit()
    return conn


def table_columns(conn: sqlite3.Connection, table: str) -> List[str]:
    cols = TABLE_COLUMNS.get(table)
    if cols is None:
        cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
        TABLE_COLUMNS[table] = cols
    return cols


def upsert(conn: sqlite3.Connection, table: str, rows: Iterable[Dict[str, object]]) -> int:
    """``INSERT OR REPLACE`` every dict row into ``table``; unknown keys are dropped."""
    cols = table_columns(conn, table)
    n = 0
    payload = []
    for row in rows:
        payload.append(tuple(row.get(c) for c in cols))
        n += 1
    if payload:
        sql = (
            f"INSERT OR REPLACE INTO {table}({','.join(cols)}) "
            f"VALUES({','.join('?' * len(cols))})"
        )
        conn.executemany(sql, payload)
    return n


def fetch_dicts(conn: sqlite3.Connection, sql: str, args: Sequence[object] = ()) -> List[Dict[str, object]]:
    cur = conn.execute(sql, args)
    names = [d[0] for d in cur.description]
    return [dict(zip(names, row)) for row in cur.fetchall()]


def delete_children(conn: sqlite3.Connection, run_ids: Sequence[str]) -> None:
    for rid in run_ids:
        conn.execute("DELETE FROM bt_trades WHERE run_id=?", (rid,))
        conn.execute("DELETE FROM bt_baskets WHERE run_id=?", (rid,))
