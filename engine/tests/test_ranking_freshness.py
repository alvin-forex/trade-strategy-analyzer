"""排名新鮮度（2026-12-16 全站數據更新審查）

被測：scripts/ranking_daily_chain.py（閘 A／閘 B／主流程次序）＋
      scripts/prep_ranking_data.py（meta.data_date）＋ docs/rank_*.js（dataLabel）
背景：排名 .enc 自 11-15 起 61 次 commit 長度不變——04:41／05:30 job 只係重讀同一個
      data/tsa.db 再加密，頁面用 as_of＝now() 扮「數據截至」。呢組測試釘住：
        ① meta 真係帶評分批次日期（data_date），唔係得生成時間；
        ② 評分滯後就唔出貨（閘 A 攔住 → prep／encrypt 都唔行）；
        ③ 寫出嚟嘅 JSON 必須係閘 A 認可嘅嗰個 batch（閘 B）；
        ④ 前端 dataLabel：有 data_date 用 data_date、冇就退 as_of、滯後先出警告。
"""
import importlib.util
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, REPO / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


chain = _load('ranking_daily_chain', 'scripts/ranking_daily_chain.py')
prep = _load('prep_ranking_data', 'scripts/prep_ranking_data.py')

SCHEMA = """
CREATE TABLE dde_scores (
    id INTEGER PRIMARY KEY AUTOINCREMENT, signal_id TEXT, symbol TEXT, type TEXT,
    strategy_version TEXT, batch_run_id TEXT, created_at TEXT, analysis_date TEXT,
    dde_score REAL, win_rate REAL, profit_factor REAL, trades INTEGER,
    total_net_pips REAL, max_dd_pips REAL, avg_hold REAL, red_card INTEGER,
    red_reasons TEXT, ea TEXT, lv TEXT, layers_json TEXT);
CREATE TABLE batch_runs (
    batch_run_id TEXT, strategy_version TEXT, run_date TEXT, status TEXT);
"""


_UNSET = object()


def _db(path: Path, batch: str, run_date, analysis_date=_UNSET, with_batch_runs=True):
    """analysis_date=_UNSET（預設）＝跟 run_date；明確傳 None 先係真係冇。"""
    if analysis_date is _UNSET:
        analysis_date = run_date
    conn = sqlite3.connect(str(path))
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO dde_scores (signal_id, symbol, type, strategy_version, batch_run_id,"
                 " created_at, analysis_date) VALUES ('1','AUDCAD','buy','v5',?,?,?)",
                 (batch, '2026-12-16 05:30:00', analysis_date))
    if with_batch_runs:
        conn.execute("INSERT INTO batch_runs VALUES (?, 'v5', ?, 'completed')", (batch, run_date))
    conn.commit()
    conn.close()


