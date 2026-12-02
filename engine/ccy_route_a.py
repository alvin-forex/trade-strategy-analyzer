"""路線 A 診斷：逐幣殘差（signed）同跳動幅度比值。

「路線 A」原本假設 CAD 有**常數偏移**、XAU 係 clone **跳得太多**。呢個模組只做量測，
唔做修正——輸出係證據，唔係結論。所有數字都可由 (M1 dump, 真值 CSV, 兩個 offset)
完全重現，冇任何預設假設藏喺代碼入面。

用法::

    python -m engine.ccy_route_a --m1-dir <dir> --truth <csv> \
        --epoch-offset-hours -4 --truth-offset-hours 2

輸出：
* 每幣 ``signed_mean``（clone − truth，正 = clone 偏高）、``sd``、``min``/``max``
* 每幣相鄰時點跳動 ``Σ|Δ|`` 比值（clone / truth）
* 總體 ``hits`` / ``mean_gap`` / ``corr`` / ``slope``

⚠️ 單位紀律：真值係 0..9 刻度、2dp。任何「+8.60」之類嘅數字，如果唔講明係邊個
刻度（0..9 / 0..100 / count 0..9 次），就唔可以同本模組輸出直接比較。本模組
一律輸出 **0..9 刻度**，並喺 :func:`format_report` 標題寫明。
"""

from __future__ import annotations

import argparse
from typing import Dict, List, Optional, Sequence

from .count_parity import CURRENCIES_9, evaluate, read_truth
from .parity_instruments import PARITY_UNIVERSE

SCALE_NOTE = "刻度：0..9（真值 panel 同 clone 同刻度，2dp）"


class RouteAError(ValueError):
    """輸入不足或參數唔合法。"""


def _mean(xs: Sequence[float]) -> float:
    return sum(xs) / len(xs) if xs else float("nan")


def _pstdev(xs: Sequence[float]) -> float:
    if not xs:
        return float("nan")
    m = _mean(xs)
    return (sum((x - m) ** 2 for x in xs) / len(xs)) ** 0.5


def residuals(per_target: Sequence[dict], ccy: str) -> List[float]:
    """逐時點 signed 殘差（clone − truth），略過任何一邊缺值嘅時點。"""
    out: List[float] = []
    for row in per_target:
        cv = row["clone"].get(ccy)
        tv = row["truth"].get(ccy)
        if cv is None or tv is None:
            continue
        out.append(round(cv - tv, 4))
    return out


def jump_ratio(per_target: Sequence[dict], ccy: str) -> Optional[float]:
    """相鄰時點 Σ|Δ| 比值（clone / truth）。truth 冇跳動時回 ``None``。

    「clone 跳得太多」嘅直接量度：比值 > 1 = clone 每步震得比原作厲害。
    """
    clone_steps: List[float] = []
    truth_steps: List[float] = []
    for a, b in zip(per_target, per_target[1:]):
        ca, cb = a["clone"].get(ccy), b["clone"].get(ccy)
        ta, tb = a["truth"].get(ccy), b["truth"].get(ccy)
        if None in (ca, cb, ta, tb):
            continue
        clone_steps.append(abs(cb - ca))
        truth_steps.append(abs(tb - ta))
    denom = sum(truth_steps)
    if not truth_steps or denom == 0:
        return None
    return sum(clone_steps) / denom


def build_report(result: dict) -> Dict[str, object]:
    """由 :func:`engine.count_parity.evaluate` 結果砌出逐幣報告。"""
    per_target = result.get("per_target") or []
    if not per_target:
        raise RouteAError("per_target 係空——真值同 M1 冇任何重疊時點")
    per_ccy: Dict[str, dict] = {}
    for ccy in CURRENCIES_9:
        g = residuals(per_target, ccy)
        per_ccy[ccy] = {
            "n": len(g),
            "signed_mean": _mean(g) if g else None,
            "sd": _pstdev(g) if g else None,
            "min": min(g) if g else None,
            "max": max(g) if g else None,
            "jump_ratio": jump_ratio(per_target, ccy),
        }
    return {
        "scale": "0-9",
        "targets": len(per_target),
        "hits": result.get("hits"),
        "total": result.get("total"),
        "mean_gap": result.get("mean_gap"),
        "corr": result.get("corr"),
        "slope": result.get("slope"),
        "per_ccy": per_ccy,
    }


def format_report(report: dict) -> str:
    """人類可讀表（Markdown）。"""
    lines = [
        f"路線 A 殘差（{SCALE_NOTE}）",
        "",
        "| 幣 | n | signed_mean | sd | min | max | 跳動比 clone/truth |",
        "|---|---|---|---|---|---|---|",
    ]
    for ccy, row in report["per_ccy"].items():
        def fmt(v, spec=".3f"):
            return "—" if v is None else format(v, spec)
        jr = row["jump_ratio"]
        lines.append(
            f"| {ccy} | {row['n']} | {fmt(row['signed_mean'])} | {fmt(row['sd'])} | "
            f"{fmt(row['min'])} | {fmt(row['max'])} | "
            f"{'—' if jr is None else format(jr, '.2f')} |")
    lines += [
        "",
        f"總體：hits {report['hits']}/{report['total']}、"
        f"mean_gap {report['mean_gap']:.4f}、corr {report['corr']:.4f}、"
        f"slope {report['slope']:.4f}（{report['targets']} 個時點）",
    ]
    return "\n".join(lines)


def run(m1_dir: str, truth_path: str, epoch_offset_hours: int,
        truth_offset_hours: int, symbols: Sequence[str] = PARITY_UNIVERSE,
        tf: str = "H1", c: int = 9, include_forming: bool = True) -> dict:
    """端到端：讀料 → 對拍 → 逐幣報告。"""
    from .clone_panel import load_m1_dir

    m1 = load_m1_dir(m1_dir, list(symbols), epoch_offset_hours)
    missing = [s for s in symbols if s not in m1]
    truth = read_truth(truth_path)
    result = evaluate(m1, truth, list(symbols), truth_offset_hours, tf=tf, c=c,
                      include_forming=include_forming)
    report = build_report(result)
    report["missing_symbols"] = missing
    return report


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m engine.ccy_route_a",
        description="路線 A 逐幣殘差量測（零預設；全部口徑參數必填）")
    p.add_argument("--m1-dir", required=True)
    p.add_argument("--truth", required=True)
    p.add_argument("--epoch-offset-hours", type=int, required=True)
    p.add_argument("--truth-offset-hours", type=int, required=True)
    p.add_argument("--tf", default="H1")
    p.add_argument("--c", type=int, default=9)
    p.add_argument("--closed-only", action="store_true")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    report = run(args.m1_dir, args.truth, args.epoch_offset_hours,
                 args.truth_offset_hours, tf=args.tf, c=args.c,
                 include_forming=not args.closed_only)
    if report["missing_symbols"]:
        print(f"WARN: {len(report['missing_symbols'])} 隻冇 M1："
              f"{', '.join(report['missing_symbols'])}")
    print(format_report(report))
    return 0


if __name__ == "__main__":                       # pragma: no cover - CLI
    import sys

    sys.exit(main())
