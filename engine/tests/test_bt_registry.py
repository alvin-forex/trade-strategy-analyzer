"""#163 WP-BT1 tests: MT4 report parsing, .set lineage, baskets, path MFE/MAE, CLI.

Every rule pinned here was measured on the 2,425 real reports of
``origin/feat/bt-125-ack`` (see the #163 ACK and design comments):

* the summary block is a six logical column grid with ``colspan=2`` row headers;
* every order is opened once and closed once;
* the ``Profit`` column alone misses "Total net profit" on 1,572/2,425 reports
  (rounding + swap), so ``net_profit`` is the ``Balance`` delta;
* ``TaskInfo.TestPeriod`` is a private code (0/4/8/10/11/14), the report's
  ``Period`` line is the authority;
* ``.set`` text arrives with three different line endings and must be
  normalised before hashing;
* local ``.hst`` cannot cover the BT range at M1, so the precision ladder and
  the alignment gate decide what may be shown.

The real-sample class reads nine DW / MKD / Flash ``.htm.gz`` straight from the
git ref when it is present and skips (never fakes) when it is not.
"""

from __future__ import annotations

import calendar
import gzip
import json
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone

from engine.bt_registry import cli, schema
from engine.martingale.setfile import parse_set_text
from engine.bt_registry.mt4_htm_parser import (
    TF_MINUTES,
    TradeRow,
    assign_baskets,
    assign_lot_layers,
    bt_pip_size,
    classify_params,
    count_and_pct,
    decode_report,
    decompress_report,
    default_digits,
    detect_archetype,
    drawdown_metrics,
    iso_minutes,
    max_consec_losses,
    money_and_pct,
    normalize_set_text,
    num,
    outlier_metrics,
    pair_trades,
    param_group,
    parse_report,
    parse_taskinfo,
    pick_parent,
    reconcile,
    report_time_to_iso,
    set_sha256,
    unit_value_per_lot,
)
from engine.bt_registry.path_mfe_mae import (
    ALIGN_FAIL,
    UNAVAILABLE,
    HistorySource,
    Series,
    UsdRates,
    compute_basket_mae,
    compute_run_path,
    ladder_for,
    precision_label,
    to_ingest_trades,
    unit_value_fallback,
)

REAL_REF = "origin/feat/bt-125-ack"
REAL_SUBTREE = "exchange/from_bt/raw_reports"


# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #
def report_html(summary_rows, deals, title="EA X v1.00", server="Demo-Server", build="1492"):
    out = [
        '<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.01//EN"><html><head>',
        f"<title>Strategy Tester: {title}</title>",
        f'<meta name="version" content="Build {build}">',
        f'<meta name="server" content="{server}"></head><body>',
    ]
    for cells in summary_rows:
        tds = "".join(f'<td colspan={cs}>{t}</td>' if cs > 1 else f"<td>{t}</td>" for t, cs in cells)
        out.append(f'<tr align=left>{tds}</tr>')
        # MT4 quirk: the Parameters row is followed by an unclosed <td colspan=2>
        if cells and cells[0][0] == "Parameters":
            out.append('<tr align=left><td colspan=2>')
    out.append('<tr bgcolor="#C0C0C0" align=right><td>#</td><td>Time</td><td>Type</td><td>Order</td>'
               "<td>Size</td><td>Price</td><td>S / L</td><td>T / P</td><td>Profit</td><td>Balance</td></tr>")
    for i, d in enumerate(deals, 1):
        # d = (time, type, order, lots, price, sl, tp, profit, balance); profit/balance "" for opens
        profit, balance = d[7], d[8]
        tail = (f'<td class=mspt>{profit}</td><td class=mspt>{balance}</td>' if balance != ""
                else '<td colspan=2></td>')
        out.append(f'<tr align=right><td>{i}</td><td class=msdate>{d[0]}</td><td>{d[1]}</td><td>{d[2]}</td>'
                   f'<td class=mspt>{d[3]}</td><td style="mso-number-format:0\\.00000;">{d[4]:.5f}</td>'
                   f'<td style="mso-number-format:0\\.00000;" align=right>{d[5]:.5f}</td>'
                   f'<td style="mso-number-format:0\\.00000;" align=right>{d[6]:.5f}</td>{tail}</tr>')
    out.append("</body></html>")
    return "\n".join(out)


SUMMARY_ROWS = [
    [("Symbol", 2), ("EURUSD (Euro vs US Dollar)", 4)],
    [("Period", 2), ("5 Minutes (M5) 2024.01.02 10:00 - 2024.03.01 12:00    (2024.01.01 - 2024.12.31)", 4)],
    [("Model", 2), ("Every tick", 4)],
    [("Parameters", 2), ('EA_NAME="EA X"; Lots=0.01;', 4)],
    [("Bars in test", 1), ("100", 1), ("Ticks modelled", 1), ("1000", 1), ("Modelling quality", 1), ("99.00%", 1)],
    [("Mismatched charts errors", 1), ("0", 1), ("", 1), ("", 1), ("", 1), ("", 1)],
    [("", 6)],
    [("Initial deposit", 1), ("1000.00", 1), ("", 1), ("", 1), ("Spread", 1), ("12", 1)],
    [("Total net profit", 1), ("30.10", 1), ("Gross profit", 1), ("50.00", 1), ("Gross loss", 1), ("-19.90", 1)],
    [("Profit factor", 1), ("2.51", 1), ("Expected payoff", 1), ("10.03", 1), ("", 1), ("", 1)],
    [("Absolute drawdown", 1), ("10.00", 1), ("Maximal drawdown", 1), ("10.00 (0.99%)", 1),
     ("Relative drawdown", 1), ("0.99% (10.00)", 1)],
    [("", 6)],
    [("Total trades", 1), ("3", 1), ("Short positions (won %)", 1), ("1 (0.00%)", 1),
     ("Long positions (won %)", 1), ("2 (100.00%)", 1)],
    [("", 2), ("Profit trades (% of total)", 1), ("2 (66.67%)", 1), ("Loss trades (% of total)", 1), ("1 (33.33%)", 1)],
    [("Largest", 2), ("profit trade", 1), ("20.00", 1), ("loss trade", 1), ("-9.90", 1)],
    [("Average", 2), ("profit trade", 1), ("25.00", 1), ("loss trade", 1), ("-9.90", 1)],
    [("Maximum", 2), ("consecutive wins (profit in money)", 1), ("2 (40.00)", 1),
     ("consecutive losses (loss in money)", 1), ("1 (-9.90)", 1)],
]

# three orders: a winner, a swap-carrying winner whose Profit column hides a cent, a loser
DEALS = [
    ("2024.01.02 10:00", "buy", "1", "0.10", 1.10000, 0.0, 0.0, "", ""),
    ("2024.01.02 11:00", "modify", "1", "0.10", 1.10050, 1.09900, 1.10100, "", ""),
    ("2024.01.03 11:00", "modify", "1", "0.10", 1.10080, 1.09950, 1.10150, "", ""),
    ("2024.01.04 12:00", "t/p", "1", "0.10", 1.10150, 1.09950, 1.10150, "20.00", "1020.00"),
    ("2024.01.05 10:00", "sell", "2", "0.10", 1.10000, 0.0, 0.0, "", ""),
    ("2024.01.06 10:00", "close", "2", "0.10", 1.09800, 0.0, 0.0, "19.99", "1040.00"),  # swap +0.01 not in Profit
    ("2024.01.07 10:00", "buy", "3", "0.10", 1.10000, 0.0, 0.0, "", ""),
    ("2024.01.08 10:00", "close at stop", "3", "0.10", 1.09010, 0.0, 0.0, "-9.90", "1030.10"),
]


def taskinfo(**over):
    base = {
        "TaskStatus": "1", "ReportStatus": "0", "BatchName": "B1", "Expert": "EA X v1.00",
        "OriginalSetFileName": "ea_x_a", "TestSymbol": "EURUSD", "TestPeriod": "4", "Deposit": "1000",
        "Spread": "-1", "FromDate": "2024-01-01T00:00:00", "ToDate": "2024-12-31T00:00:00",
        "FirstStartTime": "2026-12-01T10:00:00+08:00", "TaskID": "B1_EURUSD_M5_EA_X_A_1",
        "SetFileContent": "EA_NAME=EA X v1.00\r\r\nLots=0.01\r\r\nLotMul=1.5\r\r\nPipStep=20\r\r\n",
        "SetFilePath": "C:\\Users\\SomeBody\\Downloads\\x.set", "CPUName": "Intel(R) Core (X64)", "OS": "Windows 11",
        "CPUCores": "22", "RAM": "48000",
    }
    base.update(over)
    return base


