"""Clone-panel generator for #37 parity (route A, OC/老闆 11-26 裁定).

Given a directory of AC M1 dumps (``<SYM>_M1_60d.csv.gz``) and a list of
original-indicator truth timestamps, rebuild the *clone* 9-currency panel at
those exact timestamps from M1 via the existing, tested primitives:

* :mod:`engine.m1_aggregation` -- M1 -> H1 fold (single source, no rewrite)
* :mod:`ccy_backtest.core` -- RSI-50 x ATR%-weighted 9-currency decomposition
* :func:`display_scale` -- OC 0940 candidate ``val = 4.5 + 0.09*pw``

Three correctness rules learned from review (all covered by tests):

1. **Frame**: truth stamps are MT4 *server* time (Alpari GMT+2 in winter),
   the dumps' ``time`` is UTC. Convert with an explicit, configurable offset
   before looking up M1 bars; never compare the two frames directly.
2. **Forming bar**: truth is sampled every 5 minutes inside one H1 bucket and
   *changes* within that bucket. Slice M1 at the target minute before folding,
   so the forming H1 bar's close is the close at that minute (no look-ahead).
3. **No fabrication**: refuse a target outside the actual first/last M1 epoch
   at minute granularity -- including same-bucket-but-past-last-bar and
   before-first-bar cases. Renaming an old bar to a new stamp is fake data.

Only 3 of the 36 instruments are available, so every output is a PARTIAL clone
and is labelled as such in a sidecar. No network, no terminal, no data
invention: a missing dump or an out-of-window timestamp is a hard error.
"""

from __future__ import annotations

import csv
import datetime as dt
import gzip
import json
import os
from typing import Dict, List, Optional, Sequence, Tuple

from ccy_backtest import core as bt_core
from ccy_backtest import series as bt_series

from .m1_aggregation import aggregate, timeframe_minutes, usable_buckets
from .parity_instruments import PARITY_UNIVERSE as _PARITY_UNIVERSE

DEFAULT_TF = "H1"
DEFAULT_SYMBOLS: Tuple[str, ...] = ("EURUSD", "USDJPY", "XAUUSD")
# ⚠️ OC 2026-11-30 19:40 新規：**本模組唔准有預設 offset**。
# dump 時間欄語義隨批次變（實測舊批 11-24 兩欄皆 = 真UTC+2；新批 11-30
# label = 真UTC−4、time 欄 = 真UTC−6）。任何時區換算必須先用
# `engine.m1_clock` 偵測框架，再顯式傳入。硬編碼一個預設值 = 靜靜雞用錯框架。
#
# ⚠️ 2026-12-01 01:01 老闆裁決方案 A：**對拍基準 ＝ 33 隻**，唔係白皮書的 36。
# 真值 180 格反解 `round_half_up(k/N,2)` 命中 180/180、分母合計 66 ＝ 33×2；
# 加上老闆確認 Alpari／Vantage 兩個 broker 都冇 XAUCHF／XAUCAD／XAUNZD。
# 由 `engine.parity_instruments.PARITY_UNIVERSE` 單一真相源推導，唔再硬寫 36。
FULL_UNIVERSE_SIZE = len(_PARITY_UNIVERSE)


class MissingM1Error(FileNotFoundError):
    """A requested instrument's M1 dump is absent."""


class TargetOutsideM1Error(ValueError):
    """The M1 dump does not cover a requested truth timestamp (minute level)."""


#: dump 認得的時間欄，按優先次序。`utc_true` 排第一並且**唔減 offset**——
#: 佢係 AC 承認 `iso_utc` 少 4 小時後新增的真 UTC 欄（OC 2026-12-08 07:30 裁決）。
_TIME_COLUMNS: Tuple[str, ...] = ("utc_true", "time", "iso_utc")


class UnrecognisedTimeColumnError(ValueError):
    """A dump exists but carries none of :data:`_TIME_COLUMNS`.

    呢個 error 存在嘅唯一理由：**唔可以靜靜讀成空**。

    實測過的靜默失敗（2026-12-08 三情境探針）：
      ① `utc_true` 與 `iso_utc` 並存          → 正常（舊 iso_utc 照套 offset）
      ② 只剩 `utc_true`（iso_utc 被刪）        → 改修前讀 **0 行、零報錯**
      ③ 並存但 `iso_utc` 已修成真 UTC          → 舊碼仍套 −4，整體偏 4h、零報錯

    三者都係「有料讀唔到」而唔係「冇料」。`load_m1_dir` 過往對每行 `continue`，
    於是 33 隻料到手都可以出一個空 dict，同「完全冇交料」無法區分。
    """


