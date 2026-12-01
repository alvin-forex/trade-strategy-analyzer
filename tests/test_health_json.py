"""`scripts/generate_health_json.py` 的 ranking_fresh 探針測試（2026-12-01 派工）。

背景（OC 2026-12-01 09:40 派工，老闆 09:18「咩ranking有問題，追尋原因」）：
  `ranking_fresh` 原本跟 `git log -1 docs/signal_ranking.html`。但該頁自 11-19
  起係 StatiCrypt 靜態殼（hash-gated），**設計上永遠唔會變** ⇒ 探針結構性長紅，
  同數據新舊完全脫鈎。同時每日 05:30 重加密令 `.enc` 日日有 commit（`as_of`
  時間戳變），雙重掩護住真正的停更（`batch_runs.run_date` 停在 2026-11-14）。

  改法：改讀 `data/tsa.db` 的 `SELECT MAX(run_date) FROM batch_runs`，
  以「內容日期」判新鮮度；db 唔存在／讀唔到 → 灰燈（null），唔當停更誤報。

測試全部離線：用 tempfile 建 fixture db，唔依賴 repo 內任何 state。
"""
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

import generate_health_json as gh  # noqa: E402


def make_db(path, run_dates, drop_table=False):
    """建一個只有 batch_runs 的 fixture db；`drop_table=True` 模擬 schema 不對。"""
    con = sqlite3.connect(path)
    try:
        if not drop_table:
            con.execute(
                "CREATE TABLE batch_runs ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT,"
                "batch_run_id TEXT NOT NULL UNIQUE,"
                "strategy_version TEXT NOT NULL,"
                "run_date TEXT NOT NULL,"
                "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
            for i, d in enumerate(run_dates):
                con.execute(
                    "INSERT INTO batch_runs (batch_run_id, strategy_version, run_date)"
                    " VALUES (?,?,?)", (f"b{i}", "v5", d))
        else:
            con.execute("CREATE TABLE something_else (x TEXT)")
        con.commit()
    finally:
        con.close()
    return path


class TsaDbRunDateTests(unittest.TestCase):
    def test_reads_max_run_date(self):
        with tempfile.TemporaryDirectory() as d:
            p = make_db(os.path.join(d, "tsa.db"),
                        ["2026-11-13", "2026-11-14", "2026-11-12"])
            raw, reason = gh.tsa_db_run_date(p)
        self.assertEqual(raw, "2026-11-14")
        self.assertIsNone(reason)

    def test_missing_db_reports_reason(self):
        with tempfile.TemporaryDirectory() as d:
            raw, reason = gh.tsa_db_run_date(os.path.join(d, "nope.db"))
        self.assertIsNone(raw)
        self.assertEqual(reason, "db_not_found")

    def test_empty_table_reports_reason(self):
        with tempfile.TemporaryDirectory() as d:
            p = make_db(os.path.join(d, "tsa.db"), [])
            raw, reason = gh.tsa_db_run_date(p)
        self.assertIsNone(raw)
        self.assertEqual(reason, "batch_runs_empty")

    def test_wrong_schema_reports_sqlite_error(self):
        with tempfile.TemporaryDirectory() as d:
            p = make_db(os.path.join(d, "tsa.db"), [], drop_table=True)
            raw, reason = gh.tsa_db_run_date(p)
        self.assertIsNone(raw)
        self.assertTrue(reason.startswith("sqlite_error:"), reason)

    def test_not_a_database_file(self):
        """垃圾檔（非 sqlite）唔准拋出──探針會每 30 分鐘跑。"""
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "tsa.db")
            with open(p, "wb") as fh:
                fh.write(b"not a database at all")
            raw, reason = gh.tsa_db_run_date(p)
        self.assertIsNone(raw)
        self.assertTrue(reason.startswith("sqlite_error:"), reason)

    def test_opens_read_only(self):
        """read-only URI：探針唔應該有寫權（cron 每 30 分鐘，寫鎖會拖死 05:30 鏈）。"""
        with tempfile.TemporaryDirectory() as d:
            p = make_db(os.path.join(d, "tsa.db"), ["2026-12-01"])
            before = os.path.getsize(p)
            gh.tsa_db_run_date(p)
            self.assertEqual(os.path.getsize(p), before)
            # 直接驗證：用同一條 URI 寫入會被拒
            from pathlib import Path
            uri = Path(p).resolve().as_uri() + "?mode=ro"
            con = sqlite3.connect(uri, uri=True)
            try:
                with self.assertRaises(sqlite3.OperationalError):
                    con.execute("INSERT INTO batch_runs"
                                " (batch_run_id, strategy_version, run_date)"
                                " VALUES ('x','v5','2026-12-01')")
            finally:
                con.close()