def write_hst(path, symbol, period, digits, bars):
    header = bytearray(148)
    header[68:68 + len(symbol)] = symbol.encode("ascii")
    struct.pack_into("<ii", header, 80, period, digits)
    body = b"".join(struct.pack("<i4x4d2i12x", b[0], b[1], b[2], b[3], b[4], 1, 0) for b in bars)
    with open(path, "wb") as fh:
        fh.write(bytes(header) + body)


class FakeSource:
    """HistorySource stand-up: series keyed by (symbol, period)."""

    def __init__(self, series):
        self.series_map = series

    def series(self, symbol, period):
        return self.series_map.get((symbol, period))


def bars(period, start_epoch, ohlc):
    return Series([start_epoch + i * period * 60 for i in range(len(ohlc))],
                  [b[0] for b in ohlc], [b[1] for b in ohlc], [b[2] for b in ohlc], [b[3] for b in ohlc],
                  period, 5)


def trade(order, direction, lots, open_time, close_time, open_price, close_price, profit_raw, net):
    return TradeRow(run_id="r", order_no=order, direction=direction, lots=lots, open_time=open_time,
                    close_time=close_time, open_price=open_price, close_price=close_price, sl_final=None,
                    tp_final=None, n_modifies=0, close_type="close", forced_close=0, profit_raw=profit_raw,
                    balance_residual=round(net - profit_raw, 2) if profit_raw is not None else None,
                    net_profit=net, balance_after=None)


