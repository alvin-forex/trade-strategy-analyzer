#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ranking_daily_chain.py — 排名日鏈一條龍（評分 → 新鮮度閘 → prep → 閘 → 加密）

背景（2026-12-16 全站數據更新審查）：Signal／CCY 排名自 11-15 起冇真更新——
04:41／05:30 兩個 job 只係重讀同一個 data/tsa.db 再加密（as_of＝now（）），評分 batch
本身 11-13 人手跑過一次之後就冇排程。本腳本補返缺失嘅「評分」步驟，並且出貨前閘新鮮度。

步驟（repo root 行）：
  ① dde_v5_scorer.py         讀 samples/＋downloads/ CSV → 評分 → 寫 data/tsa.db（新 batch）
  ② 閘 A                      dde_scores 最新 v5 batch 嘅 run_date 必須夠新（預設＝今日）
  ③ prep_ranking_data.py      → docs/data/{signal,ccy}_ranking.json（meta 帶 data_date）
  ④ 閘 B                      兩個 JSON 嘅 meta.batch／meta.data_date 必須等於閘 A 攞到嘅值
  ⑤ encrypt_ranking_json.mjs  → docs/data/*.json.enc（需 TSA_PW_FILE；腳本自己解密自驗）
任一步失敗即非零退出、唔出貨：閘 A 失敗時 ③⑤ 唔會行，舊 .enc 原封不動。

用法：
  python3 scripts/ranking_daily_chain.py                    # 日鏈（cron 用）
  python3 scripts/ranking_daily_chain.py --max-lag-days 1   # 容許滯後 1 日
  python3 scripts/ranking_daily_chain.py --skip-score       # DB 已新鮮，只做 ③④⑤
退出碼：0 成功｜2 評分失敗｜3 閘 A｜4 prep 失敗｜5 閘 B｜6 加密失敗
依賴：Python 3＋Node >= 18（加密腳本）；零第三方套件。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DB = REPO / 'data' / 'tsa.db'
OUT = REPO / 'docs' / 'data'
JSONS = ('signal_ranking.json', 'ccy_ranking.json')

EXIT_SCORE, EXIT_GATE_A, EXIT_PREP, EXIT_GATE_B, EXIT_ENCRYPT = 2, 3, 4, 5, 6


def run(cmd: list[str]) -> int:
    print('$ ' + ' '.join(str(c) for c in cmd), flush=True)
    return subprocess.run([str(c) for c in cmd], cwd=str(REPO)).returncode


# ── 閘 A：DB 入面 prep 會讀嘅嗰個 batch 有幾新 ─────────────────────────────
def latest_batch(db_path: Path) -> tuple[str | None, str | None]:
    """回 (batch_id, run_date)。batch_id 同 prep_ranking_data.load_batch 同一條查詢
    （dde_scores 最新 v5 batch）；run_date 先查 batch_runs，冇就退用 dde_scores.analysis_date。"""
    if not db_path.exists():
        return None, None
    conn = sqlite3.connect(str(db_path))
    try:
        cur = conn.cursor()
        cur.execute("SELECT batch_run_id FROM dde_scores WHERE strategy_version='v5' "
                    'ORDER BY created_at DESC, id DESC LIMIT 1')
        row = cur.fetchone()
        if not row:
            return None, None
        batch = row[0]
        cur.execute("SELECT run_date FROM batch_runs WHERE batch_run_id=? AND strategy_version='v5'",
                    (batch,))
        r = cur.fetchone()
        if r and r[0]:
            return batch, str(r[0])
        cur.execute("SELECT MAX(analysis_date) FROM dde_scores "
                    "WHERE batch_run_id=? AND strategy_version='v5'", (batch,))
        r = cur.fetchone()
        return batch, (str(r[0]) if r and r[0] else None)
    except sqlite3.Error as e:
        print(f'   讀 DB 出錯：{e}')
        return None, None
    finally:
        conn.close()


def parse_day(s: str | None) -> date | None:
    try:
        return datetime.strptime(str(s)[:10], '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return None


def gate_freshness(db_path: Path, today: date, max_lag_days: int) -> tuple[str | None, str | None, str | None]:
    """回 (batch, run_date, 錯誤訊息)。錯誤訊息係 None＝過閘。"""
    batch, run_date = latest_batch(db_path)
    if not batch:
        return None, None, f'❌ 閘 A：{db_path} 冇 v5 評分數據（scorer 未跑過？）'
    d = parse_day(run_date)
    if d is None:
        return batch, run_date, f'❌ 閘 A：batch {batch} 冇 run_date（batch_runs 同 analysis_date 都冇）'
    lag = (today - d).days
    if lag < 0 or lag > max_lag_days:
        return batch, run_date, (f'❌ 閘 A：batch {batch} run_date={run_date} 滯後 {lag} 日'
                                 f'（上限 {max_lag_days}）——評分冇更新，唔出貨')
    print(f'✅ 閘 A：batch {batch} run_date={run_date}（滯後 {lag} 日，上限 {max_lag_days}）')
    return batch, run_date, None


# ── 閘 B：寫咗出嚟嘅 JSON 真係用嗰個 batch ─────────────────────────────────
def gate_outputs(out_dir: Path, batch: str, run_date: str) -> str | None:
    for name in JSONS:
        p = out_dir / name
        if not p.exists():
            return f'❌ 閘 B：{p} 唔存在'
        try:
            meta = json.loads(p.read_text(encoding='utf-8'))['meta']
        except (ValueError, KeyError, OSError) as e:
            return f'❌ 閘 B：{p} 讀唔到 meta（{e}）'
        if meta.get('batch') != batch:
            return f'❌ 閘 B：{name} meta.batch={meta.get("batch")!r} ≠ DB batch {batch!r}'
        if str(meta.get('data_date') or '') != str(run_date or ''):
            return f'❌ 閘 B：{name} meta.data_date={meta.get("data_date")!r} ≠ run_date {run_date!r}'
    print(f'✅ 閘 B：兩個 JSON meta.batch={batch} data_date={run_date}')
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--db', default=str(DB))
    ap.add_argument('--out', default=str(OUT))
    ap.add_argument('--max-lag-days', type=int, default=0,
                    help='閘 A 容許嘅滯後日數（預設 0＝batch 必須係今日）')
    ap.add_argument('--skip-score', action='store_true', help='唔行 ①，由閘 A 開始')
    args = ap.parse_args(argv)

    db_path, out_dir = Path(args.db), Path(args.out)
    today = date.today()
    print(f'== ranking_daily_chain {datetime.now():%Y-%m-%d %H:%M:%S} ==')

    if not args.skip_score:
        if run([sys.executable, REPO / 'dde_v5_scorer.py']) != 0:
            print('❌ ① 評分失敗（dde_v5_scorer.py 非零退出）')
            return EXIT_SCORE

    batch, run_date, err = gate_freshness(db_path, today, args.max_lag_days)
    if err:
        print(err)
        return EXIT_GATE_A

    if run([sys.executable, REPO / 'scripts' / 'prep_ranking_data.py',
            '--db', db_path, '--out', out_dir]) != 0:
        print('❌ ③ prep 失敗')
        return EXIT_PREP

    err = gate_outputs(out_dir, batch, run_date)
    if err:
        print(err)
        return EXIT_GATE_B

    if run(['node', REPO / 'scripts' / 'encrypt_ranking_json.mjs']) != 0:
        print('❌ ⑤ 加密失敗（TSA_PW_FILE／Node？）')
        return EXIT_ENCRYPT

    print(f'✅ 排名日鏈完成：batch {batch} data_date={run_date} → {out_dir}/*.json.enc')
    return 0


if __name__ == '__main__':
    sys.exit(main())
