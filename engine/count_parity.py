"""count 模型的對拍入口：可重現命令（OC 2026-12-01 08:40 §三 要求）。

為咩要另開一個入口
------------------
`engine/count_power.py` 只做單一時點的純函數；`engine/clone_panel.py` 餵佢的是
**RSI/ATR 加權**的 `bt_core.compute_power_history`。要驗 count 模型就要一條
唔經 `clone_panel` 的路徑，否則兩邊同源，對拍只會證明自己等於自己。

本模組提供：

1. :func:`fold_closes` —— 由 M1 折成指定 TF 的 close 序列（**含 forming bar**），
   係 `clone_panel.build_h1_data` 之外的第二個實作，用嚟互相對照。
2. :func:`evaluate` —— 逐時點計 count power、同真值比對，出命中／平均差／
   相關係數／迴歸斜率。
3. CLI —— OC 可以照抄命令自己跑，數字必須能逐位重現。

口徑（三個自由度，全部**由參數明示**，冇預設）
----------------------------------------------
``epoch_offset_hours``
    M1 dump 的時間欄 = 真 UTC + offset。實測 AC 單日批（`iso_utc` 欄）
    offset = **−4**：維護缺口落在 `iso_utc` 17:54→18:15，對應 server 23:54→00:15、
    即真 UTC 21:54→22:15 ⇒ `iso_utc` = 真 UTC − 4。
``truth_offset_hours``
    真值牆上時間 = 真 UTC + offset（MT4 server 冬令 = +2）。
``c``
    比較次數。50 份 `.dat` 全量解碼證實恆定 **9**。
``include_forming`` / ``closed_only``
    現值用邊根 bar：`forming` 用 target 所在桶截至 target 分鐘的 close；
    `closed` 只用 target 之前最後一個完整桶。
"""
from __future__ import annotations

import csv
import datetime as dt
import math
import os
import sys
from typing import Dict, List, Optional, Sequence, Tuple

from .count_power import CURRENCIES_9, COMPARE_COUNT, power_at, quantise

TF_MINUTES: Dict[str, int] = {
    "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440,
}


class FoldError(ValueError):
    """M1 序列不足或 target 落在覆蓋範圍外。"""


def _parse_truth_epoch(label: str, truth_offset_hours: int) -> int:
    """真值 ``YYYY.MM.DD HH:MM``（server 牆上時間）-> 真 UTC epoch 秒。"""
    s = label.strip().replace(".", "-")
    parsed = dt.datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=dt.timezone.utc)
    return int(parsed.timestamp()) - int(truth_offset_hours) * 3600


def _epoch_close(row: tuple) -> Tuple[int, float]:
    """由一列 M1 取 ``(epoch, close)``。

    兩種列格式都要食得住：`load_m1_dir` 出的是 ``(epoch, o, h, l, c)``，
    測試／輕量路徑可能只給 ``(epoch, close)``。
    """
    if len(row) == 2:
        return int(row[0]), float(row[1])
    return int(row[0]), float(row[-1])


def fold_closes(series: Sequence[tuple], tf: str, target_utc: int,
                include_forming: bool = True) -> List[float]:
    """M1 ``(epoch, close)`` -> 指定 TF 的 close 序列（升序）。

    ``include_forming=False`` 時只收 target 之前**完整結束**的桶。

    每個桶取桶內最後一根 M1 的 close（`include_forming=True` 時最後一桶可能未滿）。
    桶邊界 = `epoch - epoch % (tf_minutes*60)`，即 UTC 整點對齊。
    """
    minutes = TF_MINUTES.get(tf.upper())
    if minutes is None:
        raise FoldError(f"unsupported timeframe {tf!r}; known: {sorted(TF_MINUTES)}")
    width = minutes * 60
    rows = [_epoch_close(r) for r in series]
    if not rows:
        raise FoldError("empty M1 series")
    target_bucket = target_utc - target_utc % width
    limit = target_utc if include_forming else target_bucket - 1
    buckets: Dict[int, float] = {}
    for epoch, close in rows:
        if epoch > limit:
            break
        buckets[epoch - epoch % width] = close
    if not buckets:
        raise FoldError(f"no M1 bar at or before target bucket {target_bucket}")
    if include_forming and target_bucket not in buckets:
        # target 所在桶一根 M1 都冇 ⇒ 唔可以靜靜用上一個桶當 forming
        raise FoldError(
            f"no M1 bar inside target bucket {target_bucket}; refusing to "
            f"substitute an earlier bucket")
    return [buckets[k] for k in sorted(buckets)]


def _pearson_slope(xs: Sequence[float], ys: Sequence[float]) -> Tuple[float, float]:
    n = len(xs)
    if n < 3:
        return float("nan"), float("nan")
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    if sxx <= 0 or syy <= 0:
        return float("nan"), float("nan")
    return sxy / math.sqrt(sxx * syy), sxy / sxx


