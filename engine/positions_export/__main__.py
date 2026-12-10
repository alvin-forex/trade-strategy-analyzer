"""``python -m engine.positions_export <csv> [<csv> ...]`` — 驗一份 EA 匯出。

Collector 落庫前跑呢個；非零 exit code 即唔准入庫。
刻意**唔**提供 ``--now`` 以外嘅時間換算：``as_of`` 係伺服器時間字面值，
餵一個 UTC 嘅 now 入去只會得到一個似樣但錯嘅 age。
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from typing import List, Optional

from . import PositionsCsvError, read_positions_csv, validate_positions


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="engine.positions_export", description=__doc__)
    ap.add_argument("paths", nargs="+", help="forex_positions*.csv")
    ap.add_argument("--account", type=int, default=None, help="宣稱嘅帳戶；混帳戶即 fail")
    ap.add_argument("--max-age-minutes", type=float, default=30.0)
    ap.add_argument("--now", default=None,
                    help="伺服器時間 'YYYY-MM-DD HH:MM[:SS]'；唔畀就跳過新鮮度檢查")
    args = ap.parse_args(argv)

    now: Optional[datetime] = None
    if args.now:
        try:
            now = datetime.strptime(args.now.strip().replace(".", "-"), "%Y-%m-%d %H:%M:%S")
        except ValueError:
            try:
                now = datetime.strptime(args.now.strip().replace(".", "-"), "%Y-%m-%d %H:%M")
            except ValueError:
                print(f"--now 格式無法解析：{args.now!r}", file=sys.stderr)
                return 2

    worst = 0
    for path in args.paths:
        try:
            rows = read_positions_csv(path)
        except (PositionsCsvError, OSError) as exc:
            print(f"FAIL {path}: {exc}", file=sys.stderr)
            worst = max(worst, 1)
            continue
        rep = validate_positions(rows, expected_account=args.account,
                                 max_age_minutes=args.max_age_minutes, now=now)
        print(f"{'OK  ' if rep.ok else 'FAIL'} {path}: {rep.summary()}")
        if not rep.ok:
            worst = max(worst, 1)
    return worst


if __name__ == "__main__":
    raise SystemExit(main())
