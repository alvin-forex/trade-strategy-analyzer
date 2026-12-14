# Ultra Martingale Scanner: MT5 clone of the original MT4 panel

`UltraMartingaleScanner.mq5` (owner naming 2026-12-15; formerly
`MartingaleScanner_OrigClone.mq5`) is a clean-room MT5 re-implementation of the
MT4 indicator **Martingale Scanner v1.00** (a protected `.ex4`; none of its code
was seen). It is not a revision of AGY's `MartingaleScanner_v1.mq5` (in
`agent-exchange/postbox/shared/martingale_scanner_mt5/`), which is untouched.
The review of that file is in the pull request that adds this folder.

## Status (2026-12-12)

| Part | Evidence |
|---|---|
| Wave engine: ZigZag, Merge Percentage, tiers, statistics, range edges | Python reference `engine/scanner_orig.py` reproduces **26 / 26** cells of the original panel (EURUSD H1, screenshot of 2026-11-18, bars of the MT4 chart itself) |
| MQL5 copy of the wave engine | MetaEditor `0 errors, 0 warnings`. An independent agent re-wrote `ZigzagRaw`, `MergeCont`, `FindWindow`, `ComputeScan` and the rounding functions in Python from the MQL5 source only: identical to the reference on 19 windows (EURUSD 1022 bars, EURAUD 1024 / 1771 / 300 / 12-25 bars), 0 differing cells; rounding fuzzed on 1,681,207 values, 0 mismatches. What this does not cover: the real `DoubleToString` / object / event behaviour of the terminal. |
| Panel, chart objects, check boxes, Live tab | compile only: **the indicator has never been run in a terminal** |
| Live tab numbers | approximation; the original's batch rules are not published |

## What is copied from the original

- Three tabs: **Live**, **Scan Summary**, **Color Setting**, plus a settings view
  (the original has no settings view: its `Settings...` opens an editable dialog).
- Check boxes: Normal / Medium / Crazy / Text on Scan Summary (each tier's
  lines are hidden when unticked), Overlay / Per Tick / Trend on Live.
- Inputs with the original's order and defaults (its `.set` holds only default
  values): Depth 12, Deviation 5, Backstep 3, Normal/Medium/Crazy 80/15/5,
  Merge Percentage 35, Analysis Time Range = Past X Bars, Past X Bars 1024,
  Custom Start/End Date, the nine colours, Show Text off.
- Scan Summary wording and numbers, class-coloured zigzag, optional
  `xxx.x pips / NN bars` labels (green above an up wave, red below a down wave),
  Normal / Medium / Crazy / Text check boxes.
- Analysis Time Range: `Past X Bars` includes the forming bar; `Date Range` takes
  the bars whose open time is `start <= t < end`.
- Buffer 0 (not drawn) holds the merged pivot price on each pivot bar, so an EA
  can read the wave structure through `iCustom` / `CopyBuffer`.

## What the original does and this clone does not

- The panel is not draggable (position comes from the inputs).
- `Settings...` shows the Live parameters and tells where to change them; it is
  not an editable dialog, and the level table is a text input.
- `Auto Save Setting` is not implemented (the `.set` section is empty, so what
  it saves is unknown).
- Rounding direction and tie-breaks marked **[A]** in `engine/scanner_orig.py`:
  neither screenshot contains a case that can tell.

## Live tab = approximation (assumptions, none published by the vendor)

| | Assumption |
|---|---|
| A1 | A batch opens at every confirmed pivot, at the open of the pivot bar. Trend off: BUY at a swing low, SELL at a swing high. Trend on: the opposite. |
| A2 | Martingale add every Pip Step against the basket; lot x multiplier per level, rounded to the symbol's volume step. |
| A3 | Commission is charged once per order: rate x lots. |
| A4 | Enabled targets are checked on the bar's adverse extreme first, then the favourable one (Per Tick off: at the close only). With no target enabled the batch closes at the end of its wave. |
| A5 | M.D.D. = the worst floating P/L (commission included) of any batch. |
| | "Scanned from ... to ..." = first batch open ... last batch close. |

