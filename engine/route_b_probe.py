"""路線 B 診斷探針：比較基準間隔 S 對「原作指紋」的影響（可重跑）。

背景
----
2026-12-01 12:45 的方法 2 提案確立：原作比 clone 平滑 1.5–2 倍（兩條獨立量測）。
平滑最直接的機制＝把 9 次比較的間隔由 S=1（相鄰）拉遠到 S>1：

    u = Σ_{j=1..9} [ close[i] > close[i − j·S] ]

本模組提供**可重跑**的量測，回答「S 幾大才對得上原作」。

為咩要另一個入口
----------------
`engine/count_power.py` 只做 S=1 的固定定義；`engine/count_parity.py` 只做水平值對拍
（需 20 時點真值，統計力弱）。本模組改用**指紋**（acf1 / sd / sd(Δ)），
因為真值 `docs/ccy_power/timeline.json` 有 400+ 點，比 20 時點的對拍強得多。

⚠️ 自我更正（2026-12-01 14:xx）
--------------------------------
本模組第一版 docstring 寫「指紋唔需要真值與 clone 同一宇宙大小」，**呢句係錯的，
已否證**。實測：USD 真值 sd=1.72，而只有 3 條 pair 的 clone sd=1.95 ——
看似「clone 跳得多」，但把 clone 的 var/cov 外推到真值 8 條 pair 之後，
sd 跌到 1.31，即 clone **跳得比真值少**，方向完全相反。

正確做法：`sd` 同 `sd(Δ)` **必須做宇宙大小校正**（見 `sd_of_universe`／
`k_effective`／`sweep_universe`）。下列指標的宇宙穩健性不同：

===========  =========================================================
指標         對 universe size 的敏感度
===========  =========================================================
``acf1``     **穩健**。實測 S=3 時單條 pair 0.82/0.85/0.91、k=3 平均 0.81，
             幾乎不變；S=1 才會有 0.65→0.63 的少許差異。⇒ 唯一可以
             在 partial universe 上直接讀的指標
``sd``       敏感。k 條 pair 平均後 sd ≈ sqrt((var+(k−1)cov)/k)，只在
             cov=0 時才係 sqrt(var/k)。實測 cov 由 −1.05 到 +0.22 漂移
``sd(Δ)``    同樣敏感，且同 ``sd`` 幾乎完全同步（見下）
===========  =========================================================

另一個實測發現：clone 與真值都滿足 ``sd(Δ) ≈ sd × sqrt(2(1−acf1))``
（AR(1) 關係），9 幣 + 4 幣 × 5 個 S 全部吻合到 0.01 ⇒ 兩邊的跳動都係
「平滑衰減」型，唔存在「離散跳格」的結構差異。⇒ 差異純粹在 **sd 同 acf1
的組合**，而 sd 被宇宙大小污染，所以「S 幾大」只能靠 acf1 釘。

只用 repo 內已有的料：60d M1（3 隻）＋ timeline.json。零新採集。

指紋口徑（全部明示）
--------------------
``acf1``   一階自相關（相鄰兩點）
``sd``     標準差
``sd(Δ)``  一階差分標準差（＝每步跳動幅度）
``truth``  由 timeline 的 `currencies` 逐點讀，`timestamp` 係 server 時間
           （MT4 冬令 +2）⇒ 真 UTC = timestamp − 2h
``clone``  60d M1 的 `iso_utc` 欄 = 真 UTC − 4 ⇒ 真 UTC = iso + 4h；然後折 H1
"""
from __future__ import annotations

import bisect
import csv
import datetime as dt
import gzip
import itertools
import json
import math
import os
from typing import Dict, List, Optional, Sequence, Tuple

CURRENCIES_9 = ("USD", "EUR", "JPY", "GBP", "AUD", "CAD", "CHF", "NZD", "XAU")

#: 各幣被多少條 pair 貢獻（經紀商結構，OC 2026-12-01 晶格覆核釘死）
DENOMINATOR = {"USD": 8, "EUR": 8, "JPY": 8, "GBP": 8, "AUD": 8,
               "CAD": 7, "CHF": 7, "NZD": 7, "XAU": 5}

#: 60d M1 的 iso_utc = 真 UTC − 4（維護缺口反解，見 count_parity docstring）
ISO_TO_TRUE_UTC_HOURS = 4
#: timeline.json 的 timestamp = 真 UTC + 2（MT4 server 冬令）
TRUTH_TO_TRUE_UTC_HOURS = -2


