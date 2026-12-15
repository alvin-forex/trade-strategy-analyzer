"""CCY Power v2 `up` 定義根因探針 — 滾動區間位置（%K 型）family。

背景
----
六步清單第六步：`Period` 的真相。`engine/research/CCY_POWER_PERIOD_FINDINGS.md`
已釘死 C = 9 恆定、`acf1(Power_P) ≈ (P−1)/(P+1.5)`、`sd` 近常數，但留下兩條
互相矛盾的硬約束：

* **晶格**：真值每幣 37–71 個 distinct 值 ⇒ 每對分數必須係 0..9 的整數（C = 9）。
* **自相關**：`P=1` 真值 `acf1 ≈ −0.07`；「今 vs 前 9 根」計數模型（v1）係
  `+0.73`，doc 的相鄰比較模型係 `+0.86`。

兩者之所以矛盾，是因為之前所有候選都把 `up` 寫成「方向比較」（二元 0/1 或計數）。
方向計數本質上係隨機遊走的趨勢統計，相鄰兩根一定高度相關。

本模組測試另一個 family：`up` 係**該對價格在滾動 P 根高低區間中的位置**
（stochastic %K 型，量化成 0..9）：

    u(pair, t) = floor( 9 × (close[t−1] − LL) / (HH − LL) + 0.5 )
    HH/LL = 過去 P 根（截至 t−1，含）的 high 最高 / low 最低
    quote 側取 9 − u

這個 family 同時解釋三件事：

1. **晶格**：u 係 0..9 整數，同 Period 無關 ⇒ C 恆定 9、每幣 distinct 值上限 9N+1；
2. **acf1 定律**：相鄰兩個 P 根滾動窗重疊 P−1 根 ⇒ acf1 隨 P 單調升，
   數值上接近 (P−1)/(P+1.5)（隨機遊走模擬 P=5: 0.57 vs 0.62、P=9: 0.755 vs 0.762）；
3. **sd 平坦**：區間位置分數的分佈寬度有界，唔會像低通濾波咁隨 P 縮細。

**未證部分**：完全命中率只有 2.9–5.9%（±1 內 6–21%）、與真值相關 0.37–0.86，
即係「family 對、形狀對、定律對」，但精確參數（價格欄、窗長、shift、捨入、
missing pairs 的處理）未釘死。唔可以當已找到原公式。

只用 repo 內已有的料：`.dat` 真值（本機 `Power History` 目錄）＋
`market_data/<SYM>/H4.parquet`（24 條貨幣對，CHF 七條齊全；歐元缺 XAUEUR）。
"""
from __future__ import annotations

import math
import os
from typing import Dict, List, Optional, Sequence, Tuple

from .ccy_period_probe import acf1, read_dat

COMPARE_COUNT = 9

#: `market_data` 內有 H4.parquet 的 24 條貨幣對（實測 2026-12-15）。
MARKET_PAIRS: Tuple[str, ...] = (
    "AUDCAD", "AUDCHF", "AUDJPY", "AUDUSD", "CADCHF", "CHFJPY",
    "EURAUD", "EURCAD", "EURCHF", "EURGBP", "EURJPY", "EURNZD", "EURUSD",
    "GBPAUD", "GBPCAD", "GBPCHF", "GBPJPY", "GBPNZD",
    "NZDCAD", "NZDCHF", "NZDJPY",
    "USDCAD", "USDCHF", "USDJPY",
)

#: 真值 H4_1 era（32 instrument）每幣對數 N；ΣN = 64 = 32×2。
TRUTH_N: Dict[str, int] = {
    "EUR": 8, "GBP": 7, "AUD": 8, "NZD": 7, "CHF": 7,
    "JPY": 8, "XAU": 4, "CAD": 7, "USD": 8,
}


def range_position_score(highs: Sequence[float], lows: Sequence[float],
                         close: float, window: int,
                         c: int = COMPARE_COUNT) -> Optional[int]:
    """一對、一根 bar 的區間位置分數（0..c 整數；資料不足／區間為零回 None）。

    ``highs`` / ``lows`` 末端 ``window`` 個元素係窗口。``close`` 必須在窗口內
    （否則結果被 clamp 而無意義）；超出 [0, c] 一律 clamp 到邊界。
    捨入用 half-up（``floor(x + 0.5)``），避免 Python 銀行家捨入的歧義。
    """
    if window <= 0 or len(highs) < window or len(lows) < window:
        return None
    hs = highs[-window:]
    ls = lows[-window:]
    if any(not math.isfinite(h) for h in hs) or any(not math.isfinite(l) for l in ls):
        return None
    if not math.isfinite(close):
        return None
    hh = max(hs)
    ll = min(ls)
    if not (hh > ll):
        return None
    x = c * (close - ll) / (hh - ll)
    if x < 0.0:
        x = 0.0
    elif x > c:
        x = float(c)
    return int(math.floor(x + 0.5))


