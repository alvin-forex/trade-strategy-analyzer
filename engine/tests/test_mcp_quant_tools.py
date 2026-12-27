"""Unit tests for the 6 new quantitative MCP tools in engine.bt_registry.mcp_tools
and the upgraded 10-tool tsa-quant-mcp server.
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

from engine.bt_registry import mcp_tools, schema

HAVE_MCP = importlib.util.find_spec("mcp") is not None


def _seed_registry(db_path: str) -> None:
    conn = schema.connect(db_path)
    try:
        schema.upsert(
            conn,
            "set_versions",
            [
                {
                    "set_sha256": "sha_s10",
                    "set_name": "M30_D2_S10_XAU_R2_T5_Fusion",
                    "ea_family": "S10 Pro",
                    "ea_name": "S10 Pro v5.00",
                    "raw_set_text": "EA_NAME=S10 Pro v5.00\n",
                },
                {
                    "set_sha256": "sha_mkd",
                    "set_name": "M5_D2_MKD_H1_Strict",
                    "ea_family": "MKD",
                    "ea_name": "MKD v3.00",
                    "raw_set_text": "EA_NAME=MKD v3.00\n",
                },
            ],
        )
        schema.upsert(
            conn,
            "bt_runs",
            [
                {
                    "run_id": "run_xau_elite",
                    "batch_id": "20261227_DAY2",
                    "campaign_id": "Day2",
                    "set_sha256": "sha_s10",
                    "ea_name": "S10 Pro v5.00",
                    "symbol": "XAUUSD",
                    "tf": "M30",
                    "deposit": 5000.0,
                    "report_status": 0,
                    "n_trades": 4,
                    "n_baskets": 2,
                    "pip_size": 0.1,
                    "point_size": 0.01,
                    "unit_value_per_lot": 100.0,
                    "net_profit": 2280.64,
                    "net_ex_top3": 1800.0,
                    "profit_factor": 4.93,
                    "max_dd_money": 391.0,
                    "max_dd_pct": 7.82,
                    "win_pct": 75.0,
                    "verdict": "GO",
                    "path_precision": "M1",
                    "mfe_mae_source": "y_hst_M1",
                },
                {
                    "run_id": "run_mkd_high_dd",
                    "batch_id": "20261225_DAY1",
                    "campaign_id": "Day1",
                    "set_sha256": "sha_mkd",
                    "ea_name": "MKD v3.00",
                    "symbol": "GBPUSD",
                    "tf": "M5",
                    "deposit": 5000.0,
                    "report_status": 0,
                    "n_trades": 2,
                    "n_baskets": 1,
                    "pip_size": 0.0001,
                    "point_size": 0.00001,
                    "unit_value_per_lot": 100000.0,
                    "net_profit": -439.79,
                    "net_ex_top3": -1116.18,
                    "profit_factor": 0.87,
                    "max_dd_money": 2016.0,
                    "max_dd_pct": 40.32,
                    "win_pct": 62.0,
                    "verdict": "KILL",
                    "path_precision": "M1",
                    "mfe_mae_source": "y_hst_M1",
                },
            ],
        )
        schema.upsert(
            conn,
            "bt_baskets",
            [
                {
                    "basket_id": "b1",
                    "run_id": "run_xau_elite",
                    "symbol": "XAUUSD",
                    "direction": "buy",
                    "open_time": "2025-05-01T10:00",
                    "close_time": "2025-05-01T14:00",
                    "n_orders": 2,
                    "max_layer": 2,
                    "total_lots": 0.08,
                    "net_profit": 1646.0,
                    "basket_mae_money": -300.54,
                    "basket_mae_pips": -85.0,
                },
                {
                    "basket_id": "b2",
                    "run_id": "run_xau_elite",
                    "symbol": "XAUUSD",
                    "direction": "buy",
                    "open_time": "2026-03-10T10:00",
                    "close_time": "2026-03-10T14:00",
                    "n_orders": 1,
                    "max_layer": 1,
                    "total_lots": 0.04,
                    "net_profit": 634.64,
                    "basket_mae_money": -69.24,
                    "basket_mae_pips": -22.0,
                },
            ],
        )
        schema.upsert(
            conn,
            "bt_trades",
            [
                {
                    "trade_id": "run_xau_elite:1",
                    "run_id": "run_xau_elite",
                    "basket_id": "b1",
                    "order_no": 1,
                    "direction": "buy",
                    "lots": 0.04,
                    "open_time": "2025-05-01T10:00",
                    "close_time": "2025-05-01T14:00",
                    "open_price": 3200.0,
                    "close_price": 3250.0,
                    "net_profit": 1000.0,
                    "mfe_pips": 550.0,
                    "mae_pips": -120.0,
                    "basket_seq": 1,
                    "lot_layer": 1,
                    "add_type": "FIRST",
                    "split_tag": "IS",
                },
                {
                    "trade_id": "run_xau_elite:2",
                    "run_id": "run_xau_elite",
                    "basket_id": "b1",
                    "order_no": 2,
                    "direction": "buy",
                    "lots": 0.04,
                    "open_time": "2025-05-01T11:00",
                    "close_time": "2025-05-01T14:00",
                    "open_price": 3190.0,
                    "close_price": 3250.0,
                    "net_profit": 646.0,
                    "mfe_pips": 600.0,
                    "mae_pips": -80.0,
                    "basket_seq": 2,
                    "lot_layer": 2,
                    "add_type": "AVERAGING_DOWN",
                    "split_tag": "IS",
                },
                {
                    "trade_id": "run_xau_elite:3",
                    "run_id": "run_xau_elite",
                    "basket_id": "b2",
                    "order_no": 3,
                    "direction": "buy",
                    "lots": 0.04,
                    "open_time": "2026-03-10T10:00",
                    "close_time": "2026-03-10T14:00",
                    "open_price": 3400.0,
                    "close_price": 3440.0,
                    "net_profit": 634.64,
                    "mfe_pips": 420.0,
                    "mae_pips": -50.0,
                    "basket_seq": 1,
                    "lot_layer": 1,
                    "add_type": "FIRST",
                    "split_tag": "OOS",
                },
            ],
        )
        schema.upsert(
            conn,
            "bt_filter_board",
            [
                {
                    "scope": "L1",
                    "filter_id": "macd_h4_dist5",
                    "group_key": "MKD_M5",
                    "split_tag": "FULL",
                    "n_total": 100,
                    "n_kept": 70,
                    "poison_total": 20,
                    "poison_intercept_pct": 65.0,
                    "good_keep_pct": 85.0,
                    "pf_base": 1.4,
                    "pf_after": 3.6,
                    "net_base": 500.0,
                    "net_after": 1960.0,
                    "max_dd_after_pct": 8.35,
                    "consistency": "consistent",
                }
            ],
        )
        conn.commit()
    finally:
        conn.close()


MINIMAL_HTM = """<html><head><title>Strategy Tester: S10 Pro v5.00</title></head><body>
<table>
<tr><td>Symbol</td><td colspan=5>XAUUSD (Gold)</td></tr>
<tr><td>Period</td><td colspan=5>30 Minutes (M30) 2026.01.02 00:00 - 2026.06.01 00:00 (2026.01.02 - 2026.06.01)</td></tr>
<tr><td>Initial deposit</td><td>5000.00</td><td>Spread</td><td>Current (20)</td></tr>
<tr><td>Total net profit</td><td>450.00</td><td>Gross profit</td><td>600.00</td><td>Gross loss</td><td>-150.00</td></tr>
<tr><td>Maximal drawdown</td><td>200.00 (4.00%)</td><td>Profit factor</td><td>4.00</td></tr>
</table>
<table>
<tr bgcolor="#C0C0C0"><td>#</td><td>Time</td><td>Type</td><td>Order</td><td>Size</td><td>Price</td><td>S / L</td><td>T / P</td><td>Profit</td><td>Balance</td></tr>
<tr><td>1</td><td>2026.02.01 10:00</td><td>buy</td><td>1</td><td>0.04</td><td>3300.00</td><td>0.00</td><td>0.00</td><td></td><td></td></tr>
<tr><td>2</td><td>2026.02.01 14:00</td><td>close</td><td>1</td><td>0.04</td><td>3330.00</td><td>0.00</td><td>0.00</td><td>300.00</td><td>5300.00</td></tr>
<tr><td>3</td><td>2026.02.05 10:00</td><td>buy</td><td>2</td><td>0.04</td><td>3350.00</td><td>0.00</td><td>0.00</td><td></td><td></td></tr>
<tr><td>4</td><td>2026.02.05 15:00</td><td>close</td><td>2</td><td>0.04</td><td>3380.00</td><td>0.00</td><td>0.00</td><td>300.00</td><td>5600.00</td></tr>
<tr><td>5</td><td>2026.02.10 10:00</td><td>buy</td><td>3</td><td>0.04</td><td>3390.00</td><td>0.00</td><td>0.00</td><td></td><td></td></tr>
<tr><td>6</td><td>2026.02.10 16:00</td><td>s/l</td><td>3</td><td>0.04</td><td>3375.00</td><td>3375.00</td><td>0.00</td><td>-150.00</td><td>5450.00</td></tr>
</table>
</body></html>
"""


class TestQuantMcpTools(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmp.name, "bt_registry.db")
        _seed_registry(self.db_path)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_query_bt_leaderboard_wf_only(self) -> None:
        res = mcp_tools.query_bt_leaderboard(wf_only=True, min_pf=1.5, max_dd=15.0, db_path=self.db_path)
        self.assertTrue(res["ok"])
        self.assertEqual(res["total_matched"], 1)
        self.assertEqual(res["rows"][0]["run_id"], "run_xau_elite")
        self.assertGreater(res["rows"][0]["is_net"], 0)
        self.assertGreater(res["rows"][0]["oos_net"], 0)

    def test_inspect_run_m1_risk(self) -> None:
        res = mcp_tools.inspect_run_m1_risk("run_xau_elite", db_path=self.db_path)
        self.assertTrue(res["ok"])
        self.assertAlmostEqual(res["m1_risk"]["worst_bsk_mae_money"], 300.54, places=2)
        self.assertAlmostEqual(res["m1_risk"]["worst_bsk_mae_pct"], 6.01, places=2)
        self.assertIn(1, res["layer_survival"])
        self.assertIn(2, res["layer_survival"])

    def test_run_whatif_defence_closed_curve(self) -> None:
        res = mcp_tools.run_whatif_defence("run_xau_elite", db_path=self.db_path)
        self.assertTrue(res["ok"])
        self.assertFalse(res["has_bar_series"])
        variants = {v["variant"] for v in res["variants"]}
        self.assertIn("base", variants)
        self.assertIn("basket_sl", variants)
        self.assertIn("account_sl", variants)

    def test_get_filter_leaderboard(self) -> None:
        res = mcp_tools.get_filter_leaderboard("MKD", db_path=self.db_path)
        self.assertTrue(res["ok"])
        self.assertEqual(res["count"], 1)
        self.assertEqual(res["rows"][0]["filter_id"], "macd_h4_dist5")

    def test_preflight_validate_set_catches_mkd_rs2_and_passes_valid(self) -> None:
        # Bad MKD: H1 + lot5=0 + lot=0 + MaxSpread=10 + News=1
        bad_lines = [
            "EA_NAME=MKD v3.00",
            "EA_SYMBOL=EURJPY",
            "EA_PERIOD=60",
            "lot5=0.0",
            "lot=0.0",
            "UseVlt=1",
            "MaxSpread=10.0",
            "ExitMaxSpread=1",
            "HighNews=1",
        ] + [f"k{i}=0" for i in range(136)]
        bad = mcp_tools.preflight_validate_set("\n".join(bad_lines), expected_tf="M5")
        self.assertTrue(bad["ok"])
        self.assertFalse(bad["passed"])
        blob = " ".join(bad["errors"])
        self.assertIn("MKD v3.00 iron law", blob)
        self.assertIn("lot5", blob)
        self.assertIn("ExitMaxSpread", blob)

        # Valid MKD: 145 keys, M5, lot5=0.07, lot=0.09, MaxSpread=35.0, offline filters=0
        good_lines = [
            "EA_NAME=MKD v3.00",
            "EA_SYMBOL=EURJPY",
            "EA_PERIOD=5",
            "lot1=0.01", "lot2=0.02", "lot3=0.03", "lot4=0.05", "lot5=0.07", "lot=0.09",
            "PipStep1=18.0", "PipStep2=24.0", "PipStep3=32.0", "PipStep4=42.0", "PipStep5=55.0",
            "UseVlt=0", "UseCCY=0", "UseCorrelation=0", "UseAISignal=0",
            "HighNews=0", "NFPNews=0", "SpeaksNews=0",
            "MaxSpread=35.0", "MaxSlippage=10.0", "ExitMaxSpread=0",
        ] + [f"pad_{i}=0" for i in range(121)]
        good = mcp_tools.preflight_validate_set("\n".join(good_lines), symbols=["EURJPY"], expected_tf="M5")
        self.assertTrue(good["ok"])
        self.assertTrue(good["passed"], good["errors"])
        self.assertEqual(good["key_count"], 145)
        self.assertAlmostEqual(good["grid_summary"]["total_lots"], 0.27, places=3)

    def test_analyze_live_vs_bt(self) -> None:
        stm = os.path.join(self._tmp.name, "live_statement.htm")
        Path(stm).write_text(MINIMAL_HTM, encoding="utf-8")
        res = mcp_tools.analyze_live_vs_bt(stm, bt_run_id="run_xau_elite", db_path=self.db_path)
        self.assertTrue(res["ok"])
        self.assertEqual(res["live"]["n_trades"], 3)
        self.assertAlmostEqual(res["live"]["net_profit"], 450.0, places=2)
        self.assertAlmostEqual(res["live"]["pf"], 4.0, places=2)
        self.assertEqual(res["vs_bt"]["bt_run_id"], "run_xau_elite")
        self.assertIn(res["vs_bt"]["drift_status"], ("ALIGNED", "WATCH", "DRIFT_ALERT"))


@unittest.skipUnless(HAVE_MCP, "mcp package not installed")
class TestTenToolMcpServer(unittest.TestCase):
    def test_ten_tools_registered(self) -> None:
        from engine.mcp_server import TOOL_NAMES, build_server

        server = build_server()
        tools = asyncio.run(server.list_tools())
        names = [t.name for t in tools]
        self.assertEqual(len(names), 10)
        self.assertEqual(names, list(TOOL_NAMES))
        for expected in (
            "get_rates",
            "extract_waves",
            "compute_buckets",
            "export_table",
            "query_bt_leaderboard",
            "inspect_run_m1_risk",
            "run_whatif_defence",
            "get_filter_leaderboard",
            "preflight_validate_set",
            "analyze_live_vs_bt",
        ):
            self.assertIn(expected, names)


if __name__ == "__main__":
    unittest.main()
