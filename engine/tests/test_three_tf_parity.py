"""`engine/three_tf_parity.py` 測試——鎖住「冇料唔跑、唔准扮 0/0」。

背景：WP1 要交三 TF（H1／H4／D1）。本機實測 M1 只覆蓋 11-24 22:15 → 11-27 21:54
（真 UTC），而三批真值分別落喺 11-26／11-30／12-01。即係**只有一批有料**。
若批量入口照跑，`evaluate` 會回 `hits 0 / total 0`，睇落似「跑完零命中」，
實際係「冇跑」——呢個混淆正是本模組要消滅嘅。
"""
import datetime as dt
import gzip
import os
import tempfile
import unittest

from engine.three_tf_parity import (
    MISSING_TRUTH,
    NO_MATERIAL,
    NO_WARMUP,
    PARTIAL,
    RUNNABLE,
    ThreeTfError,
    build_report,
    currency_partners,
    dump_bounds_labels,
    plan,
    warmup_symbols,
)

SYMS = ("EURUSD", "USDJPY", "XAUUSD")

SYMS33 = (
    "AUDCAD", "AUDCHF", "AUDJPY", "AUDNZD", "AUDUSD", "CADCHF", "CADJPY",
    "CHFJPY", "EURAUD", "EURCAD", "EURCHF", "EURGBP", "EURJPY", "EURNZD",
    "EURUSD", "GBPAUD", "GBPCAD", "GBPCHF", "GBPJPY", "GBPNZD", "GBPUSD",
    "NZDCAD", "NZDCHF", "NZDJPY", "NZDUSD", "USDCAD", "USDCHF", "USDJPY",
    "XAUAUD", "XAUEUR", "XAUGBP", "XAUJPY", "XAUUSD",
)


def _iso(y, mo, d, h, mi):
    return dt.datetime(y, mo, d, h, mi, tzinfo=dt.timezone.utc).strftime("%Y-%m-%d %H:%M")


def _make_dump(dirpath, symbol, start, end):
    """寫一個最小 M1 dump（只需首尾標籤，plan 只讀邊界）。"""
    path = os.path.join(dirpath, "%s_M1_TESTUTC.csv" % symbol)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write("iso_utc,open,high,low,close,volume\n")
        fh.write("%s,1,1,1,1,1\n" % start)
        fh.write("%s,1,1,1,1,1\n" % end)