class TestBatchRunDate(unittest.TestCase):
    def test_reads_batch_runs_first(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'tsa.db'
            _db(p, '20261216_053000', '2026-12-16', analysis_date='2000-01-01')
            self.assertEqual(prep.batch_run_date(p, '20261216_053000'), '2026-12-16')

    def test_falls_back_to_analysis_date(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'tsa.db'
            _db(p, 'b1', None, analysis_date='2026-12-15', with_batch_runs=False)
            self.assertEqual(prep.batch_run_date(p, 'b1'), '2026-12-15')

    def test_none_when_db_or_row_missing(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'tsa.db'
            self.assertIsNone(prep.batch_run_date(p, 'b1'))          # DB 唔存在
            _db(p, 'b1', '2026-12-16')
            self.assertIsNone(prep.batch_run_date(p, 'nope'))       # batch 唔存在


class TestPrepMetaDataDate(unittest.TestCase):
    def test_meta_carries_data_date(self):
        sig, ccy, _ = prep.prep([], 'b1', '2026-12-16')
        self.assertEqual(sig['meta']['data_date'], '2026-12-16')
        self.assertEqual(ccy['meta']['data_date'], '2026-12-16')
        self.assertTrue(sig['meta']['as_of'])                        # 生成時間照舊保留

    def test_data_date_defaults_to_none(self):
        sig, ccy, _ = prep.prep([], 'b1')
        self.assertIsNone(sig['meta']['data_date'])
        self.assertIsNone(ccy['meta']['data_date'])


class TestGateA(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = Path(self.tmp.name) / 'tsa.db'
        self.addCleanup(self.tmp.cleanup)
        self.today = date(2026, 12, 16)

    def test_today_passes(self):
        _db(self.p, '20261216_053000', '2026-12-16')
        batch, run_date, err = chain.gate_freshness(self.p, self.today, 0)
        self.assertEqual((batch, run_date, err), ('20261216_053000', '2026-12-16', None))

    def test_stale_blocks(self):
        _db(self.p, '20261114_044100', '2026-11-14')
        batch, run_date, err = chain.gate_freshness(self.p, self.today, 0)
        self.assertEqual(batch, '20261114_044100')
        self.assertIsNotNone(err)
        self.assertIn('滯後 32 日', err)

    def test_max_lag_allows_one_day(self):
        _db(self.p, 'b', '2026-12-15')
        self.assertIsNone(chain.gate_freshness(self.p, self.today, 1)[2])
        self.assertIsNotNone(chain.gate_freshness(self.p, self.today, 0)[2])

    def test_future_date_blocks(self):
        _db(self.p, 'b', str(self.today + timedelta(days=1)))
        self.assertIsNotNone(chain.gate_freshness(self.p, self.today, 5)[2])

    def test_no_db_blocks(self):
        batch, _, err = chain.gate_freshness(self.p, self.today, 5)
        self.assertIsNone(batch)
        self.assertIn('閘 A', err)

    def test_no_run_date_blocks(self):
        _db(self.p, 'b', None, analysis_date=None, with_batch_runs=False)
        self.assertIn('冇 run_date', chain.gate_freshness(self.p, self.today, 5)[2])

    def test_fallback_analysis_date_used_for_gate(self):
        _db(self.p, 'b', None, analysis_date='2026-12-16', with_batch_runs=False)
        self.assertIsNone(chain.gate_freshness(self.p, self.today, 0)[2])

    def test_stale_analysis_date_blocks_when_batch_runs_row_missing(self):
        # 冇 batch_runs 行時唔可以「查唔到當新鮮」——analysis_date 話滯後就係滯後
        _db(self.p, 'b', None, analysis_date='2026-11-14', with_batch_runs=False)
        self.assertIn('滯後 32 日', chain.gate_freshness(self.p, self.today, 0)[2])


class TestGateB(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def _write(self, name, meta):
        (self.out / name).write_text(json.dumps({'meta': meta, 'rows': []}), encoding='utf-8')

    def _ok(self, **over):
        self._write('signal_ranking.json', dict({'batch': 'b1', 'data_date': '2026-12-16'}, **over))
        self._write('ccy_ranking.json', dict({'batch': 'b1', 'data_date': '2026-12-16'}, **over))

    def test_matching_outputs_pass(self):
        self._ok()
        self.assertIsNone(chain.gate_outputs(self.out, 'b1', '2026-12-16'))

    def test_other_batch_blocks(self):
        self._ok(batch='old')
        err = chain.gate_outputs(self.out, 'b1', '2026-12-16')
        self.assertIn('meta.batch', err)

    def test_other_data_date_blocks(self):
        self._ok(data_date='2026-11-14')
        err = chain.gate_outputs(self.out, 'b1', '2026-12-16')
        self.assertIn('meta.data_date', err)

    def test_missing_file_blocks(self):
        self._write('signal_ranking.json', {'batch': 'b1', 'data_date': '2026-12-16'})
        self.assertIn('ccy_ranking.json', chain.gate_outputs(self.out, 'b1', '2026-12-16'))


class TestMainOrder(unittest.TestCase):
    """主流程次序：用假 run（）記低每一步，唔真係行 scorer／node。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.p = Path(self.tmp.name) / 'tsa.db'
        self.out = Path(self.tmp.name) / 'out'
        self.calls = []
        self.score_rc = 0
        self._orig_run = chain.run
        chain.run = self._fake_run
        self.addCleanup(setattr, chain, 'run', self._orig_run)

    def _fake_run(self, cmd):
        # cmd = [python, <腳本路徑>, ...參數]；記低腳本名，其餘原封不動
        step = Path(cmd[1]).name
        self.calls.append(step)
        if step == 'dde_v5_scorer.py':
            return self.score_rc
        if step == 'prep_ranking_data.py':
            db = Path(cmd[cmd.index('--db') + 1])
            batch, run_date = chain.latest_batch(db)
            self.out.mkdir(parents=True, exist_ok=True)
            for name in chain.JSONS:
                (self.out / name).write_text(json.dumps(
                    {'meta': {'batch': batch, 'data_date': run_date}, 'rows': []}), encoding='utf-8')
        return 0

    def _args(self, *extra):
        return ['--db', str(self.p), '--out', str(self.out), *extra]

    def test_stale_db_blocks_before_prep_and_encrypt(self):
        _db(self.p, '20261114_044100', '2026-11-14')
        self.assertEqual(chain.main(['--skip-score', *self._args()]), chain.EXIT_GATE_A)
        self.assertEqual(self.calls, [])

    def test_score_failure_stops_chain(self):
        self.score_rc = 1
        self.assertEqual(chain.main(self._args()), chain.EXIT_SCORE)
        self.assertEqual(self.calls, ['dde_v5_scorer.py'])

    def test_fresh_skip_score_runs_prep_then_encrypt(self):
        _db(self.p, '20261216_053000', str(date.today()))
        self.assertEqual(chain.main(['--skip-score', *self._args()]), 0)
        self.assertEqual(self.calls, ['prep_ranking_data.py', 'encrypt_ranking_json.mjs'])

    def test_full_chain_order(self):
        # 假 scorer「跑完」之後 DB 先會新鮮：先放一個舊 DB，scorer 步驟將佢換成今日
        _db(self.p, '20261114_044100', '2026-11-14')
        orig = self._fake_run

        def fake(cmd):
            rc = orig(cmd)
            if Path(cmd[1]).name == 'dde_v5_scorer.py':
                self.p.unlink()
                _db(self.p, '20261216_053000', str(date.today()))
            return rc

        chain.run = fake
        self.assertEqual(chain.main(self._args()), 0)
        self.assertEqual(self.calls,
                         ['dde_v5_scorer.py', 'prep_ranking_data.py', 'encrypt_ranking_json.mjs'])


class TestFrontendDataLabel(unittest.TestCase):
    """docs/rank_signal.js／rank_ccy.js 嘅 dataLabel：用 node 行抽出嚟嘅函數。"""

    @classmethod
    def setUpClass(cls):
        if not _has_node():
            raise unittest.SkipTest('node 唔喺 PATH')
        # 唔覆寫全域 Date（node -e 係 script 作用域，function Date 會覆寫 globalThis.Date 自咬尾巴）；
        # 改用真實「今日」推 test 資料，預期值喺 Python 這邊用同一個今日計
        cls.today = date.today()
        cls.t0 = cls.today.isoformat()
        cls.t1 = (cls.today - timedelta(days=1)).isoformat()
        cls.t32 = (cls.today - timedelta(days=32)).isoformat()
        cls.results = {}
        for name in ('rank_signal.js', 'rank_ccy.js'):
            src = (REPO / 'docs' / name).read_text(encoding='utf-8')
            a = src.index('var STALE_DAYS')
            b = src.index('function renderMeta')
            js = (src[a:b] +
                  f"\nconst out={{fresh:dataLabel({{data_date:'{cls.t0}',as_of:'{cls.t0} 05:31'}}),"
                  f"lag1:dataLabel({{data_date:'{cls.t1}',as_of:'{cls.t0} 05:31'}}),"
                  f"lag32:dataLabel({{data_date:'{cls.t32}',as_of:'{cls.t0} 05:31'}}),"
                  f"legacy:dataLabel({{as_of:'{cls.t0} 05:30'}}),"
                  "none:dataLabel({})};"
                  "console.log(JSON.stringify(out));")
            r = subprocess.run(['node', '-e', js], capture_output=True, text=True, encoding='utf-8',
                               cwd=str(REPO))
            cls.results[name] = (r, json.loads(r.stdout) if r.returncode == 0 else None)

    def test_both_files_parse_and_agree(self):
        self.assertEqual(set(self.results), {'rank_signal.js', 'rank_ccy.js'})
        for name, (r, out) in self.results.items():
            self.assertEqual(r.returncode, 0, f'{name}: {r.stderr}')
            self.assertIsNotNone(out, name)
        a, b = self.results['rank_signal.js'][1], self.results['rank_ccy.js'][1]
        self.assertEqual(a, b, '兩個檔嘅 dataLabel 行為必須一致')

    def test_labels(self):
        out = self.results['rank_signal.js'][1]
        self.assertEqual(out['fresh'], {'dd': self.t0, 'warn': ''})
        self.assertEqual(out['lag1'], {'dd': self.t1, 'warn': ''})          # 滯後 1 日唔嚇人
        self.assertIn('已滯後 32 日', out['lag32']['warn'])
        self.assertEqual(out['lag32']['dd'], self.t32)
        self.assertEqual(out['legacy'], {'dd': self.t0 + ' 05:30', 'warn': ''})  # 舊 JSON（冇 data_date）退回 as_of
        self.assertEqual(out['none'], {'dd': '—', 'warn': ''})


def _has_node():
    try:
        return subprocess.run(['node', '--version'], capture_output=True).returncode == 0
    except OSError:
        return False


if __name__ == '__main__':
    unittest.main()
