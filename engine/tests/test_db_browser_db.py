"""db-browser 數據層 ``docs/js/db_browser_data.js`` 契約（db-browser 死頁修復，2026-12-27）。

老闆 2026-12-27 報「呢頁死咗」。真瀏覽器重現到兩重死因：
  ① 頁面鎖喺 owner 密碼層，全站通行密碼開唔到（降層另做，見 PR）；
  ② 開到都死——GitHub Pages 會對所有未壓縮檔做 gzip，舊版 sql.js-httpvfs 用 HEAD＋Range
     讀原始位元組，HEAD 回「Content-Encoding: gzip＋152,151」而唔係原檔 561,152，
     worker 即報「Length of the file not known」。
②嘅修法：頁面改用一個普通 GET 成份下載（瀏覽器自動解壓），再用官方 sql.js 開。
數據層抽出做明文 ``docs/js/db_browser_data.js``，所以呢度可以真行：

* 常開（唔使 node）：vendor 檔係釘死嘅官方 sql.js 1.17.0（sha256 對 npm 封包）、
  預設路徑真係存在、數據層唔准再用 Range／worker、系統文字只有繁體。
* node：用真 sql.js＋真 ``docs/data/tsa.db`` 行晒頁面全部查詢，同 Python sqlite3 逐格對拍；
  錯誤路徑（HTTP 404／非 SQLite 檔）要講人話；過期日數唔准扮新鮮。

加密頁本身（``docs/admin/db-browser.html``）係密文，CI 冇密碼解唔開——解鎖同真瀏覽器
證據放 PR 留言；round-trip byte-identical 係本機密碼作業，一樣喺 PR 申報。
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
ADMIN = DOCS / "admin"
DATA_JS = DOCS / "js" / "db_browser_data.js"
GLUE = DOCS / "js" / "vendor" / "sql-wasm.js"
WASM = DOCS / "js" / "vendor" / "sql-wasm.wasm"
LICENSE = DOCS / "js" / "vendor" / "LICENSE.sql-js.txt"
DB = DOCS / "data" / "tsa.db"
PAGE = ADMIN / "db-browser.html"
NODE = shutil.which("node")
SRC = DATA_JS.read_text(encoding="utf-8")

# 官方 sql.js 1.17.0（npm 封包 tarball sha1 35abd41694e3e5688f729bf9ae5671dacc0f95c7）
# 嘅原裝位元組。升級要刻意做：換檔同時改呢度。
PINNED = {
    GLUE: "d6a9cc234ef1104c49d5c3756bc5c85e312213e9d072fdcdb4523089a51d0fcd",
    WASM: "6918fd54c1192011b85af0365a819411285bb5579b9ae6a7308778a1750a2765",
    LICENSE: "60a3f6e4d7b29b4321359e683b36cf198d24f58e24582070f56e6fa89d5ee2be",
}
QUERY_NAMES = ("stats", "symbols", "symbolStats", "redCards", "search")


def _py_rows(sql: str, params=()) -> list:
    con = sqlite3.connect(DB)
    try:
        return [list(r) for r in con.execute(sql, params)]
    finally:
        con.close()


def _cursor_description(sql: str, params=()) -> list:
    con = sqlite3.connect(DB)
    try:
        return con.execute(sql, params).description
    finally:
        con.close()


def _top_scores(where: str, params, n: int) -> list:
    """由全表自己揀出頭 N 名分數——唔經 ORDER BY，先捉到「排錯方向」呢類變異。"""
    con = sqlite3.connect(DB)
    try:
        scores = [r[0] for r in con.execute("select dde_score from dde_scores where " + where, params)]
    finally:
        con.close()
    return sorted(scores, reverse=True)[:n]


def _same(a, b) -> bool:
    """數值用容差（AVG 嘅浮點兩邊引擎可能差最後一個 bit），其餘要完全一樣。"""
    if isinstance(a, (int, float)) and not isinstance(a, bool) \
            and isinstance(b, (int, float)) and not isinstance(b, bool):
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)
    return a == b


def _assert_rows_same(case: unittest.TestCase, got: list, want: list, label: str) -> None:
    case.assertEqual(len(got), len(want), label + " row count")
    for i, (g, w) in enumerate(zip(got, want)):
        case.assertEqual(len(g), len(w), f"{label} row {i} width")
        for j, (gv, wv) in enumerate(zip(g, w)):
            case.assertTrue(_same(gv, wv), f"{label} row {i} col {j}: sql.js={gv!r} sqlite3={wv!r}")


HARNESS = r"""
const path = require("path"), fs = require("fs");
const [dataJs, glue, wasm, adminDir, outPath] = process.argv.slice(2);
const T = require(path.resolve(dataJs));
const initSqlJs = require(path.resolve(glue));
const wasmAbs = path.resolve(wasm);
const fetchFile = async (url) => ({
  ok: true, status: 200,
  arrayBuffer: async () => fs.readFileSync(path.resolve(path.resolve(adminDir), url)),
});
const attempt = async (opts) => {
  try { const h = await T.open(opts); h.close(); return "NO ERROR"; }
  catch (e) { return String(e.message); }
};
(async () => {
  const out = { q: {}, sql: {}, params: {} };
  const handle = await T.open({ initSqlJs, fetchImpl: fetchFile, wasmUrl: wasmAbs });
  out.bytes = handle.bytes;
  // search 有三個 ? 佔位——兩邊引擎用同一組參數行
  const Q_PARAMS = { search: ["%", "%", "%"] };
  for (const [name, sql] of Object.entries(T.SQL_TEXT)) {
    out.params[name] = Q_PARAMS[name] || [];
    out.q[name] = T.query(handle.db, sql, out.params[name]);
    out.sql[name] = sql;
  }
  const rank = (symbol, version, limit) => {
    const r = T.rankingSql(symbol, version, limit);
    return { sql: r.sql, params: r.params, res: T.query(handle.db, r.sql, r.params) };
  };
  out.ranking_all = rank("", "v5", 20);
  out.ranking_xau = rank("XAUUSD", "v5", 5);
  out.ranking_v4 = rank("", "v4", 20);
  out.search_eur = T.query(handle.db, T.SQL_TEXT.search, ["%EUR%", "%EUR%", "%EUR%"]);
  out.empty = T.query(handle.db, "SELECT 1 AS x WHERE 0");
  out.param = T.query(handle.db, "SELECT ? AS a, ? AS b", [7, "eight"]);
  out.sqlite_version = T.query(handle.db, "select sqlite_version() as v").rows[0][0];
  const NOW = Date.parse("2026-12-27T04:00:00Z");
  out.age = [
    T.snapshotAgeDays("2026-06-07", NOW),          // 203 整日
    T.snapshotAgeDays("2026-12-27", NOW),          // 同一日 -> 0
    T.snapshotAgeDays("2026-12-19 23:59:59", NOW), // 帶時間都只睇日期 -> 8
    T.snapshotAgeDays("bad", NOW),                 // 讀唔到 -> null，唔扮新鮮
    T.snapshotAgeDays(null, NOW),
  ];
  out.stale_after = T.STALE_AFTER_DAYS;
  out.default_paths = T.PATHS;
  out.query_names = Object.keys(T.SQL_TEXT);
  handle.close();

  out.err_404 = await attempt({ initSqlJs, fetchImpl: async () => ({ ok: false, status: 404, arrayBuffer: async () => new ArrayBuffer(0) }), wasmUrl: wasmAbs });
  out.err_html = await attempt({ initSqlJs, fetchImpl: async () => ({ ok: true, status: 200, arrayBuffer: async () => new TextEncoder().encode("<!DOCTYPE html><html>404</html>").buffer }), wasmUrl: wasmAbs });
  out.err_nosqljs = await attempt({ initSqlJs: null, fetchImpl: fetchFile, wasmUrl: wasmAbs });
  // node 24 本身有 fetch——要模擬冇 fetch 嘅舊瀏覽器，先暫時收起佢
  const realFetch = globalThis.fetch;
  globalThis.fetch = undefined;
  out.err_nofetch = await attempt({ initSqlJs, fetchImpl: null, wasmUrl: wasmAbs });
  globalThis.fetch = realFetch;
  fs.writeFileSync(outPath, JSON.stringify(out));
})().catch((e) => { console.error("HARNESS_FAIL " + (e && e.stack || e)); process.exit(2); });
"""


def _run_node() -> dict:
    with tempfile.TemporaryDirectory() as d:
        harness, out = Path(d) / "harness.js", Path(d) / "out.json"
        harness.write_text(HARNESS, encoding="utf-8", newline="\n")
        p = subprocess.run([NODE, str(harness), str(DATA_JS), str(GLUE), str(WASM), str(ADMIN), str(out)],
                           capture_output=True, text=True, encoding="utf-8", timeout=120)
        if p.returncode != 0:
            raise AssertionError("node harness failed (rc=%d):\n%s\n%s" % (p.returncode, p.stdout, p.stderr))
        return json.loads(out.read_text(encoding="utf-8"))


class TestDbBrowserDataContract(unittest.TestCase):
    """常開：唔使 node、唔使密碼。"""

    def test_vendor_files_are_the_pinned_official_sql_js(self):
        for path, digest in PINNED.items():
            self.assertTrue(path.is_file(), str(path))
            got = hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertEqual(got, digest, f"{path.name} 唔同釘死嘅官方位元組——升級請刻意改 PINNED")
        self.assertIn(b"MIT license", LICENSE.read_bytes())
        self.assertIn(b"Copyright (c) 2017 sql.js authors", LICENSE.read_bytes())

    def test_default_paths_resolve_from_the_admin_page(self):
        db_url = re.search(r"dbUrl:\s*'([^']+)'", SRC).group(1)
        wasm_url = re.search(r"wasmUrl:\s*'([^']+)'", SRC).group(1)
        self.assertEqual(db_url, "../data/tsa.db")
        self.assertEqual(wasm_url, "../js/vendor/sql-wasm.wasm")
        for url in (db_url, wasm_url):
            self.assertTrue((ADMIN / url).resolve().is_file(), url)

    def test_data_layer_downloads_whole_file_and_never_uses_range_requests(self):
        for needle in ("async function open(opts)", "await fetchImpl(dbUrl, { cache: 'no-cache' })", "new SQL.Database(bytes)",
                       "SQLITE_HEADER = 'SQLite format 3'", "function snapshotAgeDays("):
            self.assertIn(needle, SRC, needle)
        # 只睇程式碼：檔頭註解有講「舊版用 Range」，唔算
        code = re.sub(r"/\*[\s\S]*?\*/", "", SRC)
        code = re.sub(r"(?m)^\s*//.*$", "", code)
        for banned in ("XMLHttpRequest", "Range", "setRequestHeader", "createDbWorker",
                       "sqlite.worker", "WebWorker", "importScripts", "serverMode"):
            self.assertNotIn(banned, code, banned)

    def test_data_layer_uses_traditional_chinese_only(self):
        sys.path.insert(0, str(ROOT / "tests"))
        try:
            from language_check import SIMPLIFIED_ONLY  # 同 L23 閘同一套字表
        finally:
            sys.path.pop(0)
        bad = sorted({ch for ch in SRC if ch in SIMPLIFIED_ONLY})
        self.assertEqual(bad, [], "數據層出現簡體字")

    def test_bundled_database_is_a_sqlite_snapshot_with_the_tables_the_page_queries(self):
        self.assertEqual(DB.read_bytes()[:15], b"SQLite format 3")
        con = sqlite3.connect(DB)
        try:
            tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
            for t in ("dde_scores", "batch_runs"):
                self.assertIn(t, tables)
            self.assertGreater(con.execute("select count(*) from dde_scores").fetchone()[0], 0)
        finally:
            con.close()

    def test_page_blob_is_still_encrypted(self):
        head = PAGE.read_bytes()[:4096].lower()
        self.assertIn(b"staticrypt", head, "db-browser 明文唔准落 repo（L22 同款斷言）")


@unittest.skipIf(NODE is None, "node 唔在 PATH")
class TestDbBrowserDataRunsInNode(unittest.TestCase):
    """真 sql.js＋真 tsa.db 行晒頁面全部查詢，同 Python sqlite3 逐格對拍。"""

    @classmethod
    def setUpClass(cls):
        cls.out = _run_node()

    def test_whole_file_download_opens_the_database(self):
        self.assertEqual(self.out["bytes"], DB.stat().st_size)
        self.assertEqual(self.out["bytes"], len(DB.read_bytes()))

    def test_every_page_query_matches_python_sqlite3(self):
        o = self.out
        self.assertEqual(sorted(o["query_names"]), sorted(QUERY_NAMES), "頁面查詢清單變咗要同步呢度")
        for name in QUERY_NAMES:
            with self.subTest(query=name):
                res = o["q"][name]
                self.assertEqual(res["columns"], [d[0] for d in _cursor_description(o["sql"][name], o["params"][name])])
                _assert_rows_same(self, res["rows"], _py_rows(o["sql"][name], o["params"][name]), name)

    def test_stats_row_is_the_one_the_page_prints(self):
        row = dict(zip(self.out["q"]["stats"]["columns"], self.out["q"]["stats"]["rows"][0]))
        con = sqlite3.connect(DB)
        try:
            self.assertEqual(row["total_records"], con.execute("select count(*) from dde_scores").fetchone()[0])
            self.assertEqual(row["last_analysis"], con.execute("select max(analysis_date) from dde_scores").fetchone()[0])
        finally:
            con.close()

    def test_ranking_sql_with_and_without_symbol_filter(self):
        o = self.out
        _assert_rows_same(self, o["ranking_all"]["res"]["rows"], _py_rows(o["ranking_all"]["sql"], o["ranking_all"]["params"]), "ranking_all")
        self.assertEqual(o["ranking_all"]["params"], ["v5", 20])
        _assert_rows_same(self, o["ranking_xau"]["res"]["rows"], _py_rows(o["ranking_xau"]["sql"], o["ranking_xau"]["params"]), "ranking_xau")
        self.assertEqual(o["ranking_xau"]["params"], ["v5", "XAUUSD", 5])
        self.assertEqual(o["ranking_v4"]["res"]["rows"], [], "DB 只有 v5；揀 v4 要係空，唔准靜靜雞回 v5 數")
        scores = [r[2] for r in o["ranking_all"]["res"]["rows"]]
        self.assertEqual(scores, sorted(scores, reverse=True), "排名要由高分到低分")
        # 次序唔可以靠「兩邊行同一句 SQL」對拍（一句錯兩邊一齊錯）——用全表分數自己砌出頭 N 名
        self.assertEqual(scores, _top_scores("strategy_version = ?", ["v5"], 20))
        red = [r[2] for r in o["q"]["redCards"]["rows"]]
        self.assertEqual(red, sorted(red, reverse=True), "Red Card 要由高分到低分")
        self.assertEqual(red, _top_scores("red_card = 1", [], 100))
        avg = [r[2] for r in o["q"]["symbolStats"]["rows"]]
        self.assertEqual(avg, sorted(avg, reverse=True), "貨幣對統計要由平均分高到低")
        symbols = [r[0] for r in o["q"]["symbols"]["rows"]]
        self.assertEqual(symbols, sorted(symbols), "貨幣對下拉選單要由 A 到 Z")
        self.assertTrue(all(r[1] == "XAUUSD" for r in o["ranking_xau"]["res"]["rows"]))

    def test_search_and_query_shape(self):
        o = self.out
        _assert_rows_same(self, o["search_eur"]["rows"], _py_rows(o["sql"]["search"], ["%EUR%"] * 3), "search_eur")
        self.assertEqual(o["empty"], {"columns": [], "rows": []})
        self.assertEqual(o["param"], {"columns": ["a", "b"], "rows": [[7, "eight"]]})

    def test_error_paths_say_what_happened(self):
        o = self.out
        self.assertIn("HTTP 404", o["err_404"])
        self.assertIn("不是 SQLite", o["err_html"])
        self.assertIn("sql.js", o["err_nosqljs"])
        self.assertIn("fetch", o["err_nofetch"])

    def test_snapshot_age_never_fakes_freshness(self):
        o = self.out
        self.assertEqual(o["age"], [203, 0, 8, None, None])
        self.assertEqual(o["stale_after"], 7)
        self.assertEqual(o["default_paths"], {"dbUrl": "../data/tsa.db", "wasmUrl": "../js/vendor/sql-wasm.wasm"})
        self.assertRegex(o["sqlite_version"], r"^\d+\.\d+\.\d+$")


if __name__ == "__main__":
    unittest.main()