def display_scale(power: Optional[float]) -> Optional[float]:
    """Provisional RSI-space -> 0..9 panel mapping (OC 0940 candidate).

    ``val = 4.5 + 0.09*pw``: -50->0, 0->4.5, +50->9, all confirmed by OC
    0437/0438. Full precision is kept so the 1e-4 gate is not weakened by
    premature rounding. ``ccy_backtest.core.to_display_scale`` stays identity.
    """
    if power is None:
        return None
    return 4.5 + 0.09 * power


#: M1 dump 檔名候選（按優先次序）。AC 交過兩種：
#:   · `<SYM>_M1_60d.csv.gz`        —— 11-24／11-30 1730 批（長格式，有 `time` 欄）
#:   · `<SYM>_M1_YYYYMMDDUTC.csv`   —— 11-30 2305 批（單日格式，只有 `iso_utc`）
#: ⚠️ OC 01:10 派給 AC 的原料單寫「格式照 2305 慣例」⇒ 第二種係預期交付格式，
#: 唔可以只認第一種（否則料到手都會讀成空）。
DUMP_SUFFIXES = ("_M1_60d.csv.gz", "_M1_60d.csv")


def _find_dump_file(m1_dir: str, sym: str) -> Optional[str]:
    """搵某個 symbol 的 M1 dump；認 `*_M1_60d.csv[.gz]` 同 `*_M1_<日>UTC.csv`。

    回傳路徑或 ``None``（缺席由呼叫端決定是否致命）。
    """
    for suf in DUMP_SUFFIXES:
        p = os.path.join(m1_dir, f"{sym}{suf}")
        if os.path.exists(p):
            return p
    try:
        entries = os.listdir(m1_dir)
    except OSError:
        return None
    for name in sorted(entries):
        if name.startswith(f"{sym}_M1_") and name.endswith(".csv"):
            return os.path.join(m1_dir, name)
    return None


def _open_text(path: str):
    """`.gz` 用 gzip 開，其餘當純文字。"""
    if path.endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8-sig", newline="")
    return open(path, "rt", encoding="utf-8-sig", newline="")


def _row_epoch(row: dict, shift: int) -> Optional[int]:
    """由一行 dump 取真 UTC epoch。

    三種欄位慣例，**shift 只對前兩種生效**：

      · ``utc_true`` —— 真 UTC，**唔減 shift**。AC 12-08 承認 ``iso_utc`` 少 4 小時
        （伺服器 UTC+2 卻減 6）後，OC 07:30 裁決新增此欄。若對它減 shift，
        等於把正確時間再推歪一次，而且**唔會報錯**。
      · ``time``    —— epoch 數字（60d 批），係「真UTC + offset」，減 shift。
      · ``iso_utc`` —— 單日批的 label，同屬「真UTC + offset」，減 shift。

    三者皆無則回 ``None``（呼叫端決定是否致命；見 :func:`load_m1_dir`）。
    """
    true_utc = (row.get("utc_true") or "").strip()
    if true_utc:
        return _parse_label_epoch(true_utc)
    raw = (row.get("time") or "").strip()
    if raw:
        return int(raw) - shift
    iso = (row.get("iso_utc") or "").strip()
    if not iso:
        return None
    return _parse_label_epoch(iso) - shift


def _parse_label_epoch(label: str) -> int:
    """``YYYY-MM-DD HH:MM`` → epoch 秒（當 label 已經係真 UTC）。"""
    parsed = dt.datetime.strptime(label, "%Y-%m-%d %H:%M").replace(
        tzinfo=dt.timezone.utc)
    return int(parsed.timestamp())