def _make_truth(text):
    d = tempfile.mkdtemp()
    p = os.path.join(d, "truth.csv")
    with open(p, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    return p


class DumpBoundsLabelTests(unittest.TestCase):
    def test_reads_all_suffix_variants_for_one_symbol(self):
        d = tempfile.mkdtemp()
        _make_dump(d, "EURUSD", "2026-11-26 00:00", "2026-11-26 12:00")
        # 第二個檔（區間命名）——必須取聯集
        with open(os.path.join(d, "EURUSD_M1_20261124-20261127.csv"),
                  "w", encoding="utf-8", newline="") as fh:
            fh.write("iso_utc,open,high,low,close,volume\n")
            fh.write("2026-11-24 18:15,1,1,1,1,1\n")
            fh.write("2026-11-27 17:54,1,1,1,1,1\n")
        b = dump_bounds_labels(d, ("EURUSD",))
        self.assertEqual(b["EURUSD"],
                         ("2026-11-24 18:15", "2026-11-27 17:54"))

    def test_missing_dir_raises(self):
        with self.assertRaises(ThreeTfError):
            dump_bounds_labels("no/such/dir", SYMS)

    def test_symbol_without_file_absent(self):
        d = tempfile.mkdtemp()
        _make_dump(d, "EURUSD", "2026-11-26 00:00", "2026-11-26 12:00")
        b = dump_bounds_labels(d, SYMS)
        self.assertIn("EURUSD", b)
        self.assertNotIn("USDJPY", b)


class PlanStateTests(unittest.TestCase):
    def setUp(self):
        self.dump = tempfile.mkdtemp()
        for s in SYMS:
            _make_dump(self.dump, s, "2026-11-24 18:15", "2026-11-27 17:54")
        # 有料嘅真值：真 UTC 11-26 13:36..15:11 ⇒ server(+2) 15:36..17:11
        self.truth_ok = _make_truth(
            "server_time,tf,USD,EUR,GBP,JPY,CHF,CAD,AUD,NZD,XAU\n"
            "2026.11.26 15:36,H1,5.5,7.13,5.75,3.75,3.0,2.43,4.38,3.86,4.0\n"
            "2026.11.26 17:11,H1,5.5,7.0,5.75,3.75,3.0,2.43,4.38,3.86,4.0\n")
        # 冇料嘅真值：真 UTC 11-30 05:08..08:25 ⇒ server 07:08..10:25
        self.truth_none = _make_truth(
            "server_time,tf,USD,EUR,GBP,JPY,CHF,CAD,AUD,NZD,XAU\n"
            "2026.11.30 07:08,H4,5.0,4.38,3.75,2.75,0.86,7.43,6.5,5.0,5.0\n"
            "2026.11.30 10:25,H4,5.0,4.38,3.75,2.75,0.86,7.43,6.5,5.0,5.0\n")

    def test_runnable_when_window_covers_truth(self):
        r = plan(self.dump, {"H1": self.truth_ok}, SYMS, -4, 2)
        self.assertEqual(r["slots"]["H1"]["state"], RUNNABLE)
        self.assertEqual(r["runnable"], ["H1"])

    def test_no_material_when_zero_overlap(self):
        r = plan(self.dump, {"H4": self.truth_none}, SYMS, -4, 2)
        self.assertEqual(r["slots"]["H4"]["state"], NO_MATERIAL)
        self.assertEqual(r["runnable"], [])
        self.assertEqual(r["overall"], "BLOCKED")

    def test_missing_truth_file_is_named_not_silent(self):
        r = plan(self.dump, {"D1": "no/such/truth.csv"}, SYMS, -4, 2)
        self.assertEqual(r["slots"]["D1"]["state"], MISSING_TRUTH)
        self.assertIn("唔存在", r["slots"]["D1"]["reason"])

    def test_partial_overall_when_some_run(self):
        r = plan(self.dump, {"H1": self.truth_ok, "H4": self.truth_none},
                 SYMS, -4, 2)
        self.assertEqual(r["overall"], PARTIAL)
        self.assertEqual(r["runnable"], ["H1"])

    def test_needed_window_survives_when_nothing_runnable(self):
        """零可跑（全部喺窗口外）時最需要講「要補邊段」——唔可以靜靜回 None。

        D1 要 c=9 ⇒ 10 個 D1 桶；target 桶 11-30 00:00 往前 9 個 = 11-21 00:00，
        比真值窗口起點 11-30 05:08 更早，所以聯集起點係 11-21。
        """
        r = plan(self.dump, {"H4": self.truth_none, "D1": self.truth_none},
                 SYMS, -4, 2)
        self.assertEqual(r["overall"], "BLOCKED")
        self.assertIsNotNone(r["needed_m1_window_utc"])
        lo, hi = r["needed_m1_window_utc"]
        self.assertEqual(
            dt.datetime.fromtimestamp(lo, dt.timezone.utc).strftime("%Y-%m-%d %H:%M"),
            "2026-11-21 00:00")
        self.assertEqual(
            dt.datetime.fromtimestamp(hi, dt.timezone.utc).strftime("%Y-%m-%d %H:%M"),
            "2026-11-30 08:25")
        self.assertNotIn("唔需要補料", build_report(r))

    def test_needed_window_is_expressed_in_true_utc(self):
        """要補嘅窗口必須係真 UTC（唔係 server 牆上時間），否則叫錯料。

        H4 target 桶 = 11-30 08:00，往前 9 個桶 = 11-28 20:00（比真值窗口起點
        11-30 05:08 更早）⇒ 要由 11-28 20:00 開始。只補 05:08 起嘅話，
        補完仍然是 NO_WARMUP，等於叫人補兩次。
        """
        r = plan(self.dump, {"H4": self.truth_none}, SYMS, -4, 2)
        lo, hi = r["needed_m1_window_utc"]
        self.assertEqual(
            dt.datetime.fromtimestamp(lo, dt.timezone.utc).strftime("%Y-%m-%d %H:%M"),
            "2026-11-28 20:00")
        self.assertEqual(
            dt.datetime.fromtimestamp(hi, dt.timezone.utc).strftime("%Y-%m-%d %H:%M"),
            "2026-11-30 08:25")

    def test_unknown_tf_raises(self):
        # `M15` 係 `TF_MINUTES` 內嘅合法 TF（只係唔喺 WP1 三個 slot 之內），
        # 用佢做「唔識」嘅樣本測唔到嘢——要揀真正唔識嘅（W1 唔喺 TF_MINUTES）。
        with self.assertRaises(ThreeTfError):
            plan(self.dump, {"W1": self.truth_ok}, SYMS, -4, 2)

    def test_no_needed_window_when_all_runnable(self):
        # D1 用 c=9 要 10 個 D1 桶 ⇒ 最少 10 日 M1。預設 dump 只有 3.5 日，
        # 所以「三 TF 全可跑」呢個情形要另外造一段長料。
        long_dump = tempfile.mkdtemp()
        for s in SYMS:
            _make_dump(long_dump, s, "2026-11-14 00:00", "2026-11-27 17:54")
        r = plan(long_dump, {"H1": self.truth_ok, "H4": self.truth_ok,
                             "D1": self.truth_ok}, SYMS, -4, 2)
        self.assertEqual(r["overall"], RUNNABLE)
        self.assertIsNone(r["needed_m1_window_utc"])

    def test_short_dump_makes_d1_no_warmup_not_zero_hits(self):
        """3.5 日料跑 D1：時點有 bar 但前面只有 3 個 D1 桶（要 10 個）。

        唔可以在呢種情況落場跑——`up_count` 每個時點都會 `index < 9` 回 None，
        結果係 `hit 0/0`，睇落似「跑完零命中」。要判 NO_WARMUP 並講清楚要幾長。
        """
        r = plan(self.dump, {"D1": self.truth_ok}, SYMS, -4, 2)
        self.assertEqual(r["slots"]["D1"]["state"], NO_WARMUP)
        self.assertEqual(r["runnable"], [])
        self.assertIn("10 根", r["slots"]["D1"]["reason"])
        self.assertEqual(r["slots"]["D1"]["warmup_need"], 10)


class WarmupTests(unittest.TestCase):
    def _bounds(self, start, end, syms=SYMS):
        return {s: (start, end) for s in syms}

    def test_h1_three_and_half_days_is_enough(self):
        # 3.5 日 M1 → 84 個 H1 桶 ＞ 10
        lo, hi = 1764000000, 1764000000 + 3 * 86400
        self.assertEqual(warmup_symbols(self._bounds(lo, hi), "H1", hi, 9),
                         list(SYMS))

    def test_d1_needs_ten_days(self):
        # 3.5 日 M1 → 只有約 4 個 D1 桶 ＜ 10 ⇒ 一定要判唔夠
        lo, hi = 1764000000, 1764000000 + 3 * 86400
        self.assertEqual(warmup_symbols(self._bounds(lo, hi), "D1", hi, 9), [])

    def test_d1_ten_days_is_enough(self):
        lo, hi = 1764000000, 1764000000 + 10 * 86400
        self.assertEqual(len(warmup_symbols(self._bounds(lo, hi), "D1", hi, 9)),
                         len(SYMS))

    def test_short_symbol_is_dropped_not_counted(self):
        lo, hi = 1764000000, 1764000000 + 10 * 86400
        b = self._bounds(lo, hi)
        b["USDJPY"] = (hi - 86400, hi)   # 只有 1 日 ⇒ D1 唔夠
        got = warmup_symbols(b, "D1", hi, 9)
        self.assertNotIn("USDJPY", got)
        self.assertIn("EURUSD", got)


class GzipDumpTests(unittest.TestCase):
    def test_reads_gz_dump_bounds(self):
        """AC 主力 60 日 dump 全部係 `.csv.gz`；只認 `.csv` 會令工具完全失明，
        而失明嘅表現係「M1 窗口」只剩旁邊小窗檔嘅範圍——睇落似冇料。"""
        d = tempfile.mkdtemp()
        p = os.path.join(d, "EURUSD_M1_60d.csv.gz")
        with gzip.open(p, "wt", encoding="utf-8", newline="") as fh:
            fh.write("time,iso_utc,open,high,low,close\n")
            fh.write("1794911640,2026-11-17 12:34,1,1,1,1\n")
            fh.write("1796005620,2026-11-30 04:27,1,1,1,1\n")
        b = dump_bounds_labels(d, ("EURUSD",))
        self.assertEqual(b["EURUSD"], ("2026-11-17 12:34", "2026-11-30 04:27"))

    def test_gz_ignores_non_label_first_column(self):
        """60d 批第一欄係 epoch 數字，唔可以當標籤用（會污染 min/max 比較）。"""
        d = tempfile.mkdtemp()
        p = os.path.join(d, "XAUUSD_M1_60d.csv.gz")
        with gzip.open(p, "wt", encoding="utf-8", newline="") as fh:
            fh.write("time,iso_utc,open,high,low,close\n")
            fh.write("1794911640,2026-11-17 12:34,1,1,1,1\n")
        b = dump_bounds_labels(d, ("XAUUSD",))
        self.assertEqual(b["XAUUSD"], ("2026-11-17 12:34", "2026-11-17 12:34"))


class CurrencyPartnerTests(unittest.TestCase):
    def test_three_symbols_starve_five_currencies(self):
        """3 隻 symbol ⇒ 5 幣 N=0、3 幣 N=1。呢個係「料唔齊」唔係「公式錯」。"""
        got = currency_partners(("EURUSD", "USDJPY", "XAUUSD"))
        self.assertEqual(got["GBP"], 0)
        self.assertEqual(got["AUD"], 0)
        self.assertEqual(got["CAD"], 0)
        self.assertEqual(got["CHF"], 0)
        self.assertEqual(got["NZD"], 0)
        self.assertEqual(got["EUR"], 1)
        self.assertEqual(got["JPY"], 1)
        self.assertEqual(got["XAU"], 1)
        self.assertEqual(got["USD"], 3)

    def test_33_symbols_match_known_denominators(self):
        """33 隻宇宙嘅分母：7 幣 8、CAD/CHF/NZD 7、XAU 5（已由真值反解證實）。"""
        got = currency_partners(SYMS33)
        self.assertEqual(got["USD"], 8)
        self.assertEqual(got["CAD"], 7)
        self.assertEqual(got["XAU"], 5)

    def test_report_warns_when_denominator_starved(self):
        d = tempfile.mkdtemp()
        for s in SYMS:
            _make_dump(d, s, "2026-11-24 18:15", "2026-11-27 17:54")
        truth = _make_truth(
            "server_time,tf,USD\n2026.11.26 15:36,H1,5.5\n2026.11.26 17:11,H1,5.5\n")
        text = build_report(plan(d, {"H1": truth}, SYMS, -4, 2))
        self.assertIn("分母不足", text)


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.dump = tempfile.mkdtemp()
        for s in SYMS:
            _make_dump(self.dump, s, "2026-11-24 18:15", "2026-11-27 17:54")
        self.truth_none = _make_truth(
            "server_time,tf,USD\n2026.11.30 07:08,D1,5.0\n2026.11.30 10:25,D1,5.0\n")

    def test_report_lists_every_tf_slot(self):
        r = plan(self.dump, {"H1": self.truth_none}, SYMS, -4, 2)
        text = build_report(r)
        for tf in ("H1", "H4", "D1"):
            self.assertIn("| %s |" % tf, text)

    def test_report_states_no_material_explicitly(self):
        r = plan(self.dump, {"H1": self.truth_none}, SYMS, -4, 2)
        text = build_report(r)
        self.assertIn("NO_MATERIAL", text)
        self.assertIn("冇跑", text)

    def test_report_never_claims_zero_hits_for_skipped_tf(self):
        """冇料嘅 TF 唔可以在報告出現 hit 0/0——嗰句會被讀成「跑過」。"""
        r = plan(self.dump, {"H1": self.truth_none}, SYMS, -4, 2)
        text = build_report(r)
        self.assertNotIn("hit 0/0", text)

    def test_report_lists_per_tf_needed_window(self):
        """三個 TF 要嘅窗口唔一樣（D1 要 10 日、H1 要 10 個鐘）；
        只講聯集會令補料方以為補一條短窗就搞定。"""
        truth = _make_truth(
            "server_time,tf,USD\n2026.11.30 07:08,H1,5.5\n2026.11.30 10:25,H1,5.5\n")
        text = build_report(plan(self.dump, {"H1": truth}, SYMS, -4, 2))
        self.assertIn("· H1 需要：", text)

    def test_report_says_m1_cannot_fix_missing_truth(self):
        """只得一個 TF 有真值且可跑時，補 M1 冇用——報告要講清楚要補真值。"""
        truth_ok = _make_truth(
            "server_time,tf,USD\n2026.11.26 15:36,H1,5.5\n2026.11.26 17:11,H1,5.5\n")
        r = plan(self.dump, {"H1": truth_ok}, SYMS, -4, 2)
        text = build_report(r)
        self.assertIn("補 M1 解決唔到", text)
        self.assertNotIn("唔需要補料", text)


if __name__ == "__main__":
    unittest.main()
