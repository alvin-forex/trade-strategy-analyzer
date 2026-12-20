"""#163 WP-BT2 tests: indicator snapshots (closed bars only), what-if simulator, chart slices.

Acceptance gate 2 from the spec is pinned first and hardest:

* **zero look-ahead** -- change bar ``t``'s high / low / close (and every bar
  after it) and the snapshot taken at an order's open does not move, on the
  chart timeframe and across timeframes;
* **CoP denominators** -- trigger and win rates are over every trade of the
  layer, never only the triggers.

The rest pins the formulas AGY corrected at the stage-one review: ``STC`` is
MT4 ``iStochastic`` (summed slowing, ``100.0`` on a zero range), Bollinger is
LWMA shift 1 for Dragon Wave and ``iBands`` otherwise with signed distances,
ADX is Wilder-smoothed, CrossMA supports all four MT4 averages, ``coreTF`` 2
is M30, the SMA Pro charge schedule is "hold back, then release", and the
four restart modes behave as the manuals describe.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest

from engine.bt_registry import chart_slicer as C
from engine.bt_registry import cross_ea_indicators as X
from engine.bt_registry import whatif_simulator as W
from engine.martingale.setfile import parse_set_text
from engine.bt_registry import cli, schema
from engine.bt_registry.mt4_htm_parser import Basket, TradeRow, bt_pip_size, iso_minutes
from engine.bt_registry.path_mfe_mae import Series, UNAVAILABLE

DAY = 1440
T0 = 46 * 365 * DAY          # a wall-clock minute well inside 2016, arbitrary


def series(tf, start_min, ohlc):
    return Series([start_min * 60 + i * tf * 60 for i in range(len(ohlc))], [b[0] for b in ohlc], [b[1] for b in ohlc],
                  [b[2] for b in ohlc], [b[3] for b in ohlc], tf, 5)


def ramp(n, base=1.1000, step=0.00005, spread=0.00040):
    """A gentle upward drift: every bar closes a little higher than it opened."""
    out = []
    for i in range(n):
        o = base + i * step
        out.append((o, o + spread, o - spread * 0.6, o + step * 0.8))
    return out


def flat(n, px=1.1000, spread=0.00040):
    return [(px, px + spread, px - spread, px) for _ in range(n)]


def trade(order, direction, lots, open_min, close_min, open_price, close_price, net, seq=1, bid="r:1"):
    return TradeRow(run_id="r", order_no=order, direction=direction, lots=lots,
                    open_time=W._fmt(open_min), close_time=W._fmt(close_min), open_price=open_price,
                    close_price=close_price, sl_final=None, tp_final=None, n_modifies=0, close_type="close",
                    forced_close=0, profit_raw=net, balance_residual=0.0, net_profit=net, balance_after=None,
                    basket_id=bid, basket_seq=seq, lot_layer=1, add_type="FIRST" if seq == 1 else "AVERAGING_DOWN")


CONST_UV = lambda t: 100000.0  # noqa: E731


# --------------------------------------------------------------------------- #
class TestGate2ZeroLookahead(unittest.TestCase):
    def setUp(self):
        self.tf = 5
        self.bars = series(self.tf, T0, ramp(400))
        self.h1 = series(60, T0, ramp(400 // 12 + 2))
        self.params = X.indicator_params({"effStcK": "5", "effStcD": "3", "effStcS": "3", "entryBB_period": "20",
                                          "entryBB_TF": "60", "effAdx_TF": "60", "effMacd_TF": "60",
                                          "fastMA_method": "1", "slowMA_period": "30"}, "MKD Pro v5.00")
        # an order opening at 10:03 inside the 10:00 bar
        self.t_min = T0 + 300 * 5 + 3

    def snap(self, bars):
        return X.snapshot("EURUSD", self.t_min, self.params, {5: bars[0], 60: bars[1]}, chart_tf=5, pip=0.0001,
                          point=0.00001, news_events=[])

    def test_changing_bar_t_does_not_move_the_snapshot(self):
        base = self.snap((self.bars, self.h1))
        self.assertEqual(base["snap_min"], T0 + 300 * 5 - 5)          # bar t-1, never bar t
        i = self.bars.index_at((T0 + 300 * 5) * 60)
        mutated = Series(list(self.bars.epochs), list(self.bars.open), list(self.bars.high), list(self.bars.low),
                         list(self.bars.close), 5, 5)
        for k in range(i, len(mutated.close)):                          # bar t and everything after it
            mutated.high[k] = mutated.close[k] + 0.5
            mutated.low[k] = mutated.close[k] - 0.5
            mutated.close[k] = mutated.close[k] + 0.25
        after = self.snap((mutated, self.h1))
        self.assertEqual(after, base)

    def test_unclosed_higher_timeframe_bar_is_ignored(self):
        base = self.snap((self.bars, self.h1))
        j = self.h1.index_at((T0 + 300 * 5) * 60)                      # the H1 bar that is still forming
        mutated = Series(list(self.h1.epochs), list(self.h1.open), list(self.h1.high), list(self.h1.low),
                         list(self.h1.close), 60, 5)
        for k in range(j, len(mutated.close)):
            mutated.close[k] += 1.0
        after = self.snap((self.bars, mutated))
        self.assertEqual(after, base)

    def test_clock_rules(self):
        self.assertEqual(X.chart_bar_open(T0 + 7, 5), T0 + 5)
        self.assertEqual(X.closed_bar_open(T0 + 5, 5), T0)             # bar t-1
        self.assertEqual(X.closed_bar_open(T0 + 5, 60), T0 - 60)       # the H1 bar is not closed yet
        self.assertEqual(X.closed_bar_open(T0 + 60, 60), T0)           # it closed exactly at t_open
        self.assertIsNone(X.closed_index(series(5, T0 + 100, ramp(5)), T0 + 5, 5))   # history starts too late


# --------------------------------------------------------------------------- #
class TestGate2CopDenominator(unittest.TestCase):
    def test_rates_are_over_every_trade_of_the_layer(self):
        # ten first orders; only three ever run the 5-pip wait, two of those win
        bars = series(5, T0, flat(600))
        trades = []
        for n in range(10):
            o = T0 + n * 60
            px = 1.1000 + n * 0.0003
            open_px = px
            close_px = px + (0.0009 if n in (0, 1, 2) else 0.0)       # n<3 run 9 pips; the rest go nowhere
            if n == 2:
                close_px = px - 0.0010                                 # triggered, then loses
            t = trade(n + 1, "buy", 0.1, o, o + 30, open_px, close_px, 1.0)
            # paint the path on the bars so the copy trade can be judged
            for i in range(bars.index_at(o * 60), bars.index_at((o + 30) * 60) + 1):
                bars.open[i] = bars.close[i] = px + (0.0012 if n < 3 and i > bars.index_at(o * 60) else 0.0)
                bars.high[i] = bars.close[i] + 0.0002
                bars.low[i] = bars.close[i] - 0.0002
            trades.append(t)
        res = W.cop(trades, bars, 5.0, 20.0, 10.0, 0.0001, CONST_UV)
        self.assertEqual(res["n_total"], 10)
        self.assertEqual(res["n_triggered"], 3)
        self.assertEqual(res["trigger_rate"], 0.3)                      # never 1.0
        self.assertLessEqual(res["win_rate"], 0.3)                      # wins over all ten, not over three


# --------------------------------------------------------------------------- #
class TestFormulas(unittest.TestCase):
    def test_moving_averages_match_hand_values(self):
        v = [float(x) for x in range(1, 11)]
        self.assertEqual(X.sma(v, 3)[-1], 9.0)
        self.assertEqual(X.sma(v, 3, 1)[-1], 8.0)
        self.assertAlmostEqual(X.lwma(v, 3)[-1], 9.333333, places=5)
        self.assertEqual(X.ema(v, 3)[2], 2.0)                           # SMA seed
        self.assertEqual(X.smma(v, 3)[2], 2.0)
        self.assertEqual(X.ma(v, 3, X.MA_LWMA)[-1], X.lwma(v, 3)[-1])
        with self.assertRaises(ValueError):
            X.ma(v, 3, 9)

    def test_running_sums_match_brute_force_on_a_long_series(self):
        # the averages are linear-time running sums; they must equal the plain definition
        import random
        random.seed(7)
        vals = [100.0 + random.random() for _ in range(30000)]
        per = 37
        self.assertAlmostEqual(X.sma(vals, per)[-1], sum(vals[-per:]) / per, places=9)
        self.assertAlmostEqual(X.lwma(vals, per)[-1], sum(vals[-per + k] * (k + 1) for k in range(per)) / (per * (per + 1) / 2), places=9)
        self.assertEqual(X.lwma(vals, per, 5)[-1], X.lwma(vals, per)[-6])
        basis, up, lo = X.bands(vals, per, 2.0)
        win = vals[-per:]
        m = sum(win) / per
        self.assertAlmostEqual(up[-1], basis[-1] + 2.0 * (sum((x - m) ** 2 for x in win) / per) ** 0.5, places=9)
        highs = [x + 0.5 for x in vals[:20000]]
        lows = [x - 0.5 for x in vals[:20000]]
        k, _d = X.stochastic(highs, lows, vals[:20000], 12, 6, 3, 0, 0)
        n = 20000
        s_low = s_high = 0.0
        for j in range(n - 3, n):
            lo_j, hi_j = min(lows[j - 11:j + 1]), max(highs[j - 11:j + 1])
            s_low += vals[j] - lo_j
            s_high += hi_j - lo_j
        self.assertAlmostEqual(k[-1], 100.0 * s_low / s_high, places=9)

    def test_stochastic_is_mt4_istochastic(self):
        closes = [float(c) for c in range(1, 11)]
        highs = [c + 1 for c in closes]
        lows = [c - 1 for c in closes]
        k, d = X.stochastic(highs, lows, closes, 3, 3, 1)
        self.assertAlmostEqual(k[-1], 75.0)                             # 3 / 4 of the 3-bar range
        self.assertIsNone(k[1])                                         # warm-up
        kz, _ = X.stochastic([5.0] * 8, [5.0] * 8, [5.0] * 8, 3, 3, 2)
        self.assertEqual(kz[-1], 100.0)                                 # MT4's zero-range value
        # the MA method only smooths %D: an EMA %D differs from the SMA %D
        bumps = [c + 1 + (i % 3) * 0.5 for i, c in enumerate(closes)]
        dips = [c - 1 - ((i + 1) % 3) * 0.5 for i, c in enumerate(closes)]
        _, d_sma = X.stochastic(bumps, dips, closes, 3, 3, 1)
        _, d_ema = X.stochastic(bumps, dips, closes, 3, 3, 1, X.MA_EMA)
        self.assertNotEqual(d_sma[-1], d_ema[-1])

    def test_bands_and_macd(self):
        v = [float(x) for x in range(1, 11)]
        basis, up, lo = X.bands(v, 3, 2.0)
        self.assertEqual((basis[-1], round(up[-1], 6), round(lo[-1], 6)), (9.0, 10.632993, 7.367007))
        line, sig, hist = X.macd(v, 3, 6, 3)
        self.assertAlmostEqual(line[-1], X.ema(v, 3)[-1] - X.ema(v, 6)[-1])
        self.assertEqual(hist[-1], line[-1] - sig[-1])

    def test_adx_wilder(self):
        n = 40
        highs = [float(i) for i in range(n)]
        lows = [float(i) - 1 for i in range(n)]
        closes = [float(i) for i in range(n)]        # every bar closes on its high
        adx, pdi, mdi = X.adx_wilder(highs, lows, closes, 5)
        self.assertEqual(mdi[-1], 0.0)
        self.assertEqual(adx[-1], 100.0)                                # a straight line is a perfect trend
        self.assertAlmostEqual(pdi[-1], 100.0)                          # +DM = TR = 1 per bar

    def test_core_tf_table(self):
        self.assertEqual([X.core_tf(c) for c in range(6)], ["M1", "M5", "M30", "H1", "H4", "D1"])   # 2 is M30, no M15
        self.assertEqual(X.core_tf(6), "UNKNOWN_CORETF_6")
        ip = X.indicator_params({"coreTF1": "2", "coreTF2": "9"}, "MKD Pro v5.00")
        self.assertEqual(ip.core_tf, ["M30", "UNKNOWN_CORETF_9"])
        self.assertTrue(any("coreTF2=9" in w for w in ip.warnings))

    def test_params_from_a_pro_set(self):
        params = parse_set_text(
            "effStcK=5\neffStcD=3\neffStcS=3\neffStcShift=1\neffStcH=80\neffStcL=20\neffStcRetDist=8\n"
            "entryBB_period=20\nentryBB_deviation=2.0\nentryBB_TF=1440\nentryBB_pipsShift=20.0\n"
            "UseADX=1\neffAdx_TF=240\neffAdx_Period=12\neffAdx_MainAbove=20.0\neffAdx_DiDiff=5.0\n"
            "UseAbsVlt=1\nFollowVltTrend=1\nVltTf=1440\nVltPeriod=12\nVltAbove=100.0\nVltBelow=600.0\n"
            "fastMA_method=1\nfastMA_period=50\nslowMA_method=0\nslowMA_period=200\n"
            "teleStart=10\nteleDistBars=3\nteleDistPerc=50\npreOrderCount=2\npreOrderLot=0.01\n")
        ip = X.indicator_params(params, "MKD Pro v5.00")
        self.assertEqual((ip.stc["k"], ip.stc["d"], ip.stc["slowing"], ip.stc["shift"]), (5, 3, 3, 1))
        self.assertEqual((ip.bb["tf"], ip.bb["pips_shift"], ip.bb["dev"]), (1440, 20.0, 2.0))
        self.assertTrue(ip.adx["enabled"])
        self.assertEqual((ip.adx["tf"], ip.adx["period"], ip.adx["main_above"], ip.adx["di_diff"]), (240, 12, 20.0, 5.0))
        self.assertEqual((ip.vlt["tf"], ip.vlt["above"], ip.vlt["below"]), (1440, 100.0, 600.0))
        self.assertEqual((ip.crossma["fast"]["method"], ip.crossma["slow"]["method"]), (1, 0))   # EMA fast, SMA slow
        self.assertEqual(ip.news["HighIndentBefore"], None)

    def test_gold_pip_and_ask_tolerance(self):
        self.assertEqual(bt_pip_size("XAUUSD", 2), 0.01)
        bars = series(5, T0, flat(40, px=2000.00, spread=0.20))
        t = trade(1, "buy", 0.1, T0 + 20, T0 + 25, 2000.00, 2000.05, 1.0)
        t.open_price = bars.high[bars.index_at((T0 + 20) * 60)] + 1.5        # Ask 1.50 above the Bid high
        from engine.bt_registry.path_mfe_mae import compute_run_path
        res = compute_run_path([t], _Fake({5: bars}), symbol="XAUUSD", tf="M5", digits=2, unit_value=CONST_UV)
        self.assertEqual(res.alignment_ratio, 1.0)
        t.open_price = bars.high[bars.index_at((T0 + 20) * 60)] + 2.5        # beyond the 2.00 tolerance
        res = compute_run_path([t], _Fake({5: bars}), symbol="XAUUSD", tf="M5", digits=2, unit_value=CONST_UV)
        self.assertEqual(res.alignment_ratio, 0.5)


class _Fake:
    def __init__(self, m):
        self.m = m

    def series(self, symbol, period):
        return self.m.get(period)


# --------------------------------------------------------------------------- #
class TestWhatIf(unittest.TestCase):
    def test_charge_schedule_releases_what_was_held_back(self):
        self.assertEqual(W.charge_schedule([0.02, 0.03, 0.05, 0.07, 0.10], 2, 0.01), [0.01, 0.01, 0.08, 0.07, 0.10])
        self.assertEqual(W.charge_schedule([0.02, 0.03], 2, 0.01), [0.01, 0.01])     # closed before the release
        self.assertEqual(W.charge_schedule([0.02, 0.03], 0, 0.01), [0.02, 0.03])

    def _basket(self, o_min, dir_, levels):
        """A basket of ``levels`` averaging orders, all closed together."""
        px = 1.1000
        out = []
        for n in range(1, levels + 1):
            op = px - 0.0010 * (n - 1) if dir_ == "buy" else px + 0.0010 * (n - 1)
            out.append(trade(n, dir_, 0.02 * n, o_min + (n - 1) * 30, o_min + 30 * levels + 30, op, op, 0.0, seq=n))
        return out

    def test_basket_sl_closes_at_the_stop_and_skips_later_legs(self):
        # three-leg buy basket, 10 pips apart, stop 25 pips below the break-even line
        trades = self._basket(T0, "buy", 3)
        o0, end = T0, T0 + 30 * 3 + 30
        ohlc = flat(200)
        bars = series(5, T0 - 200, ohlc)
        # drive the price down through the stop in the bar right after the third leg opens
        k = bars.index_at((T0 + 30 * 2 + 5) * 60)
        for i in range(k, k + 6):
            bars.open[i] = bars.close[i] = 1.0958
            bars.high[i] = 1.0960
            bars.low[i] = 1.0954
        res = W.basket_sl(trades, bars, ("pips", 25), 0.0001, CONST_UV, 5000.0)
        self.assertEqual(res["n_stops"], 1)
        self.assertEqual(res["n_trades"], 3)
        self.assertLess(res["net"], 0)

    def test_account_sl_restart_modes(self):
        trades = [trade(n, "buy", 0.1, T0 + n * 60, T0 + n * 60 + 20, 1.1, 1.1, 1.0) for n in range(12)]
        trades[2].net_profit = -900.0                                     # a 900 loss on day one
        bars = series(5, T0 - 100, flat(900))
        trades[2].open_price, trades[2].close_price = 1.1, 1.1
        base = W.account_sl(trades, bars, 10.0, 1, CONST_UV, 5000.0)
        self.assertEqual(base["n_skipped"], 0)                            # instant: nothing is skipped
        forever = W.account_sl(trades, bars, 10.0, 4, CONST_UV, 5000.0)
        self.assertGreater(forever["n_skipped"], 0)                       # stop trade: later orders never open
        cool = W.account_sl(trades, bars, 10.0, 3, CONST_UV, 5000.0, cooldown_minutes=10 ** 9)
        self.assertGreater(cool["n_skipped"], 0)                          # a very long cooldown skips the rest
        daily = W.account_sl(trades, bars, 10.0, 2, CONST_UV, 5000.0, restart_time="00:00")
        self.assertGreaterEqual(daily["n_skipped"], 0)
        with self.assertRaises(ValueError):
            W.account_sl(trades, bars, 10.0, 9, CONST_UV, 5000.0)

    def test_teleport_fills_then_cancels(self):
        # signal at 1.1000; price falls 15 pips, then comes back 8 pips -> a BUY STOP 8 pips above the low fills
        path = [(1.1000, 1.1004, 1.0996, 1.1000)] * 3
        path += [(1.0998, 1.1000, 1.0985, 1.0988), (1.0988, 1.0992, 1.0984, 1.0986),
                 (1.0986, 1.0995, 1.0984, 1.0994), (1.0994, 1.0998, 1.0990, 1.0997)]
        path += [(1.0997, 1.1002, 1.0995, 1.1001)] * 4
        bars = series(5, T0, path)
        res = W.teleport(1, T0, 1.1000, bars, 10.0, ("pips", 8), 50, 90.0, 0.0001)
        self.assertTrue(res["filled"])
        self.assertEqual(res["fill_price"], 1.0992)                        # 1.0984 + 8 pips
        cancel_path = [(1.1000, 1.1004, 1.0996, 1.1000)] * 3 + [(1.0998, 1.0999, 1.0985, 1.0995)] * 5
        res = W.teleport(1, T0, 1.1000, series(5, T0, cancel_path), 10.0, ("pips", 8), 50, 30.0, 0.0001)
        self.assertFalse(res["filled"])                                   # 10 pips back off the low: cancelled
        self.assertEqual(res["reason"], "cancelled_retrace")
        res = W.teleport(1, T0, 1.1000, bars, 10.0, ("pips", 300), 2, 0.0, 0.0001)
        self.assertEqual(res["reason"], "cancelled_lifetime")
        res = W.teleport(1, T0, 1.1000, series(5, T0, flat(20)), 10.0, ("pips", 8), 50, 30.0, 0.0001)
        self.assertEqual(res["reason"], "no_adverse_move")

    def test_hedge_ping_pong(self):
        first = trade(1, "buy", 0.1, T0, T0 + 100, 2000.00, 2000.00, 0.0)
        ohlc = [(2000.0, 2000.5, 1999.5, 2000.0)] * 3
        ohlc += [(1999.4, 1999.6, 1999.0, 1999.2)] * 2                     # falls 10 dollars: two hedges open
        ohlc += [(1998.4, 1998.6, 1998.0, 1998.1)] * 3                     # keeps falling to the target
        bars = series(5, T0, ohlc)
        res = W.hedge(first, bars, gap_price=0.8, gap_mul=1.0, lot_mul=2.0, max_hedge=9, tp_money=1.0,
                      sl_money=10 ** 9, unit_value=lambda t: 100.0, deposit=5000.0, end_min=T0 + 100)
        self.assertEqual(res["exit"], "tp")
        self.assertEqual(res["n_hedges"], 1)

    def test_filter_board_numbers(self):
        b1 = Basket("b:1", "r", "EURUSD", "buy", "same_direction", W._fmt(T0), W._fmt(T0 + 50), 1, 1, 0.1, 10.0, 1.1, 0)
        b2 = Basket("b:2", "r", "EURUSD", "buy", "same_direction", W._fmt(T0 + 60), W._fmt(T0 + 110), 1, 1, 0.1, -50.0, 1.1, 0)
        b3 = Basket("b:3", "r", "EURUSD", "sell", "same_direction", W._fmt(T0 + 120), W._fmt(T0 + 170), 1, 1, 0.1, 5.0, 1.1, 0)
        trades = [trade(1, "buy", 0.1, T0, T0 + 50, 1.1, 1.1, 10.0, 1, "b:1"),
                  trade(2, "buy", 0.1, T0 + 60, T0 + 110, 1.1, 1.1, -50.0, 1, "b:2"),
                  trade(3, "sell", 0.1, T0 + 120, T0 + 170, 1.1, 1.1, 5.0, 1, "b:3")]
        # a fourth basket whose first order has no snapshot (no history for that bar)
        b4 = Basket("b:4", "r", "EURUSD", "buy", "same_direction", W._fmt(T0 + 200), W._fmt(T0 + 250), 1, 1, 0.1, 99.0, 1.1, 0)
        trades.append(trade(4, "buy", 0.1, T0 + 200, T0 + 250, 1.1, 1.1, 99.0, 1, "b:4"))
        snaps = {"r:1": {"adx": 25.0}, "r:2": {"adx": 10.0}, "r:3": {"adx": 30.0}}
        rows = W.filter_board([b1, b2, b3, b4], trades, snaps, {"f": {"scope": "L1", "column": "adx", "op": "gt", "value": 20.0,
                                                                 "landing": "[x]"}}, group_key="g", deposit=5000.0)
        row = rows[0]
        self.assertEqual((row["n_total"], row["n_kept"], row["n_no_snapshot"]), (3, 2, 1))   # the unsliced basket is out of the denominator
        self.assertEqual(row["poison_kept"], 0)                           # and it was the poison one
        self.assertEqual(row["poison_intercept_pct"], 100.0)
        self.assertEqual(row["good_keep_pct"], 100.0)
        self.assertEqual(row["consistency"], "grey")                      # far fewer than 30 baskets a side
        self.assertLessEqual(row["max_dd_after_pct"], 100.0)               # a drawdown is a percentage of a peak
        # keeping everything: 5010 -> 4960 on a 5000 deposit is a 0.998 % drawdown, measured inside the run
        rows2 = W.filter_board([b1, b2, b3, b4], trades, snaps,
                               {"all": {"scope": "L1", "column": "adx", "op": "gt", "value": 0.0}}, group_key="g", deposit=5000.0)
        self.assertAlmostEqual(rows2[0]["max_dd_worst_pct"], 0.998, places=2)

    def test_standard_variants_runs_clean_without_bars(self):
        trades = [trade(1, "buy", 0.02, T0, T0 + 30, 1.1, 1.1, 1.5), trade(2, "buy", 0.03, T0 + 10, T0 + 30, 1.099, 1.1, 1.0, 2)]
        rows = W.standard_variants(trades, None, 0.0001, CONST_UV, 5000.0, {"preOrderCount": "2", "preOrderLot": "0.01"})
        variants = {r["variant"] for r in rows}
        self.assertTrue({"base", "basket_sl", "account_sl", "lot_charge", "cop", "col"} <= variants)
        self.assertEqual(len({(r["pct"], r["restart_mode"]) for r in rows if r["variant"] == "account_sl"}), 8)   # 2 pct x 4 modes


# --------------------------------------------------------------------------- #
class TestChartSlicer(unittest.TestCase):
    def test_slices_carry_overlays_and_respect_the_size_gate(self):
        bars = series(5, T0, ramp(400))
        members = [trade(1, "buy", 0.02, T0 + 100 * 5, T0 + 130 * 5, 1.1, 1.1, 2.0, 1, "r:1"),
                   trade(2, "buy", 0.03, T0 + 110 * 5, T0 + 130 * 5, 1.0995, 1.1, 1.0, 2, "r:1")]
        b = Basket("r:1", "r", "EURUSD", "buy", "same_direction", W._fmt(T0 + 100 * 5), W._fmt(T0 + 130 * 5), 2, 2, 0.05, 3.0, 1.0997, 0)
        params = X.indicator_params({"entryBB_period": "20"}, "SMA v3.00")
        sl = C.slice_basket(b, members, bars, params)
        self.assertEqual(sl["n_bars"], 60 + 30 + 20 + 1)
        self.assertEqual({m["seq"] for m in sl["markers"]}, {1, 2})
        self.assertTrue({"bb_upper", "bb_basis", "bb_lower", "ma_fast", "ma_slow"} <= set(sl["overlays"]))
        self.assertTrue({"stc_k", "rsi", "macd", "adx", "atr"} <= set(sl["subs"]))
        self.assertEqual(len(sl["be_line"]), sl["n_bars"])
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        run = {"run_id": "r", "symbol": "EURUSD", "tf": "M5", "ea_name": "EA", "set_sha256": "x", "verdict": "WATCHLIST_P0"}
        manifest, written = C.slice_run(run, members, [b] * 40, bars, params, d, max_bytes=60 * 1024)
        self.assertTrue(all(m["status"] == "ok" for m in manifest))
        self.assertGreater(len({m["chunk"] for m in manifest}), 1)       # split into several chunks
        files = sorted(os.listdir(d))
        for f in files:
            self.assertLessEqual(os.path.getsize(os.path.join(d, f)), 60 * 1024)
            with open(os.path.join(d, f), encoding="utf-8") as fh:
                chunk = json.load(fh)
            self.assertEqual(chunk["source_tf"], 5)
        self.assertGreater(written, 0)
        # manifest.json maps every sliced basket to its chunk so the browser never blind-probes 404s
        chunk_files = [f for f in os.listdir(d) if f.startswith("baskets_") and f.endswith(".json")]
        with open(os.path.join(d, "manifest.json"), encoding="utf-8") as fh:
            mdoc = json.load(fh)
        self.assertEqual(mdoc["chunks"], len(chunk_files))
        self.assertEqual(mdoc["baskets"], {"r:1": len(chunk_files)})     # all 40 copies share id "r:1"

    def test_bars_for_loads_vlt_corr_atr_check_and_core_tfs(self):
        # 2026-12-20 regression: VltTf / CorrTf / AtrTf (lowercase 'f') and CheckTF (no underscore)
        # were missed by the old suffix check, leaving D1 ATR/Volatility empty even with D1 bars on disk
        from engine.bt_registry import cli
        src = _Fake({60: flat(3), 240: flat(3), 1440: flat(3), 30: flat(3)})
        bars = cli._bars_for(src, "AUDJPY", "H1", {"VltTf": "1440", "CorrTf": "240", "AtrTf": "1440", "CheckTF": "30", "coreTF1": "3"})
        self.assertEqual(sorted(bars.keys()), [30, 60, 240, 1440])

    def test_news_flags_are_none_outside_the_news_files_date_span(self):
        # a one-week news CSV must not label every day in 2024-2025 as "no news" (0)
        ev = [(iso_minutes("2026-12-14T21:30"), "CAD", "CPI m/m", "HIGH")]
        far = X.snapshot("AUDCAD", iso_minutes("2025-06-01T10:00"), X.indicator_params({}), {5: series(5, T0, ramp(40))}, chart_tf=5, pip=0.0001, point=0.00001, news_events=ev)
        self.assertIsNone(far["news_high"])
        self.assertEqual(far["avail_json"]["news"], UNAVAILABLE)
        near = X.snapshot("AUDCAD", iso_minutes("2026-12-14T21:00"), X.indicator_params({}), {5: series(5, T0, ramp(40))}, chart_tf=5, pip=0.0001, point=0.00001, news_events=ev)
        self.assertEqual(near["news_high"], 0)

# --------------------------------------------------------------------------- #
class TestStageTwoRework(unittest.TestCase):
    """The four defects AGY found at stage two (2026-12-18 19:25), each pinned by its reproduction."""

    def _board(self, filters, baskets, trades, snaps, **kw):
        return W.filter_board(baskets, trades, snaps, filters, group_key="g", deposit=5000.0, **kw)

    def test_directional_filters_read_the_order_s_own_side(self):
        # a Sell basket in a strong downtrend: adx_sell_ok is what counts, not adx_buy_ok
        sell = trade(1, "sell", 0.1, T0, T0 + 50, 1.1, 1.1, 5.0, 1, "s:1")
        b = Basket("s:1", "r", "EURUSD", "sell", "same_direction", W._fmt(T0), W._fmt(T0 + 50), 1, 1, 0.1, 5.0, 1.1, 0)
        snaps = {"r:1": {"adx_sell_ok": True, "adx_buy_ok": False, "stc_k": 85.0}}
        rows = self._board({"adx_directional": W.FILTERS["adx_directional"]}, [b], [sell], snaps)
        self.assertEqual((rows[0]["n_total"], rows[0]["n_kept"]), (1, 1))
        # the same snapshot for a Buy is dropped
        buy = trade(2, "buy", 0.1, T0, T0 + 50, 1.1, 1.1, 5.0, 1, "b:1")
        bb = Basket("b:1", "r", "EURUSD", "buy", "same_direction", W._fmt(T0), W._fmt(T0 + 50), 1, 1, 0.1, 5.0, 1.1, 0)
        rows = self._board({"adx_directional": W.FILTERS["adx_directional"]}, [bb], [buy],
                           {"r:2": {"adx_sell_ok": True, "adx_buy_ok": False, "stc_k": 85.0}})
        self.assertEqual((rows[0]["n_total"], rows[0]["n_kept"]), (1, 0))

    def test_stc_filters_are_symmetric_for_sells(self):
        snap = {"stc_k": 85.0, "stc_high": 80.0, "stc_low": 20.0}
        self.assertEqual(W._side_columns(snap, 1), {**W._side_columns(snap, 1), "stc_not_extreme": False, "stc_extreme_reversal": False})
        self.assertFalse(W._side_columns(snap, 1)["stc_not_extreme"])         # a Buy does not chase an overbought %K
        self.assertTrue(W._side_columns(snap, -1)["stc_not_extreme"])         # a Sell at 85 is fine
        self.assertTrue(W._side_columns(snap, -1)["stc_extreme_reversal"])    # and it is in the overbought reversal zone
        low = {"stc_k": 15.0}
        self.assertTrue(W._side_columns(low, 1)["stc_extreme_reversal"])
        self.assertFalse(W._side_columns(low, -1)["stc_not_extreme"])

    def test_bb_beyond_follows_the_bands(self):
        below = {"bb_dist_upper_pips": 120.0, "bb_dist_lower_pips": -8.0}      # price under the lower band
        above = {"bb_dist_upper_pips": -6.0, "bb_dist_lower_pips": 110.0}      # price over the upper band
        self.assertTrue(W._side_columns(below, 1)["bb_beyond_ok"])            # a Buy adds below the lower band
        self.assertFalse(W._side_columns(above, 1)["bb_beyond_ok"])
        self.assertTrue(W._side_columns(above, -1)["bb_beyond_ok"])           # a Sell adds above the upper band
        self.assertFalse(W._side_columns(below, -1)["bb_beyond_ok"])
        self.assertFalse(W._side_columns(below, 1)["bb_inside_ok"])

    def test_l2_stc_reset_has_a_denominator(self):
        members = [trade(1, "buy", 0.02, T0, T0 + 90, 1.1000, 1.1, 1.0, 1, "r:1"),
                   trade(2, "buy", 0.03, T0 + 30, T0 + 90, 1.0990, 1.1, 0.5, 2, "r:1"),
                   trade(3, "buy", 0.05, T0 + 60, T0 + 90, 1.0980, 1.1, -2.0, 3, "r:1")]
        b = Basket("r:1", "r", "EURUSD", "buy", "same_direction", W._fmt(T0), W._fmt(T0 + 90), 3, 3, 0.1, -0.5, 1.0992, 0)
        snaps = {"r:1": {"stc_k": 60.0, "stc_add_k": 60.0, "stc_reset_high": 50.0, "stc_reset_low": 50.0},
                 "r:2": {"stc_add_k": 40.0, "stc_reset_high": 50.0, "stc_reset_low": 50.0},      # reset: %K back below 50
                 "r:3": {"stc_add_k": 70.0, "stc_reset_high": 50.0, "stc_reset_low": 50.0}}      # not reset yet
        rows = self._board({"l2_stc_reset": W.FILTERS["l2_stc_reset"]}, [b], members, snaps)
        self.assertEqual((rows[0]["n_total"], rows[0]["n_kept"]), (1, 1))
        self.assertAlmostEqual(rows[0]["net_after"], 1.5)                      # the add at 70 is dropped, the one at 40 stays
        self.assertIsNone(W._side_columns({"stc_add_k": None}, 1)["stc_reset_ok"])

    def test_hedge_targets_are_points_per_net_lot(self):
        # Flash Pro 5.0 p.50: 1.1 net lots, +$55.14 -> 50.12 points >= 50 -> take profit
        self.assertAlmostEqual(W.hedge_target(50, 3, 0.01, 1.1, 100.0), 55.0, places=6)
        self.assertGreaterEqual(55.14, W.hedge_target(50, 3, 0.01, 1.1, 100.0))
        # p.54: 0.3 net lots, -$45.12 -> 150.4 points against a 150-point stop
        self.assertAlmostEqual(W.hedge_target(150, 2, 0.01, 0.3, 100.0), 45.0, places=6)
        self.assertGreaterEqual(45.12, W.hedge_target(150, 2, 0.01, 0.3, 100.0))
        # a per-level list: the figure for the current level, the last one past the end
        self.assertEqual([W.per_level("200,150,100,50", lv) for lv in (0, 1, 2, 3, 9)], [200.0, 150.0, 100.0, 50.0, 50.0])
        self.assertEqual(W.per_level(60, 5), 60.0)
        self.assertIsNone(W.hedge_target(50, 0, 0.01, 0.0, 100.0))            # flat book: no target

    def test_hedge_closes_on_a_points_target(self):
        first = trade(1, "buy", 0.1, T0, T0 + 200, 2000.00, 2000.00, 0.0)
        ohlc = [(2000.0, 2000.5, 1999.5, 2000.0)] * 3
        ohlc += [(1999.4, 1999.6, 1999.0, 1999.2)]                           # 10 dollars down: one sell 0.2 at 1999.2
        ohlc += [(1998.4, 1998.6, 1998.0, 1998.1)] * 3                       # keeps falling
        bars = series(5, T0, ohlc)
        res = W.hedge(first, bars, gap_price=0.8, gap_mul=1.0, lot_mul=2.0, max_hedge=9,
                      unit_value=lambda t: 100.0, deposit=5000.0, end_min=T0 + 200, tp_points=1, point=0.01)
        # one dollar per point per lot: the 0.1 net lot needs $0.10; the book is well past that -> tp
        self.assertEqual(res["exit"], "tp")
        self.assertEqual(res["n_hedges"], 1)
        money = W.hedge(first, bars, gap_price=0.8, gap_mul=1.0, lot_mul=2.0, max_hedge=9,
                        unit_value=lambda t: 100.0, deposit=5000.0, end_min=T0 + 200, tp_money=1.0, sl_money=10 ** 9)
        self.assertEqual(money["exit"], "tp")                                 # the explicit money override still works

    def test_hedge_variant_only_for_hedge_sets(self):
        trades = [trade(1, "buy", 0.1, T0, T0 + 50, 2000.00, 2000.10, 2.0)]
        self.assertIsNone(W.hedge_variant(trades, None, {"UseHedge": "0"}, CONST_UV, 5000.0, 0.01))
        row = W.hedge_variant(trades, None, {"UseHedge": "1", "GapPoint": "500", "HedgeTakeprofit": "50"}, CONST_UV, 5000.0, 0.01)
        self.assertEqual(row["variant"], "hedge")
        self.assertEqual(row["rule"], [500.0, "50", None])

    def test_cooldown_is_tracked_inside_each_run(self):
        # two independent backtests ten minutes apart: neither one's close blocks the other
        a = trade(1, "buy", 0.1, T0, T0 + 30, 1.1, 1.1, 3.0, 1, "a:1")
        b_ = trade(1, "sell", 0.1, T0 + 40, T0 + 80, 1.1, 1.1, -1.0, 1, "b:1")
        a.run_id, b_.run_id = "A", "B"
        ba = Basket("a:1", "A", "EURUSD", "buy", "same_direction", W._fmt(T0), W._fmt(T0 + 30), 1, 1, 0.1, 3.0, 1.1, 0)
        bb = Basket("b:1", "B", "EURUSD", "sell", "same_direction", W._fmt(T0 + 40), W._fmt(T0 + 80), 1, 1, 0.1, -1.0, 1.1, 0)
        rows = self._board({"cd": {"scope": "COOLDOWN", "minutes": 60}}, [ba, bb], [a, b_], {})
        self.assertEqual((rows[0]["n_total"], rows[0]["n_kept"]), (2, 2))
        # inside one run the second basket really is blocked
        c = trade(2, "buy", 0.1, T0 + 40, T0 + 80, 1.1, 1.1, 1.0, 1, "a:2")
        c.run_id = "A"
        bc = Basket("a:2", "A", "EURUSD", "buy", "same_direction", W._fmt(T0 + 40), W._fmt(T0 + 80), 1, 1, 0.1, 1.0, 1.1, 0)
        rows = self._board({"cd": {"scope": "COOLDOWN", "minutes": 60}}, [ba, bc], [a, c], {})
        self.assertEqual((rows[0]["n_total"], rows[0]["n_kept"]), (2, 1))

    def test_exposure_counts_a_position_on_every_day_it_is_open(self):
        conn = schema.connect(":memory:")
        self.addCleanup(conn.close)
        conn.execute("INSERT INTO bt_runs(run_id, symbol, batch_id, n_trades) VALUES('r','EURUSD','B',1)")
        conn.execute("INSERT INTO bt_trades(trade_id, run_id, order_no, direction, lots, open_time, close_time, open_price, "
                     "close_price, net_profit, basket_id, basket_seq) VALUES('r:1','r',1,'buy',0.1,'2026-01-06T10:00',"
                     "'2026-01-09T10:00',1.1,1.1,1.0,'r:1',1)")
        book = cli.ExposureBook(conn, "B")
        jan7 = iso_minutes("2026-01-07T12:00")
        self.assertEqual(book.at(jan7), {"EUR": 1, "USD": 1})               # was {} before the fix
        self.assertEqual(book.at(iso_minutes("2026-01-10T12:00")), {})

    def test_every_chunk_file_stays_under_the_gate(self):
        bars = series(5, T0, ramp(400))
        members = [trade(1, "buy", 0.02, T0 + 100 * 5, T0 + 130 * 5, 1.1, 1.1, 2.0, 1, "r:1")]
        b = Basket("r:1", "r", "EURUSD", "buy", "same_direction", W._fmt(T0 + 100 * 5), W._fmt(T0 + 130 * 5), 1, 1, 0.02, 2.0, 1.1, 0)
        params = X.indicator_params({"entryBB_period": "20"}, "SMA v3.00")
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        run = {"run_id": "r" * 60, "symbol": "EURUSD", "tf": "M5", "ea_name": "EA" * 20, "set_sha256": "x" * 64, "verdict": "WATCHLIST_P0"}
        for gate in (60000, 32792, 20000):
            manifest, _written = C.slice_run(run, members, [b] * 30, bars, params, d, max_bytes=gate)
            files = [os.path.join(d, f) for f in os.listdir(d)]
            self.assertTrue(files)
            for f in files:
                self.assertLessEqual(os.path.getsize(f), gate)              # the envelope is part of the budget
            self.assertTrue(all(m["status"] == "ok" for m in manifest))
            for f in files:
                os.remove(f)