def range_position_series(bars: Dict[str, Sequence[float]], window: int,
                          shift: int = 1, price: str = "close",
                          c: int = COMPARE_COUNT) -> List[Optional[int]]:
    """整條序列：``out[t]`` 用 bar ``t − shift`` 的價及截至該 bar 的 window 根區間。

    ``bars`` 要有 ``high``／``low``／``price`` 欄（同一索引、按時間升序）。
    ``shift=1`` = 只用已收 bar（同 BompBibala／count_v1 的「唔用形成中 bar」慣例）。
    唔夠歷史回 ``None``（唔係 0，避免假中性值）。
    """
    highs = bars["high"]
    lows = bars["low"]
    px = bars[price]
    n = len(px)
    out: List[Optional[int]] = [None] * n
    for t in range(window - 1 + shift, n):
        tt = t - shift
        if tt < window - 1 or tt >= n:
            continue
        out[t] = range_position_score(highs[:tt + 1], lows[:tt + 1], px[tt],
                                      window, c)
    return out


def ccy_pair_names(ccy: str, pairs: Sequence[str] = MARKET_PAIRS) -> List[str]:
    """所有 base 或 quote 係 ``ccy`` 的 pair 名（保持輸入順序）。"""
    return [s for s in pairs if s[:3] == ccy or s[3:] == ccy]


def ccy_score_sum(pair_bars: Dict[str, Dict[str, Sequence[float]]], ccy: str,
                  window: int, shift: int = 1, price: str = "close",
                  c: int = COMPARE_COUNT) -> Tuple[List[Optional[int]], int]:
    """一幣逐 bar 的整數分總和（base 側 +u，quote 側 +(c−u)）及對數。

    任何一條對在該 bar 無值 ⇒ 該 bar 總和回 ``None``（唔用部分樣本硬算）。
    """
    names = [s for s in pair_bars if s[:3] == ccy or s[3:] == ccy]
    if not names:
        return [], 0
    n_bar = len(next(iter(pair_bars.values()))[price])
    total: List[Optional[int]] = [0] * n_bar
    for s in names:
        is_quote = s[3:] == ccy
        vals = range_position_series(pair_bars[s], window, shift, price, c)
        for t in range(n_bar):
            if total[t] is None:
                continue
            v = vals[t]
            if v is None:
                total[t] = None
                continue
            total[t] += (c - v) if is_quote else v
    return total, len(names)


def _pearson(a: Sequence[float], b: Sequence[float]) -> float:
    n = len(a)
    if n == 0:
        return 0.0
    ma = sum(a) / n
    mb = sum(b) / n
    da = sum((x - ma) ** 2 for x in a)
    db = sum((y - mb) ** 2 for y in b)
    if da == 0 or db == 0:
        return 0.0
    cov = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    return cov / math.sqrt(da * db)


def _sd(v: Sequence[float]) -> float:
    n = len(v)
    if n == 0:
        return 0.0
    m = sum(v) / n
    return math.sqrt(sum((x - m) ** 2 for x in v) / n)


def evaluate_series(truth: Sequence[float], model: Sequence[Optional[int]],
                    n_pairs: int, c: int = COMPARE_COUNT) -> Dict[str, float]:
    """對齊後一幣的比較指標。

    ``truth`` 係 truth 的 Power 值（0..c）；``model`` 係整數分總和（0..c·N）或
    ``None``。回傳只計兩邊都有值的 bar：``n``、``hit``（完全落在 same 2dp）、
    ``within1``（差 ≤1 個整數單位）、``corr``、``acf_model``、``acf_truth``、
    ``sd_model``、``sd_truth``、``mean_model``、``mean_truth``。
    """
    pairs = [(t, m) for t, m in zip(truth, model)
             if m is not None and t is not None and not math.isnan(t)]
    if not pairs:
        return {"n": 0}
    tv = [t for t, _ in pairs]
    tv_int = [t * n_pairs for t in tv]
    mv = [float(m) for _, m in pairs]
    diffs = [abs(a - b) for a, b in zip(mv, tv_int)]
    return {
        "n": len(pairs),
        "hit": sum(1 for d in diffs if d < 0.5) / len(pairs),
        "within1": sum(1 for d in diffs if d <= 1.0) / len(pairs),
        "corr": _pearson(mv, tv_int),
        "acf_model": acf1(mv),
        "acf_truth": acf1(tv_int),
        "sd_model": _sd(mv),
        "sd_truth": _sd(tv_int),
        "mean_model": sum(mv) / len(pairs),
        "mean_truth": sum(tv_int) / len(pairs),
        "n_pairs": n_pairs,
    }