def evaluate(m1: Dict[str, Sequence[tuple]],
             truth_rows: Sequence[Tuple[str, Dict[str, float]]],
             instruments: Sequence[str],
             truth_offset_hours: int,
             tf: str = "H1",
             c: int = COMPARE_COUNT,
             include_forming: bool = True) -> dict:
    """逐時點計 count power 同真值比對。

    回傳 dict：``hits`` / ``total`` / ``mean_gap`` / ``corr`` / ``slope`` /
    ``per_target``（每個時點的 clone 與 truth 逐幣值）。
    """
    hits = 0
    total = 0
    gaps: List[float] = []
    xs: List[float] = []
    ys: List[float] = []
    per_target: List[dict] = []
    for label, truth in truth_rows:
        target_utc = _parse_truth_epoch(label, truth_offset_hours)
        closes: Dict[str, List[float]] = {}
        for inst in instruments:
            series = m1.get(inst)
            if not series:
                continue
            try:
                closes[inst] = fold_closes(series, tf, target_utc, include_forming)
            except FoldError:
                continue
        index = {inst: len(s) - 1 for inst, s in closes.items()}
        got = power_at(closes, index, list(closes.keys()), c)
        row_clone: Dict[str, Optional[float]] = {}
        row_gap: Dict[str, Optional[float]] = {}
        for ccy in CURRENCIES_9:
            value = got.get(ccy)
            if value is None:
                row_clone[ccy] = None
                row_gap[ccy] = None
                continue
            q = quantise(value)
            row_clone[ccy] = q
            truth_v = truth.get(ccy)
            if truth_v is None:
                row_gap[ccy] = None
                continue
            delta = abs(q - truth_v)
            row_gap[ccy] = delta
            total += 1
            gaps.append(delta)
            xs.append(truth_v)
            ys.append(q)
            if delta <= 1e-9:
                hits += 1
        per_target.append({"time": label, "clone": row_clone,
                           "truth": dict(truth), "gap": row_gap})
    corr, slope = _pearson_slope(xs, ys)
    return {
        "hits": hits,
        "total": total,
        "mean_gap": (sum(gaps) / len(gaps)) if gaps else float("nan"),
        "corr": corr,
        "slope": slope,
        "per_target": per_target,
    }


def read_truth(path: str) -> List[Tuple[str, Dict[str, float]]]:
    """讀真值 CSV（時間欄 + ``tf`` + 9 幣）。

    時間欄認 ``time`` / ``timestamp`` / ``server_time`` 三種寫法——AC 三批交付
    分別用過（11-26 批 ``time``、11-30 與 12-01 批 ``server_time``）。
    只認前兩個會令後兩批靜靜讀出 0 行，把「有料」誤判成「冇料」。
    """
    out: List[Tuple[str, Dict[str, float]]] = []
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            label = (row.get("time") or row.get("timestamp")
                     or row.get("server_time") or "").strip()
            if not label:
                continue
            values: Dict[str, float] = {}
            for ccy in CURRENCIES_9:
                raw = (row.get(ccy) or "").strip()
                if raw:
                    values[ccy] = float(raw)
            out.append((label, values))
    return out


def summarise(result: dict, epoch_offset_hours: int, shift: Optional[int],
              tf: str, c: int, include_forming: bool) -> str:
    """一行摘要（可貼入信件，含全部口徑參數）。"""
    mode = "forming" if include_forming else "closed"
    return (
        f"c={c} tf={tf} mode={mode} epoch_offset={epoch_offset_hours:+d} "
        f"shift={shift if shift is not None else '-'} | "
        f"hit {result['hits']}/{result['total']} "
        f"mean_gap {result['mean_gap']:.4f} "
        f"corr {result['corr']:.4f} slope {result['slope']:.4f}"
    )


def build_parser():
    import argparse
    p = argparse.ArgumentParser(
        prog="python -m engine.count_parity",
        description="count 模型對拍（可重現命令；全部口徑參數必填，冇預設）")
    p.add_argument("--m1-dir", required=True, help="M1 dump 目錄")
    p.add_argument("--truth", required=True, help="真值 CSV（time,tf,9 幣）")
    p.add_argument("--symbols", required=True,
                   help="逗號分隔 instrument 清單（33 隻常見；唔准留空）")
    p.add_argument("--epoch-offset-hours", type=int, required=True,
                   help="M1 時間欄 = 真UTC + offset（AC 單日批實測 −4）")
    p.add_argument("--truth-offset-hours", type=int, required=True,
                   help="真值牆上時間 = 真UTC + offset（MT4 server 冬令 +2）")
    p.add_argument("--tf", default="H1", choices=sorted(TF_MINUTES))
    p.add_argument("--c", type=int, default=COMPARE_COUNT,
                   help="比較次數（.dat 證實恆定 9）")
    p.add_argument("--closed-only", action="store_true",
                   help="只用 target 之前完整結束的桶（預設含 forming bar）")
    p.add_argument("--limit", type=int, default=0,
                   help="只跑前 N 個時點（0 = 全部）")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    from .clone_panel import load_m1_dir

    args = build_parser().parse_args(argv)
    symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
    if not symbols:
        print("ERROR: --symbols 唔可以留空", file=sys.stderr)
        return 2

    m1 = load_m1_dir(args.m1_dir, symbols, args.epoch_offset_hours)
    missing = [s for s in symbols if s not in m1]
    if missing:
        print(f"WARN: {len(missing)} 隻冇 M1 dump，會令部分貨幣分母不足："
              f"{', '.join(missing)}", file=sys.stderr)

    truth_rows = read_truth(args.truth)
    if args.limit:
        truth_rows = truth_rows[:args.limit]

    result = evaluate(m1, truth_rows, symbols, args.truth_offset_hours,
                      tf=args.tf, c=args.c,
                      include_forming=not args.closed_only)
    print(summarise(result, args.epoch_offset_hours, None, args.tf, args.c,
                    not args.closed_only))
    print()
    header = "time".ljust(17) + "".join(f"{c:>14}" for c in CURRENCIES_9)
    print(header)
    print("-" * len(header))
    for row in result["per_target"]:
        line = row["time"].ljust(17)
        for ccy in CURRENCIES_9:
            q = row["clone"].get(ccy)
            t = row["truth"].get(ccy)
            if q is None:
                line += f"{'—':>14}"
            else:
                line += f"{f'{q:.2f}/{t:.2f}':>14}"
        print(line)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