def load_m1_dir(m1_dir: str,
                symbols: Sequence[str] = DEFAULT_SYMBOLS,
                epoch_offset_hours: Optional[int] = None) -> Dict[str, List[tuple]]:
    """Read AC M1 dumps -> ``{symbol: [(真UTC_epoch, o,h,l,c), ...]}``.

    ``epoch_offset_hours``：dump 的時間欄 = 真UTC + offset。**必填**（唔准預設）——
    由 :func:`detect_epoch_offset_from_dump` 或 `engine.m1_clock` 偵測後傳入。
    傳 ``None`` 等於「當時間欄就係真 UTC」，只在明知框架如此時用。

    認三種時間欄（見 :data:`_TIME_COLUMNS`）：`utc_true`（真 UTC，唔減 offset）、
    有 `time` 欄的長格式、以及只有 `iso_utc` 欄的單日格式。
    缺席的 symbol 靜靜略過（由呼叫端判斷是否致命）。

    **但「有檔、冇一個認得的時間欄」係硬錯**：拋
    :class:`UnrecognisedTimeColumnError`，唔可以回一個空 dict 扮冇料。
    """
    if not os.path.isdir(m1_dir):
        raise FileNotFoundError(f"M1 dump directory missing: {m1_dir}")
    shift = int(epoch_offset_hours or 0) * 3600
    out: Dict[str, List[tuple]] = {}
    for sym in symbols:
        path = _find_dump_file(m1_dir, sym)
        if path is None:
            continue  # caller decides which symbols are mandatory
        rows: List[tuple] = []
        with _open_text(path) as fh:
            reader = csv.DictReader(fh)
            fields = {f.strip() for f in (reader.fieldnames or [])}
            if not fields & set(_TIME_COLUMNS):
                raise UnrecognisedTimeColumnError(
                    f"{os.path.basename(path)} 冇任何可辨識的時間欄"
                    f"（搵過 {', '.join(_TIME_COLUMNS)}；實際欄位："
                    f"{', '.join(sorted(fields)) or '（空 header）'}）")
            for r in reader:
                epoch = _row_epoch(r, shift)
                if epoch is None:
                    continue
                rows.append((epoch, float(r["open"]), float(r["high"]),
                             float(r["low"]), float(r["close"])))
        if not rows:
            continue
        rows.sort(key=lambda x: x[0])
        out[sym] = rows
    return out


def detect_epoch_offset_from_dump(m1_dir: str,
                                  symbols: Sequence[str] = DEFAULT_SYMBOLS) -> int:
    """由 dump 目錄自動偵測時間欄的 offset（真UTC + N = 該欄）。

    內部交 :mod:`engine.m1_clock` 用經紀商物理不變量反解；兩條不變量不一致時
    `FrameUndetermined` 直接向上拋，**唔准 catch 完再估**。

    兩種格式都支援：`iso_utc` 恒作 label；有 `time` 欄就用它做 epoch，
    冇（單日 format）就以 `iso_utc` 自身換算的 epoch 代替 —— 該欄與 label
    同框架，故反解出的 epoch offset 等於 label offset（實測 2305 批 = −4）。
    """
    from .m1_clock import detect_epoch_offset_hours as _detect

    if not os.path.isdir(m1_dir):
        raise FileNotFoundError(f"M1 dump directory missing: {m1_dir}")
    for sym in symbols:
        path = _find_dump_file(m1_dir, sym)
        if path is None:
            continue
        rows = []
        with _open_text(path) as fh:
            for r in csv.DictReader(fh):
                lab = (r.get("iso_utc") or "").strip()
                if not lab:
                    continue
                try:
                    label = dt.datetime.strptime(lab, "%Y-%m-%d %H:%M")
                except ValueError:
                    continue
                raw = (r.get("time") or "").strip()
                epoch = int(raw) if raw else int(
                    label.replace(tzinfo=dt.timezone.utc).timestamp())
                rows.append((epoch, label))
        if len(rows) < 200:
            raise ValueError(f"可解析行數不足（{len(rows)} < 200），定唔到框架：{path}")
        return _detect(rows)
    raise MissingM1Error(f"冇任何 M1 dump 可偵測：{m1_dir}")


def _truth_epoch(ts: str, truth_offset_hours: int) -> int:
    """Truth 'YYYY.MM.DD HH:MM' -> 真 UTC epoch 秒。

    ``truth_offset_hours``：真值牆上時間 = 真UTC + offset（MT4 server 冬令為 +2）。
    **必填**——唔准有預設值（OC 2026-11-30 19:40 新規）。
    """
    s = ts.strip().replace(".", "-")
    parsed = dt.datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=dt.timezone.utc)
    return int(parsed.timestamp()) - int(truth_offset_hours) * 3600


def _norm_label(ts: str) -> str:
    return ts.strip().replace(".", "-").replace(" ", "T")


def _bar_epoch(bar) -> int:
    parsed = dt.datetime.strptime(bar.time_label, "%Y-%m-%dT%H:%M")
    return int(parsed.replace(tzinfo=dt.timezone.utc).timestamp())