def load_market_h4(market_dir: str, pair: str):
    """讀 `market_data/<pair>/H4.parquet` 為 dict of lists（pandas 延遲匯入）。"""
    import pandas as pd  # pragma: no cover - 需要 pandas/pyarrow

    path = os.path.join(market_dir, pair, "H4.parquet")
    df = pd.read_parquet(path)
    df = df[~df.index.duplicated()]
    return {
        "index": list(df.index),
        "high": [float(x) for x in df["High"]],
        "low": [float(x) for x in df["Low"]],
        "close": [float(x) for x in df["Close"]],
        "open": [float(x) for x in df["Open"]],
    }


def _align_market(pair_frames: Dict[str, dict], truth_stamps: Sequence[int]):
    """按 truth 時戳重排每條對（bar 索引對齊；缺 bar 補 nan）。"""
    import datetime as _dt

    times = [_dt.datetime.fromtimestamp(int(s), _dt.timezone.utc).replace(tzinfo=None)
             for s in truth_stamps]
    aligned: Dict[str, Dict[str, Sequence[float]]] = {}
    for s, fr in pair_frames.items():
        pos = {}
        for i, ts in enumerate(fr["index"]):
            key = ts.to_pydatetime() if hasattr(ts, "to_pydatetime") else ts
            if getattr(key, "tzinfo", None) is not None:
                key = key.astimezone(_dt.timezone.utc).replace(tzinfo=None)
            pos[key] = i
        cols: Dict[str, List[float]] = {"high": [], "low": [], "close": [], "open": []}
        for t in times:
            i = pos.get(t)
            if i is None:
                for k in cols:
                    cols[k].append(float("nan"))
            else:
                for k in cols:
                    cols[k].append(fr[k][i])
        aligned[s] = cols
    return aligned


def run_truth_probe(truth_dir: str, market_dir: str,
                    ccy: str = "CHF",
                    periods: Sequence[int] = (1, 2, 3, 5, 9),
                    window: Optional[int] = None) -> List[Dict[str, float]]:
    """對一隻幣、一組 Period 跑 family 對照（回傳每 P 一行指標）。

    ``window`` 預設跟 truth 的 P；只計 truth 與 model 都有值的 bar。
    """
    frames: Dict[str, dict] = {}
    for s in ccy_pair_names(ccy):
        path = os.path.join(market_dir, s, "H4.parquet")
        if os.path.exists(path):
            frames[s] = load_market_h4(market_dir, s)
    if not frames:
        raise FileNotFoundError("market_dir 冇 %s 的 pair parquet" % ccy)
    rows: List[Dict[str, float]] = []
    for p in periods:
        dat_path = os.path.join(truth_dir, "PowerHistory_H4_%d.dat" % p)
        if not os.path.exists(dat_path):
            continue
        dat = read_dat(dat_path)
        truth_col = dat.column(ccy)[23:]
        stamps = dat.stamps[23:]
        aligned = _align_market(frames, stamps)
        wlen = window if window is not None else p
        total, n_pairs = ccy_score_sum(aligned, ccy, wlen, shift=1)
        truth_vals = [float(v) for v in truth_col]
        metrics = evaluate_series(truth_vals, total, n_pairs)
        metrics["P"] = p
        metrics["window"] = wlen
        rows.append(metrics)
    return rows


def main(argv: Optional[Sequence[str]] = None) -> int:
    import argparse

    repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ap = argparse.ArgumentParser(description="CCY Power v2 up-definition range-position probe")
    ap.add_argument("--truth-dir", default=os.path.join(
        os.path.expanduser("~"), "Downloads", "AutoClaw", "Power History"))
    ap.add_argument("--market-dir", default=os.path.join(repo, "market_data"))
    ap.add_argument("--ccy", default="CHF")
    ap.add_argument("--periods", default="1,2,3,5,9")
    args = ap.parse_args(argv)
    periods = [int(x) for x in args.periods.split(",") if x.strip()]
    rows = run_truth_probe(args.truth_dir, args.market_dir, args.ccy, periods)
    print("CCY=%s pairs=%s" % (args.ccy, ccy_pair_names(args.ccy)))
    print("%2s %5s %5s %7s %7s %8s %7s %8s %8s %7s %7s %7s" % (
        "P", "wlen", "n", "corr", "hit%", "within1%", "acf_m", "acf_t", "sd_m", "sd_t", "mean_m", "mean_t"))
    for r in rows:
        if r.get("n", 0) == 0:
            continue
        print("%2d %5d %5d %+7.3f %7.1f %8.1f %+7.3f %+8.3f %8.2f %7.2f %7.2f %7.2f" % (
            r["P"], r["window"], r["n"], r["corr"], 100 * r["hit"], 100 * r["within1"],
            r["acf_model"], r["acf_truth"], r["sd_model"], r["sd_truth"],
            r["mean_model"], r["mean_truth"]))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