The only data point is the Live screenshot of 2026-12-12 (EURAUD H1): one batch,
BUY 0.10 on the 2026.10.30 17:00 bar (the swing-low bar), closed at
2026.11.04 06:00 with +141.16, M.D.D. -8.53 at 2026.10.30 17:00, "Number of
Stop Loss Batches: 0". The span and the side agree with A1 + A4; the gain
(+141.16 for 0.10 lot, about 200 pips) does not follow from any target setting
that is visible, and the reason the scan starts at that pivot rather than at
the first one of the window is unknown. In that screenshot Overlay, Per Tick
and Trend were all ticked; their defaults are not known.
The Live panel says so on its last line.

## One-minute machine check of the MQL5 numbers

1. Compile the file, attach it to **EURAUD H1** on the MT5 terminal this
   machine uses (Alpari demo).
2. Inputs: Analysis Time Range = `Date Range`, Custom Start Date =
   `2026.10.14 02:00`, Custom End Date = `2026.12.11 19:00`.
3. The Experts journal prints `UltraMartingaleScanner: ...` on the first run and on
   every new bar. Expected (pre-registered from the MT5 bars fetched on
   2026-12-12 01:37 server time, `evidence/scanner/mt5_EURAUD_H1_bars.csv`):

```
Martingale Scanner (12)(5)(3)(35%)
Analyzed from 2026.10.14 02:00 to 2026.12.11 18:00
Symbol: EURAUD Period: H1

Normal Wave Frequency [80%]: 44 pips - 167 pips
Total: 597 bars with 4196.4 pips
Average: 13.0 bars with 91.2 pips
Longest: 32 bars with 109.1 pips
Shortest: 2 bars with 58.3 pips

Medium Wave Frequency [15%]: 167 pips - 299 pips
Total: 272 bars with 1986.6 pips
Average: 30.2 bars with 220.7 pips
Longest: 50 bars with 278.7 pips
Shortest: 8 bars with 234.8 pips

Crazy Wave Frequency [5%]: 299 pips - 328 pips
Total: 141 bars with 949.6 pips
Average: 47.0 bars with 316.5 pips
Longest: 60 bars with 327.6 pips
Shortest: 25 bars with 314.6 pips
```

A different text means either a transcription error in the MQL5 (report it with
the journal lines) or a history that the broker revised since the fetch.

The original panel itself, on the same symbol and a window ending at the same
bar, showed `43 pips - 158 pips`, Normal 589 bars / 4129.7 / 12.8 / 89.8 /
108.6 / 56.3, Medium 280 bars / 1976.5 / 31.1 / 219.6 and `43 / 158` for the
two lower edges. Those numbers come from the MT4 chart's own history, which is
not on this machine: the MT4 `.hst` file and the MT5 feed disagree on 143 of
their 990 common H1 bars. On `.hst + MT5 tail` bars the reference scores
17 / 26, on the MT5 feed 15 / 26; class counts (46 / 9 / 3) and all eight Crazy
cells are exact on both.

## What the 26 / 26 gate proves, and what it does not

Measured by changing one rule at a time in `engine/scanner_orig.py` and scoring
the EURUSD screenshot again:

| Change | Cells |
|---|---|
| baseline | 26 / 26 |
| Merge = drop-next / pre / post | 14 / 0 / 0 |
| Normal low taken from merged legs instead of raw legs | 25 |
| Normal high / Medium high / Crazy high rounded instead of truncated, or the reverse | 25 each |
| Longest or Shortest tie goes to the earlier wave | 26 (no tie occurs: unverified) |
| half-up replaced by `round()` | 26 (no tie value occurs: unverified) |
| class counts truncated instead of rounded | 26 (39.2 -> 39 either way) |

Tests: `python -m unittest engine.tests.test_scanner_orig` (14 tests).