class ProbeError(ValueError):
    """資料不足或格式不符。"""


def sd(xs: Sequence[float]) -> float:
    if len(xs) < 2:
        return float("nan")
    m = sum(xs) / len(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / len(xs))


def acf1(xs: Sequence[float]) -> float:
    """一階自相關。"""
    if len(xs) < 3:
        return float("nan")
    a, b = xs[:-1], xs[1:]
    ma = sum(a) / len(a)
    mb = sum(b) / len(b)
    sa = sum((x - ma) ** 2 for x in a)
    sb = sum((y - mb) ** 2 for y in b)
    if sa <= 0 or sb <= 0:
        return float("nan")
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / math.sqrt(sa * sb)


def fingerprint(values: Sequence[float]) -> Dict[str, float]:
    """``{"sd": .., "acf1": .., "sd_diff": ..}``。"""
    diffs = [values[i] - values[i - 1] for i in range(1, len(values))]
    return {"sd": sd(values), "acf1": acf1(values), "sd_diff": sd(diffs)}


def load_m1_60d(path: str) -> Dict[int, float]:
    """讀 AC 60d M1 dump（`.gz` 或明文）→ ``{真UTC_H1_桶: close}``。

    每個 H1 桶取桶內最後一根 M1 的 close。
    """
    opener = gzip.open if path.endswith(".gz") else open
    buckets: Dict[int, float] = {}
    with opener(path, "rt", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            iso = (row.get("iso_utc") or "").strip()
            if not iso:
                continue
            t = dt.datetime.strptime(iso, "%Y-%m-%d %H:%M").replace(tzinfo=dt.timezone.utc)
            epoch = int(t.timestamp()) + ISO_TO_TRUE_UTC_HOURS * 3600
            buckets[epoch - epoch % 3600] = float(row["close"])
    if not buckets:
        raise ProbeError(f"no usable rows: {path}")
    return buckets


def load_truth_timeline(path: str,
                        tf: str = "H1") -> List[Tuple[int, Dict[str, float]]]:
    """讀 ``timeline.json`` → ``[(真UTC_epoch, {ccy: power}), ...]``（按時間排序）。"""
    with open(path, "r", encoding="utf-8") as fh:
        blob = json.load(fh)
    series = blob.get("timeline", {}).get(tf)
    if not series:
        raise ProbeError(f"timeline.json 冇 {tf!r} 序列")
    out: List[Tuple[int, Dict[str, float]]] = []
    for row in series:
        ts = (row.get("timestamp") or "").strip()
        if not ts:
            continue
        parsed = dt.datetime.strptime(ts, "%Y.%m.%d %H:%M").replace(tzinfo=dt.timezone.utc)
        epoch = int(parsed.timestamp()) + TRUTH_TO_TRUE_UTC_HOURS * 3600
        out.append((epoch - epoch % 3600, dict(row.get("currencies") or {})))
    out.sort(key=lambda r: r[0])
    return out


def up_count_spaced(closes: Sequence[float], index: int, spacing: int,
                    c: int = 9) -> Optional[int]:
    """``closes[index]`` 相對前 c 個**間隔 spacing** 的值上升次數。

    ``spacing <= 0`` 或歷史不足 ⇒ ``None``（唔准用不足樣本硬算）。
    """
    if spacing <= 0:
        return None
    if index < c * spacing:
        return None
    cur = closes[index]
    return sum(1 for j in range(1, c + 1) if cur > closes[index - j * spacing])


def up_series_spaced(closes: Sequence[float], spacing: int,
                     c: int = 9) -> List[Optional[int]]:
    return [up_count_spaced(closes, i, spacing, c) for i in range(len(closes))]


def clone_power_at(buckets: Dict[str, Dict[int, float]], epoch: int,
                   contributions: Dict[str, Sequence[Tuple[str, str]]],
                   spacing: int = 1, c: int = 9) -> Optional[Dict[str, float]]:
    """在 ``epoch`` 算部分宇宙的 9 幣 power（缺料回 ``None``）。

    ``contributions``：``{ccy: [(instrument, "b"|"q"), ...]}``
    （"b" ＝ 該幣係 base、取 u；"q" ＝ quote、取 c−u）
    ``spacing`` 預設 1（即現行 count 模型的相鄰比較）。
    """
    keys = {inst: sorted(bk) for inst, bk in buckets.items()}
    out: Dict[str, float] = {}
    for ccy, items in contributions.items():
        total = 0
        for inst, role in items:
            bk = buckets[inst]
            if epoch not in bk:
                return None
            index = keys[inst].index(epoch)
            u = up_count_spaced([bk[k] for k in keys[inst]], index, spacing, c)
            if u is None:
                return None
            total += u if role == "b" else (c - u)
        out[ccy] = 9.0 * total / (9 * len(items))
    return out


def sweep_spacing(buckets: Dict[str, Dict[int, float]],
                  truth: Sequence[Tuple[int, Dict[str, float]]],
                  contributions: Dict[str, Sequence[Tuple[str, str]]],
                  spacings: Sequence[int] = (1, 2, 3, 4, 5, 6),
                  c: int = 9) -> List[dict]:
    """逐 spacing 計 clone 的逐幣指紋，同真值對照。

    回傳每項：``{"spacing": S, "n": 樣本數, "clone": {ccy: fp}, "truth": {ccy: fp}}``
    """
    truth_by_ccy: Dict[str, List[float]] = {k: [] for k in contributions}
    for _, row in truth:
        for k in contributions:
            if k in row:
                truth_by_ccy[k].append(row[k])
    truth_fp = {k: fingerprint(v) for k, v in truth_by_ccy.items()}

    results: List[dict] = []
    for spacing in spacings:
        got: Dict[str, List[float]] = {k: [] for k in contributions}
        for epoch, _row in truth:
            power = clone_power_at(buckets, epoch, contributions, spacing, c)
            if power is None:
                continue
            for k in contributions:
                got[k].append(power[k])
        n = len(got[next(iter(contributions))]) if contributions else 0
        results.append({
            "spacing": spacing,
            "n": n,
            "clone": {k: fingerprint(v) for k, v in got.items()} if n else {},
            "truth": truth_fp,
        })
    return results


def required_covariance(var: float, target_sd: float, k: int) -> float:
    """反解：要令 ``k`` 條 pair 等權平均的 sd 等於 ``target_sd``，pair 之間
    需要多大共變異數。

    ``target_sd² = (var + (k−1)cov) / k`` ⇒ ``cov = (k·target² − var)/(k−1)``。

    ⚠️ 方向唔可以搞錯：**cov 越大 ⇒ 平均後 sd 越大**（pair 同步擺動，平均
    抵銷唔到）。所以要令 sd **細過**獨立基準 ``sqrt(var/k)``，必須要 **負**
    cov。實測 USD 三條 pair 的 cov 在 −1.05…+0.22 之間；clone 的 S 越大
    cov 越負 ⇒ 越平滑。
    """
    if k < 2:
        raise ProbeError("k 必須 ≥ 2（1 條 pair 冇「pair 之間」可言）")
    return (k * target_sd ** 2 - var) / (k - 1)


def required_correlation(var: float, target_sd: float, k: int) -> float:
    """同上，但回相關係數 ``ρ = cov / var``（pair 同分佈時 ρ ＝ cov/var）。"""
    if var <= 0:
        return float("nan")
    return required_covariance(var, target_sd, k) / var


def _interior(epoch: int, sorted_epochs: Sequence[int], step: int = 3600) -> bool:
    """``epoch`` 在排序序列中，前後鄰居都剛好隔 ``step``（即不在斷點／頭尾）。"""
    # 用 bisect 避免 O(n²)
    i = bisect.bisect_left(sorted_epochs, epoch)
    if i < 1 or i >= len(sorted_epochs) - 1:
        return False
    if sorted_epochs[i] != epoch:
        return False
    return (sorted_epochs[i] - sorted_epochs[i - 1] == step
            and sorted_epochs[i + 1] - sorted_epochs[i] == step)


def contiguous_run(truth: Sequence[Tuple[int, Dict[str, float]]],
                   step: int = 3600) -> List[Tuple[int, Dict[str, float]]]:
    """只保留「前後鄰居都剛好隔 ``step``」的連續段（去掉頭尾與斷點）。

    ⚠️ 為何必須做：`timeline.json` 的 timestamp 係 panel 按實際時鐘觸發，
    秒級漂移。H1 原始相鄰間隔實測分佈係
    ``{60: 218, 61: 111, 56: 29, 62: 7, 57: 6, 55: 4, …}``（分鐘）；
    落到 H1 桶之後就變成 ``{60: 396, 0: 4, 120: 4, 3120: 4, 3000: 1}`` ——
    即「兩點跌入同一個桶」（Δ=0，塞入假 0 差分）同「跳過一個桶」
    （Δ=120，把兩小時變動算成一次跳動）。兩者都會污染 sd(Δ)，所以量指紋前
    必須先把斷點切走。
    """
    if len(truth) < 3:
        return []
    keep: List[Tuple[int, Dict[str, float]]] = []
    n = len(truth)
    for i in range(n):
        prev_ok = i > 0 and truth[i][0] - truth[i - 1][0] == step
        next_ok = i < n - 1 and truth[i + 1][0] - truth[i][0] == step
        if prev_ok and next_ok:
            keep.append(truth[i])
    return keep


def variance(xs: Sequence[float]) -> float:
    """母體變異數。"""
    if len(xs) < 2:
        return float("nan")
    m = sum(xs) / len(xs)
    return sum((x - m) ** 2 for x in xs) / len(xs)


def covariance(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) < 2 or len(a) != len(b):
        return float("nan")
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / len(a)


def sd_of_universe(k: int, var: float, cov: float) -> float:
    """``k`` 條**同分佈** pair 等權平均後的標準差（唔係除 sqrt(k)）。

    平均數變異數 = ``[k·var + k(k−1)·cov] / k²`` = ``(var + (k−1)cov)/k``。
    只有 ``cov == 0`` 時才等於 ``sqrt(var/k)``；pair 之間相關時必須用這條，
    否則會低估或高估。實測 USD 三條 pair 的 cov 在 −1.05…+0.22 之間擺動
    （S=1 正、S≥2 負），除以 sqrt(k) 會錯得很遠。
    """
    if k < 1:
        raise ProbeError("k 必須 ≥ 1")
    v = (k * var + k * (k - 1) * cov) / (k * k)
    return math.sqrt(v) if v >= 0 else 0.0


def k_effective(var: float, cov: float, target_sd: float) -> float:
    """反解：要令 ``sd_of_universe(k) == target_sd`` 的 ``k``。

    ``target_sd² = (var + (k−1)cov)/k`` ⇒ ``k = (var − cov)/(target² − cov)``。
    用途：partial universe（k=3）量到 clone 後，問「真值那條 sd(Δ) 對應
    幾條等效獨立 pair」——若答出的 k 遠大或遠細於該幣真實 pair 數，
    就證明 diff 唔止係 pair 數目造成。
    """
    if target_sd ** 2 == cov:
        return float("nan")
    return (var - cov) / (target_sd ** 2 - cov)


def pair_series(buckets: Dict[str, Dict[int, float]], inst: str, role: str,
                spacing: int, epochs: Sequence[int], c: int = 9) -> List[Optional[float]]:
    """單條 pair 在 ``epochs`` 上貢獻給該幣的次數（``q`` 取 ``c − u``）。"""
    ks = sorted(buckets[inst])
    index = {k: i for i, k in enumerate(ks)}
    closes = [buckets[inst][k] for k in ks]
    us = up_series_spaced(closes, spacing, c)
    out: List[Optional[float]] = []
    for e in epochs:
        i = index.get(e)
        if i is None or us[i] is None:
            out.append(None)
        else:
            out.append(us[i] if role == "b" else c - us[i])
    return out


def align_truth(truth: Sequence[Tuple[int, Dict[str, float]]],
                epochs: Sequence[int]) -> List[Tuple[int, Dict[str, float]]]:
    """只保留 ``epochs`` 內有的 truth 點（**apples-to-apples**）。

    ⚠️ 為何必須做：clone 受 60d M1 窗口所限只有 ~160 點可用，而 truth 的
    連續段有 ~386 點。兩邊樣本窗口唔同就直接比 sd / acf1，等於用不同期間
    的變動率相比。實測差距可到 0.04（XAU：全 386 點 sd=1.946 vs 同 161 點
    sd=1.989）。所以正確做法係先用 clone 能覆蓋的時點篩 truth。
    """
    keep = set(epochs)
    return [(e, row) for e, row in truth if e in keep]


def sweep_universe(buckets: Dict[str, Dict[int, float]],
                   truth: Sequence[Tuple[int, Dict[str, float]]],
                   ccy: str,
                   contributions: Sequence[Tuple[str, str]],
                   pair_count: int,
                   spacings: Sequence[int] = (1, 2, 3, 4, 5, 6),
                   c: int = 9) -> List[dict]:
    """逐 spacing 量 clone 指紋，並**用變異數分解外推到真實宇宙大小**。

    為咩要外推：60d 批只有 3 隻 instrument，`ccy` 實際只用 1–3 條 pair，
    而真值係 ``pair_count`` 條（USD 8、CAD 7、XAU 5）。直接比 sd(Δ) 會把
    「宇宙細」誤讀成「跳得多」。這裡分開兩個量：

    - ``sd_at_k``：把實測的 ``var``／``cov`` 套到 ``pair_count`` 條 pair 上
    - ``k_eff``：反解「真值那條 sd(Δ) 等效幾條 pair」

    回傳每項：``{"spacing", "n", "var", "cov", "sd_at_k", "k_eff", "acf1", "truth"}``
    """
    common = sorted(set.intersection(*[set(b) for b in buckets.values()])) \
        if buckets else []
    #: ⚠️ 兩邊都要先切斷點，否則 sd(Δ) 會被「跨 2 小時的 Δ」同「重複時戳」污染
    common = [e for e in common if _interior(e, common, 3600)]
    truth = contiguous_run(truth, 3600)

    results: List[dict] = []
    for spacing in spacings:
        cols = {inst: pair_series(buckets, inst, role, spacing, common, c)
                for inst, role in contributions}
        usable = [i for i in range(len(common))
                  if all(col[i] is not None for col in cols.values())]
        #: ⚠️ truth 只取「clone 這個 S 真的算得出」的時點 —— 否則樣本窗口
        #: 唔同，sd／acf1 唔可比。S 越大 clone 可用點越少，truth 亦要跟住縮。
        aligned = align_truth(truth, [common[i] for i in usable])
        truth_fp = fingerprint([row[ccy] for _, row in aligned if ccy in row])
        if len(usable) < 3:
            results.append({"spacing": spacing, "n": len(usable),
                            "var": float("nan"), "cov": float("nan"),
                            "sd_at_k": float("nan"), "k_eff": float("nan"),
                            "acf1": float("nan"), "truth": truth_fp})
            continue
        series = {k: [v[i] for i in usable] for k, v in cols.items()}
        names = list(series)
        var = sum(variance(series[n]) for n in names) / len(names)
        pairs = list(itertools.combinations(names, 2))
        #: ⚠️ 只有 1 條 pair 時 cov 無法量（設 0 ＝ 假設獨立）。實測 USD 三條
        #: pair 的 cov 在 −1.05…+0.22 之間，獨立假設會錯 20% 以上，所以
        #: k=1 的幣（EUR/JPY/XAU）此行結果標記 cov_known=False，勿當結論用。
        cov = (sum(covariance(series[a], series[b]) for a, b in pairs) / len(pairs)
               if pairs else 0.0)
        avg = [sum(series[n][i] for n in names) / len(names) for i in range(len(usable))]
        #: 水平值（唔係差分）的變異數分解 —— 更容易解讀，且唔受 Δ 白噪聲影響
        lvar = sum(variance(series[n]) for n in names) / len(names)
        lcov = (sum(covariance(series[a], series[b]) for a, b in pairs) / len(pairs)
                if pairs else 0.0)
        results.append({
            "spacing": spacing,
            "n": len(usable),
            "var": var,
            "cov": cov,
            "cov_known": bool(pairs),
            "sd_at_k": sd_of_universe(pair_count, var, cov),
            "k_eff": k_effective(var, cov, truth_fp["sd_diff"]),
            "level_var": lvar,
            "level_cov": lcov,
            "level_sd_at_k": sd_of_universe(pair_count, lvar, lcov),
            "level_k_eff": k_effective(lvar, lcov, truth_fp["sd"]),
            "acf1": acf1(avg),
            "truth": truth_fp,
        })
    return results


def summarise_universe_row(item: dict, pair_count: int) -> str:
    tr = item["truth"]
    warn = "" if item.get("cov_known", True) else "  ⚠️cov未知(只有1條pair)"
    return (f"S={item['spacing']} n={item['n']:>4} | "
            f"水平 sd@{pair_count}={item['level_sd_at_k']:5.2f} (truth {tr['sd']:5.2f}) "
            f"k_eff={item['level_k_eff']:5.2f} | "
            f"差分 sd(Δ)@{pair_count}={item['sd_at_k']:5.2f} (truth {tr['sd_diff']:5.2f}) "
            f"k_eff={item['k_eff']:5.2f} | acf1={item['acf1']:.2f} (truth {tr['acf1']:.2f}){warn}")


def summarise_row(item: dict, ccy: str) -> str:
    """一行摘要（spacing / n / clone 指紋 / truth 指紋）。"""
    cl = item["clone"].get(ccy, {})
    tr = item["truth"].get(ccy, {})
    return (f"S={item['spacing']} n={item['n']:>4} | clone "
            f"acf1={cl.get('acf1', float('nan')):.2f} sd(Δ)={cl.get('sd_diff', float('nan')):.2f}"
            f"  | truth acf1={tr.get('acf1', float('nan')):.2f} "
            f"sd(Δ)={tr.get('sd_diff', float('nan')):.2f}")


#: 60d 批只有 3 隻；用佢們能覆蓋的幣（USD 三條、EUR/JPY/XAU 各一條）
DEFAULT_CONTRIBUTIONS: Dict[str, Sequence[Tuple[str, str]]] = {
    "USD": (("EURUSD", "q"), ("USDJPY", "b"), ("XAUUSD", "q")),
    "EUR": (("EURUSD", "b"),),
    "JPY": (("USDJPY", "q"),),
    "XAU": (("XAUUSD", "b"),),
}


def main(argv: Optional[Sequence[str]] = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m engine.route_b_probe",
                                 description="路線 B：比較基準間隔 S 對原作指紋的影響")
    ap.add_argument("--m1-dir", required=True, help="60d M1 dump 目錄（含 *_M1_60d.csv[.gz]）")
    ap.add_argument("--timeline", required=True, help="docs/ccy_power/timeline.json")
    ap.add_argument("--symbols", default="EURUSD,USDJPY,XAUUSD")
    ap.add_argument("--spacings", default="1,2,3,4,5,6")
    ap.add_argument("--ccy", default="USD", help="印明細用邊個幣")
    ap.add_argument("--mode", default="both", choices=("fingerprint", "universe", "both"))
    args = ap.parse_args(argv)

    syms = [s.strip() for s in args.symbols.split(",") if s.strip()]
    buckets = {}
    for s in syms:
        path = None
        for suffix in ("_M1_60d.csv.gz", "_M1_60d.csv"):
            cand = os.path.join(args.m1_dir, s + suffix)
            if os.path.exists(cand):
                path = cand
                break
        if path is None:
            print(f"WARN: 搵唔到 {s} 的 60d dump，跳過")
            continue
        buckets[s] = load_m1_60d(path)
        ks = sorted(buckets[s])
        print(f"{s}: {len(ks)} 根 H1  "
              f"{dt.datetime.fromtimestamp(ks[0], dt.timezone.utc):%m-%d %H:%M} → "
              f"{dt.datetime.fromtimestamp(ks[-1], dt.timezone.utc):%m-%d %H:%M}")
    if not buckets:
        print("ERROR: 冇任何 M1 可讀", flush=True)
        return 2

    contributions = {k: v for k, v in DEFAULT_CONTRIBUTIONS.items()
                     if all(inst in buckets for inst, _ in v)}
    truth = load_truth_timeline(args.timeline)
    spacings = [int(x) for x in args.spacings.split(",") if x.strip()]

    print()
    print(f"宇宙：{', '.join(sorted(buckets))} ⇒ 幣 {', '.join(contributions)}")

    if args.mode in ("fingerprint", "both") and args.ccy in contributions:
        print()
        print("── 模式 1：直接比指紋（⚠️ 受宇宙大小偏誤，k 少會顯得跳得多）──")
        rows = sweep_spacing(buckets, truth, contributions, spacings)
        for item in rows:
            print(summarise_row(item, args.ccy))

    if args.mode in ("universe", "both") and args.ccy in contributions:
        print()
        print("── 模式 2：變異數分解外推到真實 pair 數（宇宙偏誤已消除）──")
        n_pairs = DENOMINATOR[args.ccy]
        urows = sweep_universe(buckets, truth, args.ccy, contributions[args.ccy],
                               n_pairs, spacings)
        for item in urows:
            print(summarise_universe_row(item, n_pairs))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