# --------------------------------------------------------------------------- #
class TestSummaryGrid(unittest.TestCase):
    def test_real_shaped_summary_is_read_by_logical_grid(self):
        parsed = parse_report(report_html(SUMMARY_ROWS, DEALS))
        s = parsed.summary
        self.assertEqual(s["Symbol"], "EURUSD (Euro vs US Dollar)")
        self.assertEqual(parsed.symbol, "EURUSD")
        self.assertEqual(parsed.tf, "M5")
        self.assertEqual(parsed.req_from, "2024-01-01")
        self.assertEqual(parsed.req_to, "2024-12-31")
        self.assertEqual(parsed.first_trade_time, "2024-01-02T10:00")
        self.assertEqual(s["Initial deposit"], "1000.00")
        self.assertEqual(s["Spread"], "12")
        self.assertEqual(s["Total net profit"], "30.10")
        self.assertEqual(s["Maximal drawdown"], "10.00 (0.99%)")
        self.assertEqual(s["Relative drawdown"], "0.99% (10.00)")
        self.assertEqual(s["Total trades"], "3")
        # row headers ("Largest", "Average", "Maximum") prefix the label; an empty one does not
        self.assertEqual(s["Largest profit trade"], "20.00")
        self.assertEqual(s["Largest loss trade"], "-9.90")
        self.assertEqual(s["Average profit trade"], "25.00")
        self.assertEqual(s["Maximum consecutive wins (profit in money)"], "2 (40.00)")
        self.assertEqual(s["Profit trades (% of total)"], "2 (66.67%)")
        self.assertEqual(s["Loss trades (% of total)"], "1 (33.33%)")
        self.assertEqual(parsed.ea_name, "EA X v1.00")
        self.assertEqual(parsed.server, "Demo-Server")
        self.assertEqual(parsed.build, "Build 1492")
        self.assertEqual(parsed.digits, 5)

    def test_value_helpers(self):
        self.assertEqual(money_and_pct("91.28 (1.81%)"), (91.28, 1.81))
        self.assertEqual(money_and_pct("1.81% (91.28)"), (91.28, 1.81))
        self.assertEqual(count_and_pct("42 (69.05%)"), (42, 69.05))
        self.assertIsNone(num(""))
        self.assertIsNone(num("-"))
        self.assertEqual(num("1 234.56"), 1234.56)
        self.assertEqual(num(7), 7.0)
        self.assertEqual(report_time_to_iso("2026.01.12 00:00"), "2026-01-12T00:00")
        self.assertIsNone(report_time_to_iso("garbage"))

    def test_iso_minutes_matches_calendar(self):
        for iso in ("1970-01-01T00:00", "2024-02-29T23:59", "2026-12-08T01:05", "2000-03-01T12:00"):
            dt = datetime.strptime(iso, "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc)
            self.assertEqual(iso_minutes(iso) * 60, calendar.timegm(dt.timetuple()), iso)

    def test_pip_rule_is_the_vendor_pip_adjust(self):
        # boss ruling 2026-12-18 09:07: the second-to-last digit for FX, always
        # 0.01 for gold, the last digit for everything else
        self.assertEqual(bt_pip_size("EURUSD", 5), 0.0001)
        self.assertEqual(bt_pip_size("EURUSD", 4), 0.0001)     # an old 4-digit feed is the same pip
        self.assertEqual(bt_pip_size("USDJPY", 3), 0.01)
        self.assertEqual(bt_pip_size("XAUUSD", 2), 0.01)       # NOT 0.10, NOT engine.bar.pip_size rules
        self.assertEqual(bt_pip_size("XAUUSD", 3), 0.01)       # 3-digit gold feed: still 0.01
        self.assertEqual(bt_pip_size("XAUEUR", 2), 0.01)
        self.assertEqual(bt_pip_size("XAUJPY", 0), 1.0)        # "others": the last digit
        self.assertEqual(bt_pip_size("US30", 0), 1.0)
        self.assertEqual(bt_pip_size("XAGUSD", 3), 0.001)
        self.assertEqual(default_digits("USDJPY"), 3)
        self.assertEqual(default_digits("XAUJPY"), 0)
        self.assertEqual(default_digits("XAUUSD"), 2)
        self.assertEqual(default_digits("AUDCAD"), 5)

    def test_encoding_sniff_and_gzip(self):
        text = report_html(SUMMARY_ROWS, DEALS)
        self.assertIn("EURUSD", decode_report(text.encode("utf-8")))
        self.assertIn("EURUSD", decode_report(b"\xff\xfe" + text.encode("utf-16-le")))
        self.assertIn("EURUSD", decode_report(text.encode("utf-16-le")))
        gz = gzip.compress(text.encode("utf-8"))
        self.assertIn("EURUSD", decompress_report(gz, "x.htm.gz"))
        self.assertIn("EURUSD", decompress_report(text.encode("utf-8"), "x.htm"))


class TestDealsPairing(unittest.TestCase):
    def setUp(self):
        self.parsed = parse_report(report_html(SUMMARY_ROWS, DEALS))

    def test_one_open_one_close_with_last_modify(self):
        trades, flags = pair_trades(self.parsed, "run")
        self.assertEqual(flags, [])
        self.assertEqual(len(trades), 3)
        t1 = next(t for t in trades if t.order_no == 1)
        self.assertEqual((t1.sl_final, t1.tp_final, t1.n_modifies), (1.09950, 1.10150, 2))
        self.assertEqual((t1.close_type, t1.forced_close), ("t/p", 0))
        t3 = next(t for t in trades if t.order_no == 3)
        self.assertEqual((t3.close_type, t3.forced_close), ("close at stop", 1))

    def test_net_profit_is_balance_delta_not_profit_column(self):
        trades, _ = pair_trades(self.parsed, "run")
        t2 = next(t for t in trades if t.order_no == 2)
        self.assertEqual(t2.profit_raw, 19.99)
        self.assertEqual(t2.net_profit, 20.0)              # 1040.00 - 1020.00
        self.assertEqual(t2.balance_residual, 0.01)        # the field is NOT called swap_commission
        self.assertFalse(hasattr(t2, "swap_commission"))
        recon = reconcile(trades, self.parsed)
        self.assertTrue(recon.ok)
        self.assertEqual((recon.header_trades, recon.parsed_trades), (3, 3))
        self.assertEqual(recon.sum_net, 30.10)
        # the Profit column alone would have missed by a cent
        self.assertEqual(round(sum(t.profit_raw for t in trades), 2), 30.09)

    def test_reconcile_flags_header_mismatch(self):
        trades, _ = pair_trades(self.parsed, "run")
        trades[0].net_profit += 5.0
        self.assertFalse(reconcile(trades, self.parsed).ok)

    def test_pairing_flags_are_reported_not_guessed(self):
        html = report_html(SUMMARY_ROWS, [
            ("2024.01.02 10:00", "buy", "1", "0.10", 1.10000, 0.0, 0.0, "", ""),
            ("2024.01.02 11:00", "buy", "1", "0.10", 1.10000, 0.0, 0.0, "", ""),
            ("2024.01.02 12:00", "modify", "9", "0.10", 1.10000, 1.0, 0.0, "", ""),
            ("2024.01.02 13:00", "close", "2", "0.10", 1.10000, 0.0, 0.0, "1.00", "1001.00"),
            ("2024.01.02 14:00", "sell", "3", "0.10", 1.10000, 0.0, 0.0, "", ""),
        ])
        trades, flags = pair_trades(parse_report(html), "run")
        self.assertEqual(len(trades), 0)
        self.assertTrue(any("opened twice" in f for f in flags))
        self.assertTrue(any("unopened order 9" in f for f in flags))
        self.assertTrue(any("close without open" in f for f in flags))
        self.assertTrue(any("never closed" in f for f in flags))

    def test_unknown_deal_type_and_bad_time_are_noted(self):
        html = report_html(SUMMARY_ROWS, [
            ("2024.01.02 10:00", "buy", "1", "0.10", 1.10000, 0.0, 0.0, "", ""),
            ("nope", "close", "1", "0.10", 1.10000, 0.0, 0.0, "1.00", "1001.00"),
            ("2024.01.02 12:00", "warp", "1", "0.10", 1.10000, 0.0, 0.0, "1.00", "1001.00"),
        ])
        parsed = parse_report(html)
        self.assertTrue(any("bad time" in n for n in parsed.notes))
        self.assertTrue(any("unknown deal type" in n for n in parsed.notes))


class TestTaskInfoAndSets(unittest.TestCase):
    def test_taskinfo_values_normalised_to_text(self):
        ti = parse_taskinfo('\ufeff{"TaskID": 5, "ReportStatus": 0, "Deposit": null, "Expert": "EA"}')
        self.assertEqual(ti, {"TaskID": "5", "ReportStatus": "0", "Deposit": "", "Expert": "EA"})
        with self.assertRaises(ValueError):
            parse_taskinfo("[1,2]")

    def test_line_endings_normalised_before_hash(self):
        a = "A=1\r\r\nB=2\r\r\n"
        b = "A=1\r\nB=2\r\n"
        c = "A=1\nB=2\n"
        self.assertEqual({set_sha256(normalize_set_text(x)) for x in (a, b, c)}, {set_sha256("A=1\nB=2\n")})
        self.assertNotEqual(set_sha256(a), set_sha256(c))

    def test_param_groups_partition_every_key(self):
        params = {
            "EA_NAME": "MKD", "PipStep": "30", "teleStart": "10", "teleDistX": "5", "StopLoss": "500",
            "ExitMaxSpread": "40", "ExitAI": "1", "lot1": "0.01", "lot16": "0.5", "lot17": "9", "lotS3": "0.02",
            "UseNewsFilter": "1", "TradeType": "2", "HedgeGap": "100", "HedgeTP": "30", "someThingElse": "x",
        }
        g = classify_params(params)
        self.assertEqual(set(g), {"entry_params", "grid_lot_params", "exit_risk_params", "session_filter_params", "other_params"})
        merged = {}
        for part in g.values():
            merged.update(part)
        self.assertEqual(merged, params)                          # 100% kept, nothing dropped
        # AGY correction 5: Teleport is an entry trigger, not an exit
        self.assertEqual(param_group("teleStart"), "entry_params")
        self.assertEqual(param_group("teleDistX"), "entry_params")
        # an explicitly listed key beats an earlier wildcard (ExitMaxSpread vs Exi*)
        self.assertEqual(param_group("ExitMaxSpread"), "session_filter_params")
        self.assertEqual(param_group("ExitAI"), "exit_risk_params")
        self.assertEqual(param_group("lot1"), "grid_lot_params")
        self.assertEqual(param_group("lot16"), "grid_lot_params")
        self.assertEqual(param_group("lotS3"), "grid_lot_params")
        self.assertEqual(param_group("lot17"), "other_params")
        self.assertEqual(param_group("HedgeGap"), "grid_lot_params")
        self.assertEqual(param_group("HedgeTP"), "exit_risk_params")
        self.assertEqual(param_group("UseNewsFilter"), "session_filter_params")
        self.assertEqual(param_group("someThingElse"), "other_params")
        # AGY stage-2 calibration (2026-12-18): keys the first table missed
        for key, group in (
            ("MaxCorr", "entry_params"), ("MinCorr", "entry_params"), ("macd_shift", "entry_params"),
            ("effEntryMA_Period", "entry_params"), ("CheckTF", "entry_params"), ("BiasPips", "entry_params"),
            ("lot", "grid_lot_params"), ("Lot", "grid_lot_params"), ("AutoLot", "grid_lot_params"),
            ("PercOfBalance", "grid_lot_params"),
            ("UseExitStc", "exit_risk_params"), ("exiStcK", "exit_risk_params"), ("DollarLoss", "exit_risk_params"),
            ("DynamicTP", "exit_risk_params"), ("DynTP_Start", "exit_risk_params"), ("Stoploss", "exit_risk_params"),
            ("TrailStep", "exit_risk_params"), ("BEStart", "exit_risk_params"), ("UseLifetimeExit", "exit_risk_params"),
            ("LifetimeMin", "exit_risk_params"),
            ("NFPIndentBefore", "session_filter_params"), ("HighIndentAfter", "session_filter_params"),
            ("UseSessionFilter", "session_filter_params"), ("CloseFriEnd", "session_filter_params"),
            ("TimeStd", "session_filter_params"),
            # identity / display keys stay unclassified on purpose
            ("EA_NAME", "other_params"), ("ShowPanel", "other_params"), ("magic_number_B", "other_params"),
            ("comment_S", "other_params"), ("XPoint", "other_params"),
        ):
            self.assertEqual(param_group(key), group, key)

    def test_archetype_priority(self):
        self.assertEqual(detect_archetype({"UseHedge": "1", "LotMul": "2", "PipStep": "30"}), "hedge_recovery")
        self.assertEqual(detect_archetype({"BU": "0.01", "PipStep": "30"}), "asymmetric_pyramid")
        self.assertEqual(detect_archetype({"BU": "0.01", "SD": "0.01", "BD": "0.01", "PipStep": "30"}), "hybrid_pyramid_grid")
        self.assertEqual(detect_archetype({"MaxTrades": "1", "LotMul": "2"}), "single_shot")
        self.assertEqual(detect_archetype({"LotMul": "1.5", "PipStep": "30"}), "martingale_grid")
        self.assertEqual(detect_archetype({"LotMul": "1.5", "lot1": "0.01", "lot2": "0.02"}), "martingale_grid")
        self.assertEqual(detect_archetype({"TakeProfit": "50", "StopLoss": "100"}), "single_shot")

    def test_parent_is_earliest_smallest_diff_within_40pct(self):
        base = {"EA_NAME": "EA", "A": "1", "B": "2", "C": "3", "D": "4", "E": "5"}
        tweak = dict(base, B="9")
        far = {"A": str(i) for i in range(20)}
        pool = [("tweak", tweak, "2026-12-01T10:00:00+08:00"), ("far", far, "2026-11-01T10:00:00+08:00"),
                ("later", tweak, "2026-12-09T10:00:00+08:00")]
        parent, diff = pick_parent("base", base, "EA", "2026-12-05T10:00:00+08:00", pool)
        self.assertEqual(parent, "tweak")                        # smallest diff, and earlier only
        self.assertEqual(json.loads(diff), [{"key": "B", "old": "9", "new": "2"}])
        self.assertEqual(pick_parent("x", far, "EA", "2026-12-05T10:00:00+08:00",
                                     [("base", base, "2026-11-01T10:00:00+08:00")]), (None, None))  # > 40% changed


class TestBaskets(unittest.TestCase):
    def test_overlap_grouping_and_strict_boundary(self):
        trades = [
            trade(1, "buy", 0.02, "2024-01-02T10:00", "2024-01-02T12:00", 1.1000, 1.1010, 1.5, 1.5),
            # overlaps order 1 -> same basket, worse price -> averaging down
            trade(2, "buy", 0.03, "2024-01-02T11:00", "2024-01-02T12:00", 1.0990, 1.1010, 4.0, 4.0),
            # closes at 14:00; the next opens at the same second -> a NEW basket (strict <)
            trade(3, "sell", 0.02, "2024-01-02T13:00", "2024-01-02T14:00", 1.1000, 1.0990, 1.6, 1.6),
            trade(4, "sell", 0.02, "2024-01-02T14:00", "2024-01-02T15:00", 1.1000, 1.0995, 0.8, 0.8),
            # better price than L1 -> pyramid add
            trade(5, "buy", 0.02, "2024-01-03T10:00", "2024-01-03T11:00", 1.1000, 1.1010, 1.6, 1.6),
            trade(6, "buy", 0.03, "2024-01-03T10:30", "2024-01-03T11:00", 1.1010, 1.1015, 0.8, 0.8),
        ]
        assign_lot_layers(trades)
        baskets = assign_baskets(trades, "run", "EURUSD", "martingale_grid")
        self.assertEqual([b.n_orders for b in baskets], [2, 1, 1, 2])
        self.assertEqual([t.basket_seq for t in trades], [1, 2, 1, 1, 1, 2])
        self.assertEqual([t.add_type for t in trades],
                         ["FIRST", "AVERAGING_DOWN", "FIRST", "FIRST", "FIRST", "PYRAMID_ADD"])
        self.assertEqual(baskets[0].break_even_price, round((0.02 * 1.1 + 0.03 * 1.099) / 0.05, 10))
        self.assertEqual(baskets[0].max_layer, 2)
        self.assertEqual(baskets[0].net_profit, 5.5)
        self.assertTrue(all(b.basket_algo == "same_direction" for b in baskets))

    def test_hedge_recovery_groups_both_directions(self):
        trades = [
            trade(1, "buy", 0.02, "2024-01-02T10:00", "2024-01-02T12:00", 1.1000, 1.1010, 1.5, 1.5),
            trade(2, "sell", 0.02, "2024-01-02T11:00", "2024-01-02T12:00", 1.1000, 1.0995, 0.8, 0.8),
        ]
        assign_lot_layers(trades)
        baskets = assign_baskets(trades, "run", "EURUSD", "hedge_recovery")
        self.assertEqual(len(baskets), 1)
        self.assertEqual(baskets[0].basket_algo, "both_direction")
        self.assertEqual([t.add_type for t in trades], ["FIRST", "HEDGE"])
        self.assertIsNone(baskets[0].break_even_price)          # equal opposite lots -> no break-even

    def test_lot_layers_follow_the_excel_tier_model(self):
        trades = [trade(i, "buy", lot, "2024-01-02T10:00", "2024-01-02T12:00", 1.1, 1.1, 1.0, 1.0)
                  for i, lot in enumerate([0.02, 0.02, 0.02, 0.03, 0.03, 0.05], 1)]
        info = assign_lot_layers(trades)
        self.assertEqual(info["method"], "excel")
        self.assertEqual([t.lot_layer for t in trades], [1, 1, 1, 2, 2, 3])
        self.assertEqual(info["max_layer"], 3)


class TestMetrics(unittest.TestCase):
    def test_outlier_guard(self):
        trades = [
            trade(1, "buy", 0.1, "2024-01-02T10:00", "2024-01-02T11:00", 1.1, 1.1, 100.0, 100.0),
            trade(2, "buy", 0.1, "2024-02-02T10:00", "2024-02-02T11:00", 1.1, 1.1, 90.0, 90.0),
            trade(3, "buy", 0.1, "2024-02-03T10:00", "2024-02-03T11:00", 1.1, 1.1, 80.0, 80.0),
            trade(4, "buy", 0.1, "2024-03-02T10:00", "2024-03-02T11:00", 1.1, 1.1, -60.0, -60.0),
            trade(5, "buy", 0.1, "2024-03-03T10:00", "2024-03-03T11:00", 1.1, 1.1, -50.0, -50.0),
        ]
        out = outlier_metrics(trades)
        self.assertEqual(out["net_ex_top3"], -110.0)            # only the two losers remain
        self.assertEqual(out["pf_ex_top3"], 0.0)                # only losers left -> PF 0, not a fake 1.0
        self.assertEqual(out["top3_flag"], 1)                   # PF < 1 without the top 3
        self.assertEqual(out["net_ex_best_month"], -10.0)        # Feb (+170) was the best month
        self.assertEqual(outlier_metrics([])["net_ex_top3"], None)

    def test_drawdown_duration_and_consecutive_losses(self):
        trades = [
            trade(1, "buy", 0.1, "2024-01-01T10:00", "2024-01-01T11:00", 1.1, 1.1, 100.0, 100.0),
            trade(2, "buy", 0.1, "2024-01-02T10:00", "2024-01-02T11:00", 1.1, 1.1, -150.0, -150.0),
            trade(3, "buy", 0.1, "2024-01-05T10:00", "2024-01-05T11:00", 1.1, 1.1, 60.0, 60.0),
        ]
        for t, bal in zip(trades, (1100.0, 950.0, 1010.0)):
            t.balance_after = bal
        out = drawdown_metrics(trades, 1000.0)
        self.assertEqual(out["max_dd_duration_days"], 4.0)      # peak 01-01 -> still under water 01-05
        self.assertEqual(out["dd_unrecovered"], 1)
        trades[3 - 1].balance_after = 1110.0                    # recovers above the peak on 01-05
        out = drawdown_metrics(trades, 1000.0)
        self.assertEqual((out["max_dd_duration_days"], out["dd_unrecovered"]), (4.0, 0))

        class B:
            def __init__(self, bid, t, net):
                self.basket_id, self.open_time, self.net_profit = bid, t, net

        bs = [B("a", "2024-01-01T10:00", 1), B("b", "2024-01-02T10:00", -1), B("c", "2024-01-03T10:00", -1),
              B("d", "2024-01-04T10:00", 1), B("e", "2024-01-05T10:00", -1)]
        self.assertEqual(max_consec_losses(bs), 2)

    def test_unit_value_is_a_run_level_median_immune_to_break_even_and_swaps(self):
        # AGY correction 2: close == open must not divide by zero; swap-flipped cents must not blow up
        trades = [
            trade(1, "buy", 0.1, "2024-01-02T10:00", "2024-01-02T11:00", 1.10000, 1.10000, 0.03, 0.03),
            trade(2, "sell", 0.1, "2024-01-02T10:00", "2024-01-02T11:00", 1.10000, 1.10010, 0.02, 0.02),
            trade(3, "buy", 0.1, "2024-01-02T10:00", "2024-01-03T11:00", 1.10000, 1.10100, 10.0, 10.0),
            trade(4, "sell", 0.2, "2024-01-02T10:00", "2024-01-03T11:00", 1.10000, 1.09900, 20.0, 20.0),
            trade(5, "buy", 0.1, "2024-01-02T10:00", "2024-01-03T11:00", 1.10000, 1.10100, 99.0, 99.0),
        ]
        out = unit_value_per_lot(trades, 0.0001)
        self.assertEqual(out["unit_val_source"], "MEDIAN")
        self.assertEqual(out["unit_value_n"], 3)                # the two micro moves are excluded
        self.assertAlmostEqual(out["unit_value_per_lot"], 100000.0)
        few = unit_value_per_lot(trades[:2], 0.0001)
        self.assertEqual((few["unit_value_per_lot"], few["unit_val_source"]), (None, "FALLBACK"))


class TestPath(unittest.TestCase):
    M1 = 60

    def setUp(self):
        # 12 M1 bars from 2024-01-02 10:00, flat 1.10000 except bars 3..5 which dip and bars 7..9 which rally
        t0 = iso_minutes("2024-01-02T10:00") * 60
        self.t0 = t0
        ohlc = [(1.1, 1.1002, 1.0998, 1.1)] * 12
        ohlc[3] = (1.1, 1.1003, 1.0990, 1.0992)     # -10 pips low
        ohlc[8] = (1.1, 1.1015, 1.0999, 1.1010)     # +15 pips high
        ohlc[10] = (1.1, 1.1015, 1.0990, 1.1010)    # the 10:10 bar contains both test exits
        self.m1 = bars(1, t0, ohlc)
        self.h1 = bars(60, t0 - 3600, [(1.1, 1.1015, 1.0990, 1.1)] * 2)

    def test_ladder_prefers_m1_then_tf_then_coarse(self):
        src = FakeSource({("EURUSD", 1): self.m1, ("EURUSD", 5): None, ("EURUSD", 60): self.h1})
        self.assertEqual(ladder_for(src, "EURUSD", "M5"), [(1, "M1"), (60, "H1_COARSE")])
        self.assertEqual(ladder_for(src, "EURUSD", "H1"), [(1, "M1"), (60, "TF_BAR")])
        self.assertEqual(ladder_for(FakeSource({("EURUSD", 1440): self.h1}), "EURUSD", "M15"),
                         [(1440, "D1_COARSE")])
        self.assertEqual(precision_label(5, "M15"), "M5")
        self.assertEqual(precision_label(240, "M15"), "H4_COARSE")

    def test_excursion_and_labels(self):
        t = trade(1, "buy", 0.1, "2024-01-02T10:01", "2024-01-02T10:10", 1.10000, 1.10100, 10.0, 10.0)
        res = compute_run_path([t], FakeSource({("EURUSD", 1): self.m1}), symbol="EURUSD", tf="M5", digits=5,
                               unit_value=lambda x: 100000.0)
        self.assertEqual((t.mfe_pips, t.mae_pips), (15.0, 10.0))
        self.assertEqual((t.mfe_money, t.mae_money), (15.0, 10.0))   # 0.1 lot at $10 / pip / lot
        self.assertEqual(t.net_pips, 10.0)
        self.assertEqual((t.mfe_mae_source, res.path_precision), ("M1", "M1"))
        self.assertEqual(res.alignment_ratio, 1.0)
        sell = trade(2, "sell", 0.1, "2024-01-02T10:01", "2024-01-02T10:10", 1.10000, 1.09900, 10.0, 10.0)
        compute_run_path([sell], FakeSource({("EURUSD", 1): self.m1}), symbol="EURUSD", tf="M5", digits=5,
                         unit_value=lambda x: 100000.0)
        self.assertEqual((sell.mfe_pips, sell.mae_pips), (10.0, 15.0))

    def test_uncovered_window_is_unavailable_never_a_crash(self):
        t = trade(1, "buy", 0.1, "2024-01-02T10:01", "2024-01-02T23:10", 1.10000, 1.10100, 10.0, 10.0)
        res = compute_run_path([t], FakeSource({("EURUSD", 1): self.m1}), symbol="EURUSD", tf="M5", digits=5,
                               unit_value=lambda x: 100000.0)
        self.assertEqual((t.mfe_mae_source, res.path_precision, t.mfe_pips), (UNAVAILABLE, UNAVAILABLE, None))
        self.assertEqual(t.net_pips, 10.0)                      # net pips need no bars

    def test_ask_fills_get_a_wide_upper_tolerance_but_not_unlimited(self):
        # a Buy opens at Ask: up to the spread above the Bid bar high is normal (AGY correction 3)
        src = FakeSource({("EURUSD", 1): self.m1})
        ok = trade(1, "buy", 0.1, "2024-01-02T10:00", "2024-01-02T10:10", 1.1002 + 0.0006, 1.1001, 10.0, 10.0)
        res = compute_run_path([ok], src, symbol="EURUSD", tf="M5", digits=5, unit_value=lambda x: 100000.0)
        self.assertEqual(res.alignment_ratio, 1.0)
        far = trade(2, "buy", 0.1, "2024-01-02T10:00", "2024-01-02T10:10", 1.1002 + 0.0100, 1.1001, 10.0, 10.0)
        res = compute_run_path([far], src, symbol="EURUSD", tf="M5", digits=5, unit_value=lambda x: 100000.0)
        self.assertEqual(res.alignment_ratio, 0.5)
        self.assertEqual(far.mfe_mae_source, ALIGN_FAIL)
        self.assertIsNone(far.mfe_pips)
        # a Bid fill (Sell open) keeps the tight tolerance
        bid = trade(3, "sell", 0.1, "2024-01-02T10:00", "2024-01-02T10:10", 1.1002 + 0.0006, 1.0999, 10.0, 10.0)
        res = compute_run_path([bid], src, symbol="EURUSD", tf="M5", digits=5, unit_value=lambda x: 100000.0)
        self.assertEqual(res.alignment_ratio, 0.5)

    def test_coarse_rung_is_labelled_as_such(self):
        t = trade(1, "buy", 0.1, "2024-01-02T10:01", "2024-01-02T10:10", 1.10000, 1.10100, 10.0, 10.0)
        src = FakeSource({("EURUSD", 60): self.h1})
        res = compute_run_path([t], src, symbol="EURUSD", tf="M5", digits=5, unit_value=lambda x: 100000.0)
        self.assertEqual((t.mfe_mae_source, res.path_precision, t.path_period), ("H1_COARSE", "H1_COARSE", 60))

    def test_run_precision_is_the_coarsest_trade_not_the_finest(self):
        early = trade(1, "buy", 0.1, "2024-01-02T10:01", "2024-01-02T10:10", 1.10000, 1.10010, 10.0, 10.0)
        late = trade(2, "buy", 0.1, "2024-01-02T11:01", "2024-01-02T11:10", 1.10000, 1.10010, 10.0, 10.0)
        h1 = bars(60, self.t0 - 3600, [(1.1, 1.1015, 1.0990, 1.1)] * 3)
        src = FakeSource({("EURUSD", 1): self.m1, ("EURUSD", 60): h1})
        res = compute_run_path([early, late], src, symbol="EURUSD", tf="M5", digits=5, unit_value=lambda x: 100000.0)
        self.assertEqual((early.mfe_mae_source, late.mfe_mae_source), ("M1", "H1_COARSE"))
        self.assertEqual(res.path_precision, "H1_COARSE")           # a run is only as good as its worst trade
        self.assertEqual(res.sources, {"M1": 1, "H1_COARSE": 1})

    def test_basket_mae_and_contract_fallback(self):
        a = trade(1, "buy", 0.1, "2024-01-02T10:01", "2024-01-02T10:10", 1.10000, 1.10100, 10.0, 10.0)
        b = trade(2, "buy", 0.1, "2024-01-02T10:03", "2024-01-02T10:10", 1.09920, 1.10100, 18.0, 18.0)
        src = FakeSource({("EURUSD", 1): self.m1})
        uv = lambda x: 100000.0  # noqa: E731
        compute_run_path([a, b], src, symbol="EURUSD", tf="M5", digits=5, unit_value=uv)
        assign_lot_layers([a, b])
        baskets = assign_baskets([a, b], "run", "EURUSD", "martingale_grid")
        compute_basket_mae(baskets, [a, b], src, symbol="EURUSD", tf="M5", unit_value=uv)
        # at the close of bar 3 (low 1.0990 -> close 1.0992) both legs are under water
        self.assertEqual(baskets[0].basket_mae_pips, 10.0)
        self.assertEqual(baskets[0].basket_mae_money, round((0.0008 * 0.1 + 0.0000 * 0.1) * 100000, 2))
        self.assertEqual(baskets[0].mfe_mae_source, "M1")

        rates = UsdRates(FakeSource({("USDCAD", 1440): bars(1440, 0, [(1.35, 1.36, 1.34, 1.35)] * 5)}))
        self.assertEqual(unit_value_fallback("AUDUSD", "2024-01-02T10:00", rates), 100000.0)
        jpy = UsdRates(FakeSource({("USDJPY", 1440): bars(1440, 0, [(150.0, 151.0, 149.0, 150.0)] * 40)}))
        self.assertAlmostEqual(unit_value_fallback("USDJPY", "2024-01-02T10:00", jpy), 100000.0 / 150.0)
        self.assertIsNone(unit_value_fallback("AUDCAD", "2024-01-02T10:00", rates))    # no USDCAD D1 -> None
        self.assertIsNone(unit_value_fallback("AUDCAD", "2024-01-02T10:00", None))
        self.assertEqual(unit_value_fallback("XAUUSD", "2024-01-02T10:00", rates), 100.0)

    def test_ingest_adapter_shape(self):
        t = trade(1, "buy", 0.1, "2024-01-02T10:01", "2024-01-02T10:10", 1.10000, 1.10100, 10.0, 10.0)
        compute_run_path([t], FakeSource({("EURUSD", 1): self.m1}), symbol="EURUSD", tf="M5", digits=5,
                         unit_value=lambda x: 100000.0)
        row = to_ingest_trades([t], "EURUSD")[0]
        self.assertEqual((row.symbol, row.direction, row.net_pips, row.max_pips, row.max_loss_pips),
                         ("EURUSD", "buy", 10.0, 15.0, 10.0))
        self.assertEqual((row.max_profit, row.max_loss), (15.0, 10.0))
        # THA slices by date range, so the adapter hands over real datetimes (server wall time)
        self.assertEqual((row.open_time, row.close_time), (datetime(2024, 1, 2, 10, 1), datetime(2024, 1, 2, 10, 10)))

    def test_history_source_reads_headers_not_names(self):
        with tempfile.TemporaryDirectory() as d:
            write_hst(os.path.join(d, "EURUSD60.hst"), "AUDJPY", 1, 3, [(1700000000, 150.0, 150.5, 149.5, 150.2)])
            src = HistorySource(d)
            self.assertEqual(src.periods("AUDJPY"), [1])
            self.assertIsNone(src.series("EURUSD", 60))
            s = src.series("AUDJPY", 1)
            self.assertEqual((len(s), s.digits, s.high[0]), (1, 3, 150.5))
            self.assertEqual(s.index_at(1700000030), 0)
            self.assertIsNone(s.index_at(1699999999))


# --------------------------------------------------------------------------- #
class TestCliEndToEnd(unittest.TestCase):
    def _source(self, root, task_id="B1_EURUSD_M5_EA_X_A_1", rows=SUMMARY_ROWS, deals=DEALS, ti=None):
        os.makedirs(root, exist_ok=True)
        ti = ti or taskinfo(TaskID=task_id)
        name = root + "/" + task_id
        with open(name + ".json", "w", encoding="utf-8") as fh:
            json.dump(ti, fh)
        with open(name + ".htm.gz", "wb") as fh:
            fh.write(gzip.compress(report_html(rows, deals).encode("utf-8")))
        return ti

    def test_ingest_verify_path_export(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        src = os.path.join(d, "raw")
        self._source(src)
        db = os.path.join(d, "reg.db")
        self.assertEqual(cli.main(["ingest", "--db", db, "--source-dir", src]), 0)
        conn = schema.connect(db)
        self.addCleanup(conn.close)      # registered after rmtree, so it runs before it
        run = schema.fetch_dicts(conn, "SELECT * FROM bt_runs")[0]
        self.assertEqual((run["ingest_status"], run["n_trades"]), ("OK", 3))
        self.assertEqual(run["net_profit"], 30.1)
        self.assertEqual((run["tf"], run["symbol"], run["digits"], run["pip_size"]), ("M5", "EURUSD", 5, 0.0001))
        self.assertEqual(run["max_dd_pct"], 0.99)
        self.assertEqual(run["verdict"], "ITERATE")
        self.assertEqual(run["mfe_mae_source"], UNAVAILABLE)
        self.assertEqual(run["campaign_id"], "ea-x-v1-00:B1")
        sv = schema.fetch_dicts(conn, "SELECT * FROM set_versions")[0]
        self.assertEqual(sv["strategy_archetype"], "martingale_grid")
        self.assertIsNone(sv["parent_set_sha256"])
        self.assertNotIn("SomeBody", json.dumps(schema.fetch_dicts(conn, "SELECT * FROM bt_runs"), default=str))

        # verify re-derives gate #1 from the database, not from cached flags
        self.assertEqual(cli.main(["verify", "--db", db, "--samples", "B1_EURUSD_M5_EA_X_A_1"]), 0)

        # path with a real .hst file on disk: a week of M1 bars covers every trade
        hist = os.path.join(d, "hist")
        os.makedirs(hist)
        t0 = iso_minutes("2024-01-02T09:00") * 60
        ohlc = [(1.1, 1.1016, 1.0899, 1.1)] * (7 * 1440)
        write_hst(os.path.join(hist, "EURUSD1.hst"), "EURUSD", 1, 5, [(t0 + i * 60, *b) for i, b in enumerate(ohlc)])
        self.assertEqual(cli.main(["path", "--db", db, "--history-dir", hist]), 0)
        run = schema.fetch_dicts(conn, "SELECT * FROM bt_runs")[0]
        self.assertEqual((run["path_precision"], run["unit_val_source"], run["alignment_ratio"]), ("M1", "MEDIAN", 1.0))
        self.assertEqual(json.loads(run["path_mix"]), {"M1": 3})
        trades = schema.fetch_dicts(conn, "SELECT * FROM bt_trades ORDER BY order_no")
        self.assertEqual([t["mfe_mae_source"] for t in trades], ["M1", "M1", "M1"])
        self.assertTrue(all(t["net_pips"] is not None and t["mfe_pips"] is not None for t in trades))
        self.assertEqual([t["split_tag"] for t in trades], ["IS", "IS", "IS"])
        self.assertEqual([t["add_type"] for t in trades], ["FIRST", "FIRST", "FIRST"])
        # three non-overlapping trades in both directions -> three one-order baskets, numbered in time
        baskets = schema.fetch_dicts(conn, "SELECT * FROM bt_baskets ORDER BY basket_id")
        self.assertEqual([(x["n_orders"], x["net_profit"], x["direction"]) for x in baskets],
                         [(1, 20.0, "buy"), (1, 20.0, "sell"), (1, -9.9, "buy")])
        self.assertTrue(all(x["mfe_mae_source"] == "M1" and x["basket_mae_money"] is not None for x in baskets))

        out = os.path.join(d, "out")
        detail_path = os.path.join(out, "runs", "B1_EURUSD_M5_EA_X_A_1.json")
        # (a) by default an ITERATE run is not on the watchlist: summary only, no run detail
        self.assertEqual(cli.main(["export", "--db", db, "--out", out, "--source-dir", src]), 0)
        with open(os.path.join(out, "index.json"), encoding="utf-8") as fh:
            index = json.load(fh)
        self.assertEqual((index["meta"]["n_runs"], index["meta"]["n_sets"]), (1, 1))
        self.assertEqual(index["campaigns"]["cols"][0], "campaign_id")
        self.assertEqual(len(index["campaigns"]["rows"]), 1)
        self.assertEqual(index["batches"][0]["batch_id"], "B1")
        self.assertFalse(os.path.exists(detail_path))
        # (b) a named batch gets its full trade detail whatever the verdict
        self.assertEqual(cli.main(["export", "--db", db, "--out", out, "--source-dir", src, "--filter", "B1"]), 0)
        with open(detail_path, encoding="utf-8") as fh:
            detail = json.load(fh)
        self.assertEqual(detail["trades"]["cols"][0], "order_no")
        self.assertEqual(len(detail["trades"]["rows"]), 3)            # nothing inlined in HTML: fetch() only
        os.remove(detail_path)
        # (a) watchlist runs are the ones that live on Pages by default
        conn.execute("UPDATE bt_runs SET verdict='WATCHLIST_P1' WHERE run_id='B1_EURUSD_M5_EA_X_A_1'")
        conn.commit()
        self.assertEqual(cli.main(["export", "--db", db, "--out", out, "--source-dir", src]), 0)
        self.assertTrue(os.path.exists(detail_path))
        # baskets are read in time order, not ":1, :10, :2" string order (AGY stage-2 note)
        conn.executemany(
            "INSERT OR REPLACE INTO bt_baskets(basket_id, run_id, symbol, direction, basket_algo, open_time, close_time, "
            "n_orders, max_layer, total_lots, net_profit, break_even_price, forced_close) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [("X:1", "X", "EURUSD", "buy", "same_direction", "2024-01-02T10:00", "2024-01-02T11:00", 1, 1, 0.1, 1.0, 1.1, 0),
             ("X:10", "X", "EURUSD", "buy", "same_direction", "2024-01-01T09:00", "2024-01-01T10:00", 1, 1, 0.1, 1.0, 1.1, 0),
             ("X:2", "X", "EURUSD", "buy", "same_direction", "2024-01-02T10:00", "2024-01-02T12:00", 1, 1, 0.1, 1.0, 1.1, 0),
             ("X:3", "X", "EURUSD", "buy", "same_direction", "2024-01-02T10:00", "2024-01-02T12:00", 1, 1, 0.1, 1.0, 1.1, 0)])
        conn.commit()
        self.assertEqual([b.basket_id for b in cli.load_baskets(conn, "X")], ["X:10", "X:1", "X:2", "X:3"])
        with open(os.path.join(out, "sets", index["sets"][0]["sha12"] + ".set"), encoding="utf-8") as fh:
            set_text = fh.read()
        self.assertEqual(set_text, "EA_NAME=EA X v1.00\nLots=0.01\nLotMul=1.5\nPipStep=20\n")   # lossless
        for root_dir, _dirs, files in os.walk(out):
            for f in files:
                with open(os.path.join(root_dir, f), "rb") as fh:
                    data = fh.read()
                for marker in cli.PRIVATE_MARKERS:
                    self.assertNotIn(marker.encode(), data, f"{f} leaks {marker}")
        self.assertEqual(cli.main(["export", "--db", db, "--out", out, "--no-runs"]), 0)
        self.assertEqual(cli.main(["export", "--db", db, "--out", out, "--max-total-mb", "0.000001"]), 2)

    def test_tf_conflict_no_trades_and_no_report(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        db = os.path.join(d, "reg.db")
        raw = os.path.join(d, "raw")
        # TF_CONFLICT: TaskInfo code 11 means H1 but the report says M5
        self._source(raw, task_id="B1_T1", ti=taskinfo(TaskID="B1_T1", TestPeriod="11"))
        # NO_TRADES: a report without deal rows and a header that agrees (0 trades, 0.00 net)
        zero = {"3": "0", "30.10": "0.00", "50.00": "0.00", "-19.90": "0.00",
                "2 (66.67%)": "0 (0.00%)", "1 (33.33%)": "0 (0.00%)"}
        zero_rows = [[(zero.get(c, c), s) for c, s in row] for row in SUMMARY_ROWS]
        self._source(raw, task_id="B1_T2", rows=zero_rows, deals=[], ti=taskinfo(TaskID="B1_T2"))
        # NO_REPORT: TaskInfo only
        os.makedirs(raw, exist_ok=True)
        with open(os.path.join(raw, "B1_T3.json"), "w", encoding="utf-8") as fh:
            json.dump(taskinfo(TaskID="B1_T3", ReportStatus="1"), fh)
        self.assertEqual(cli.main(["ingest", "--db", db, "--source-dir", raw]), 0)
        conn = schema.connect(db)
        self.addCleanup(conn.close)
        st = {r["run_id"]: (r["ingest_status"], r["n_trades"], r["verdict"], r["retire_reason_tag"])
              for r in schema.fetch_dicts(conn, "SELECT run_id, ingest_status, n_trades, verdict, retire_reason_tag FROM bt_runs")}
        self.assertEqual(st["B1_T1"][0], "TF_CONFLICT")
        self.assertEqual(st["B1_T2"], ("NO_TRADES", 0, "RETIRED", "NO_TRADE"))
        self.assertEqual(st["B1_T3"][0], "NO_REPORT")
        # zero-trade reports count as reconciled (0 == 0); NO_REPORT rows are not checked
        self.assertEqual(cli.main(["verify", "--db", db]), 0)

    def test_big_run_is_split_into_parts_under_the_500kb_gate(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        db = os.path.join(d, "reg.db")
        raw = os.path.join(d, "raw")
        # 4,500 one-order trades, +0.50 each: ~130 bytes a row in compact form -> about 600 KB
        n = 4500
        deals = []
        base_min = iso_minutes("2024-01-01T00:00")
        for i in range(n):
            t0 = datetime.fromtimestamp((base_min + 2 * i) * 60, timezone.utc).strftime("%Y.%m.%d %H:%M")
            t1 = datetime.fromtimestamp((base_min + 2 * i + 1) * 60, timezone.utc).strftime("%Y.%m.%d %H:%M")
            deals.append((t0, "buy", str(i + 1), "0.10", 1.10000, 0.0, 0.0, "", ""))
            deals.append((t1, "t/p", str(i + 1), "0.10", 1.10005, 0.0, 1.10005, "0.50", f"{1000 + (i + 1) * 0.5:.2f}"))
        head_values = {"3": str(n), "30.10": f"{n * 0.5:.2f}", "50.00": f"{n * 0.5:.2f}", "-19.90": "0.00"}
        rows = [[(head_values.get(c, c), s) for c, s in row] for row in SUMMARY_ROWS]
        self._source(raw, task_id="BIG", rows=rows, deals=deals, ti=taskinfo(TaskID="BIG"))
        self.assertEqual(cli.main(["ingest", "--db", db, "--source-dir", raw]), 0)
        conn = schema.connect(db)
        self.addCleanup(conn.close)
        self.assertEqual(schema.fetch_dicts(conn, "SELECT ingest_status FROM bt_runs")[0]["ingest_status"], "OK")
        out = os.path.join(d, "out")
        self.assertEqual(cli.main(["export", "--db", db, "--out", out, "--source-dir", raw, "--runs", "BIG"]), 0)
        with open(os.path.join(out, "runs", "BIG.json"), encoding="utf-8") as fh:
            head = json.load(fh)
        self.assertGreaterEqual(len(head["trades_parts"]), 2)                 # too big for one file
        self.assertNotIn("trades", head)                                      # rows live in the parts
        seen = 0
        for name in head["trades_parts"]:
            path = os.path.join(out, name)
            self.assertLessEqual(os.path.getsize(path), cli.MAX_FILE_BYTES)   # the 500 KB gate holds
            with open(path, encoding="utf-8") as fh:
                seen += len(json.load(fh)["rows"])
        self.assertEqual(seen, n)



def _has_real_ref():
    try:
        r = subprocess.run(["git", "rev-parse", "--verify", "--quiet", REAL_REF], capture_output=True, cwd=".")
        return r.returncode == 0
    except OSError:
        return False


@unittest.skipUnless(_has_real_ref(), f"{REAL_REF} not fetched here")
class TestRealSamples(unittest.TestCase):
    """Gate #1 on nine real reports (3 Dragon Wave / 3 MKD / 3 Flash), read from the git ref."""

    @classmethod
    def setUpClass(cls):
        cls.jsons, cls.reports = cli.list_git_source(".", REAL_REF, REAL_SUBTREE)
        cls.blob = cli.GitBlobs(".", REAL_REF)

    @classmethod
    def tearDownClass(cls):
        cls.blob.close()

    def _pick(self, needle, n=3):
        stems = {cli._stem(j) for j in self.jsons}
        out = [p for p in self.reports if p.endswith(".htm.gz") and needle in p and cli._stem(p) in stems]
        self.assertGreaterEqual(len(out), n, f"need {n} real {needle} reports")
        return out[:n]

    def test_gate1_on_real_reports(self):
        checked = 0
        for needle in ("DW", "MKD", "Flash"):
            for rp in self._pick(needle):
                raw = self.blob.get(rp)
                parsed = parse_report(decompress_report(raw, rp))
                trades, flags = pair_trades(parsed, "x")
                recon = reconcile(trades, parsed)
                self.assertEqual(flags, [], rp)
                self.assertTrue(recon.trades_ok, rp)
                self.assertTrue(recon.net_ok, rp)
                self.assertIn(parsed.tf, TF_MINUTES, rp)
                checked += 1
        self.assertEqual(checked, 9)

    def test_set_round_trip_on_real_taskinfo(self):
        jp = next(p for p in self.jsons if "Flash" in p)
        ti = parse_taskinfo(self.blob.get(jp).decode("utf-8-sig"))
        text = normalize_set_text(ti["SetFileContent"])
        self.assertNotIn("\r", text)
        self.assertIn("=", text)
        params = parse_set_text(text)
        groups = classify_params(params)
        merged = {}
        for part in groups.values():
            merged.update(part)
        self.assertEqual(merged, params)


if __name__ == "__main__":
    unittest.main()


# --------------------------------------------------------------------------- #
class TestExportContractBT3(unittest.TestCase):
    """WP-BT3 static-layer contract: what the front end may rely on under ``docs/data/bt_registry/``."""

    def _db_with_run(self, d, verdict="ITERATE"):
        src = os.path.join(d, "raw")
        os.makedirs(src, exist_ok=True)
        ti = taskinfo(TaskID="B1_EURUSD_M5_EA_X_A_1")
        name = src + "/B1_EURUSD_M5_EA_X_A_1"
        with open(name + ".json", "w", encoding="utf-8") as fh:
            json.dump(ti, fh)
        with open(name + ".htm.gz", "wb") as fh:
            fh.write(gzip.compress(report_html(SUMMARY_ROWS, DEALS).encode("utf-8")))
        db = os.path.join(d, "reg.db")
        self.assertEqual(cli.main(["ingest", "--db", db, "--source-dir", src]), 0)
        conn = schema.connect(db)
        self.addCleanup(conn.close)
        if verdict:
            conn.execute("UPDATE bt_runs SET verdict=? WHERE run_id='B1_EURUSD_M5_EA_X_A_1'", (verdict,))
            conn.commit()
        hist = os.path.join(d, "hist")
        os.makedirs(hist, exist_ok=True)
        t0 = iso_minutes("2024-01-02T09:00") * 60
        ohlc = [(1.1, 1.1016, 1.0899, 1.1)] * (7 * 1440)
        write_hst(os.path.join(hist, "EURUSD1.hst"), "EURUSD", 1, 5, [(t0 + i * 60, *b) for i, b in enumerate(ohlc)])
        write_hst(os.path.join(hist, "EURUSD5.hst"), "EURUSD", 5, 5, [(t0 - 1440 * 60 + i * 300, *b) for i, b in enumerate(ohlc[:600])])
        return db, hist

    @staticmethod
    def _load(out, rel):
        with open(os.path.join(out, rel), encoding="utf-8") as fh:
            return json.load(fh)

    def test_index_sets_whatif_and_board_files(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        rid = "B1_EURUSD_M5_EA_X_A_1"
        db, hist = self._db_with_run(d, verdict="WATCHLIST_P1")
        self.assertEqual(cli.main(["indicators", "--db", db, "--history-dir", hist, "--filter", "B1", "--no-news"]), 0)
        self.assertEqual(cli.main(["whatif", "--db", db, "--history-dir", hist, "--run", rid]), 0)
        self.assertEqual(cli.main(["board", "--db", db, "--filter", "B1"]), 0)
        out = os.path.join(d, "out")
        charts = os.path.join(d, "charts")
        os.makedirs(os.path.join(charts, rid), exist_ok=True)
        with open(os.path.join(charts, rid, "manifest.json"), "w", encoding="utf-8") as fh:
            json.dump({"run_id": rid, "source_tf": 5, "chunks": 1, "n_baskets": 1, "baskets": {rid + ":1": 1}}, fh)
        self.assertEqual(cli.main(["export", "--db", db, "--out", out, "--source-dir", os.path.join(d, "raw"), "--charts-dir", charts]), 0)
        index = self._load(out, "index.json")
        meta = index["meta"]
        self.assertEqual(meta["sec_schema"], 1)
        self.assertEqual(sorted(meta["param_groups"]),
                         ["entry_params", "exit_risk_params", "grid_lot_params", "session_filter_params"])
        self.assertIn("MaxCorr", meta["param_groups"]["entry_params"])       # the calibrated table, not a front-end copy
        self.assertEqual(index["whatif_runs"], [rid])
        bf = index["board_files"]
        self.assertEqual((len(bf), bf[0]["group_key"], bf[0]["file"]), (1, "B1", "board/b1.json"))
        self.assertGreater(bf[0]["n_rows"], 0)
        self.assertEqual(index["batches"][0]["files"], ["batches/b1.json"])
        self.assertIn("dd_unrecovered", self._load(out, "batches/b1.json")["cols"])
        sha12 = index["sets"][0]["sha12"]
        self.assertEqual(index["sets"][0]["groups_file"], f"sets/{sha12}.json")
        groups = self._load(out, f"sets/{sha12}.json")["groups"]
        self.assertEqual(sorted(groups), ["entry_params", "exit_risk_params", "grid_lot_params", "other_params", "session_filter_params"])
        self.assertEqual(groups["grid_lot_params"]["LotMul"], "1.5")
        whatif = self._load(out, f"whatif/{rid}.json")
        self.assertEqual(whatif["cols"][0], "variant")
        vi = whatif["cols"].index("variant")
        variants = {row[vi] for row in whatif["rows"]}
        self.assertTrue({"base", "basket_sl", "account_sl", "cop", "col"} <= variants)
        self.assertIn("bars_cover", whatif["cols"])
        # AGY 2026-12-20 rework #6: no undefined rule params or empty CoP denominator in whatif/*.json
        for col in ("pct", "pre_order_count", "pre_order_lot", "wait_pips", "tp_pips", "sl_pips", "max_seq",
                    "sl_cap_pips", "n_copies", "n_total"):
            self.assertIn(col, whatif["cols"], col)
        for row in whatif["rows"]:
            if row[vi] == "cop":
                self.assertIsNotNone(row[whatif["cols"].index("n_trades")])
                self.assertIsNotNone(row[whatif["cols"].index("wait_pips")])
            if row[vi] == "account_sl":
                self.assertIsNotNone(row[whatif["cols"].index("pct")])
        self.assertEqual(index["chart_runs"], [rid])
        detail = self._load(out, f"runs/{rid}.json")
        self.assertTrue({"stc_k", "adx", "atr_points", "ccy_diff"} <= set(detail["trades"]["cols"]))
        self.assertGreater(sum(1 for row in detail["trades"]["rows"] if row[detail["trades"]["cols"].index("stc_k")] is not None), 0)
        board = self._load(out, "board/b1.json")
        self.assertIn("pf_base", board["cols"])
        self.assertIn("n_orders_dropped", board["cols"])
        si = board["cols"].index("scope")
        self.assertTrue({"L1", "L2", "COOLDOWN"} <= {row[si] for row in board["rows"]})

    def test_a_batch_that_outgrows_the_gate_is_split_into_parts(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        db, _hist = self._db_with_run(d, verdict=None)
        conn = schema.connect(db)
        self.addCleanup(conn.close)
        base = schema.fetch_dicts(conn, "SELECT * FROM bt_runs WHERE run_id='B1_EURUSD_M5_EA_X_A_1'")[0]
        for n in (2, 3):                                                   # two more runs in the same batch
            row = dict(base)
            row["run_id"] = f"B1_EURUSD_M5_EA_X_A_{n}"
            cols = [k for k in row if k != "run_id"]
            conn.execute(f"INSERT INTO bt_runs(run_id,{','.join(cols)}) VALUES({','.join('?' * (len(cols) + 1))})",
                         [row["run_id"]] + [row[k] for k in cols])
        conn.commit()
        out = os.path.join(d, "out")
        old = cli._BATCH_HEADROOM
        cli._BATCH_HEADROOM = cli.MAX_FILE_BYTES - 420                       # a batch budget that fits one run per part
        try:
            self.assertEqual(cli.main(["export", "--db", db, "--out", out, "--no-runs"]), 0)
        finally:
            cli._BATCH_HEADROOM = old
        files = sorted(os.listdir(os.path.join(out, "batches")))
        self.assertEqual(files, ["b1.json", "b1.p2.json", "b1.p3.json"])
        for f in files:
            self.assertLessEqual(os.path.getsize(os.path.join(out, "batches", f)), cli.MAX_FILE_BYTES)
        index = self._load(out, "index.json")
        self.assertEqual(index["batches"][0]["files"], [f"batches/{f}" for f in files])
        self.assertEqual(index["batches"][0]["file"], "batches/b1.json")
        self.assertEqual(index["batches"][0]["n_runs"], 3)
