"""Reference model of the ORIGINAL MT4 "Martingale Scanner v1.00" panel.

Why this module exists
----------------------
The original is a protected MT4 indicator (.ex4), so its Scan Summary cannot be
read from code. This module is the wave engine recovered from two screenshots
of the original panel, every number reproduced from raw bars:

    2026-11-18  EURUSD H1  bars of the MT4 chart (dump)        26 / 26 cells
    2026-12-12  EURAUD H1  MT5 feed of this machine           15 / 26 cells

Both screenshots are transcribed in ``evidence/scanner/panel_truth.json``.

Rules
-----
Marked [V] = changing it breaks the EURUSD panel; [A] = assumed, the two
screenshots contain no case that can tell (see the mutation list in the README
of ``engine/martingale_scanner``).

1. Window. [V] "Past X Bars" = the last X bars including the forming bar.
   "Date Range" = bars whose OPEN time satisfies start <= t < end (end exclusive).
2. ZigZag = the MetaQuotes algorithm (``engine/zigzag.py``), computed inside the
   window only.
3. [V] Merge Percentage = extreme-aware continuation (``engine/merge.py``,
   ``merge_pivots_cont``); drop-next gives 14 / 26, pre / post give 0 / 26.
4. [V] Tiers are split by COUNT of segments (80% / 15%, the rest is Crazy).
   [A] The counts are rounded half-up (39.2 -> 39, 8.7 -> 9: no .5 case occurs).
5. [V] Total / Average / Longest / Shortest per tier, Longest and Shortest
   chosen by BARS, the pips read off that wave.
   [A] A tie on bars goes to the later wave (no tie occurs).
   [A] Values are rounded half-up to one decimal (no x.x5 value occurs, so
   half-up cannot be told from half-even on this evidence).
6. Range edges. [V] Normal low = the smallest RAW zig-zag leg (not a merged
   leg); Normal high = the smallest Medium wave, truncated (110.7 -> 110);
   Medium high = the largest Medium wave rounded (128.5 -> 129);
   Crazy high = the largest wave rounded (249.7 -> 250).
   [A] Normal low is truncated (the value is 12.0, so floor and round agree).

The second screenshot (EURAUD 2026-12-12)
-----------------------------------------
The model is exact on the class counts and on all eight Crazy cells; every miss
is in the Normal / Medium class or in the edges e0 / e1. The original panel
reads the history of the MT4 chart it was dropped on, which this machine does
not have: the MT4 ``.hst`` file and the MT5 feed disagree on 143 of their 990
common H1 bars (MT5 lows up to 32.6 pips lower). On ".hst + MT5 tail" bars the
score is 17 / 26. So the remaining gap is a data-feed difference, not an
algorithm difference -- that is an inference: it can only be closed with the
bars of the MT4 chart that produced the screenshot.

``engine/martingale_scanner/MartingaleScanner_OrigClone.mq5`` is this module
translated to MQL5; ``tests/test_scanner_orig.py`` pins both to the screenshots.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import List, Sequence

from .bar import Bar
from .merge import merge_pivots_cont
from .zigzag import Pivot, zigzag

TIER_NAMES = ("Normal", "Medium", "Crazy")


def half_up(x: float, nd: int = 1) -> float:
    """Round half-up on the shortest decimal text of ``x`` (58.65 -> 58.7).

    Same construction as ``HuRoundScaled`` in the MQL5 clone, so the two
    cannot disagree: take the shortest text with at most 17 decimal places
    that reads back to the same double (Python's ``repr`` needs 18 places or
    more only for values below 0.1), then the first dropped digit decides.
    """
    a = abs(float(x))
    if a > 1.0e15:  # same guard as the MQL5 clone: such values never occur
        return float(x)
    text = format(a, ".17f")
    for p in range(18):
        text = format(a, f".{p}f")
        if float(text) == a:
            break
    q = Decimal(1).scaleb(-nd)
    out = float(Decimal(text).quantize(q, rounding=ROUND_HALF_UP))
    return -out if x < 0 else out


@dataclass(frozen=True)
class TierStat:
    """One class of the Scan Summary (all pips / averages already half-up)."""

    count: int
    total_bars: int
    total_pips: float
    avg_bars: float
    avg_pips: float
    long_bars: int
    long_pips: float
    short_bars: int
    short_pips: float
    max_amp: float  # not displayed; used for the range edges


@dataclass(frozen=True)
class ScanSummary:
    """Scan Summary of the original scanner as data (text is built separately)."""

    first_bar: str
    last_bar: str
    n_bars: int
    raw_pivots: int
    waves: int
    counts: tuple  # (Normal, Medium, Crazy)
    tiers: tuple  # TierStat | None per tier
    edges: tuple  # (Normal low, Normal high, Medium high, Crazy high)
    start_idx: tuple
    end_idx: tuple
    amp: tuple  # amplitude in pips, unrounded
    bars: tuple
    dir: tuple  # +1 up wave, -1 down wave
    tier: tuple
    merged: tuple  # the merged pivot chain


def summary(
    bars: Sequence[Bar],
    shares: Sequence[int] = (80, 15, 5),
    merge_pct: float = 35.0,
    depth: int = 12,
    deviation_points: int = 5,
    backstep: int = 3,
    point: float = 1e-5,
    pip: float = None,
) -> ScanSummary:
    """Return the Scan Summary the original panel shows for ``bars``.

    ``bars`` is the analysis window itself (already sliced, chronological).
    """
    if pip is None:
        pip = point * 10.0
    empty = ScanSummary(
        first_bar=bars[0].time_label if bars else "",
        last_bar=bars[-1].time_label if bars else "",
        n_bars=len(bars),
        raw_pivots=0,
        waves=0,
        counts=(0, 0, 0),
        tiers=(None, None, None),
        edges=(0, 0, 0, 0),
        start_idx=(), end_idx=(), amp=(), bars=(), dir=(), tier=(), merged=(),
    )
    if len(bars) < 2:
        return empty

    piv = zigzag(bars, depth, deviation_points, backstep, point)
    merged = merge_pivots_cont(piv, merge_pct)
    n = len(merged) - 1
    start_idx, end_idx, amp, nbars, dirs = [], [], [], [], []
    for a, b in zip(merged[:-1], merged[1:]):
        start_idx.append(a.idx)
        end_idx.append(b.idx)
        amp.append(abs(b.price - a.price) / pip)
        nbars.append(b.idx - a.idx)
        dirs.append(1 if b.price > a.price else -1)
    if n < 1:
        return ScanSummary(
            first_bar=bars[0].time_label, last_bar=bars[-1].time_label, n_bars=len(bars),
            raw_pivots=len(piv), waves=0, counts=(0, 0, 0), tiers=(None, None, None),
            edges=(0, 0, 0, 0), start_idx=(), end_idx=(), amp=(), bars=(), dir=(),
            tier=(), merged=tuple(merged),
        )

    order = sorted(range(n), key=lambda i: (amp[i], i))
    tot = shares[0] + shares[1] + shares[2]
    c0 = int(half_up(n * shares[0] / tot, 0)) if tot else 0
    c1 = int(half_up(n * shares[1] / tot, 0)) if tot else 0
    if n >= 3:
        if c0 < 1:
            c0 = 1
        if c1 < 1:
            c1 = 1
        if n - c0 - c1 < 1:
            if c0 > n - 2:
                c0 = n - 2
            if c1 > n - c0 - 1:
                c1 = n - c0 - 1
    tier = [0] * n
    for rank, i in enumerate(order):
        tier[i] = 0 if rank < c0 else (1 if rank < c0 + c1 else 2)

    tiers: List = []
    for t in range(3):
        members = [i for i in range(n) if tier[i] == t]
        if not members:
            tiers.append(None)
            continue
        il = ish = members[0]
        for i in members[1:]:
            if nbars[i] >= nbars[il]:
                il = i
            if nbars[i] <= nbars[ish]:
                ish = i
        tiers.append(
            TierStat(
                count=len(members),
                total_bars=sum(nbars[i] for i in members),
                total_pips=half_up(sum(amp[i] for i in members)),
                avg_bars=half_up(sum(nbars[i] for i in members) / len(members)),
                avg_pips=half_up(sum(amp[i] for i in members) / len(members)),
                long_bars=nbars[il],
                long_pips=half_up(amp[il]),
                short_bars=nbars[ish],
                short_pips=half_up(amp[ish]),
                max_amp=max(amp[i] for i in members),
            )
        )

    raw_legs = [abs(piv[i + 1].price - piv[i].price) / pip for i in range(len(piv) - 1)]
    lo = int(min(raw_legs)) if raw_legs else 0
    e1 = int(amp[order[c0]]) if c0 < n else 0
    e2 = int(half_up(tiers[1].max_amp, 0)) if tiers[1] else e1
    e3 = int(half_up(max(amp), 0))

    return ScanSummary(
        first_bar=bars[0].time_label,
        last_bar=bars[-1].time_label,
        n_bars=len(bars),
        raw_pivots=len(piv),
        waves=n,
        counts=tuple(tiers[t].count if tiers[t] else 0 for t in range(3)),
        tiers=tuple(tiers),
        edges=(lo, e1, e2, e3),
        start_idx=tuple(start_idx), end_idx=tuple(end_idx), amp=tuple(amp),
        bars=tuple(nbars), dir=tuple(dirs), tier=tuple(tier), merged=tuple(merged),
    )


def panel_time(label: str) -> str:
    """``2026-09-17T02:00`` -> ``2026.09.17 02:00`` (the panel's own format)."""
    return label.replace("T", " ").replace("-", ".")


def _pct_text(pct: float) -> str:
    return str(int(pct)) if float(pct).is_integer() else f"{pct:g}"


def format_summary(
    res: ScanSummary,
    symbol: str = "EURUSD",
    period: str = "H1",
    shares: Sequence[int] = (80, 15, 5),
    merge_pct: float = 35.0,
    depth: int = 12,
    deviation_points: int = 5,
    backstep: int = 3,
) -> List[str]:
    """The Scan Summary tab as text lines, in the original panel's wording."""
    lines = [
        f"Martingale Scanner ({depth})({deviation_points})({backstep})({_pct_text(merge_pct)}%)",
        f"Analyzed from {panel_time(res.first_bar)} to {panel_time(res.last_bar)}",
        f"Symbol: {symbol} Period: {period}",
    ]
    for t, name in enumerate(TIER_NAMES):
        if res.tiers[t] is None:
            continue
        s = res.tiers[t]
        lines.append("")
        lines.append(
            f"{name} Wave Frequency [{shares[t]}%]: "
            f"{res.edges[t]} pips - {res.edges[t + 1]} pips"
        )
        lines.append(f"Total: {s.total_bars} bars with {s.total_pips:.1f} pips")
        lines.append(f"Average: {s.avg_bars:.1f} bars with {s.avg_pips:.1f} pips")
        lines.append(f"Longest: {s.long_bars} bars with {s.long_pips:.1f} pips")
        lines.append(f"Shortest: {s.short_bars} bars with {s.short_pips:.1f} pips")
    return lines