def targets_from_truth(truth_csv: str) -> List[Tuple[str, str]]:
    """Extract ordered ``(timestamp, tf)`` targets from a truth CSV."""
    out: List[Tuple[str, str]] = []
    with open(truth_csv, "r", encoding="utf-8-sig", newline="") as fh:
        for r in csv.DictReader(fh):
            ts = (r.get("time") or r.get("timestamp") or "").strip()
            tf = (r.get("tf") or r.get("timeframe") or DEFAULT_TF).strip().upper()
            if ts:
                out.append((ts, tf))
    return out


def build_h1_data(series: Sequence[tuple], target_ts: str,
                  truth_offset_hours: int) -> dict:
    """Fold M1 into H1 up to the target minute, keeping the forming bar.

    The returned ``d`` values are unique keys; completed warm-up bars use UTC
    labels, the final forming bar uses the (server-frame) truth timestamp.
    """
    minutes = timeframe_minutes(DEFAULT_TF)
    bucket_width = minutes * 60
    if not series:
        raise TargetOutsideM1Error(f"empty M1 series for target {target_ts}")
    first_epoch, last_epoch = series[0][0], series[-1][0]
    target_utc = _truth_epoch(target_ts, truth_offset_hours)
    if target_utc < first_epoch or target_utc > last_epoch:
        raise TargetOutsideM1Error(
            f"target {target_ts} (UTC {target_utc}) outside M1 coverage "
            f"[{first_epoch}, {last_epoch}]; refusing to fabricate a clone")

    target_bucket = target_utc - target_utc % bucket_width
    cut = [r for r in series if r[0] <= target_utc]
    seg = [r for r in cut if r[0] >= target_bucket]
    if not seg:
        raise TargetOutsideM1Error(
            f"no M1 bar in target bucket of {target_ts} (UTC bucket {target_bucket})")

    from engine.bar import Bar
    bars = [Bar(
        time_label=dt.datetime.fromtimestamp(e, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M"),
        open=o, high=h, low=l, close=c,
    ) for e, o, h, l, c in cut]
    agg = aggregate(bars, DEFAULT_TF)
    # Completed, trustworthy warm-up buckets only; the short forming bucket is
    # rebuilt explicitly below from M1 up to the exact truth minute.
    warm = [b for b in usable_buckets(agg) if _bar_epoch(b) < target_bucket]
    forming = Bar(
        time_label=_norm_label(target_ts),
        open=seg[0][1],
        high=max(r[2] for r in seg),
        low=min(r[3] for r in seg),
        close=seg[-1][4],
    )
    all_bars = warm + [forming]
    return {
        "d": [b.time_label for b in all_bars],
        "o": [b.open for b in all_bars],
        "h": [b.high for b in all_bars],
        "l": [b.low for b in all_bars],
        "c": [b.close for b in all_bars],
    }


def compute_clone_panels(m1_dir: str,
                         targets: Sequence[Tuple[str, str]],
                         symbols: Sequence[str] = DEFAULT_SYMBOLS,
                         truth_offset_hours: Optional[int] = None,
                         epoch_offset_hours: Optional[int] = None
                         ) -> Dict[str, Dict[str, float]]:
    """Rebuild a clone panel per target timestamp (PARTIAL: 3 of 36).

    ``truth_offset_hours`` / ``epoch_offset_hours`` 唔給就由 dump 自動偵測
    （真值 offset 用 :mod:`engine.m1_clock` 由**真值來源**無從得知，
    所以要靠呼叫端或 `--truth-offset-hours`；dump 的 epoch offset 則可自動偵測）。
    """
    if epoch_offset_hours is None:
        epoch_offset_hours = detect_epoch_offset_from_dump(m1_dir, symbols)
    if truth_offset_hours is None:
        raise ValueError(
            "truth_offset_hours 必填：真值牆上時間 = 真UTC + offset（MT4 server 冬令 +2）"
            "——呢個唔可以由 dump 推出，必須由呼叫端明示")
    data = load_m1_dir(m1_dir, symbols, epoch_offset_hours)
    missing = [s for s in symbols if s not in data]
    if missing:
        raise MissingM1Error(f"missing M1 dumps: {', '.join(missing)}")
    instruments = list(symbols)
    out: Dict[str, Dict[str, float]] = {}
    for ts, tf in targets:
        if tf.upper() != DEFAULT_TF:
            raise ValueError(f"unsupported clone timeframe {tf!r}; only {DEFAULT_TF} for now")
        panel_data = {sym: build_h1_data(data[sym], ts, truth_offset_hours)
                      for sym in instruments}
        rows = bt_core.compute_power_history(panel_data, DEFAULT_TF,
                                             instruments=instruments)
        if not rows:
            raise ValueError(f"clone produced no row for {ts}")
        row = rows[-1]
        out[ts] = {c: display_scale(row["power"].get(c))
                   for c in bt_core.universe.CURRENCIES_9
                   if row["power"].get(c) is not None}
    return out


def clone_meta(panels: Dict[str, Dict[str, float]],
               symbols: Sequence[str] = DEFAULT_SYMBOLS) -> dict:
    """Describe coverage so a partial clone can never pass as a full rebuild.

    ``coverage`` 以 :data:`FULL_UNIVERSE_SIZE`（＝33，老闆 2026-12-01 01:01 裁決）
    為分母；``missing_instruments`` 亦以 33 為基準——所以 33 隻齊會報
    ``full 33/33`` 且 ``note`` 唔會再寫 PARTIAL。
    """
    symbols_set = set(symbols)
    full = len(symbols) >= FULL_UNIVERSE_SIZE
    return {
        "coverage": (f"full {FULL_UNIVERSE_SIZE}/{FULL_UNIVERSE_SIZE}" if full
                     else f"partial {len(symbols)}/{FULL_UNIVERSE_SIZE}"),
        "symbols": list(symbols),
        "missing_instruments": [i for i in _PARITY_UNIVERSE if i not in symbols_set],
        "targets": sorted(panels),
        "scale": "provisional OC candidate val=4.5+0.09*pw; core.to_display_scale untouched",
        "note": ("full-universe reconstruction (33 instruments, boss ruling 2026-12-01)"
                 if full else
                 "PARTIAL reconstruction -- not a valid #37 full-universe parity clone"),
    }


def write_clone_csv(panels: Dict[str, Dict[str, float]], out_path: str,
                    symbols: Sequence[str] = DEFAULT_SYMBOLS) -> str:
    """Write ``series.HEADER``-compatible CSV + a ``.meta.json`` sidecar.

    Header ``timestamp,tf,<lowercase 9 currencies>,avg`` is accepted by both
    ``ccy_backtest.series.read_cp_power_history`` and the #68 parity loader.
    """
    parent = os.path.dirname(os.path.abspath(out_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    currencies = list(bt_core.universe.CURRENCIES_9)
    with open(out_path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(bt_series.HEADER)
        for ts in sorted(panels):
            p = panels[ts]
            vals = [p.get(c) for c in currencies if p.get(c) is not None]
            avg = sum(vals) / len(vals) if vals else None
            w.writerow([ts, DEFAULT_TF] +
                       ["" if p.get(c) is None else f"{p[c]:.6f}" for c in currencies] +
                       ["" if avg is None else f"{avg:.6f}"])
    with open(out_path + ".meta.json", "w", encoding="utf-8") as fh:
        json.dump(clone_meta(panels, symbols), fh, indent=2, sort_keys=True,
                  ensure_ascii=False)
    return out_path


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI: M1 dump + truth CSV -> clone panel CSV (ready for the parity tool)."""
    import argparse

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--m1-dir", required=True, help="directory of <SYM>_M1_60d.csv.gz")
    ap.add_argument("--truth", required=True, help="original truth CSV (target timestamps)")
    ap.add_argument("--out", required=True, help="clone panel CSV path")
    ap.add_argument("--symbols", default=",".join(DEFAULT_SYMBOLS))
    ap.add_argument("--truth-offset-hours", type=int, required=True,
                    help="真值牆上時間 = 真UTC + N（MT4 server 冬令 +2）——必填，禁預設")
    ap.add_argument("--epoch-offset-hours", type=int, default=None,
                    help="dump 的 time 欄 = 真UTC + N；唔給就自動偵測（engine.m1_clock）")
    args = ap.parse_args(argv)
    symbols = tuple(s.strip() for s in args.symbols.split(",") if s.strip())
    targets = targets_from_truth(args.truth)
    panels = compute_clone_panels(args.m1_dir, targets, symbols,
                                  args.truth_offset_hours, args.epoch_offset_hours)
    path = write_clone_csv(panels, args.out, symbols)
    print(json.dumps({"targets": len(targets), "symbols": list(symbols),
                      "coverage": clone_meta(panels, symbols)["coverage"],
                      "out": path}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