class CheckRankingFreshTests(unittest.TestCase):
    def test_today_is_green(self):
        today = datetime.now(gh.HKT).strftime("%Y-%m-%d")
        with tempfile.TemporaryDirectory() as d:
            p = make_db(os.path.join(d, "tsa.db"), [today])
            ok, detail = gh.check_ranking_fresh(p, gh.THRESH_RANKING_MIN, {})
        self.assertIs(ok, True)
        self.assertEqual(detail["ranking_fresh"]["last_batch_date"], today)
        self.assertEqual(detail["ranking_fresh"]["threshold_min"], 48 * 60)

    def test_two_days_ago_is_red(self):
        """48h 閾值 + 日期粒度 ⇒ 「前日」就紅（今日/昨日綠）。"""
        old = (datetime.now(gh.HKT) - timedelta(days=3)).strftime("%Y-%m-%d")
        with tempfile.TemporaryDirectory() as d:
            p = make_db(os.path.join(d, "tsa.db"), [old])
            ok, detail = gh.check_ranking_fresh(p, gh.THRESH_RANKING_MIN, {})
        self.assertIs(ok, False)
        self.assertEqual(detail["ranking_fresh"]["last_batch_date"], old)

    def test_yesterday_is_green(self):
        """週末／時區邊界：昨日跑過仍算綠（48h 容錯的原意）。"""
        y = (datetime.now(gh.HKT) - timedelta(days=1)).strftime("%Y-%m-%d")
        with tempfile.TemporaryDirectory() as d:
            p = make_db(os.path.join(d, "tsa.db"), [y])
            ok, _ = gh.check_ranking_fresh(p, gh.THRESH_RANKING_MIN, {})
        self.assertIs(ok, True)

    def test_missing_db_is_grey_not_red(self):
        """契約：null = N/A。非生產機冇 db 唔可以報成「停更」。"""
        with tempfile.TemporaryDirectory() as d:
            ok, detail = gh.check_ranking_fresh(
                os.path.join(d, "nope.db"), gh.THRESH_RANKING_MIN, {})
        self.assertIsNone(ok)
        self.assertEqual(detail["ranking_fresh"]["reason"], "db_not_found")
        self.assertIs(detail["ranking_fresh"]["present"], False)

    def test_detail_carries_source_and_age(self):
        today = datetime.now(gh.HKT).strftime("%Y-%m-%d")
        with tempfile.TemporaryDirectory() as d:
            p = make_db(os.path.join(d, "tsa.db"), [today, "2026-11-14"])
            _, detail = gh.check_ranking_fresh(p, gh.THRESH_RANKING_MIN, {})
        row = detail["ranking_fresh"]
        self.assertIn("batch_runs.run_date", row["source"])
        self.assertIn("age_min", row)
        self.assertLess(row["age_min"], 48 * 60)

    def test_bad_date_string_is_grey(self):
        """run_date 唔係 YYYY-MM-DD（上游寫壞）→ 灰燈 + 原因，唔准當紅。"""
        with tempfile.TemporaryDirectory() as d:
            p = make_db(os.path.join(d, "tsa.db"), ["not-a-date"])
            ok, detail = gh.check_ranking_fresh(p, gh.THRESH_RANKING_MIN, {})
        self.assertIsNone(ok)
        self.assertIn("解析失敗", detail["ranking_fresh"]["reason"])

    def test_date_granularity_semantics(self):
        """run_date 只有日期 ⇒ 48h 閾值實際語義係「兩日內跑過」。

        今日／昨日綠、前日紅。鎖住呢個語義，免得日後有人以為係「48 小時內」。
        已實測 05:30 鏈連週末都跑（11-28 Sat／11-29 Sun 有 commit），
        所以兩日容錯足夠。
        """
        now = datetime.now(gh.HKT)
        cases = [(0, True), (1, True), (2, False), (3, False)]
        for days_ago, expect in cases:
            d_str = (now - timedelta(days=days_ago)).strftime("%Y-%m-%d")
            with tempfile.TemporaryDirectory() as d:
                p = make_db(os.path.join(d, "tsa.db"), [d_str])
                ok, _ = gh.check_ranking_fresh(p, gh.THRESH_RANKING_MIN, {})
            self.assertIs(ok, expect, f"{days_ago} 日前（{d_str}）應為 {expect}")


class BuildHealthIntegrationTests(unittest.TestCase):
    def _build(self, db_path):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            # 造一個最小 git repo，令 build_health 的環境假設成立
            subprocess.run(["git", "init", "-q", d], check=True)
            payload = gh.build_health(d, None, True, db_path)
        return payload

    def test_payload_has_all_five_lamps(self):
        today = datetime.now(gh.HKT).strftime("%Y-%m-%d")
        with tempfile.TemporaryDirectory() as td:
            p = make_db(os.path.join(td, "tsa.db"), [today])
            payload = self._build(p)
        for k in ("ranking_fresh", "newsguard_ok", "mt5_connected",
                  "backup_ok", "ea_heartbeat", "checked_at"):
            self.assertIn(k, payload)
        self.assertIs(payload["ranking_fresh"], True)
        self.assertIn("ranking_fresh", payload["_meta"]["detail"])

    def test_default_db_path_under_repo_data(self):
        """唔傳 tsa_db 時要指 <repo>/data/tsa.db（唔係 docs/data/tsa.db 那個 demo 庫）。"""
        with tempfile.TemporaryDirectory() as d:
            payload = gh.build_health(d, None, True)
        row = payload["_meta"]["detail"]["ranking_fresh"]
        self.assertEqual(row["db"], os.path.join(d, "data", "tsa.db"))
        self.assertIsNone(payload["ranking_fresh"])

    def test_ranking_fresh_no_longer_reads_html(self):
        """回歸鎖：探針唔准再用 signal_ranking.html 做探針對象。

        docstring 會提及舊做法（解釋根因），所以只驗「程式碼內的字符串常數」——
        用 AST 抽出所有非 docstring 的字串字面值再檢查。
        """
        self.assertFalse(hasattr(gh, "RANKING_PAGE"),
                         "RANKING_PAGE 應該已移除（探針唔再跟 html）")
        import ast

        with open(gh.__file__, encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        docstrings = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef)):
                body = getattr(node, "body", [])
                if body and isinstance(body[0], ast.Expr) and isinstance(
                        getattr(body[0], "value", None), ast.Constant):
                    docstrings.add(id(body[0].value))
        literals = [
            n.value for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)
            and id(n) not in docstrings
        ]
        offenders = [s for s in literals if "signal_ranking.html" in s]
        self.assertEqual(offenders, [],
                         f"程式碼仍然引用 signal_ranking.html：{offenders}")


if __name__ == "__main__":
    unittest.main()
