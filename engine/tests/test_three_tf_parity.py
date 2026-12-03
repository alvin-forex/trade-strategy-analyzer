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

from engine.clone_panel import load_m1_dir
from engine.three_tf_parity import (
    MISSING_TRUTH,
    NO_BARS_AT_TARGET,
    TRUTH_BROKEN,
    NO_MATERIAL,
    NO_WARMUP,
    PARTIAL,
    RUNNABLE,
    ThreeTfError,
    build_report,
    currency_partners,
    dump_bounds_labels,
    plan,
    run,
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


def _make_dump(dirpath, symbol, start, end, step_minutes=1, name=None):
    """寫一個 M1 dump，由 ``start`` 到 ``end`` 每 ``step_minutes`` 分鐘一根。

    ⚠️ 一定要逐分鐘填滿：只寫首尾兩行嘅 fixture 會令「首尾範圍覆蓋但中間
    冇 bar」變成所有測試嘅常態，正好掩蓋 `classify()` 的假綠 bug。
    真 dump 係每分鐘一根，fixture 要同真料同構。
    """
    path = os.path.join(dirpath, name or ("%s_M1_TESTUTC.csv" % symbol))
    t = dt.datetime.strptime(start, "%Y-%m-%d %H:%M")
    t_end = dt.datetime.strptime(end, "%Y-%m-%d %H:%M")
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write("iso_utc,open,high,low,close,volume\n")
        while t <= t_end:
            fh.write("%s,1,1,1,1,1\n" % t.strftime("%Y-%m-%d %H:%M"))
            t += dt.timedelta(minutes=step_minutes)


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


class MidWindowHoleTests(unittest.TestCase):
    """首尾範圍正確但中間有洞 ⇒ 唔可以判 RUNNABLE。

    呢個係 `classify()` 只查 dump 首尾 bounds 的必然後果：`dump_bounds_labels`
    刻意取跨檔聯集（「唔需要同一份檔連續」），於是 11-19 與 11-26 兩個孤立
    小檔會令 11-21 呢個**完全冇 bar** 的時點落喺 bounds 之內。舊碼照判
    RUNNABLE，`evaluate` 因 `fold_closes` 每隻幣都拋 `FoldError` 而回
    `hits 0/0`，報告印出「hit 0/0」——正正係本模組要消滅嘅假綠。
    """

    def setUp(self):
        self.dump = tempfile.mkdtemp()
        for s in SYMS:
            p = os.path.join(self.dump, "%s_M1_hole.csv" % s)
            with open(p, "w", encoding="utf-8", newline="") as fh:
                fh.write("iso_utc,open,high,low,close,volume\n")
                for lab in ("2026-11-19 03:38", "2026-11-19 04:00"):
                    fh.write("%s,1,1,1,1,1\n" % lab)
                fh.write("2026-11-26 23:50,1,1,1,1,1\n")
        # 真 UTC 11-21 15:36..17:11 完全冇 bar ⇒ server(+2) 17:36..19:11
        self.truth_hole = _make_truth(
            "server_time,tf,USD,EUR,GBP,JPY,CHF,CAD,AUD,NZD,XAU\n"
            "2026.11.21 17:36,H1,5.5,7.13,5.75,3.75,3.0,2.43,4.38,3.86,4.0\n"
            "2026.11.21 19:11,H1,5.5,7.0,5.75,3.75,3.0,2.43,4.38,3.86,4.0\n")

    def test_hole_inside_bounds_is_not_runnable(self):
        r = plan(self.dump, {"H1": self.truth_hole}, SYMS, -4, 2)
        self.assertNotEqual(r["slots"]["H1"]["state"], RUNNABLE)
        self.assertEqual(r["slots"]["H1"]["state"], NO_BARS_AT_TARGET)
        self.assertEqual(r["runnable"], [])

    def test_hole_report_never_prints_zero_hits(self):
        r = run({s: [] for s in SYMS}, {"H1": self.truth_hole}, SYMS, -4, 2, self.dump)
        self.assertIsNone(r["slots"]["H1"]["result"])
        text = build_report(r)
        self.assertNotIn("hit 0/0", text)
        self.assertIn("冇跑", text)

    def test_hole_reason_says_zero_bars_at_target(self):
        r = plan(self.dump, {"H1": self.truth_hole}, SYMS, -4, 2)
        reason = r["slots"]["H1"]["reason"]
        self.assertIn("冇 bar", reason)
        # 唔可以講成「零重疊」——首尾明明覆蓋到，講錯會叫對方重 dump 錯窗口
        self.assertNotIn("零重疊", reason)

    def test_target_with_bars_is_still_runnable(self):
        """真 bars 存在時唔可以因為新檢查而誤判——回歸保護。

        dump label = 真UTC − 4（offset −4）；真值 11-26 15:36 server(+2)
        = 真UTC 13:36 ⇒ dump 內對應 label 09:36。
        """
        d = tempfile.mkdtemp()
        for s in SYMS:
            _make_dump(d, s, "2026-11-26 00:00", "2026-11-26 09:40")
        truth = _make_truth(
            "server_time,tf,USD\n2026.11.26 15:36,H1,5.5\n")
        r = plan(d, {"H1": truth}, SYMS, -4, 2)
        self.assertEqual(r["slots"]["H1"]["state"], RUNNABLE)


class PartialBarsTests(unittest.TestCase):
    """只有部分幣在 target 桶有真 bar ⇒ PARTIAL，唔可以當全綠。

    真值 11-26 15:36 server(+2) = 真UTC 13:36 ⇒ dump label（−4）= 09:36。
    """

    def test_one_symbol_without_bar_at_target_makes_partial(self):
        d = tempfile.mkdtemp()
        for s in ("EURUSD", "USDJPY"):
            _make_dump(d, s, "2026-11-26 00:00", "2026-11-26 09:40")
        # XAUUSD 有 10 個 H1 桶歷史（23:00 前一日 → 08:00）但 target 桶
        # （09:00–09:36）冇 bar ⇒ 覆蓋不足，但唔係 warmup 不足
        _make_dump(d, "XAUUSD", "2026-11-25 23:00", "2026-11-26 08:59",
                   name="XAUUSD_M1_TESTUTC_a.csv")
        _make_dump(d, "XAUUSD", "2026-11-26 10:00", "2026-11-26 10:30",
                   name="XAUUSD_M1_TESTUTC_b.csv")
        truth = _make_truth("server_time,tf,USD\n2026.11.26 15:36,H1,5.5\n")
        r = plan(d, {"H1": truth}, SYMS, -4, 2)
        self.assertEqual(r["slots"]["H1"]["state"], PARTIAL)
        self.assertEqual(r["runnable"], [])


class SparseBarsWarmupTests(unittest.TestCase):
    """首尾跨度夠長但實際 bar 稀疏 ⇒ 仍然做唔到 c 次比較，唔可以判 RUNNABLE。

    `warmup_symbols` 原本只用 bounds 首尾算桶數（「上界」），假設範圍內無缺口。
    一旦 dump 由幾個稀疏小檔併成（11-19 兩根、11-26 兩根），首尾跨度 7 日
    ⇒ 帳面 168 個 H1 桶 ⇒ 判「夠 warmup」；實際每個時點 `index < c`
    ⇒ `up_count` 全部回 None ⇒ `hits 0/0`。呢個係同一個假綠的第二道門。
    """

    def setUp(self):
        self.dump = tempfile.mkdtemp()
        for s in SYMS:
            p = os.path.join(self.dump, "%s_M1_sparse.csv" % s)
            with open(p, "w", encoding="utf-8", newline="") as fh:
                fh.write("iso_utc,open,high,low,close,volume\n")
                # target 真UTC 13:36 ⇒ label 09:36；桶 09:00–09:36 有兩根
                for lab in ("2026-11-19 03:38", "2026-11-19 04:00",
                            "2026-11-26 09:05", "2026-11-26 09:36"):
                    fh.write("%s,1,1,1,1,1\n" % lab)
        self.truth = _make_truth(
            "server_time,tf,USD\n2026.11.26 15:36,H1,5.5\n")

    def test_sparse_bars_do_not_count_as_warmup(self):
        r = plan(self.dump, {"H1": self.truth}, SYMS, -4, 2)
        self.assertEqual(r["slots"]["H1"]["state"], NO_WARMUP)
        self.assertEqual(r["runnable"], [])

    def test_sparse_bars_never_produce_zero_hit_report(self):
        r = run({s: [] for s in SYMS}, {"H1": self.truth}, SYMS, -4, 2, self.dump)
        self.assertIsNone(r["slots"]["H1"]["result"])
        self.assertNotIn("hit 0/0", build_report(r))


class MissingSymbolNamingTests(unittest.TestCase):
    """補料方最需要知道「邊幾隻冇料」，而唔止「幾多隻冇料」。

    30/33 隻 dump 止於 11-27、真值落 11-30：叫人「補 11-30 前後」係補錯方向，
    真正要做嘅係叫嗰 30 隻重 dump。所以報告要點名。
    """

    def setUp(self):
        self.dump = tempfile.mkdtemp()
        # EURUSD／USDJPY 覆蓋到 target；XAUUSD 止於 11-20（完全冇料）
        for s in ("EURUSD", "USDJPY"):
            _make_dump(self.dump, s, "2026-11-26 00:00", "2026-11-26 09:40")
        _make_dump(self.dump, "XAUUSD", "2026-11-20 00:00", "2026-11-20 12:00")
        self.truth = _make_truth("server_time,tf,USD\n2026.11.26 15:36,H1,5.5\n")

    def test_slot_names_symbols_without_data(self):
        r = plan(self.dump, {"H1": self.truth}, SYMS, -4, 2)
        slot = r["slots"]["H1"]
        self.assertEqual(slot["state"], PARTIAL)
        self.assertEqual(slot["no_data_symbols"], ["XAUUSD"])

    def test_report_names_the_symbols(self):
        text = build_report(plan(self.dump, {"H1": self.truth}, SYMS, -4, 2))
        self.assertIn("XAUUSD", text)
        self.assertIn("完全冇覆蓋", text)


class TruthInvariantGateTests(unittest.TestCase):
    """真值本身唔守恆 ⇒ 唔准跑。

    守恆式 ``Σ Power_c × N_c ≡ c × n_inst`` 只涉真值同分母，完全唔碰行情。
    唔守恆即係分母／缺幣／時間軸混批有問題——跑落去出的命中率會被讀成
    「模型差」，但真兇係料。呢種情況要**先停**，唔係照跑。
    """

    def setUp(self):
        self.dump = tempfile.mkdtemp()
        for s in SYMS33:
            _make_dump(self.dump, s, "2026-11-26 00:00", "2026-11-26 09:40")

    def _truth(self, usd):
        cols = ",".join("%.2f" % (usd if c == "USD" else 4.5)
                        for c in ("AUD", "CAD", "CHF", "EUR", "GBP",
                                  "JPY", "NZD", "USD", "XAU"))
        return _make_truth("server_time,tf,AUD,CAD,CHF,EUR,GBP,JPY,NZD,USD,XAU\n"
                           "2026.11.26 15:36,H1,%s\n" % cols)

    def test_conserving_truth_is_runnable(self):
        r = plan(self.dump, {"H1": self._truth(4.5)}, SYMS33, -4, 2)
        self.assertEqual(r["slots"]["H1"]["state"], RUNNABLE)

    def test_non_conserving_truth_is_refused(self):
        # USD 4.5 → 6.5 ⇒ Σ 偏 +16（N=8）> 容差 0.33
        r = plan(self.dump, {"H1": self._truth(6.5)}, SYMS33, -4, 2)
        self.assertEqual(r["slots"]["H1"]["state"], TRUTH_BROKEN)
        self.assertEqual(r["runnable"], [])
        self.assertIn("唔守恆", r["slots"]["H1"]["reason"])

    def test_broken_truth_never_runs_and_never_prints_zero_hits(self):
        r = run({s: [] for s in SYMS33}, {"H1": self._truth(6.5)},
                SYMS33, -4, 2, self.dump)
        self.assertIsNone(r["slots"]["H1"]["result"])
        self.assertNotIn("hit 0/0", build_report(r))

    def test_three_symbol_subset_is_not_invariant_checked(self):
        """只交 3 隻 symbol 時真值仍係 33 隻的產物，式子必然唔成立 ⇒ 唔可以驗。"""
        r = plan(self.dump, {"H1": self._truth(6.5)}, SYMS, -4, 2)
        self.assertNotEqual(r["slots"]["H1"]["state"], TRUTH_BROKEN)


if __name__ == "__main__":
    unittest.main()
